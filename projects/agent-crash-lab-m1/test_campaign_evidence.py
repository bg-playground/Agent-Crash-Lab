from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from campaign_evidence import (
    CampaignEvidenceError,
    analyze_campaign,
    validate_campaign,
    validate_campaign_file,
)
from reliability_stats import wilson_interval

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "evidence" / "generic_campaign.example.json"


def load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class GenericCampaignEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = load_fixture()

    def test_example_fixture_validates(self) -> None:
        analysis = validate_campaign(self.data)
        self.assertEqual(analysis["valid_trials"], 10)
        self.assertEqual(analysis["recoveries"], 8)
        self.assertEqual(analysis["failures"], 2)
        self.assertEqual(analysis["invalid_infrastructure_attempts"], 2)
        self.assertTrue(analysis["fully_retained"])

    def test_validate_campaign_file_round_trip(self) -> None:
        data, analysis = validate_campaign_file(FIXTURE)
        self.assertEqual(data["schema_version"], "crashlab-campaign-evidence-v1")
        self.assertEqual(analysis["failure_classes"]["incomplete_at_shipping"], 1)

    def test_wilson_interval_matches_reliability_stats(self) -> None:
        analysis = validate_campaign(self.data)
        low, high = wilson_interval(2, 10)
        self.assertEqual(analysis["failure_probability_wilson_95"], [round(low, 3), round(high, 3)])
        self.assertEqual(analysis["failure_probability_wilson_95"], [0.057, 0.510])

    def test_missing_oracle_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        del changed["oracle"]
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_incomplete_oracle_definition_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        del changed["oracle"]["pass_definition"]
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_agent_self_report_cannot_be_oracle(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["oracle"]["agent_self_report_is_oracle"] = True
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_agent_self_report_source_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["oracle"]["source"] = "agent_self_report"
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_missing_commit_pin_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["campaign"]["frozen_implementation_commit"] = ""
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_missing_model_version_pin_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        del changed["campaign"]["model_version"]
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_unfrozen_perturbation_spec_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["campaign"]["perturbation_spec"]["frozen"] = False
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_wrong_schema_version_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["schema_version"] = "m2-evidence-v1"
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_not_retained_trial_cannot_carry_pass(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["trials"][0]["retention_status"] = "not_retained"
        changed["trials"][0]["objective_outcome"] = "PASS"
        with self.assertRaisesRegex(CampaignEvidenceError, "fabricated PASS/FAIL"):
            validate_campaign(changed)

    def test_not_retained_trial_cannot_carry_fail(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["trials"][2]["retention_status"] = "not_retained"
        changed["trials"][2]["objective_outcome"] = "FAIL"
        with self.assertRaisesRegex(CampaignEvidenceError, "fabricated PASS/FAIL"):
            validate_campaign(changed)

    def test_not_retained_unavailable_trial_is_allowed_with_disclosure(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["trials"][0]["retention_status"] = "not_retained"
        changed["trials"][0]["objective_outcome"] = "unavailable"
        changed["trials"][0]["failure_class"] = "unavailable"
        del changed["summary"]
        analysis = validate_campaign(changed)
        self.assertFalse(analysis["fully_retained"])
        self.assertEqual(analysis["unscored_trials"], 1)
        self.assertEqual(analysis["retention_counts"]["not_retained"], 1)
        self.assertNotIn("failure_rate", analysis)

    def test_infrastructure_invalid_trials_are_not_agent_failures(self) -> None:
        analysis = validate_campaign(self.data)
        self.assertEqual(analysis["failures"], 2)
        self.assertEqual(analysis["invalid_infrastructure_attempts"], 2)
        self.assertEqual(analysis["valid_trials"], 10)

    def test_invalid_trial_cannot_be_counted_as_agent_failure(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["invalid_infrastructure_trials"][0]["counted_as_agent_failure"] = True
        with self.assertRaisesRegex(CampaignEvidenceError, "never be counted as agent failures"):
            validate_campaign(changed)

    def test_invalid_trial_cannot_carry_fail_outcome(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["invalid_infrastructure_trials"][0]["objective_outcome"] = "FAIL"
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_infrastructure_invalid_record_cannot_live_in_trials(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["trials"][0]["infrastructure_invalid"] = True
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_summary_cannot_fold_infra_invalids_into_failures(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["summary"]["failures"] = 4
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_mismatched_summary_failure_rate_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["summary"]["failure_rate"] = 0.4
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_mismatched_condition_breakdown_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["summary"]["conditions"]["session_expiry"]["failures"] = 2
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_condition_breakdown_matches_retained_trials(self) -> None:
        analysis = validate_campaign(self.data)
        session = analysis["conditions"]["session_expiry"]
        stale = analysis["conditions"]["stale_cart_view"]
        self.assertEqual(session["failures"], 1)
        self.assertEqual(stale["failures"], 1)
        self.assertEqual(session["failure_probability_wilson_95"], [0.036, 0.624])

    def test_invalid_trials_alias_is_accepted(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["invalid_trials"] = changed.pop("invalid_infrastructure_trials")
        analysis = validate_campaign(changed)
        self.assertEqual(analysis["invalid_infrastructure_attempts"], 2)

    def test_secret_patterns_are_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["campaign"]["title"] = "https://example.preview.getsolari.com/"
        with self.assertRaises(CampaignEvidenceError):
            validate_campaign(changed)

    def test_analyze_campaign_does_not_invent_missing_outcomes(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["trials"][9]["retention_status"] = "partially_retained"
        changed["trials"][9]["objective_outcome"] = "unavailable"
        changed["trials"][9]["failure_class"] = None
        analysis = analyze_campaign(changed)
        self.assertEqual(analysis["observed_recoveries_in_retained_trials"], 7)
        self.assertEqual(analysis["observed_failures_in_retained_trials"], 2)
        self.assertFalse(analysis["fully_retained"])


if __name__ == "__main__":
    unittest.main()
