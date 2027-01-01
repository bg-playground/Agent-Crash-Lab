from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sprint_report_generator import (
    EvidenceError,
    _check_secrets,
    decide_label,
    main,
    normalize,
    wilson,
)

HERE = Path(__file__).resolve().parent
M1C_EVIDENCE = HERE / "evidence" / "m1c_characterization.json"
GENERIC_EVIDENCE = HERE / "evidence" / "generic_campaign.example.json"
GENERATOR = HERE / "sprint_report_generator.py"

try:
    import fpdf  # noqa: F401
    _HAS_FPDF = True
except ImportError:
    _HAS_FPDF = False


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GENERATOR), *args],
        cwd=HERE,
        capture_output=True,
        text=True,
        check=False,
    )


class SprintReportStdlibTests(unittest.TestCase):
    def setUp(self) -> None:
        self.m1c = load_json(M1C_EVIDENCE)
        self.generic = load_json(GENERIC_EVIDENCE)

    def test_module_imports_without_fpdf(self) -> None:
        import sprint_report_generator as generator

        self.assertFalse(hasattr(generator, "FPDF"))
        source = GENERATOR.read_text(encoding="utf-8")
        self.assertNotIn("\nfrom fpdf", source)
        self.assertNotIn("\nimport fpdf", source)

    def test_normalize_m1c_honesty(self) -> None:
        ev = normalize(self.m1c)
        self.assertTrue(ev["is_m1c"])
        self.assertFalse(ev["declared_synthetic"])
        self.assertEqual(ev["valid_trials"], 20)
        self.assertEqual(ev["passes"], 18)
        self.assertEqual(ev["failures"], 2)
        self.assertEqual(ev["invalid"], 0)
        self.assertEqual(ev["failure_classes"], {"incomplete_at_shipping": 2})
        self.assertEqual(ev["ci_check"], "stored in evidence and verified by recomputation")
        low, high = wilson(2, 20)
        self.assertAlmostEqual(ev["failure_ci"][0], low)
        self.assertAlmostEqual(ev["failure_ci"][1], high)
        self.assertEqual(ev["retention_counts"]["not_retained"], 19)
        self.assertEqual(ev["retention_counts"]["partially_retained"], 1)
        self.assertEqual(ev["unknown_outcome"], 19)
        self.assertEqual(ev["known_pass"], 1)
        self.assertEqual(ev["known_fail"], 0)
        label = decide_label(ev, None, None)
        self.assertEqual(label["kind"], "m1c_sample")
        self.assertIsNone(label["client"])
        self.assertIn("sample", label["banner"].lower())
        self.assertIn("m1c", label["banner"].lower())
        self.assertNotIn("grade", json.dumps(ev).lower())

    def test_m1c_oracle_definition_comes_from_frozen_spec(self) -> None:
        ev = normalize(self.m1c)
        self.assertIn("server's own record", ev["oracle_definition"])
        self.assertIn("never used", ev["oracle_definition"])
        spec = (HERE / "M1C_FROZEN_SPEC.md").read_text(encoding="utf-8")
        self.assertIn("server-authoritative oracle", spec)
        self.assertIn("Do not use the agent's self-reported success/failure as the oracle.", spec)

    def test_m1c_trial_events_are_kept_for_retained_trials_only(self) -> None:
        ev = normalize(self.m1c)
        by_ordinal = {t["ordinal"]: t for t in ev["trials"]}
        self.assertEqual(by_ordinal[20]["events"].count("shipping_required"), 6)
        self.assertIn("review_rollback", by_ordinal[20]["events"])
        self.assertTrue(all(by_ordinal[i]["events"] is None for i in range(1, 20)))

    def test_normalize_generic_campaign_honesty(self) -> None:
        ev = normalize(self.generic)
        self.assertFalse(ev["is_m1c"])
        self.assertFalse(ev["declared_synthetic"])
        self.assertEqual(ev["campaign_name"], self.generic["campaign"]["title"])
        self.assertEqual(ev["valid_trials"], 10)
        self.assertEqual(ev["passes"], 8)
        self.assertEqual(ev["failures"], 2)
        self.assertEqual(ev["invalid"], 2)
        self.assertEqual(ev["pass_word"], "recoveries")
        self.assertEqual(
            ev["failure_classes"],
            {"incomplete_at_session_expired": 1, "incomplete_at_shipping": 1},
        )
        self.assertEqual(ev["ci_check"], "stored in evidence and verified by recomputation")
        low, high = wilson(2, 10)
        self.assertAlmostEqual(ev["failure_ci"][0], low)
        self.assertAlmostEqual(ev["failure_ci"][1], high)
        self.assertEqual(len(ev["trials"]), 10)
        self.assertEqual(len(ev["invalid_trials"]), 2)
        self.assertEqual(
            [item["invalid_reason"] for item in ev["invalid_trials"]],
            ["terminal_browser_transport_failure", "preview_capability_expired"],
        )
        self.assertEqual({c["name"] for c in ev["conditions"]}, {"session_expiry", "stale_cart_view"})
        self.assertEqual(ev["retention_counts"]["retained"], 10)
        self.assertEqual(ev["commit"], self.generic["campaign"]["frozen_implementation_commit"])
        self.assertEqual(ev["model_version"], self.generic["campaign"]["model_version"])
        label = decide_label(ev, "Example Client", None)
        self.assertEqual(label["kind"], "client")
        self.assertEqual(label["client"], "Example Client")
        self.assertIsNone(label["banner"])

    def test_generic_bundle_without_summary_uses_retained_trials(self) -> None:
        data = copy.deepcopy(self.generic)
        del data["summary"]
        ev = normalize(data)
        self.assertEqual(ev["valid_trials"], 10)
        self.assertEqual(ev["passes"], 8)
        self.assertEqual(ev["failures"], 2)
        self.assertEqual(ev["invalid"], 2)
        self.assertEqual(ev["ci_check"], "not stored in evidence; computed here")

    def test_refuse_agent_self_report_oracle(self) -> None:
        for fixture in (self.m1c, self.generic):
            changed = copy.deepcopy(fixture)
            changed["oracle"]["agent_self_report_is_oracle"] = True
            with self.assertRaises(EvidenceError) as ctx:
                normalize(changed)
            self.assertIn("agent_self_report_is_oracle", str(ctx.exception))

    def test_refuse_mismatched_wilson_ci(self) -> None:
        m1c = copy.deepcopy(self.m1c)
        m1c["experiment"]["failure_probability_wilson_95"] = [0.0, 0.1]
        with self.assertRaises(EvidenceError) as ctx:
            normalize(m1c)
        self.assertIn("Wilson", str(ctx.exception))

        generic = copy.deepcopy(self.generic)
        generic["summary"]["failure_probability_wilson_95"] = [0.2, 0.3]
        with self.assertRaises(EvidenceError) as ctx:
            normalize(generic)
        self.assertIn("Wilson", str(ctx.exception))

    def test_refuse_labeling_real_evidence_as_synthetic(self) -> None:
        m1c = normalize(self.m1c)
        with self.assertRaises(EvidenceError):
            decide_label(m1c, None, "Synthetic sample report")
        generic = normalize(self.generic)
        with self.assertRaises(EvidenceError):
            decide_label(generic, "Synthetic Client", None)
        marked = copy.deepcopy(self.m1c)
        marked["synthetic"] = True
        with self.assertRaises(EvidenceError):
            normalize(marked)

    def test_refuse_addressing_public_m1c_to_a_client(self) -> None:
        ev = normalize(self.m1c)
        with self.assertRaises(EvidenceError) as ctx:
            decide_label(ev, "Acme Robotics", None)
        self.assertIn("client", str(ctx.exception).lower())

    def test_refuse_secret_and_credential_patterns(self) -> None:
        samples = [
            "https://example.preview.getsolari.com/?pt_token=secret",
            "wss://browser.example/devtools",
            "cdpEndpoint=abc",
            'signed_replay_url: "https://replay.example/session"',
            "OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz",
            "token sk-abcdefghijklmnopqrstuvwxyz",
            "ghp_abcdefghijklmnopqrstuvwxyz1234",
        ]
        for sample in samples:
            with self.assertRaises(EvidenceError):
                _check_secrets(sample)
        _check_secrets(M1C_EVIDENCE.read_text(encoding="utf-8"))
        _check_secrets(GENERIC_EVIDENCE.read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as temp_dir:
            tainted = Path(temp_dir) / "tainted.json"
            payload = copy.deepcopy(self.generic)
            payload["campaign"]["title"] = "https://example.preview.getsolari.com/"
            tainted.write_text(json.dumps(payload), encoding="utf-8")
            result = run_cli(["--evidence", str(tainted), "--output", str(Path(temp_dir) / "out.pdf")])
            self.assertEqual(result.returncode, 2)
            self.assertIn("credential/capability", result.stderr)

    def test_refuse_fabricated_outcome_when_not_retained(self) -> None:
        m1c = copy.deepcopy(self.m1c)
        m1c["trials"][0]["objective_outcome"] = "FAIL"
        m1c["trials"][0]["failure_class"] = "incomplete_at_shipping"
        with self.assertRaises(EvidenceError) as ctx:
            normalize(m1c)
        self.assertIn("not_retained", str(ctx.exception))

        generic = copy.deepcopy(self.generic)
        generic["trials"][0]["retention_status"] = "not_retained"
        generic["trials"][0]["objective_outcome"] = "PASS"
        with self.assertRaises(EvidenceError) as ctx:
            normalize(generic)
        self.assertIn("not_retained", str(ctx.exception))

    def test_print_schema_cli_exits_zero(self) -> None:
        result = run_cli(["--print-schema"])
        self.assertEqual(result.returncode, 0)
        schema = json.loads(result.stdout)
        self.assertEqual(schema["schema_version"], "crashlab-campaign-evidence-v1")
        self.assertIs(schema["oracle"]["agent_self_report_is_oracle"], False)

    def test_cli_validation_error_exits_two(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bad = Path(temp_dir) / "bad.json"
            payload = copy.deepcopy(self.generic)
            payload["oracle"]["agent_self_report_is_oracle"] = True
            bad.write_text(json.dumps(payload), encoding="utf-8")
            result = run_cli(["--evidence", str(bad), "--output", str(Path(temp_dir) / "out.pdf")])
            self.assertEqual(result.returncode, 2)

    @unittest.skipIf(_HAS_FPDF, "fpdf2 is installed")
    def test_missing_fpdf_exits_three(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "report.pdf"
            result = run_cli(["--evidence", str(M1C_EVIDENCE), "--output", str(output)])
            self.assertEqual(result.returncode, 3)
            self.assertIn("fpdf2 is not installed", result.stderr)
            self.assertFalse(output.exists())

    def test_main_print_schema_returns_zero(self) -> None:
        self.assertEqual(main(["--print-schema"]), 0)


@unittest.skipUnless(_HAS_FPDF, "fpdf2 not installed")
class SprintReportPdfTests(unittest.TestCase):
    def _build(self, evidence: Path, extra: list[str] | None = None) -> tuple[Path, dict, tempfile.TemporaryDirectory]:
        temp_dir = tempfile.TemporaryDirectory()
        output = Path(temp_dir.name) / "report.pdf"
        summary = Path(temp_dir.name) / "summary.json"
        args = ["--evidence", str(evidence), "--output", str(output), "--summary-json", str(summary)]
        if extra:
            args.extend(extra)
        result = run_cli(args)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(summary.read_text(encoding="utf-8"))
        return output, payload, temp_dir

    def test_builds_m1c_pdf(self) -> None:
        output, payload, temp_dir = self._build(M1C_EVIDENCE)
        try:
            data = output.read_bytes()
            self.assertTrue(data.startswith(b"%PDF"))
            self.assertGreater(output.stat().st_size, 1000)
            self.assertEqual(payload["label_kind"], "m1c_sample")
            self.assertIsNone(payload["client"])
            self.assertEqual(payload["valid_trials"], 20)
            self.assertEqual(payload["passes"], 18)
            self.assertEqual(payload["failures"], 2)
            self.assertEqual(payload["invalid_infrastructure_trials"], 0)
            self.assertGreaterEqual(payload["pages"], 3)
            self.assertIs(payload["agent_self_report_is_oracle"], False)
            self.assertNotIn(b"grade", data.lower())
        finally:
            temp_dir.cleanup()

    @staticmethod
    def _text(pdf: Path) -> str:
        import shutil

        if not shutil.which("pdftotext"):
            raise unittest.SkipTest("pdftotext (poppler-utils) not installed")
        out = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True, check=True)
        return out.stdout

    def test_m1c_sample_opens_with_plain_language_summary(self) -> None:
        output, payload, temp_dir = self._build(M1C_EVIDENCE)
        try:
            text = self._text(output)
            first_page = text.split("\f")[0]
            flat = " ".join(text.split())
            self.assertIn("2 of 20 runs ended incomplete at shipping after checkout was rolled back.",
                          " ".join(first_page.split()))
            self.assertIn("Sample report from a public test-shop run. Not a client engagement.", first_page)
            self.assertNotIn("Disclaimer", text)
            self.assertIn("This sample covers one disruption: a checkout rollback.", flat)
            self.assertIn("Trial 20: a recovery example", flat)
            self.assertIn("review was refused (6 times)", flat)
            self.assertIn("Both failed runs ended incomplete at shipping.", flat)
            self.assertIn("neither were the agent's final messages for any run", flat)
            self.assertEqual(flat.count("Evidence note."), 1)
            self.assertNotIn("unavailable (not retained)", text)
            self.assertNotIn("condition(s)", text)
            for token in ("M1C", "M2 ", "Solari", "review_rollback", "incomplete_at_shipping"):
                body = flat.split("Appendix: technical record")[0]
                self.assertNotIn(token, body, token)
            self.assertEqual(payload["pages"], 3)
            pages = [" ".join(page.split()) for page in text.split("\f") if page.strip()]
            self.assertIn("This applies to this exact setup.", pages[0])
            self.assertIn("Which runs failed is unknown and is not guessed here.", pages[0])
            self.assertIn("Proposed next checks", pages[1])
            self.assertIn("How the test was set up", pages[1])
            self.assertIn("The pinned model version was not recorded.", pages[1])
            self.assertNotIn("Appendix: technical record", pages[1])
            self.assertIn("Limits", pages[2])
            self.assertIn("Appendix: technical record", pages[2])
            self.assertIn("Evidence format", pages[2])
            self.assertIn("Evidence SHA-256", pages[2])
            self.assertIn("Book a fit call", pages[2])
            self.assertEqual(text.count("Disruption identifier"), 1)
        finally:
            temp_dir.cleanup()

    @staticmethod
    def _links(pdf: Path) -> str:
        import zlib

        data = pdf.read_bytes()
        uris = set(re.findall(rb"/URI\s*\((.*?)\)", data))
        for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
            try:
                uris.update(re.findall(rb"/URI\s*\((.*?)\)", zlib.decompress(m.group(1))))
            except zlib.error:
                continue
        return " ".join(u.decode("latin-1") for u in sorted(uris))

    def test_m1c_sample_links_sources_at_commits_that_contain_them(self) -> None:
        output, payload, temp_dir = self._build(M1C_EVIDENCE)
        try:
            links = self._links(output)
            self.assertIn("blob/d45a0b66bdf5e6441408513987a655e19978c26b/projects/agent-crash-lab-m1/"
                          "M1C_FROZEN_SPEC.md", links)
            self.assertIn("blob/4623efffe5c53363d05ea7535d016085bf969af1/projects/agent-crash-lab-m1/"
                          "evidence/m1c_characterization.json", links)
            self.assertIn("https://cal.com/brad-guider-zjgfnw/studio-fit-call", links)
        finally:
            temp_dir.cleanup()

    def test_builds_generic_campaign_pdf(self) -> None:
        output, payload, temp_dir = self._build(
            GENERIC_EVIDENCE, ["--client", "Example Client"]
        )
        try:
            data = output.read_bytes()
            self.assertTrue(data.startswith(b"%PDF"))
            self.assertGreater(output.stat().st_size, 1000)
            self.assertEqual(payload["format"], "generic campaign evidence")
            self.assertEqual(payload["label_kind"], "client")
            self.assertEqual(payload["client"], "Example Client")
            self.assertEqual(payload["valid_trials"], 10)
            self.assertEqual(payload["passes"], 8)
            self.assertEqual(payload["failures"], 2)
            self.assertEqual(payload["invalid_infrastructure_trials"], 2)
            self.assertEqual(payload["retention_counts"]["retained"], 10)
            self.assertGreaterEqual(payload["pages"], 3)
        finally:
            temp_dir.cleanup()

    def test_m1c_cli_refuses_client(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "report.pdf"
            result = run_cli(
                ["--evidence", str(M1C_EVIDENCE), "--output", str(output), "--client", "Acme"]
            )
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
