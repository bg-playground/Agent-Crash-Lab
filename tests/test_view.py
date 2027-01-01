"""Stdlib tests for the local `crashlab view` dashboard."""

from __future__ import annotations

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
M1 = ROOT / "projects" / "agent-crash-lab-m1"

from crashlab.cli import main  # noqa: E402
from crashlab.view import (  # noqa: E402
    ViewError,
    build_comparison,
    build_dashboard_data,
    embed_json,
    load_evidence,
    render_html,
    resolve_inputs,
    wilson_interval,
)


def _trial(ordinal, condition, outcome, claim=None, cost=None):
    t = {
        "ordinal": ordinal,
        "condition": condition,
        "objective_outcome": outcome,
        "failure_class": "passed" if outcome == "PASS" else "incomplete_at_shipping",
        "final_stage": "review" if outcome == "PASS" else "shipping",
        "final_state": {"stage": "review" if outcome == "PASS" else "shipping", "shipping": None},
        "server_events": ["product_added", "cart_rendered"],
    }
    if claim:
        t["agent_claim"] = {"final_message": f"message {ordinal}", "claim_vs_server": claim, "claim_class": "claims_success"}
    if cost is not None:
        t["usage"] = {"estimated_cost_usd": cost}
    return t


def _campaign(cid, trials, invalid=None, status="CHARACTERIZED", ledger=None):
    campaign = {"id": cid, "title": cid, "status": status, "model": "test agent", "frozen_implementation_commit": "abc"}
    if ledger is not None:
        campaign["usage_summary"] = {"estimated_cost_usd": ledger}
    return {
        "schema_version": "crashlab-campaign-evidence-v1",
        "campaign": campaign,
        "trials": trials,
        "invalid_infrastructure_trials": invalid or [],
    }


def _write(folder: Path, name: str, data) -> Path:
    d = folder / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / "evidence.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


class LoadingTests(unittest.TestCase):
    def test_wilson_matches_report_values(self):
        lo, hi = wilson_interval(2, 20)
        self.assertAlmostEqual(lo, 0.028, places=3)
        self.assertAlmostEqual(hi, 0.301, places=3)
        lo, hi = wilson_interval(0, 80)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.0458, places=3)
        self.assertIsNone(wilson_interval(0, 0))

    def test_campaign_aggregation_and_claims(self):
        with tempfile.TemporaryDirectory() as tmp:
            trials = [
                _trial(1, "baseline", "PASS", "agree_success", 0.01),
                _trial(2, "review_rollback", "FAIL", "false_success_claim", 0.02),
                _trial(3, "review_rollback", "PASS", "false_incomplete_claim", 0.03),
                _trial(4, "baseline", "FAIL", "agree_incomplete", 0.04),
            ]
            p = _write(Path(tmp), "run-a", _campaign("run-a-v1", trials, invalid=[{"attempt": 9, "condition": "baseline", "reason": "timeout"}], ledger=1.5))
            run = load_evidence(p)
        self.assertEqual(run["label"], "run-a")
        self.assertEqual((run["valid_trials"], run["failures"], run["recoveries"]), (4, 2, 2))
        self.assertEqual(run["failure_rate"], 0.5)
        self.assertEqual(run["invalid_attempts"], 1)
        self.assertEqual(run["invalid"][0]["reason"], "timeout")
        self.assertEqual([c["name"] for c in run["conditions"]], ["baseline", "review_rollback"])
        self.assertEqual(run["conditions"][1]["failure_rate"], 0.5)
        self.assertEqual(run["conditions"][1]["label"], "Checkout rolled back before review")
        self.assertTrue(run["claims_recorded"])
        self.assertEqual(run["claims"]["false_success_claim"], 1)
        self.assertEqual(run["claims_by_condition"]["review_rollback"]["false_success_claim"], 1)
        # Spend is this run's own trial costs, not the shared ledger running total.
        self.assertAlmostEqual(run["spend_usd"], 0.10)
        self.assertEqual(run["ledger_total_usd"], 1.5)
        self.assertEqual(run["trials"][1]["agent_message"], "message 2")

    def test_demo_without_claims_and_generic_example(self):
        run = load_evidence(M1 / "evidence" / "generic_campaign.example.json")
        self.assertFalse(run["claims_recorded"])
        self.assertIsNone(run["claims"])
        self.assertEqual(run["valid_trials"], 10)
        self.assertEqual(run["failures"], 2)
        self.assertEqual(run["invalid_attempts"], 2)
        self.assertIsNone(run["spend_usd"])

    def test_m1c_sample_uses_saved_summary(self):
        run = load_evidence(M1 / "evidence" / "m1c_characterization.json")
        self.assertEqual(run["schema"], "m2-evidence-v1")
        self.assertEqual(run["label"], "M1C")
        self.assertEqual((run["valid_trials"], run["failures"]), (20, 2))
        self.assertAlmostEqual(run["failure_rate"], 0.1)
        self.assertEqual(run["wilson_95"], [round(0.0279, 4), round(0.301, 4)])
        self.assertEqual(len(run["trials"]), 20)
        self.assertEqual(run["retained_trial_details"], 1)
        self.assertEqual(run["conditions"][0]["name"], "review_rollback")
        self.assertEqual(run["trials"][19]["outcome"], "PASS")
        self.assertEqual(run["trials"][0]["outcome"], "unavailable")

    def test_bad_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{\"schema_version\": \"other\"}", encoding="utf-8")
            with self.assertRaises(ViewError):
                load_evidence(bad)
            bad.write_text("not json", encoding="utf-8")
            with self.assertRaises(ViewError):
                load_evidence(bad)
            with self.assertRaises(ViewError):
                resolve_inputs([str(Path(tmp) / "missing.json")])
            with self.assertRaises(ViewError):
                resolve_inputs([tmp])

    def test_resolve_directories_and_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = _write(root, "a", _campaign("a", [_trial(1, "baseline", "PASS")]))
            b = _write(root, "nested/b", _campaign("b", [_trial(1, "baseline", "PASS")]))
            self.assertEqual(resolve_inputs([str(a)]), [a])
            self.assertEqual(resolve_inputs([str(a.parent)]), [a])
            self.assertEqual(resolve_inputs([tmp]), [a, b])
            self.assertEqual(resolve_inputs([str(a), str(a.parent), tmp]), [a, b])


class ComparisonTests(unittest.TestCase):
    def test_deltas_and_untested_conditions(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = _write(Path(tmp), "a", _campaign("a", [_trial(1, "baseline", "FAIL"), _trial(2, "baseline", "PASS"), _trial(3, "review_rollback", "FAIL")]))
            b = _write(Path(tmp), "b", _campaign("b", [_trial(1, "baseline", "PASS"), _trial(2, "baseline", "PASS"), _trial(3, "silent_shipping_drop", "PASS")]))
            data = build_dashboard_data([a, b])
        cmp = data["comparison"]
        self.assertEqual(cmp["overall"][0]["rate"], round(2 / 3, 4))
        self.assertEqual(cmp["overall"][1]["delta_vs_first"], round(0 - 2 / 3, 4))
        rows = {r["name"]: r for r in cmp["rows"]}
        self.assertEqual(rows["baseline"]["cells"][1]["delta_vs_first"], -0.5)
        self.assertIsNone(rows["review_rollback"]["cells"][1]["rate"])
        self.assertIsNone(rows["silent_shipping_drop"]["cells"][0]["rate"])
        self.assertIsNone(cmp["story"])

    def test_single_run_has_no_comparison(self):
        data = build_dashboard_data([M1 / "evidence" / "m1c_characterization.json"])
        self.assertIsNone(data["comparison"])

    def test_ra_story_detected_by_campaign_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = _write(Path(tmp), "x", _campaign("ra1-real-agent-recorded-v1", [_trial(1, "baseline", "FAIL", "agree_incomplete")]))
            b = _write(Path(tmp), "y", _campaign("ra1b-real-agent-recorded-v1", [_trial(1, "baseline", "PASS", "agree_success")]))
            story = build_comparison(build_dashboard_data([a, b])["runs"])["story"]
        self.assertEqual(story["kind"], "ra1_to_ra1b")
        self.assertEqual((story["from_rate"], story["to_rate"]), (1.0, 0.0))


class HtmlTests(unittest.TestCase):
    def _data_from_html(self, html):
        m = re.search(r'<script id="crashlab-data" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(m)
        return json.loads(m.group(1))

    def test_embedded_json_cannot_close_script(self):
        text = embed_json({"m": "</script><script>alert(1)</script> & \u2028"})
        self.assertNotIn("</script", text)
        self.assertNotIn("<", text)
        self.assertEqual(json.loads(text)["m"], "</script><script>alert(1)</script> & \u2028")

    def test_html_is_self_contained_and_escapes_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = _trial(1, "baseline", "FAIL", "false_success_claim")
            t["agent_claim"]["final_message"] = "</script><img src=x onerror=alert(1)>"
            p = _write(Path(tmp), "a", _campaign("a", [t]))
            html = render_html(build_dashboard_data([p]))
        self.assertNotRegex(html, r"(?i)<script[^>]+src=")
        self.assertNotRegex(html, r"(?i)<link[^>]+href=")
        self.assertNotRegex(html, r"(?i)(src|href)\s*=\s*[\"']?https?://")
        self.assertNotIn("fetch(", html)
        self.assertNotIn("XMLHttpRequest", html)
        self.assertNotIn("<img src=x", html)
        data = self._data_from_html(html)
        self.assertEqual(data["runs"][0]["trials"][0]["agent_message"], "</script><img src=x onerror=alert(1)>")
        for needle in ("Failures by condition", "What the agent said vs. what the server recorded", "Trials", "Runs only on this computer"):
            self.assertIn(needle, html)

    def test_cli_writes_dashboard_and_demo_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = _write(Path(tmp), "a", _campaign("a", [_trial(1, "baseline", "PASS")], status="DEMO"))
            b = _write(Path(tmp), "b", _campaign("b", [_trial(1, "baseline", "FAIL")]))
            out = Path(tmp) / "view.html"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(["view", str(a.parent), str(b), "--no-open", "--output", str(out)])
            self.assertEqual(code, 0)
            self.assertTrue(out.is_file())
            self.assertIn("Dashboard (2 evidence files)", buf.getvalue())
            data = self._data_from_html(out.read_text(encoding="utf-8"))
            self.assertEqual(len(data["runs"]), 2)
            self.assertTrue(data["runs"][0]["demo"])
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(main(["view", str(Path(tmp) / "nope"), "--no-open"]), 2)


if __name__ == "__main__":
    unittest.main()
