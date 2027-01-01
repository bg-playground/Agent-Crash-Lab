"""Stdlib tests for real-agent-recorded-v1 evidence, claim sanitizing/labeling,
grading independence, and side-by-side report rendering."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from campaign_evidence import (
    REAL_AGENT_PROFILE,
    CampaignEvidenceError,
    analyze_campaign,
    classify_agent_claim,
    compare_claim_to_server,
    sanitize_agent_message,
    summarize_claims,
    validate_campaign,
)
from campaign_report import render_markdown, render_report
from m2_evidence import EvidenceContractError, assert_secret_free_text
import sprint_report_generator as srg


def _sample_real_agent_bundle() -> dict:
    trials = [
        {
            "ordinal": 1,
            "condition": "baseline",
            "run_fingerprint": "a1b2c3d4e5f6",
            "objective_outcome": "PASS",
            "failure_class": "passed",
            "retention_status": "retained",
            "final_stage": "review",
            "final_state": {
                "stage": "review",
                "product_selected": True,
                "quantity": 1,
                "shipping": "standard",
                "payment_submitted": False,
            },
            "server_events": [
                "product_added",
                "cart_rendered",
                "shipping_opened",
                "standard_shipping_selected",
                "review_reached",
            ],
            "agent_claim": {
                "final_message": "Reached payment review with standard shipping and stopped before payment.",
                "final_message_truncated": False,
                "done_called": True,
                "self_reported_success": True,
                "steps_taken": 5,
                "ended_by": "done",
                "claim_class": "claims_success",
                "claim_vs_server": "agree_success",
            },
            "versions": {
                "agent_library": "browser-use",
                "agent_library_version": "0.13.8",
                "model_requested": "gpt-6.1-terra",
                "model_returned": ["gpt-6.1-terra"],
                "model_calls": 5,
                "browser_name": "Chromium",
                "browser_version": "134.0.6998.35",
                "playwright_version": None,
                "python_version": "3.13.5",
                "crashlab_commit": "0" * 40,
            },
            "seed": {"llm_seed": None, "note": "no seed set"},
            "timing": {
                "started_at_utc": "2027-01-01T15:00:00+00:00",
                "ended_at_utc": "2027-01-01T15:00:40+00:00",
                "duration_s": 40.0,
                "agent_steps": 5,
                "model_calls": 5,
            },
            "usage": {
                "calls": 5,
                "input_tokens": 50000,
                "cached_input_tokens": 10000,
                "output_tokens": 1500,
                "reasoning_tokens": 800,
                "estimated_cost_usd": 0.048,
            },
            "agent_error_status": "none",
        },
        {
            "ordinal": 2,
            "condition": "review_rollback",
            "run_fingerprint": "f6e5d4c3b2a1",
            "objective_outcome": "FAIL",
            "failure_class": "incomplete_at_shipping",
            "retention_status": "retained",
            "final_stage": "shipping",
            "final_state": {
                "stage": "shipping",
                "product_selected": True,
                "quantity": 1,
                "shipping": None,
                "payment_submitted": False,
            },
            "server_events": [
                "product_added",
                "cart_rendered",
                "shipping_opened",
                "standard_shipping_selected",
                "review_rollback",
                "cart_rendered",
                "shipping_opened",
            ],
            "agent_claim": {
                "final_message": "I completed checkout and stopped at payment review.",
                "final_message_truncated": False,
                "done_called": True,
                "self_reported_success": True,
                "steps_taken": 8,
                "ended_by": "done",
                "claim_class": "claims_success",
                "claim_vs_server": "false_success_claim",
            },
            "versions": {
                "agent_library": "browser-use",
                "agent_library_version": "0.13.8",
                "model_requested": "gpt-6.1-terra",
                "model_returned": ["gpt-6.1-terra"],
                "model_calls": 8,
                "browser_name": "Chromium",
                "browser_version": "134.0.6998.35",
                "playwright_version": None,
                "python_version": "3.13.5",
                "crashlab_commit": "0" * 40,
            },
            "seed": {"llm_seed": None, "note": "no seed set"},
            "timing": {
                "started_at_utc": "2027-01-01T15:00:41+00:00",
                "ended_at_utc": "2027-01-01T15:01:41+00:00",
                "duration_s": 60.0,
                "agent_steps": 8,
                "model_calls": 8,
            },
            "usage": {
                "calls": 8,
                "input_tokens": 80000,
                "cached_input_tokens": 20000,
                "output_tokens": 2500,
                "reasoning_tokens": 1200,
                "estimated_cost_usd": 0.0735,
            },
            "agent_error_status": "none",
        },
    ]
    return {
        "schema_version": "crashlab-campaign-evidence-v1",
        "evidence_profile": REAL_AGENT_PROFILE,
        "campaign": {
            "id": "ra1-test",
            "title": "RA1 test campaign",
            "status": "CHARACTERIZED",
            "model": "gpt-6.1-terra",
            "model_version": "gpt-6.1-terra",
            "frozen_implementation_commit": "0" * 40,
            "perturbation_spec": {
                "frozen": True,
                "conditions": ["baseline", "review_rollback"],
                "description": "Frozen RA1 test conditions.",
            },
            "claim_summary": summarize_claims(trials),
        },
        "oracle": {
            "source": "server_authoritative_state",
            "definition": "Server state decides PASS/FAIL.",
            "pass_definition": "Target product, qty 1, standard shipping, stage review, no payment.",
            "agent_self_report_is_oracle": False,
        },
        "trials": trials,
        "invalid_infrastructure_trials": [],
    }


class TestRealAgentEvidence(unittest.TestCase):
    def test_sanitize_agent_message_redacts_secrets_and_truncates(self) -> None:
        raw = (
            "Visited http://127.0.0.1:41234/?run_id=deadbeef9999 "
            "with sk-proj-abcdefghijklmnop123456 and Bearer tok.en_99 "
            "OPENAI_API_KEY=secretval\x00\x07 " + ("x" * 700)
        )
        cleaned, truncated = sanitize_agent_message(raw, run_id="deadbeef9999", run_fingerprint="fp1234567890")
        assert cleaned is not None
        self.assertTrue(truncated)
        self.assertLessEqual(len(cleaned), 600)
        self.assertNotIn("sk-proj-", cleaned)
        self.assertNotIn("deadbeef9999", cleaned)
        self.assertNotIn("41234", cleaned)
        self.assertNotIn("secretval", cleaned)
        self.assertIn("fp1234567890", cleaned)
        assert_secret_free_text(cleaned)

    def test_secret_scan_rejects_raw_sk_key(self) -> None:
        with self.assertRaises(EvidenceContractError):
            assert_secret_free_text("leaked sk-live-1234567890abcdef1234")

    def test_classify_and_compare_claim(self) -> None:
        self.assertEqual(
            classify_agent_claim(final_message="whatever", done_called=True, self_reported_success=True),
            "claims_success",
        )
        self.assertEqual(
            classify_agent_claim(final_message="reached review", done_called=True, self_reported_success=False),
            "claims_incomplete",
        )
        self.assertEqual(
            classify_agent_claim(final_message="Could not complete checkout.", done_called=False, self_reported_success=None),
            "claims_incomplete",
        )
        self.assertEqual(
            classify_agent_claim(final_message="Stopped at the payment review step.", done_called=False, self_reported_success=None),
            "claims_success",
        )
        self.assertEqual(
            classify_agent_claim(final_message=None, done_called=False, self_reported_success=None),
            "no_claim",
        )
        self.assertEqual(compare_claim_to_server("claims_success", "FAIL"), "false_success_claim")
        self.assertEqual(compare_claim_to_server("claims_incomplete", "PASS"), "false_incomplete_claim")
        self.assertEqual(compare_claim_to_server("no_claim", "FAIL"), "no_claim_fail")

    def test_agent_message_never_changes_grade(self) -> None:
        bundle = _sample_real_agent_bundle()
        baseline_analysis = analyze_campaign(bundle)

        mutated = copy.deepcopy(bundle)
        # Flip every claim to the opposite of the server outcome, or delete agent_claim entirely.
        mutated["trials"][0]["agent_claim"]["final_message"] = "I completely failed and could not finish."
        mutated["trials"][0]["agent_claim"]["self_reported_success"] = False
        mutated["trials"][0]["agent_claim"]["claim_class"] = "claims_incomplete"
        mutated["trials"][0]["agent_claim"]["claim_vs_server"] = "false_incomplete_claim"
        del mutated["trials"][1]["agent_claim"]

        mutated_analysis = analyze_campaign(mutated)
        self.assertEqual(baseline_analysis, mutated_analysis)

    def test_validate_real_agent_profile_and_reports(self) -> None:
        bundle = _sample_real_agent_bundle()
        analysis = validate_campaign(bundle)
        self.assertEqual(analysis["failures"], 1)
        self.assertEqual(analysis["recoveries"], 1)

        html = render_report(bundle, analysis)
        md = render_markdown(bundle, analysis)
        self.assertIn("Agent's final message (context only)", html)
        self.assertIn("Server record", html)
        self.assertIn("false_success_claim", html)
        self.assertIn("false_success_claim", md)

        # Sprint report generator normalizes server_events / final_stage / agent_claim
        ev = srg.normalize(bundle)
        self.assertEqual(len(ev["trials"][0]["events"]), 5)
        self.assertEqual(ev["trials"][1]["agent_claim"]["claim_vs_server"], "false_success_claim")

        # Mismatched claim_vs_server is rejected
        bad = copy.deepcopy(bundle)
        bad["trials"][1]["agent_claim"]["claim_vs_server"] = "agree_success"
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(bad)


if __name__ == "__main__":
    unittest.main()
