from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from campaign_evidence import validate_campaign, validate_campaign_file
from campaign_report import (
    DEFAULT_EVIDENCE,
    generate_report,
    render_markdown,
    render_report,
)
from m2_evidence import assert_secret_free_text

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "evidence" / "generic_campaign.example.json"


class GenericCampaignReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data, cls.analysis = validate_campaign_file(DEFAULT_EVIDENCE)

    def test_render_is_deterministic(self) -> None:
        first = render_report(self.data, self.analysis)
        second = render_report(self.data, self.analysis)
        self.assertEqual(first, second)

    def test_report_contains_headline_values(self) -> None:
        report = render_report(self.data, self.analysis)
        self.assertIn("8/10", report)
        self.assertIn("2/10", report)
        self.assertIn("80.0%", report)
        self.assertIn("20.0%", report)
        self.assertIn("5.7%–51.0%", report)
        self.assertIn("incomplete_at_shipping", report)
        self.assertIn("incomplete_at_session_expired", report)

    def test_report_explains_oracle_and_finite_sample_scope(self) -> None:
        report = render_report(self.data, self.analysis)
        self.assertIn("server_authoritative_state", report)
        self.assertIn("agent's own final message is explicitly not the oracle", report)
        self.assertIn("not a universal model reliability", report)
        self.assertIn("finite sample", report)

    def test_report_separates_infrastructure_invalid_attempts(self) -> None:
        report = render_report(self.data, self.analysis)
        self.assertIn("terminal_browser_transport_failure", report)
        self.assertIn("preview_capability_expired", report)
        self.assertIn("never rewritten as agent FAIL", report)
        self.assertIn("Infrastructure-invalid attempts recorded separately: <strong>2</strong>", report)

    def test_report_includes_retention_and_condition_breakdown(self) -> None:
        report = render_report(self.data, self.analysis)
        self.assertIn("10 retained, 0 partially retained, 0 not retained", report)
        self.assertIn("session_expiry", report)
        self.assertIn("stale_cart_view", report)
        self.assertEqual(report.count('class="trial pass"'), 8)
        self.assertEqual(report.count('class="trial fail"'), 2)

    def test_incomplete_retention_is_disclosed_without_guessing(self) -> None:
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        data["trials"][0]["retention_status"] = "not_retained"
        data["trials"][0]["objective_outcome"] = "unavailable"
        data["trials"][0]["failure_class"] = "unavailable"
        del data["summary"]
        analysis = validate_campaign(data)
        report = render_report(data, analysis)
        markdown = render_markdown(data, analysis)
        self.assertIn("Incomplete retention", report)
        self.assertIn("does not guess those ordinals", report)
        self.assertIn('class="trial unknown"', report)
        self.assertIn("not retained", markdown)
        self.assertNotIn("8/10", report)

    def test_markdown_summary_is_honest_about_sample_size(self) -> None:
        markdown = render_markdown(self.data, self.analysis)
        self.assertIn("finite-sample characterization", markdown)
        self.assertIn("Infrastructure-invalid attempts", markdown)
        self.assertIn("5.7%–51.0%", markdown)
        assert_secret_free_text(markdown)

    def test_report_does_not_render_capability_secrets(self) -> None:
        report = render_report(self.data, self.analysis)
        assert_secret_free_text(report)
        self.assertNotIn("wss://", report.lower())
        self.assertNotIn("pt_token", report.lower())
        self.assertNotIn("preview.getsolari.com", report.lower())

    def test_offline_generation_writes_html_and_optional_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "report.html"
            markdown = Path(temp_dir) / "report.md"
            generated = generate_report(DEFAULT_EVIDENCE, output, markdown)
            self.assertEqual(generated, output)
            text = output.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("<!doctype html>"))
            self.assertIn("<style>", text)
            self.assertNotIn("<script", text.lower())
            self.assertNotIn("http://", text.lower())
            self.assertNotIn("https://", text.lower())
            self.assertTrue(markdown.read_text(encoding="utf-8").startswith("# "))

    def test_partial_campaign_copy_does_not_mutate_canonical_m2_fixture(self) -> None:
        mutated = copy.deepcopy(self.data)
        mutated["campaign"]["title"] = "copy"
        self.assertNotEqual(mutated["campaign"]["title"], self.data["campaign"]["title"])


if __name__ == "__main__":
    unittest.main()
