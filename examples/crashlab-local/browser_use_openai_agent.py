"""Real browser-use + OpenAI agent adapter for `crashlab run --agent-cmd`.

Runs one trial against local ChaosShop using headless Chromium (no Solari),
records the agent's final message (context only — never used for grading),
returned model versions, and actual API token usage/cost with a hard pre-request
spend cap.

Environment variables read from Crash Lab:
  CRASHLAB_TASK_URL           Target URL for this trial (includes run_id & mutations)
  CRASHLAB_TASK               Task prompt text
  CRASHLAB_RUN_ID             Trial run id
  CRASHLAB_MAX_STEPS          Max agent steps (default: 20)
  CRASHLAB_AGENT_RESULT_PATH  JSON output path for context-only trial metadata

Optional configuration:
  CRASHLAB_MODEL              OpenAI model ID (default: gpt-6.1-terra)
  CRASHLAB_USE_VISION         true/false (default: true)
  CRASHLAB_REASONING_EFFORT   low/medium/high/minimal (default: low)
  CRASHLAB_CHROMIUM_PATH      Explicit Chromium/Chrome binary path
  CRASHLAB_COST_LEDGER_PATH   Shared JSONL ledger for cumulative spend tracking
  CRASHLAB_SPEND_CAP_USD      Hard total USD spend cap across ledger
  CRASHLAB_LLM_SEED           Optional integer seed

Note: CRASHLAB_CONDITION is intentionally NOT read, so the agent is never told
which perturbation is active.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

# Disable browser-use telemetry/cloud sync before importing browser_use.
os.environ["ANONYMIZED_TELEMETRY"] = "false"
os.environ["BROWSER_USE_CLOUD_SYNC"] = "false"

REPO_ROOT = Path(__file__).resolve().parents[2]
M1_DIR = REPO_ROOT / "projects" / "agent-crash-lab-m1"
for p in (str(REPO_ROOT), str(M1_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import httpx  # noqa: E402
from browser_use import Agent, BrowserSession, ChatOpenAI  # noqa: E402
from model_version_log import ModelVersionHttpHook, ModelVersionLog, VersionChangePolicy  # noqa: E402

from crashlab.cost_meter import (  # noqa: E402
    SPEND_CAP_EXIT_CODE,
    CostMeter,
    SpendCapExceeded,
    summarize_ledger,
)

PROVIDER_ERROR_EXIT_CODE = 75
URL_SHORTENING_LIMIT = 10_000


def build_agent_kwargs(
    task_url: str,
    task_text: str,
    *,
    llm: Any,
    browser_session: Any,
    use_vision: bool,
) -> dict[str, Any]:
    """Build browser-use Agent kwargs that preserve the full trial URL.

    browser-use 0.13.8 defaults _url_shortening_limit=25, which rewrites
    long ChaosShop query strings (?run_id=...&mutations=...) into
    ...<7-char-md5> in LLM messages. Passing the exact URL via
    initial_actions and raising _url_shortening_limit prevents both
    unknown perturbation navigation errors and false URL-suffix mismatch
    complaints.
    """
    return {
        "task": f"Open this exact URL: {task_url}. {task_text}",
        "llm": llm,
        "browser_session": browser_session,
        "use_vision": use_vision,
        "use_judge": False,
        "directly_open_url": False,
        "initial_actions": [{"navigate": {"url": task_url, "new_tab": False}}],
        "_url_shortening_limit": URL_SHORTENING_LIMIT,
    }


def detect_url_truncation_artifact(
    final_message: str | None,
    urls: list[str | None] | None = None,
) -> str | None:
    """Return a short reason if the attempt hit a URL-truncation harness artifact."""
    for u in urls or ():
        if u and "..." in u:
            return f"navigated_truncated_url:{u[:120]}"
    msg = (final_message or "").lower()
    if "unknown perturbation" in msg:
        return "chaosshop_unknown_perturbation"
    if ("ellipsis" in msg or "truncated" in msg) and ("url" in msg or "run id" in msg):
        return "reported_truncated_url"
    return None

REASONING_MODEL_PREFIXES = [
    "o1",
    "o1-pro",
    "o3",
    "o3-mini",
    "o3-pro",
    "o4-mini",
    "gpt-5",
    "gpt-5-mini",
    "gpt-5-nano",
    "gpt-6",
]


def _find_chromium() -> Path:
    explicit = os.environ.get("CRASHLAB_CHROMIUM_PATH")
    if explicit and Path(explicit).is_file():
        return Path(explicit)
    pw_cache = Path.home() / ".cache" / "ms-playwright"
    if pw_cache.is_dir():
        candidates = sorted(pw_cache.glob("chromium-*/chrome-linux*/chrome"), reverse=True)
        for cand in candidates:
            if cand.is_file():
                return cand
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return Path(found)
    raise RuntimeError("No Chromium/Chrome executable found; set CRASHLAB_CHROMIUM_PATH.")


def _browser_version(exe: Path) -> tuple[str, str]:
    try:
        out = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=10)
        line = (out.stdout or out.stderr or "").strip()
        if line:
            parts = line.split()
            name = " ".join(parts[:-1]) if len(parts) > 1 else exe.name
            ver = parts[-1] if len(parts) > 1 else line
            return name, ver
    except Exception:
        pass
    return exe.name, "unknown"


def _pkg_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except Exception:
        return None


def _is_provider_or_infra_error(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    infra_markers = (
        "ratelimit",
        "429",
        "apiconnection",
        "apitimeout",
        "internalserver",
        "authentication",
        "permissiondenied",
        "badrequest",
        "notfound",
        "connecterror",
        "readtimeout",
        "remotepprotocol",
        "browser",
        "cdp",
        "targetclosed",
        "modelversion",
    )
    return any(m in name or m in msg for m in infra_markers)


def _write_result(path: str | None, payload: dict[str, Any]) -> None:
    if not path:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


async def _run() -> int:
    if not os.environ.get("OPENAI_API_KEY"):
        sys.stderr.write("OPENAI_API_KEY is not set\n")
        return PROVIDER_ERROR_EXIT_CODE

    task_url = os.environ["CRASHLAB_TASK_URL"]
    task_text = os.environ["CRASHLAB_TASK"]
    run_id = os.environ.get("CRASHLAB_RUN_ID", "unknown")
    max_steps = int(os.environ.get("CRASHLAB_MAX_STEPS", "20"))
    result_path = os.environ.get("CRASHLAB_AGENT_RESULT_PATH")

    model = os.environ.get("CRASHLAB_MODEL", "gpt-6.1-terra")
    use_vision = os.environ.get("CRASHLAB_USE_VISION", "true").strip().lower() not in ("0", "false", "no")
    reasoning_effort = os.environ.get("CRASHLAB_REASONING_EFFORT", "low").strip()
    seed_raw = os.environ.get("CRASHLAB_LLM_SEED")
    llm_seed = int(seed_raw) if (seed_raw and seed_raw.strip()) else None

    ledger_path_env = os.environ.get("CRASHLAB_COST_LEDGER_PATH")
    spend_cap_env = os.environ.get("CRASHLAB_SPEND_CAP_USD")

    chromium = _find_chromium()
    browser_name, browser_ver = _browser_version(chromium)
    bu_version = _pkg_version("browser-use") or "unknown"
    pw_version = _pkg_version("playwright")

    tmp_dir = Path(tempfile.mkdtemp(prefix="crashlab-bu-"))
    model_log_path = tmp_dir / "model_versions.jsonl"
    model_log = ModelVersionLog(model_log_path, run_id, policy=VersionChangePolicy.MARK_INVALID)
    version_hook = ModelVersionHttpHook(model_log)

    cost_meter: CostMeter | None = None
    ledger_path: Path | None = None
    if ledger_path_env:
        ledger_path = Path(ledger_path_env)
    else:
        ledger_path = tmp_dir / "trial_cost_ledger.jsonl"

    spend_cap = float(spend_cap_env) if spend_cap_env else 40.0
    cost_meter = CostMeter(
        ledger_path,
        spend_cap_usd=spend_cap,
        run_id=run_id,
        model_requested=model,
    )

    async def on_request(request: httpx.Request) -> None:
        await cost_meter.on_httpx_request(request)

    async def on_response(response: httpx.Response) -> None:
        await version_hook(response)
        await cost_meter.on_httpx_response(response)

    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(120.0, connect=30.0),
        event_hooks={"request": [on_request], "response": [on_response]},
    )

    llm_kwargs: dict[str, Any] = {
        "model": model,
        "http_client": http_client,
        "max_retries": 3,
        "reasoning_models": REASONING_MODEL_PREFIXES,
    }
    if reasoning_effort:
        llm_kwargs["reasoning_effort"] = reasoning_effort
    if llm_seed is not None:
        llm_kwargs["seed"] = llm_seed

    llm = ChatOpenAI(**llm_kwargs)
    browser = BrowserSession(headless=True, executable_path=str(chromium))

    final_message: str | None = None
    done_called: bool | None = None
    self_reported_success: bool | None = None
    steps_taken: int | None = None
    ended_by = "unknown"
    agent_error_status = "none"
    exit_code = 0
    invalid_reason: str | None = None

    try:
        agent = Agent(
            **build_agent_kwargs(
                task_url,
                task_text,
                llm=llm,
                browser_session=browser,
                use_vision=use_vision,
            )
        )
        history = await agent.run(max_steps=max_steps)
        final_message = history.final_result()
        done_called = bool(history.is_done())
        self_reported_success = history.is_successful()
        steps_taken = int(history.number_of_steps())
        try:
            visited_urls = list(history.urls())
        except Exception:
            visited_urls = []
        trunc_reason = detect_url_truncation_artifact(final_message, visited_urls)
        if trunc_reason is not None:
            ended_by = "url_truncation_artifact"
            agent_error_status = "url_truncation_artifact"
            invalid_reason = f"url_truncation_artifact: {trunc_reason}"
            exit_code = PROVIDER_ERROR_EXIT_CODE
        elif done_called:
            ended_by = "done"
        elif steps_taken >= max_steps:
            ended_by = "max_steps"
            agent_error_status = "max_steps_reached"
        else:
            ended_by = "stopped_without_done"
            agent_error_status = "agent_stopped_without_done"
        if cost_meter.cap_exceeded is not None:
            raise cost_meter.cap_exceeded
    except SpendCapExceeded as exc:
        ended_by = "spend_cap_exceeded"
        agent_error_status = "spend_cap_exceeded"
        invalid_reason = str(exc)
        exit_code = SPEND_CAP_EXIT_CODE
        sys.stderr.write(f"SpendCapExceeded: {exc}\n")
    except Exception as exc:
        if cost_meter.cap_exceeded is not None:
            ended_by = "spend_cap_exceeded"
            agent_error_status = "spend_cap_exceeded"
            invalid_reason = str(cost_meter.cap_exceeded)
            exit_code = SPEND_CAP_EXIT_CODE
            sys.stderr.write(f"SpendCapExceeded: {cost_meter.cap_exceeded}\n")
        else:
            ended_by = type(exc).__name__
            agent_error_status = type(exc).__name__
            invalid_reason = f"{type(exc).__name__}: {str(exc)[:200]}"
            exit_code = PROVIDER_ERROR_EXIT_CODE if _is_provider_or_infra_error(exc) else 1
            sys.stderr.write(f"{invalid_reason}\n")
    finally:
        try:
            await browser.stop()
        except Exception:
            pass
        try:
            await http_client.aclose()
        except Exception:
            pass

    returned_models = sorted({r.returned_version for r in model_log.records if r.returned_version})
    usage = summarize_ledger(ledger_path, run_id=run_id) if ledger_path.is_file() else {}

    payload: dict[str, Any] = {
        "final_message": final_message,
        "done_called": done_called,
        "self_reported_success": self_reported_success,
        "steps_taken": steps_taken,
        "ended_by": ended_by,
        "agent_error_status": agent_error_status,
        "invalid_reason": invalid_reason,
        "versions": {
            "agent_library": "browser-use",
            "agent_library_version": bu_version,
            "model_requested": model,
            "model_returned": returned_models,
            "model_calls": len(model_log.records),
            "browser_name": browser_name,
            "browser_version": browser_ver,
            "playwright_version": pw_version,
            "python_version": platform.python_version(),
        },
        "seed": {
            "llm_seed": llm_seed,
            "note": (
                f"ChatOpenAI seed={llm_seed}"
                if llm_seed is not None
                else "no seed set; trials are independent stochastic runs"
            ),
        },
        "usage": usage,
    }
    _write_result(result_path, payload)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    return exit_code


if __name__ == "__main__":
    sys.exit(asyncio.run(_run()))
