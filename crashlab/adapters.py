"""Minimal agent adapter interface for local Crash Lab trials.

An adapter drives a browser to the task URL and returns when it is done (or
raises). Crash Lab owns the run id, the perturbation, the server-state oracle
read and the PASS/FAIL grading. Nothing the agent says about its own success is
used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class TrialContext:
    """Everything an adapter is told about one trial."""

    task_url: str
    task: str
    run_id: str
    condition: str  # "" for the baseline (no perturbation)
    max_steps: int
    trial_timeout_s: float


@runtime_checkable
class AgentAdapter(Protocol):
    name: str
    version: str
    kind: str  # e.g. "scripted_demo_policy", "external_command", "browser_agent"

    def run_trial(self, page: Any, ctx: TrialContext) -> None:
        """Drive ``page`` (a Playwright sync Page, or None for command adapters)."""
        ...
