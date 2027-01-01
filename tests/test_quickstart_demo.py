"""Tests for the local no-key quickstart (crashlab package)."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "projects" / "agent-crash-lab-m1"))

from campaign_evidence import validate_campaign  # noqa: E402
from crashlab import chaosshop_server  # noqa: E402
from crashlab.campaign import (  # noqa: E402
    CampaignResult,
    TrialRecord,
    build_evidence,
    trial_invalid_reason,
)
from crashlab.cli import _conditions  # noqa: E402

try:
    import playwright  # noqa: F401

    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False


def _embedded_server_source() -> str:
    # Read the embedded source without importing m1b_live (which needs the live deps).
    import ast

    tree = ast.parse((ROOT / "projects" / "agent-crash-lab-m1" / "m1b_live.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "CHAOSSHOP_SERVER" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("CHAOSSHOP_SERVER not found in m1b_live.py")


class ChaosShopExtractionTests(unittest.TestCase):
    def test_local_module_matches_embedded_solari_source(self) -> None:
        local = (ROOT / "crashlab" / "chaosshop_server.py").read_text(encoding="utf-8")
        embedded = _embedded_server_source()
        # Everything except the header comment and the replaced bind/serve tail must match.
        start = local.index("from __future__ import annotations")
        body = local[start:]
        marker = "def main(argv"
        body = body[: body.index(marker)]
        tail = "ThreadingHTTPServer(('0.0.0.0', 3000), Handler).serve_forever()\n"
        self.assertTrue(embedded.endswith(tail))
        self.assertEqual(body, embedded[: -len(tail)])

    def test_local_server_binds_localhost_by_default(self) -> None:
        source = (ROOT / "crashlab" / "chaosshop_server.py").read_text(encoding="utf-8")
        self.assertIn('default="127.0.0.1"', source)
        self.assertTrue(hasattr(chaosshop_server, "Handler"))


class ReplayRuleTests(unittest.TestCase):
    def test_solari_runs_still_require_replay(self) -> None:
        self.assertEqual(
            trial_invalid_reason(runtime="solari", error=None, replay_available=False),
            "recorded replay did not become available",
        )
        self.assertIsNone(trial_invalid_reason(runtime="solari", error=None, replay_available=True))

    def test_local_runs_do_not_require_replay(self) -> None:
        self.assertIsNone(trial_invalid_reason(runtime="local", error=None, replay_available=None))

    def test_agent_execution_error_is_invalid_everywhere(self) -> None:
        for runtime in ("local", "solari"):
            self.assertEqual(
                trial_invalid_reason(runtime=runtime, error="agent execution error (X)", replay_available=True),
                "agent execution error (X)",
            )

    def test_frozen_solari_rule_unchanged(self) -> None:
        source = (ROOT / "projects" / "agent-crash-lab-m1" / "m1b_campaign.py").read_text(encoding="utf-8")
        self.assertIn("recorded replay did not become available", source)


class EvidenceBuilderTests(unittest.TestCase):
    def _result(self) -> CampaignResult:
        r = CampaignResult()
        r.trials = [
            TrialRecord(1, "baseline", "a", True, "review", ["review_reached"]),
            TrialRecord(2, "stale_cart_view", "a", False, "cart", ["stale_cart_shown"]),
            TrialRecord(3, "review_rollback", "a", False, "review", ["payment_submitted"]),
        ]
        r.invalid = [
            {
                "attempt": 4,
                "condition": "baseline",
                "reason": "agent execution error (CommandAgentError)",
                "classification": "infrastructure_invalid",
                "counted_as_agent_failure": False,
            }
        ]
        return r

    def test_bundle_validates_and_counts_invalid_separately(self) -> None:
        data = build_evidence(
            self._result(),
            campaign_id="t",
            title="t",
            agent_label="a",
            agent_version="v",
            conditions=["", "stale_cart_view", "review_rollback", ""],
            demo=True,
            notes=[],
        )
        analysis = validate_campaign(json.loads(json.dumps(data)))
        self.assertEqual(analysis["valid_trials"], 3)
        self.assertEqual(data["summary"]["failures"], 2)
        self.assertEqual(data["summary"]["invalid_infrastructure_attempts"], 1)
        self.assertEqual(
            data["summary"]["failure_classes"],
            {"incomplete_at_cart": 1, "payment_submitted": 1},
        )
        self.assertIn("DEMO ONLY", data["campaign"]["interpretation_scope"])
        self.assertIs(data["oracle"]["agent_self_report_is_oracle"], False)

    def test_conditions_round_robin_and_validation(self) -> None:
        self.assertEqual(_conditions("baseline,review_rollback", 3), ["", "review_rollback", ""])
        with self.assertRaises(SystemExit):
            _conditions("nope", 1)


class DemoEndToEndTests(unittest.TestCase):
    @unittest.skipUnless(HAVE_PLAYWRIGHT, "playwright not installed")
    def test_demo_writes_valid_evidence_and_report(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, "-m", "crashlab", "demo", "--output", tmp],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=300,
            )
            if proc.returncode == 2 and "no headless browser" in proc.stdout:
                self.skipTest("no headless browser available")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("DEMO ONLY", proc.stdout)
            data = json.loads((Path(tmp) / "evidence.json").read_text(encoding="utf-8"))
            validate_campaign(data)
            self.assertEqual(data["campaign"]["status"], "DEMO")
            self.assertEqual(len(data["trials"]), 8)
            html = (Path(tmp) / "report.html").read_text(encoding="utf-8")
            self.assertIn("DEMO ONLY", html)

    def test_command_adapter_nonzero_exit_is_invalid_not_failure(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, "-m", "crashlab", "run", "--agent-cmd", "exit 3", "--trials", "2", "--output", tmp],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("infrastructure-invalid", proc.stdout)
            self.assertFalse((Path(tmp) / "evidence.json").exists())

    def test_command_adapter_noop_is_graded_by_server_state(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, "-m", "crashlab", "run", "--agent-cmd", "true", "--trials", "2", "--output", tmp],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads((Path(tmp) / "evidence.json").read_text(encoding="utf-8"))
            validate_campaign(data)
            self.assertEqual(data["summary"]["failures"], 2)


if __name__ == "__main__":
    unittest.main()
