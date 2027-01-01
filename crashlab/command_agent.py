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
- The command drives its own browser (any framework or language) and exits.
- Exit code 0: the trial is graded from server state.
- Non-zero exit, or exceeding the trial timeout: the attempt is recorded as
  infrastructure-invalid and is never counted as an agent failure.
- stdout/stderr are ignored for grading. The agent's own claims are never the oracle.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import Any

from crashlab.adapters import TrialContext


class CommandAgentError(RuntimeError):
    pass


class CommandAgent:
    kind = "external_command"

    def __init__(self, command: str, name: str | None = None, version: str = "unspecified") -> None:
        if not command.strip():
            raise ValueError("--agent-cmd must not be empty")
        self.command = command
        self.name = name or f"external command: {shlex.split(command)[0]}"
        self.version = version

    def run_trial(self, page: Any, ctx: TrialContext) -> None:  # page is unused
        env = dict(os.environ)
        env.update(
            {
                "CRASHLAB_TASK_URL": ctx.task_url,
                "CRASHLAB_TASK": ctx.task,
                "CRASHLAB_RUN_ID": ctx.run_id,
                "CRASHLAB_CONDITION": ctx.condition,
                "CRASHLAB_MAX_STEPS": str(ctx.max_steps),
            }
        )
        try:
            completed = subprocess.run(
                self.command,
                shell=True,
                env=env,
                timeout=ctx.trial_timeout_s,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            raise CommandAgentError("agent command timed out") from exc
        if completed.returncode != 0:
            raise CommandAgentError(f"agent command exited with code {completed.returncode}")
