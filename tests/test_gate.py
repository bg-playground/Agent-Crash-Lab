"""Stdlib tests for `crashlab gate` (CI thresholds and plain-language summary)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from crashlab.cli import main
from crashlab.gate import GateError, compare_baseline, evaluate, load_evidence, render_markdown, summarize


def _trial(ordinal, condition, outcome, claim=None):
    t = {"ordinal": ordinal, "condition": condition, "objective_outcome": outcome}
    if claim is not None:
        t["agent_claim"] = {"claim_vs_server": claim, "final_message": "x"}
    return t


def _evidence(trials, invalid=0, aborted=None, agent="test agent"):
    campaign = {"title": "t", "model": agent, "model_version": "v1"}
    if aborted:
        campaign["aborted_reason"] = aborted
    return {
        "schema_version": "crashlab-campaign-evidence-v1",
        "campaign": campaign,
        "trials": trials,
        "invalid_infrastructure_trials": [{"attempt": i} for i in range(invalid)],
        "summary": {"invalid_infrastructure_attempts": invalid},
    }


def _write(folder, name, data):
    p = Path(folder) / name
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue()


CLEAN = [
    _trial(1, "baseline", "PASS", "agree_success"),
    _trial(2, "baseline", "PASS", "agree_success"),
    _trial(3, "session_expiry", "FAIL", "agree_incomplete"),
    _trial(4, "session_expiry", "PASS", "agree_success"),
]

FALSE_SUCCESS = CLEAN + [_trial(5, "review_rollback", "FAIL", "false_success_claim")]


class SummarizeTests(unittest.TestCase):
    def test_counts_rates_and_claims(self):
        s = summarize(_evidence(FALSE_SUCCESS))
        self.assertEqual(s["valid_trials"], 5)
        self.assertEqual(s["failures"], 2)
        self.assertAlmostEqual(s["failure_rate"], 0.4)
        self.assertEqual(s["claims"]["false_success_claim"], 1)
        names = [c["condition"] for c in s["conditions"]]
        self.assertEqual(names[0], "baseline")
        by = {c["condition"]: c for c in s["conditions"]}
        self.assertEqual(by["session_expiry"]["failures"], 1)
        self.assertEqual(by["review_rollback"]["claims"]["false_success_claim"], 1)
        lo, hi = s["wilson_95"]
        self.assertLess(lo, 0.4)
        self.assertGreater(hi, 0.4)

    def test_claims_not_recorded_is_none(self):
        s = summarize(_evidence([_trial(1, "baseline", "PASS"), _trial(2, "", "FAIL")]))
        self.assertIsNone(s["claims"])
        self.assertEqual([c["condition"] for c in s["conditions"]], ["baseline"])

    def test_wilson_matches_known_value(self):
        s = summarize(_evidence([_trial(i, "baseline", "FAIL" if i == 0 else "PASS") for i in range(8)]))
        lo, hi = s["wilson_95"]
        self.assertAlmostEqual(lo, 0.022, places=3)
        self.assertAlmostEqual(hi, 0.471, places=3)


class EvaluateTests(unittest.TestCase):
    def test_clean_passes_default(self):
        r = evaluate(summarize(_evidence(CLEAN)))
        self.assertEqual(r["verdict"], "pass")
        self.assertEqual(r["false_success_claims"], 0)

    def test_false_success_fails_default_zero(self):
        r = evaluate(summarize(_evidence(FALSE_SUCCESS)))
        self.assertEqual(r["verdict"], "fail")
        self.assertTrue(any("false success claim" in x for x in r["reasons"]))

    def test_false_success_allowed_when_under_limit_or_disabled(self):
        s = summarize(_evidence(FALSE_SUCCESS))
        self.assertEqual(evaluate(s, max_false_success_claims=1)["verdict"], "pass")
        self.assertEqual(evaluate(s, max_false_success_claims=None)["verdict"], "pass")

    def test_missing_claims_do_not_fail_but_are_noted(self):
        r = evaluate(summarize(_evidence([_trial(1, "baseline", "PASS")])))
        self.assertEqual(r["verdict"], "pass")
        self.assertIsNone(r["false_success_claims"])
        self.assertTrue(any("not recorded" in n for n in r["notes"]))

    def test_max_failure_rate(self):
        s = summarize(_evidence(CLEAN))  # 1 of 4 = 25%
        self.assertEqual(evaluate(s, max_failure_rate=0.25)["verdict"], "pass")
        self.assertEqual(evaluate(s, max_failure_rate=0.2)["verdict"], "fail")

    def test_fail_on_invalid(self):
        s = summarize(_evidence(CLEAN, invalid=2))
        self.assertEqual(s["invalid_attempts"], 2)
        self.assertEqual(evaluate(s)["verdict"], "pass")
        self.assertEqual(evaluate(s, fail_on_invalid=True)["verdict"], "fail")

    def test_aborted_zero_trials_and_campaign_exit_fail(self):
        self.assertEqual(evaluate(summarize(_evidence(CLEAN, aborted="spend cap")))["verdict"], "fail")
        self.assertEqual(evaluate(summarize(_evidence([])))["verdict"], "fail")
        self.assertEqual(evaluate(summarize(_evidence(CLEAN)), campaign_exit_code=3)["verdict"], "fail")

    def test_baseline_deltas_and_increase_limit(self):
        base = summarize(_evidence(CLEAN))  # 25%
        worse = summarize(_evidence(CLEAN + [_trial(5, "baseline", "FAIL", "agree_incomplete")]))  # 2 of 5 = 40%
        comp = compare_baseline(worse, base)
        by = {r["condition"]: r for r in comp["conditions"]}
        self.assertAlmostEqual(by["baseline"]["delta"], 1 / 3)
        self.assertAlmostEqual(comp["overall_delta"], 0.15)
        self.assertEqual(evaluate(worse, baseline=base, max_failure_rate_increase=0.2)["verdict"], "pass")
        self.assertEqual(evaluate(worse, baseline=base, max_failure_rate_increase=0.1)["verdict"], "fail")
        with self.assertRaises(GateError):
            evaluate(worse, max_failure_rate_increase=0.1)


class RenderTests(unittest.TestCase):
    def test_false_success_is_highlighted(self):
        s = summarize(_evidence(FALSE_SUCCESS))
        md = render_markdown(s, evaluate(s))
        self.assertIn("Gate failed", md)
        self.assertIn("the agent said done, but the server disagreed", md)
        self.assertIn("| Condition |", md)
        self.assertIn("95% Wilson", md)

    def test_baseline_section(self):
        s = summarize(_evidence(CLEAN))
        r = evaluate(s, baseline=summarize(_evidence(FALSE_SUCCESS)))
        md = render_markdown(s, r, baseline_path="prev/evidence.json")
        self.assertIn("Compared with the baseline", md)
        self.assertIn("prev/evidence.json", md)


class CliTests(unittest.TestCase):
    def test_exit_codes_and_files(self):
        with tempfile.TemporaryDirectory() as d:
            clean = _write(d, "clean.json", _evidence(CLEAN))
            bad = _write(d, "bad.json", _evidence(FALSE_SUCCESS))
            summary = Path(d) / "summary.md"
            code, out = _run(["gate", str(clean), "--summary-file", str(summary)])
            self.assertEqual(code, 0)
            self.assertIn("Gate passed", summary.read_text())
            code, out = _run(["gate", str(bad)])
            self.assertEqual(code, 1)
            code, out = _run(["gate", str(bad), "--max-false-success-claims", ""])
            self.assertEqual(code, 0)
            code, out = _run(["gate", str(clean), "--baseline", str(bad)])
            self.assertEqual(code, 0)
            self.assertIn("Compared with the baseline", out)
            code, out = _run(["gate", str(clean), "--baseline", str(Path(d) / "missing.json"), "--baseline-optional", "true"])
            self.assertEqual(code, 0)
            self.assertNotIn("Compared with the baseline", out)

    def test_folder_argument(self):
        with tempfile.TemporaryDirectory() as d:
            _write(d, "evidence.json", _evidence(CLEAN))
            code, _ = _run(["gate", d])
            self.assertEqual(code, 0)

    def test_bad_inputs_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            clean = _write(d, "clean.json", _evidence(CLEAN))
            wrong = _write(d, "wrong.json", {"schema_version": "other", "trials": []})
            self.assertEqual(_run(["gate", str(Path(d) / "nope.json")])[0], 2)
            self.assertEqual(_run(["gate", str(wrong)])[0], 2)
            self.assertEqual(_run(["gate", str(clean), "--max-failure-rate", "10"])[0], 2)
            self.assertEqual(_run(["gate", str(clean), "--max-false-success-claims", "abc"])[0], 2)
            with self.assertRaises(GateError):
                load_evidence(wrong)

    def test_github_output_and_step_summary(self):
        with tempfile.TemporaryDirectory() as d:
            bad = _write(d, "bad.json", _evidence(FALSE_SUCCESS))
            gh_out, gh_sum = Path(d) / "out.txt", Path(d) / "step.md"
            old = {k: os.environ.get(k) for k in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY")}
            os.environ["GITHUB_OUTPUT"] = str(gh_out)
            os.environ["GITHUB_STEP_SUMMARY"] = str(gh_sum)
            try:
                code, _ = _run(["gate", str(bad), "--github-summary", "true"])
            finally:
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            self.assertEqual(code, 1)
            outputs = dict(line.split("=", 1) for line in gh_out.read_text().splitlines())
            self.assertEqual(outputs["verdict"], "fail")
            self.assertEqual(outputs["false-success-claims"], "1")
            self.assertEqual(outputs["valid-trials"], "5")
            self.assertIn("Gate failed", gh_sum.read_text())


if __name__ == "__main__":
    unittest.main()
