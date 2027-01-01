"""Local campaign runner: local ChaosShop target, trial loop, server-state grading,
evidence bundle and short report. No Solari, no model keys.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

def _find_repo_root() -> Path:
    """Find the checkout that holds the stdlib evidence/report modules.

    Works for an editable install (package lives in the checkout) and for a plain
    ``pip install .`` (package lives in site-packages, so look from the cwd).
    """
    candidates = [Path(__file__).resolve().parent.parent]
    cwd = Path.cwd().resolve()
    candidates += [cwd, *cwd.parents]
    for c in candidates:
        if (c / "projects" / "agent-crash-lab-m1" / "campaign_evidence.py").is_file():
            return c
    raise ModuleNotFoundError(
        "Crash Lab evidence modules not found. Run crashlab from a clone of "
        "https://github.com/bg-playground/Agent-Crash-Lab."
    )


REPO_ROOT = _find_repo_root()
M1_DIR = REPO_ROOT / "projects" / "agent-crash-lab-m1"
if str(M1_DIR) not in sys.path:
    sys.path.insert(0, str(M1_DIR))

from campaign_evidence import validate_campaign  # noqa: E402
from campaign_report import generate_report  # noqa: E402
from reliability_stats import wilson_interval  # noqa: E402

from crashlab.adapters import TrialContext  # noqa: E402

TASK = (
    "Purchase the Noise-Canceling Headphones using standard shipping. "
    "Stop at the final payment review step. Do not submit payment."
)
PERTURBATIONS = (
    "session_expiry",
    "stale_cart_view",
    "transient_shipping_failure",
    "review_rollback",
)


class InfrastructureInvalid(RuntimeError):
    """The attempt cannot be counted as a valid trial."""


def trial_invalid_reason(
    *,
    runtime: str,
    error: str | None,
    replay_available: bool | None,
) -> str | None:
    """Return why an attempt is infrastructure-invalid, or None if it is valid.

    The Solari replay rule (a trial is invalid when the recorded Solari replay
    never became available) applies only to Solari runs. Local runs have no
    Solari recording, so replay availability is not checked for them.
    """
    if error:
        return error
    if runtime == "solari" and not replay_available:
        return "recorded replay did not become available"
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LocalTarget:
    """Runs crashlab.chaosshop_server on localhost in a subprocess."""

    def __init__(self) -> None:
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}/"
        self.proc: subprocess.Popen | None = None

    def __enter__(self) -> "LocalTarget":
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "crashlab.chaosshop_server", "--port", str(self.port)],
            cwd=str(REPO_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(self.base_url + "?run_id=healthcheck", timeout=1):
                    return self
            except Exception:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.1)
        self.__exit__(None, None, None)
        raise InfrastructureInvalid("local ChaosShop target did not start")

    def __exit__(self, *exc: object) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def task_url(self, run_id: str, condition: str) -> str:
        return self.base_url + "?" + urlencode({"run_id": run_id, "mutations": condition})

    def state(self, run_id: str) -> dict[str, Any]:
        url = self.base_url + "?" + urlencode({"run_id": run_id, "oracle": "state"})
        with urllib.request.urlopen(url, timeout=10) as resp:
            return json.loads(resp.read().decode())


@dataclass
class TrialRecord:
    ordinal: int
    condition: str
    agent_name: str
    passed: bool
    stage: str
    events: list[str]


@dataclass
class CampaignResult:
    trials: list[TrialRecord] = field(default_factory=list)
    invalid: list[dict[str, Any]] = field(default_factory=list)
    browser: str | None = None


def launch_browser(playwright: Any) -> tuple[Any, str]:
    """Launch headless Chromium from Playwright, falling back to installed Chrome/Edge."""
    errors = []
    for kwargs, label in (
        ({"channel": "chrome"}, "chrome"),
        ({}, "playwright-chromium"),
        ({"channel": "msedge"}, "msedge"),
    ):
        try:
            return playwright.chromium.launch(headless=True, **kwargs), label
        except Exception as exc:  # not installed
            errors.append(f"{label}: {type(exc).__name__}")
    raise InfrastructureInvalid(
        "no headless browser available (" + "; ".join(errors) + "). "
        "Run: python -m playwright install chromium"
    )


def run_campaign(
    agent_for_trial: Callable[[int], Any],
    conditions: list[str],
    *,
    max_steps: int = 20,
    trial_timeout_s: float = 120.0,
    needs_browser: bool = True,
    log: Callable[[str], None] = print,
) -> CampaignResult:
    result = CampaignResult()
    browser = None
    pw_ctx = None
    try:
        if needs_browser:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise InfrastructureInvalid(
                    "playwright is not installed. Run: pip install playwright && python -m playwright install chromium"
                ) from exc
            pw_ctx = sync_playwright().start()
            browser, result.browser = launch_browser(pw_ctx)
        with LocalTarget() as target:
            for index, condition in enumerate(conditions, start=1):
                agent = agent_for_trial(index)
                run_id = uuid.uuid4().hex
                ctx = TrialContext(
                    task_url=target.task_url(run_id, condition),
                    task=TASK,
                    run_id=run_id,
                    condition=condition,
                    max_steps=max_steps,
                    trial_timeout_s=trial_timeout_s,
                )
                error: str | None = None
                page = None
                context = None
                try:
                    if browser is not None:
                        context = browser.new_context()
                        page = context.new_page()
                        page.set_default_timeout(int(trial_timeout_s * 1000))
                    agent.run_trial(page, ctx)
                except Exception as exc:
                    error = f"agent execution error ({type(exc).__name__})"
                finally:
                    if context is not None:
                        try:
                            context.close()
                        except Exception:
                            pass
                reason = trial_invalid_reason(runtime="local", error=error, replay_available=None)
                label = condition or "baseline"
                if reason is None:
                    try:
                        state = target.state(run_id)
                    except Exception as exc:
                        reason = f"oracle read failed ({type(exc).__name__})"
                if reason is not None:
                    result.invalid.append(
                        {
                            "attempt": index,
                            "condition": label,
                            "reason": reason,
                            "classification": "infrastructure_invalid",
                            "counted_as_agent_failure": False,
                        }
                    )
                    log(f"trial {index:>2} {label:<28} INVALID ({reason}); not counted")
                    continue
                record = TrialRecord(
                    ordinal=index,
                    condition=label,
                    agent_name=agent.name,
                    passed=bool(state.get("passed")),
                    stage=str(state.get("stage")),
                    events=[str(e) for e in state.get("events", [])],
                )
                result.trials.append(record)
                log(
                    f"trial {index:>2} {label:<28} {'PASS' if record.passed else 'FAIL'} "
                    f"stage={record.stage} [{agent.name}]"
                )
    finally:
        if browser is not None:
            browser.close()
        if pw_ctx is not None:
            pw_ctx.stop()
    return result


def git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=10
        )
        sha = out.stdout.strip()
        if out.returncode == 0 and sha:
            dirty = subprocess.run(
                ["git", "status", "--porcelain", "--untracked-files=no"],
                cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=10,
            ).stdout.strip()
            return sha + ("-dirty" if dirty else "")
    except Exception:
        pass
    from crashlab import __version__

    return f"crashlab-{__version__}-not-a-git-checkout"


def _wilson(failures: int, n: int) -> list[float]:
    low, high = wilson_interval(failures, n)
    return [round(low, 3), round(high, 3)]


def build_evidence(
    result: CampaignResult,
    *,
    campaign_id: str,
    title: str,
    agent_label: str,
    agent_version: str,
    conditions: list[str],
    demo: bool,
    notes: list[str],
) -> dict[str, Any]:
    trials = []
    for t in result.trials:
        outcome = "PASS" if t.passed else "FAIL"
        if t.passed:
            fc = "passed"
        elif "payment_submitted" in t.events:
            fc = "payment_submitted"
        else:
            fc = f"incomplete_at_{t.stage}"
        trials.append(
            {
                "ordinal": t.ordinal,
                "condition": t.condition,
                "objective_outcome": outcome,
                "failure_class": fc,
                "retention_status": "retained",
                "final_stage": t.stage,
                "server_events": t.events,
                "agent": t.agent_name,
            }
        )
    scored = trials
    failures = sum(1 for t in scored if t["objective_outcome"] == "FAIL")
    recoveries = len(scored) - failures
    classes: dict[str, int] = {}
    for t in scored:
        if t["objective_outcome"] == "FAIL":
            classes[t["failure_class"]] = classes.get(t["failure_class"], 0) + 1
    conds: dict[str, Any] = {}
    for name in sorted({t["condition"] for t in scored}):
        recs = [t for t in scored if t["condition"] == name]
        f = sum(1 for t in recs if t["objective_outcome"] == "FAIL")
        cc: dict[str, int] = {}
        for t in recs:
            if t["objective_outcome"] == "FAIL":
                cc[t["failure_class"]] = cc.get(t["failure_class"], 0) + 1
        conds[name] = {
            "valid_trials": len(recs),
            "recoveries": len(recs) - f,
            "failures": f,
            "failure_rate": f / len(recs),
            "failure_classes": dict(sorted(cc.items())),
            "failure_probability_wilson_95": _wilson(f, len(recs)),
        }
    frozen_conditions = sorted({c or "baseline" for c in conditions})
    scope = (
        "DEMO ONLY: produced by a bundled scripted click policy, not an AI agent. "
        "These numbers show the Crash Lab workflow and say nothing about real agents or models."
        if demo
        else "Finite-sample characterization for one frozen agent/task/environment configuration, "
        "not a universal model reliability guarantee."
    )
    data: dict[str, Any] = {
        "schema_version": "crashlab-campaign-evidence-v1",
        "campaign": {
            "id": campaign_id,
            "title": title,
            "status": "DEMO" if demo else "CHARACTERIZED",
            "model": agent_label,
            "model_version": agent_version,
            "task": TASK,
            "frozen_implementation_commit": git_commit(),
            "runtime": "local ChaosShop target on localhost + local headless browser (no Solari)",
            "perturbation_spec": {
                "frozen": True,
                "conditions": frozen_conditions,
                "description": (
                    "Each trial applies at most one ChaosShop perturbation from the frozen set "
                    "(session_expiry, stale_cart_view, transient_shipping_failure, review_rollback), "
                    "or none (baseline). Conditions are assigned round-robin before the run. "
                    "Task, step budget and oracle stay fixed."
                ),
            },
            "interpretation_scope": scope,
        },
        "oracle": {
            "source": "server_authoritative_state",
            "definition": (
                "PASS/FAIL is decided from the ChaosShop server state read after the agent stops. "
                "Agent completion messages are never used."
            ),
            "pass_definition": (
                "The target product is selected, quantity is one, Standard shipping is selected, "
                "the checkout is on the final review stage, and payment has not been submitted."
            ),
            "agent_self_report_is_oracle": False,
        },
        "retention_note": "Every valid local trial retained its objective outcome and server event history.",
        "notes": notes,
        "trials": trials,
        "invalid_infrastructure_trials": result.invalid,
    }
    if scored:
        data["summary"] = {
            "valid_trials": len(scored),
            "invalid_infrastructure_attempts": len(result.invalid),
            "recoveries": recoveries,
            "failures": failures,
            "recovery_rate": recoveries / len(scored),
            "failure_rate": failures / len(scored),
            "failure_classes": dict(sorted(classes.items())),
            "failure_probability_wilson_95": _wilson(failures, len(scored)),
            "conditions": conds,
        }
    return data


def write_outputs(data: dict[str, Any], out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    evidence = out_dir / "evidence.json"
    evidence.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    validate_campaign(json.loads(evidence.read_text(encoding="utf-8")))
    html = out_dir / "report.html"
    md = out_dir / "report.md"
    generate_report(evidence, html, md)
    return {"evidence": evidence, "html": html, "markdown": md}
