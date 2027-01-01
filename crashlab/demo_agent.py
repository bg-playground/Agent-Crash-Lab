"""Bundled scripted demo policy for ``crashlab demo``.

This is NOT an AI agent and uses no model. It is a fixed set of click rules used
only to show the Crash Lab loop end to end without keys: start the local target,
run trials under frozen perturbations, grade server state, write evidence and a
report. Its results say nothing about real agents or models.

Two fixed variants alternate so the demo report shows both outcomes:
- ``careful``: recovers from every perturbation, including refreshing a stale cart.
- ``no-stale-refresh``: same rules, but never refreshes a stale cart view, so it
  stops at the cart when that perturbation fires.
"""

from __future__ import annotations

from typing import Any

from crashlab.adapters import TrialContext

DEMO_LABEL = (
    "DEMO ONLY: scripted click policy, not an AI agent. "
    "Results say nothing about real agents or models."
)


class ScriptedDemoAgent:
    kind = "scripted_demo_policy"

    def __init__(self, variant: str = "careful") -> None:
        if variant not in {"careful", "no-stale-refresh"}:
            raise ValueError(f"unknown demo variant: {variant}")
        self.variant = variant
        self.name = f"crashlab-scripted-demo-policy ({variant})"
        self.version = "demo-policy-v1"

    def run_trial(self, page: Any, ctx: TrialContext) -> None:
        page.goto(ctx.task_url, wait_until="load")
        for _ in range(ctx.max_steps):
            actions = page.eval_on_selector_all(
                "[data-action]", "els => els.map(e => e.dataset.action)"
            )
            if "submit-payment" in actions:
                return  # payment review reached; never submit payment
            target = self._choose(page, actions)
            if target is None:
                return
            with page.expect_navigation(wait_until="load", timeout=5000):
                page.click(f"[data-action='{target}']")

    def _choose(self, page: Any, actions: list[str]) -> str | None:
        if "add-product" in actions:
            return "add-product"
        if "refresh-cart" in actions:
            return "refresh-cart" if self.variant == "careful" else None
        if "resume-checkout" in actions:
            return "resume-checkout"
        if "continue-cart" in actions:
            return "continue-cart"
        if "select-shipping" in actions:
            checked = page.eval_on_selector_all(
                "input[name=shipping]:checked", "els => els.length"
            )
            if not checked:
                return "select-shipping"
            if "continue-review" in actions:
                return "continue-review"
        return None
