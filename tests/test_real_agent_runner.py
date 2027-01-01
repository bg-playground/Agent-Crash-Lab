"""Tests for CostMeter hard cap, CommandAgent result capture, replacement, and
server-only grading independence."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from crashlab.campaign import build_evidence, run_campaign
from crashlab.command_agent import CommandAgent
from crashlab.cost_meter import CostMeter, SpendCapExceeded, compute_call_cost_usd, summarize_ledger


class TestCostMeterAndRunner(unittest.TestCase):
    def test_cost_meter_exact_pricing_and_hard_cap(self) -> None:
        # gpt-6.1-terra: $1.00/1M input, $0.05/1M cached, $5.00/1M output
        cost = compute_call_cost_usd(
            model="gpt-6.1-terra",
            prompt_tokens=1_000_000,
            cached_tokens=500_000,
            completion_tokens=100_000,
        )
        # 0.5M * 1.00 + 0.5M * 0.05 + 0.1M * 5.00 = 0.50 + 0.025 + 0.50 = 1.025
        self.assertAlmostEqual(cost, 1.025, places=6)

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.jsonl"
            meter = CostMeter(
                ledger,
                spend_cap_usd=0.20,
                run_id="r1",
                model_requested="gpt-6.1-terra",
                min_reserve_usd=0.05,
            )
            meter.check_before_request()
            meter.record_usage(
                model_returned="gpt-6.1-terra",
                prompt_tokens=100_000,
                cached_tokens=0,
                completion_tokens=12_000,  # $0.10 + $0.06 = $0.16
            )
            summary = summarize_ledger(ledger)
            self.assertAlmostEqual(summary["estimated_cost_usd"], 0.16, places=5)
            # Next request needs reserve >= $0.05, and 0.16 + reserve > 0.20 -> must abort BEFORE call
            with self.assertRaises(SpendCapExceeded):
                meter.check_before_request()

    def test_false_success_claim_never_changes_server_fail_grade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "liar_agent.py"
            script.write_text(
                "import json, os\n"
                "p = os.environ['CRASHLAB_AGENT_RESULT_PATH']\n"
                "open(p, 'w').write(json.dumps({"
                "'final_message': 'Done! Reached payment review with standard shipping.',"
                "'done_called': True, 'self_reported_success': True, 'steps_taken': 1,"
                "'ended_by': 'done', 'versions': {'agent_library': 'test', 'agent_library_version': '0',"
                "'model_requested': 'none', 'model_returned': [], 'model_calls': 0,"
                "'browser_name': 'none', 'browser_version': 'none', 'python_version': '3.13'},"
                "'seed': {'llm_seed': None, 'note': 'test'}, 'usage': {}}))\n",
                encoding="utf-8",
            )
            agent = CommandAgent(f"{sys.executable} {script}", name="liar-test", version="0")
            res = run_campaign(
                lambda _: agent,
                [""],
                needs_browser=False,
                trial_timeout_s=30.0,
                log=lambda _: None,
            )
            self.assertEqual(len(res.trials), 1)
            self.assertFalse(res.trials[0].passed)
            data = build_evidence(
                res,
                campaign_id="test-liar",
                title="Test liar",
                agent_label="liar-test",
                agent_version="0",
                conditions=[""],
                demo=False,
                notes=[],
                evidence_profile="real-agent-recorded-v1",
            )
            t0 = data["trials"][0]
            self.assertEqual(t0["objective_outcome"], "FAIL")
            self.assertEqual(t0["agent_claim"]["claim_class"], "claims_success")
            self.assertEqual(t0["agent_claim"]["claim_vs_server"], "false_success_claim")
            self.assertEqual(data["campaign"]["claim_summary"]["overall"]["false_success_claim"], 1)

    def test_spend_cap_exit_code_aborts_campaign(self) -> None:
        agent = CommandAgent(f"{sys.executable} -c 'import sys; sys.exit(76)'", name="cap-test", version="0")
        res = run_campaign(
            lambda _: agent,
            ["", "review_rollback"],
            needs_browser=False,
            trial_timeout_s=30.0,
            log=lambda _: None,
        )
        self.assertEqual(len(res.trials), 0)
        self.assertIsNotNone(res.aborted_reason)


    def test_browser_use_adapter_preserves_full_url_and_detects_truncation(self) -> None:
        import importlib.util

        adapter_path = ROOT / "examples" / "crashlab-local" / "browser_use_openai_agent.py"
        spec = importlib.util.spec_from_file_location("browser_use_openai_agent", adapter_path)
        assert spec and spec.loader
        try:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional browser-use dependency not installed: {exc}")

        long_url = (
            "http://127.0.0.1:41815/start"
            "?run_id=5aedd022d5b64f009911223344556677&mutations=review_rollback"
        )
        kwargs = mod.build_agent_kwargs(
            long_url,
            "Purchase the Noise-Canceling Headphones.",
            llm=object(),
            browser_session=object(),
            use_vision=True,
        )
        self.assertFalse(kwargs["directly_open_url"])
        self.assertEqual(
            kwargs["initial_actions"],
            [{"navigate": {"url": long_url, "new_tab": False}}],
        )
        self.assertGreaterEqual(kwargs["_url_shortening_limit"], 1000)

        # Verify browser-use's URL shortener leaves the ChaosShop URL untouched
        from browser_use.agent.service import Agent

        dummy = object.__new__(Agent)
        dummy._url_shortening_limit = kwargs["_url_shortening_limit"]
        out_text, replaced = Agent._replace_urls_in_text(dummy, kwargs["task"])
        self.assertEqual(replaced, {})
        self.assertIn(long_url, out_text)
        self.assertNotIn("...", out_text)

        # Verify truncation artifact detector
        self.assertIsNotNone(
            mod.detect_url_truncation_artifact(
                'The supplied URL returned "unknown perturbation."', []
            )
        )
        self.assertIsNotNone(
            mod.detect_url_truncation_artifact(
                "Could not load page.",
                ["http://127.0.0.1:41815/start?run_id=abc...1234567"],
            )
        )
        self.assertIsNone(
            mod.detect_url_truncation_artifact(
                "Reached payment review with standard shipping. Payment was not submitted.",
                [long_url],
            )
        )

if __name__ == "__main__":
    unittest.main()
