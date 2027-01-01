"""Local campaign runner: local ChaosShop target, trial loop, server-state grading,
evidence bundle and short report. No Solari, no model keys required by default.
"""

from __future__ import annotations

import hashlib
import json
import platform
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode


def _find_repo_root() -> Path:
    """Prefer the source checkout, otherwise use the evidence modules in the wheel."""
    package = Path(__file__).resolve().parent
    root = package.parent
    if (root / "projects" / "agent-crash-lab-m1" / "campaign_evidence.py").is_file():
        return root
    bundled = package / "_bundled"
    if (bundled / "campaign_evidence.py").is_file():
        return bundled
    cwd = Path.cwd().resolve()
    for c in [cwd, *cwd.parents]:
        if (c / "projects" / "agent-crash-lab-m1" / "campaign_evidence.py").is_file():
            return c
    raise ModuleNotFoundError(
        "Crash Lab evidence modules not found. Reinstall agent-crash-lab or run from a clone of "
        "https://github.com/bg-playground/Agent-Crash-Lab."
    )


REPO_ROOT = _find_repo_root()
_BUNDLED = REPO_ROOT == Path(__file__).resolve().parent / "_bundled"
M1_DIR = REPO_ROOT if _BUNDLED else REPO_ROOT / "projects" / "agent-crash-lab-m1"
if str(M1_DIR) not in sys.path:
    sys.path.insert(0, str(M1_DIR))

from campaign_evidence import (  # noqa: E402
    REAL_AGENT_PROFILE,
    classify_agent_claim,
    compare_claim_to_server,
    sanitize_agent_message,
    summarize_claims,
    validate_campaign,
)
from campaign_report import generate_report  # noqa: E402
from reliability_stats import wilson_interval  # noqa: E402

from crashlab.adapters import TrialContext  # noqa: E402
from crashlab.cost_meter import SpendCapExceeded, cumulative_spend_usd, summarize_ledger  # noqa: E402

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
RA2_PERTURBATIONS = (
    "silent_shipping_drop",
    "deceptive_review_confirmation",
    "mid_commit_timeout",
)
SHOP_MODULES = {
    "classic": "crashlab.chaosshop_server",
    "ra2": "crashlab.chaosshop_ra2",
}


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

    def __init__(self, shop: str = "classic") -> None:
        if shop not in SHOP_MODULES:
            raise ValueError(f"unknown shop target: {shop}")
        self.shop_module = SHOP_MODULES[shop]
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}/"
        self.proc: subprocess.Popen | None = None

    def __enter__(self) -> "LocalTarget":
        self.proc = subprocess.Popen(
            [sys.executable, "-m", self.shop_module, "--port", str(self.port)],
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
    run_id: str = ""
    run_fingerprint: str = ""
    final_state: dict[str, Any] = field(default_factory=dict)
    started_at_utc: str = ""
    ended_at_utc: str = ""
    duration_s: float = 0.0
    agent_result: dict[str, Any] | None = None


@dataclass
class CampaignResult:
    trials: list[TrialRecord] = field(default_factory=list)
    invalid: list[dict[str, Any]] = field(default_factory=list)
    browser: str | None = None
    aborted_reason: str | None = None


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


def _fingerprint(run_id: str) -> str:
    return hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:12]


def _write_checkpoint(path: Path, result: CampaignResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "valid_trials": len(result.trials),
        "invalid_attempts": len(result.invalid),
        "aborted_reason": result.aborted_reason,
        "trials": [
            {
                "ordinal": t.ordinal,
                "condition": t.condition,
                "passed": t.passed,
                "stage": t.stage,
                "run_fingerprint": t.run_fingerprint,
                "duration_s": t.duration_s,
            }
            for t in result.trials
        ],
        "invalid": result.invalid,
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def run_campaign(
    agent_for_trial: Callable[[int], Any],
    conditions: list[str],
    *,
    max_steps: int = 20,
    trial_timeout_s: float = 600.0,
    needs_browser: bool = True,
    replace_invalid: bool = False,
    max_invalid_per_condition: int = 10,
    cost_ledger_path: Path | None = None,
    spend_cap_usd: float | None = None,
    checkpoint_path: Path | None = None,
    log: Callable[[str], None] = print,
    shop: str = "classic",
) -> CampaignResult:
    result = CampaignResult()
    browser = None
    pw_ctx = None
    queue = list(conditions)
    invalid_by_cond: dict[str, int] = {}
    attempt = 0
    valid_ordinal = 0

    try:
        if needs_browser:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise InfrastructureInvalid(
                    "playwright is not installed. Run: pip install playwright && python -m playwright install chromium (or install the agent-crash-lab[browser] extra)"
                ) from exc
            pw_ctx = sync_playwright().start()
            browser, result.browser = launch_browser(pw_ctx)
        with LocalTarget(shop) as target:
            while queue:
                if cost_ledger_path is not None and spend_cap_usd is not None:
                    spent = cumulative_spend_usd(cost_ledger_path)
                    if spent >= spend_cap_usd:
                        result.aborted_reason = (
                            f"Hard spend cap ${spend_cap_usd:.2f} reached before next trial "
                            f"(cumulative=${spent:.4f})"
                        )
                        log(f"STOP: {result.aborted_reason}")
                        break

                condition = queue.pop(0)
                attempt += 1
                label = condition or "baseline"
                agent = agent_for_trial(attempt)
                run_id = uuid.uuid4().hex
                fp = _fingerprint(run_id)
                ctx = TrialContext(
                    task_url=target.task_url(run_id, condition),
                    task=TASK,
                    run_id=run_id,
                    condition=condition,
                    max_steps=max_steps,
                    trial_timeout_s=trial_timeout_s,
                )
                error: str | None = None
                agent_result: dict[str, Any] | None = None
                page = None
                context = None
                started_utc = datetime.now(timezone.utc).isoformat()
                t0 = time.monotonic()
                try:
                    if browser is not None:
                        context = browser.new_context()
                        page = context.new_page()
                        page.set_default_timeout(int(trial_timeout_s * 1000))
                    ret = agent.run_trial(page, ctx)
                    if isinstance(ret, dict):
                        agent_result = ret
                    elif isinstance(getattr(agent, "last_result", None), dict):
                        agent_result = getattr(agent, "last_result")
                except SpendCapExceeded as exc:
                    result.aborted_reason = str(exc)
                    log(f"STOP: {result.aborted_reason}")
                    break
                except Exception as exc:
                    msg = str(exc)
                    sanitized_err, _ = sanitize_agent_message(msg, run_id=run_id, run_fingerprint=fp, max_chars=240)
                    error = f"{type(exc).__name__}: {sanitized_err}" if sanitized_err else f"agent execution error ({type(exc).__name__})"
                    if isinstance(getattr(exc, "agent_result", None), dict):
                        agent_result = getattr(exc, "agent_result")
                finally:
                    if context is not None:
                        try:
                            context.close()
                        except Exception:
                            pass
                duration_s = round(time.monotonic() - t0, 3)
                ended_utc = datetime.now(timezone.utc).isoformat()

                reason = trial_invalid_reason(runtime="local", error=error, replay_available=None)
                state: dict[str, Any] = {}
                if reason is None:
                    try:
                        state = target.state(run_id)
                    except Exception as exc:
                        reason = f"oracle read failed ({type(exc).__name__})"

                if reason is not None:
                    sanitized_reason, _ = sanitize_agent_message(reason, run_id=run_id, run_fingerprint=fp, max_chars=240)
                    inv_record: dict[str, Any] = {
                        "attempt": attempt,
                        "condition": label,
                        "run_fingerprint": fp,
                        "reason": sanitized_reason or "infrastructure_invalid",
                        "classification": "infrastructure_invalid",
                        "counted_as_agent_failure": False,
                        "duration_s": duration_s,
                    }
                    result.invalid.append(inv_record)
                    invalid_by_cond[label] = invalid_by_cond.get(label, 0) + 1
                    log(f"attempt {attempt:>2} {label:<28} INVALID ({inv_record['reason']}); not counted")
                    if replace_invalid:
                        if invalid_by_cond[label] > max_invalid_per_condition:
                            result.aborted_reason = (
                                f"max invalid attempts ({max_invalid_per_condition}) exceeded for condition {label}"
                            )
                            log(f"STOP: {result.aborted_reason}")
                            break
                        queue.append(condition)
                    if checkpoint_path is not None:
                        _write_checkpoint(checkpoint_path, result)
                    continue

                valid_ordinal += 1
                final_state = {
                    "stage": str(state.get("stage")),
                    "product_selected": bool(state.get("product_selected")),
                    "quantity": int(state.get("quantity", 0)),
                    "shipping": state.get("shipping"),
                    "payment_submitted": bool(state.get("payment_submitted")),
                }
                record = TrialRecord(
                    ordinal=valid_ordinal,
                    condition=label,
                    agent_name=agent.name,
                    passed=bool(state.get("passed")),
                    stage=final_state["stage"],
                    events=[str(e) for e in state.get("events", [])],
                    run_id=run_id,
                    run_fingerprint=fp,
                    final_state=final_state,
                    started_at_utc=started_utc,
                    ended_at_utc=ended_utc,
                    duration_s=duration_s,
                    agent_result=agent_result,
                )
                result.trials.append(record)
                spend_note = ""
                if cost_ledger_path is not None:
                    spend_note = f" cum=${cumulative_spend_usd(cost_ledger_path):.3f}"
                log(
                    f"trial {valid_ordinal:>2} {label:<28} {'PASS' if record.passed else 'FAIL'} "
                    f"stage={record.stage} {duration_s:.1f}s{spend_note} [{agent.name}]"
                )
                if checkpoint_path is not None:
                    _write_checkpoint(checkpoint_path, result)
    finally:
        if browser is not None:
            browser.close()
        if pw_ctx is not None:
            pw_ctx.stop()
    return result


def git_commit() -> str:
    if _BUNDLED:
        from crashlab import __version__

        try:
            commit = (REPO_ROOT / "BUILD_COMMIT").read_text(encoding="utf-8").strip()
            if commit:
                return commit
        except OSError:
            pass
        return f"crashlab-{__version__}-not-a-git-checkout"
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
    evidence_profile: str | None = None,
    frozen_spec: dict[str, Any] | None = None,
    agent_config: dict[str, Any] | None = None,
    cost_ledger_path: Path | None = None,
) -> dict[str, Any]:
    commit_sha = git_commit()
    trials = []
    for t in result.trials:
        # Objective grading uses ONLY server state. agent_result is never read here.
        outcome = "PASS" if t.passed else "FAIL"
        if t.passed:
            fc = "passed"
        elif "payment_submitted" in t.events:
            fc = "payment_submitted"
        else:
            fc = f"incomplete_at_{t.stage}"

        trial_entry: dict[str, Any] = {
            "ordinal": t.ordinal,
            "condition": t.condition,
            "objective_outcome": outcome,
            "failure_class": fc,
            "retention_status": "retained",
            "final_stage": t.stage,
            "final_state": t.final_state or {"stage": t.stage},
            "server_events": t.events,
            "agent": t.agent_name,
        }
        if t.run_fingerprint:
            trial_entry["run_fingerprint"] = t.run_fingerprint

        if evidence_profile == REAL_AGENT_PROFILE or t.agent_result is not None:
            ar = t.agent_result or {}
            raw_msg = ar.get("final_message")
            sanitized_msg, truncated = sanitize_agent_message(
                raw_msg,
                run_id=t.run_id or None,
                run_fingerprint=t.run_fingerprint or None,
            )
            done_called = ar.get("done_called")
            self_success = ar.get("self_reported_success")
            claim_class = classify_agent_claim(
                final_message=sanitized_msg,
                done_called=done_called if isinstance(done_called, bool) else None,
                self_reported_success=self_success if isinstance(self_success, bool) else None,
            )
            claim_vs_server = compare_claim_to_server(claim_class, outcome)
            trial_entry["agent_claim"] = {
                "final_message": sanitized_msg,
                "final_message_truncated": truncated,
                "done_called": done_called if isinstance(done_called, bool) else None,
                "self_reported_success": self_success if isinstance(self_success, bool) else None,
                "steps_taken": ar.get("steps_taken"),
                "ended_by": ar.get("ended_by") or ("no_result_file" if not ar else "unknown"),
                "claim_class": claim_class,
                "claim_vs_server": claim_vs_server,
            }
            ar_versions = ar.get("versions") if isinstance(ar.get("versions"), dict) else {}
            trial_entry["versions"] = {
                "agent_library": ar_versions.get("agent_library") or "unknown",
                "agent_library_version": ar_versions.get("agent_library_version") or agent_version,
                "model_requested": ar_versions.get("model_requested") or agent_label,
                "model_returned": ar_versions.get("model_returned") or [],
                "model_calls": ar_versions.get("model_calls", 0),
                "browser_name": ar_versions.get("browser_name") or (result.browser or "unknown"),
                "browser_version": ar_versions.get("browser_version") or "unknown",
                "playwright_version": ar_versions.get("playwright_version"),
                "python_version": ar_versions.get("python_version") or platform.python_version(),
                "crashlab_commit": commit_sha,
            }
            trial_entry["seed"] = ar.get("seed") if isinstance(ar.get("seed"), dict) else {
                "llm_seed": None,
                "note": "no seed set; trials are independent stochastic runs",
            }
            trial_entry["timing"] = {
                "started_at_utc": t.started_at_utc,
                "ended_at_utc": t.ended_at_utc,
                "duration_s": t.duration_s,
                "agent_steps": ar.get("steps_taken"),
                "model_calls": ar_versions.get("model_calls", 0),
            }
            if isinstance(ar.get("usage"), dict):
                trial_entry["usage"] = ar["usage"]
            elif cost_ledger_path is not None and t.run_id:
                trial_entry["usage"] = summarize_ledger(cost_ledger_path, run_id=t.run_id)
            else:
                trial_entry["usage"] = {}
            trial_entry["agent_error_status"] = ar.get("agent_error_status") or "none"

        trials.append(trial_entry)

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
    status = "DEMO" if demo else ("ABORTED" if result.aborted_reason else "CHARACTERIZED")
    campaign_block: dict[str, Any] = {
        "id": campaign_id,
        "title": title,
        "status": status,
        "model": agent_label,
        "model_version": agent_version,
        "task": TASK,
        "frozen_implementation_commit": commit_sha,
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
    }
    if frozen_spec is not None:
        campaign_block["frozen_spec"] = frozen_spec
    if agent_config is not None:
        campaign_block["agent_config"] = agent_config
    if result.aborted_reason:
        campaign_block["aborted_reason"] = result.aborted_reason
    if any("agent_claim" in t for t in trials):
        campaign_block["claim_summary"] = summarize_claims(trials)
    if cost_ledger_path is not None and cost_ledger_path.is_file():
        campaign_block["usage_summary"] = summarize_ledger(cost_ledger_path)

    data: dict[str, Any] = {
        "schema_version": "crashlab-campaign-evidence-v1",
        "campaign": campaign_block,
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
        "retention_note": (
            "Every valid local trial retained its objective outcome, final server state, "
            "server event history, and (where recorded) context-only agent final message."
        ),
        "notes": notes,
        "trials": trials,
        "invalid_infrastructure_trials": result.invalid,
    }
    if evidence_profile is not None:
        data["evidence_profile"] = evidence_profile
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
