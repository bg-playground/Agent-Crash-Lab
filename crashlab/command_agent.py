"""Adapter that runs an external agent command once per trial.

Contract (``crashlab run --agent-cmd "<command>"``):

- Crash Lab starts the local ChaosShop target and, for each trial, runs
  ``<command>`` through the shell with these environment variables:
  - ``CRASHLAB_TASK_URL``: URL to open; already carries this trial's run id and
    perturbation.
  - ``CRASHLAB_TASK``: the task text.
  - ``CRASHLAB_RUN_ID``: this trial's run id.
  - ``CRASHLAB_CONDITION``: perturbation name, or empty for the baseline.
  - ``CRASHLAB_MAX_STEPS``: suggested step budget.
  - ``CRASHLAB_AGENT_RESULT_PATH``: path where the agent may write a JSON file
    with its final message (context only), versions, usage, and timing.
- The command drives its own browser (any framework or language) and exits.
- Exit code 0: the trial is graded from server state.
- Exit code 76: hard spend cap reached; the campaign stops immediately.
- Any other non-zero exit, or exceeding the trial timeout: the attempt is
  recorded as infrastructure-invalid and is never counted as an agent failure.
- stdout/stderr are never used for grading. The agent's own claims are never
  the oracle.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from crashlab.adapters import TrialContext
from crashlab.cost_meter import SPEND_CAP_EXIT_CODE, SpendCapExceeded


class CommandAgentError(RuntimeError):
    def __init__(self, message: str, *, agent_result: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.agent_result = agent_result


def _read_result_file(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


class CommandAgent:
    kind = "external_command"

    def __init__(
        self,
        command: str,
        name: str | None = None,
        version: str = "unspecified",
        *,
        cost_ledger_path: str | Path | None = None,
        spend_cap_usd: float | None = None,
    ) -> None:
        if not command.strip():
            raise ValueError("--agent-cmd must not be empty")
        self.command = command
        self.name = name or f"external command: {shlex.split(command)[0]}"
        self.version = version
        self.cost_ledger_path = str(cost_ledger_path) if cost_ledger_path is not None else None
        self.spend_cap_usd = spend_cap_usd
        self.last_result: dict[str, Any] | None = None

    def run_trial(self, page: Any, ctx: TrialContext) -> dict[str, Any] | None:  # page is unused
        self.last_result = None
        fd, result_path_str = tempfile.mkstemp(prefix="crashlab-agent-result-", suffix=".json")
        os.close(fd)
        result_path = Path(result_path_str)
        try:
            result_path.unlink(missing_ok=True)
            env = dict(os.environ)
            env.update(
                {
                    "CRASHLAB_TASK_URL": ctx.task_url,
                    "CRASHLAB_TASK": ctx.task,
                    "CRASHLAB_RUN_ID": ctx.run_id,
                    "CRASHLAB_CONDITION": ctx.condition,
                    "CRASHLAB_MAX_STEPS": str(ctx.max_steps),
                    "CRASHLAB_AGENT_RESULT_PATH": str(result_path),
                }
            )
            if self.cost_ledger_path is not None:
                env["CRASHLAB_COST_LEDGER_PATH"] = self.cost_ledger_path
            if self.spend_cap_usd is not None:
                env["CRASHLAB_SPEND_CAP_USD"] = str(self.spend_cap_usd)
            try:
                completed = subprocess.run(
                    self.command,
                    shell=True,
                    env=env,
                    timeout=ctx.trial_timeout_s,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            except subprocess.TimeoutExpired as exc:
                agent_result = _read_result_file(result_path)
                self.last_result = agent_result
                raise CommandAgentError("agent command timed out", agent_result=agent_result) from exc

            agent_result = _read_result_file(result_path)
            self.last_result = agent_result

            if completed.returncode == SPEND_CAP_EXIT_CODE:
                detail = (agent_result or {}).get("invalid_reason") or "hard spend cap reached"
                raise SpendCapExceeded(str(detail))

            if completed.returncode != 0:
                reason = None
                if isinstance(agent_result, dict) and agent_result.get("invalid_reason"):
                    reason = str(agent_result["invalid_reason"])
                else:
                    stderr_tail = (completed.stderr or "").strip().splitlines()
                    if stderr_tail:
                        reason = f"exit {completed.returncode}: {stderr_tail[-1][:200]}"
                    else:
                        reason = f"agent command exited with code {completed.returncode}"
                raise CommandAgentError(reason, agent_result=agent_result)

            return agent_result
        finally:
            result_path.unlink(missing_ok=True)
