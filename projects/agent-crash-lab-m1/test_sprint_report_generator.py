from __future__ import annotations

import copy
import json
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
