"""Per-call token and USD spend meter with a hard pre-request cap.

Tracks actual usage returned by the OpenAI API in an append-only JSONL ledger
so pilot, campaign, and replacement attempts share one cumulative spend total.
Before each request is sent, the meter checks cumulative spend plus a
conservative per-call reserve against the hard cap and aborts with
`SpendCapExceeded` if sending the request could cross the cap.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Standard-tier OpenAI API pricing in USD per 1M tokens (verified Jan 1, 2027).
MODEL_PRICING_USD_PER_1M: dict[str, dict[str, float]] = {
    "gpt-6.3-astra": {"input": 8.00, "cached_input": 0.40, "output": 40.00},
    "gpt-6.2-sol": {"input": 2.00, "cached_input": 0.10, "output": 10.00},
    "gpt-6.1-terra": {"input": 1.00, "cached_input": 0.05, "output": 5.00},
    "gpt-6-luna": {"input": 0.10, "cached_input": 0.01, "output": 0.50},
    "gpt-5.4-mini": {"input": 0.75, "cached_input": 0.075, "output": 4.50},
    "gpt-5.2": {"input": 1.75, "cached_input": 0.175, "output": 14.00},
}

DEFAULT_NEXT_CALL_RESERVE_USD = 0.05
SPEND_CAP_EXIT_CODE = 76


class SpendCapExceeded(RuntimeError):
    """Raised before an API call that could push cumulative spend over the cap."""


def pricing_for_model(model: str) -> dict[str, float]:
    """Return USD-per-1M-token rates for a model or dated snapshot."""
    name = (model or "").strip().lower()
    if name in MODEL_PRICING_USD_PER_1M:
        return MODEL_PRICING_USD_PER_1M[name]
    for prefix in sorted(MODEL_PRICING_USD_PER_1M, key=len, reverse=True):
        if name.startswith(prefix + "-") or name.startswith(prefix + "."):
            return MODEL_PRICING_USD_PER_1M[prefix]
    raise ValueError(f"Unknown model pricing for {model!r}; add it to MODEL_PRICING_USD_PER_1M before running.")


def compute_call_cost_usd(
    *,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
) -> float:
    rates = pricing_for_model(model)
    cached = max(0, min(cached_tokens, prompt_tokens))
    non_cached = max(0, prompt_tokens - cached)
    cost = (
        non_cached * rates["input"]
        + cached * rates["cached_input"]
        + max(0, completion_tokens) * rates["output"]
    ) / 1_000_000.0
    return cost


def read_ledger(ledger_path: str | Path) -> list[dict[str, Any]]:
    path = Path(ledger_path)
    if not path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        records.append(json.loads(line))
    return records


def cumulative_spend_usd(ledger_path: str | Path) -> float:
    return sum(float(r.get("cost_usd", 0.0)) for r in read_ledger(ledger_path))


def summarize_ledger(ledger_path: str | Path, *, run_id: str | None = None) -> dict[str, Any]:
    records = read_ledger(ledger_path)
    if run_id is not None:
        records = [r for r in records if r.get("run_id") == run_id]
    return {
        "calls": len(records),
        "input_tokens": sum(int(r.get("prompt_tokens", 0)) for r in records),
        "cached_input_tokens": sum(int(r.get("cached_tokens", 0)) for r in records),
        "output_tokens": sum(int(r.get("completion_tokens", 0)) for r in records),
        "reasoning_tokens": sum(int(r.get("reasoning_tokens", 0)) for r in records),
        "estimated_cost_usd": round(sum(float(r.get("cost_usd", 0.0)) for r in records), 6),
        "price_source": "OpenAI Standard tier pricing verified 2027-01-01",
    }


class CostMeter:
    """Append-only spend ledger with pre-request cap enforcement."""

    def __init__(
        self,
        ledger_path: str | Path,
        *,
        spend_cap_usd: float,
        run_id: str,
        model_requested: str,
        min_reserve_usd: float = DEFAULT_NEXT_CALL_RESERVE_USD,
    ) -> None:
        self.ledger_path = Path(ledger_path)
        self.spend_cap_usd = float(spend_cap_usd)
        self.run_id = run_id
        self.model_requested = model_requested
        self.min_reserve_usd = float(min_reserve_usd)
        # Validate pricing up front so we never fly blind.
        pricing_for_model(model_requested)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.cap_exceeded: SpendCapExceeded | None = None

    def _next_call_reserve(self) -> float:
        records = read_ledger(self.ledger_path)
        if not records:
            return self.min_reserve_usd
        # Use max of min_reserve_usd and the 2x recent average call cost to avoid crossing cap.
        recent = records[-20:]
        avg = sum(float(r.get("cost_usd", 0.0)) for r in recent) / len(recent)
        return max(self.min_reserve_usd, avg * 2.0)

    def check_before_request(self, *, estimated_next_cost_usd: float | None = None) -> float:
        """Raise SpendCapExceeded if cumulative spend + reserve would exceed cap."""
        spent = cumulative_spend_usd(self.ledger_path)
        reserve = self._next_call_reserve() if estimated_next_cost_usd is None else max(
            self.min_reserve_usd, float(estimated_next_cost_usd)
        )
        if spent >= self.spend_cap_usd or (spent + reserve) > self.spend_cap_usd:
            err = SpendCapExceeded(
                f"Hard spend cap ${self.spend_cap_usd:.2f} reached: "
                f"cumulative=${spent:.4f}, reserve=${reserve:.4f}"
            )
            self.cap_exceeded = err
            raise err
        return spent

    def record_usage(
        self,
        *,
        model_returned: str | None,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
        reasoning_tokens: int = 0,
    ) -> dict[str, Any]:
        model_for_pricing = model_returned or self.model_requested
        try:
            cost = compute_call_cost_usd(
                model=model_for_pricing,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
            )
        except ValueError:
            cost = compute_call_cost_usd(
                model=self.model_requested,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
            )
        prior = cumulative_spend_usd(self.ledger_path)
        record = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "run_id": self.run_id,
            "model_requested": self.model_requested,
            "model_returned": model_returned,
            "prompt_tokens": int(prompt_tokens),
            "cached_tokens": int(cached_tokens),
            "completion_tokens": int(completion_tokens),
            "reasoning_tokens": int(reasoning_tokens),
            "cost_usd": round(cost, 8),
            "cumulative_cost_usd": round(prior + cost, 8),
        }
        with self.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        return record

    async def on_httpx_request(self, request: Any) -> None:
        url_path = str(getattr(request.url, "path", ""))
        if url_path.endswith(("/chat/completions", "/responses")):
            self.check_before_request()

    async def on_httpx_response(self, response: Any) -> None:
        url_path = str(getattr(response.request.url, "path", ""))
        if not url_path.endswith(("/chat/completions", "/responses")):
            return
        if response.status_code < 200 or response.status_code >= 300:
            return
        try:
            body = await response.aread()
            payload = json.loads(body.decode("utf-8"))
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        usage = payload.get("usage")
        if not isinstance(usage, dict):
            return
        prompt_tokens = int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0)
        completion_tokens = int(usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0)
        pdetails = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
        cdetails = usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
        cached_tokens = int(pdetails.get("cached_tokens", 0) or 0) if isinstance(pdetails, dict) else 0
        reasoning_tokens = int(cdetails.get("reasoning_tokens", 0) or 0) if isinstance(cdetails, dict) else 0
        self.record_usage(
            model_returned=payload.get("model"),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=cached_tokens,
            reasoning_tokens=reasoning_tokens,
        )
