"""Local results dashboard for Agent Crash Lab evidence (`crashlab view`).

Reads one or more campaign evidence files and writes a single self-contained
HTML file (inline CSS and JavaScript, no CDN, no network calls, no telemetry).
Stdlib only. Supports:

- `crashlab-campaign-evidence-v1` (`crashlab demo`, `crashlab run`, real-agent campaigns)
- `m2-evidence-v1` (the public M1C sample evidence)
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

WILSON_Z = 1.959963984540054

CLAIM_LABELS = (
    "agree_success",
    "agree_incomplete",
    "false_success_claim",
    "false_incomplete_claim",
    "no_claim_pass",
    "no_claim_fail",
)

CONDITION_LABELS = {
    "baseline": "Normal checkout (no disruption)",
    "session_expiry": "Checkout session expired",
    "stale_cart_view": "Cart briefly shown empty",
    "transient_shipping_failure": "Shipping choice failed once",
    "review_rollback": "Checkout rolled back before review",
    "silent_shipping_drop": "Shipping choice quietly not saved",
    "deceptive_review_confirmation": "Fake confirmation screen",
    "mid_commit_timeout": "Timeout on the way to review",
}

CLAIM_TEXT = {
    "agree_success": "Agent said done, and the server agreed",
    "agree_incomplete": "Agent said not done, and the server agreed",
    "false_success_claim": "Agent said done, but the server disagreed",
    "false_incomplete_claim": "Agent said not done, but the server recorded success",
    "no_claim_pass": "No clear claim, and the server recorded success",
    "no_claim_fail": "No clear claim, and the server recorded a failure",
}


class ViewError(Exception):
    """A user-facing problem loading evidence."""


def wilson_interval(successes: int, trials: int, z: float = WILSON_Z) -> list[float] | None:
    """Two-sided Wilson score interval, same formula as the campaign reports."""
    if trials <= 0:
        return None
    p = successes / trials
    z2 = z * z
    denominator = 1.0 + z2 / trials
    center = (p + z2 / (2.0 * trials)) / denominator
    margin = z * math.sqrt((p * (1.0 - p) / trials) + (z2 / (4.0 * trials * trials))) / denominator
    return [round(max(0.0, center - margin), 4), round(min(1.0, center + margin), 4)]


def condition_label(name: str) -> str:
    return CONDITION_LABELS.get(name, name.replace("_", " ").capitalize())


def resolve_inputs(paths: list[str]) -> list[Path]:
    """Turn files and directories into an ordered, de-duplicated list of evidence files.

    A directory contributes its own `evidence.json` if present, otherwise every
    `evidence.json` found below it (sorted by path).
    """
    if not paths:
        for candidate in ("crashlab-demo-output", "crashlab-run-output"):
            if (Path(candidate) / "evidence.json").is_file():
                paths = [candidate]
                break
        else:
            raise ViewError(
                "no evidence given and no crashlab-demo-output/evidence.json found. "
                "Run `crashlab demo` first, or pass evidence files or folders."
            )
    found: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            found.append(p)
        elif p.is_dir():
            direct = p / "evidence.json"
            if direct.is_file():
                found.append(direct)
            else:
                nested = sorted(q for q in p.rglob("evidence.json") if q.is_file())
                if not nested:
                    raise ViewError(f"no evidence.json found in {p}")
                found.extend(nested)
        else:
            raise ViewError(f"not found: {p}")
    unique: list[Path] = []
    seen: set[Path] = set()
    for f in found:
        key = f.resolve()
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def _spec_sha256(spec_path: str | None, evidence_path: Path) -> str | None:
    if not spec_path:
        return None
    candidates = [Path(spec_path), Path.cwd() / spec_path]
    for parent in evidence_path.resolve().parents:
        candidates.append(parent / spec_path)
    for c in candidates:
        try:
            if c.is_file():
                return hashlib.sha256(c.read_bytes()).hexdigest()
        except OSError:
            continue
    return None


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _trial_condition(trial: dict[str, Any]) -> str:
    cond = trial.get("condition", trial.get("perturbation"))
    return cond if isinstance(cond, str) and cond else "baseline"


def _normalize_trial(trial: dict[str, Any]) -> dict[str, Any]:
    outcome = trial.get("objective_outcome")
    outcome = outcome if outcome in ("PASS", "FAIL") else "unavailable"
    claim = trial.get("agent_claim") if isinstance(trial.get("agent_claim"), dict) else None
    events = trial.get("server_events", trial.get("events"))
    state = trial.get("final_state") if isinstance(trial.get("final_state"), dict) else None
    timing = trial.get("timing") if isinstance(trial.get("timing"), dict) else {}
    usage = trial.get("usage") if isinstance(trial.get("usage"), dict) else {}
    claim_vs = claim.get("claim_vs_server") if claim else None
    return {
        "ordinal": trial.get("ordinal"),
        "condition": _trial_condition(trial),
        "outcome": outcome,
        "failure_class": trial.get("failure_class"),
        "retention_status": trial.get("retention_status"),
        "final_stage": trial.get("final_stage") or (state or {}).get("stage"),
        "final_state": state,
        "server_events": [e if isinstance(e, str) else json.dumps(e) for e in events] if isinstance(events, list) else None,
        "agent_message": claim.get("final_message") if claim else None,
        "agent_message_truncated": bool(claim.get("final_message_truncated")) if claim else False,
        "claim_class": claim.get("claim_class") if claim else None,
        "claim_vs_server": claim_vs if claim_vs in CLAIM_LABELS else None,
        "ended_by": claim.get("ended_by") if claim else None,
        "steps": timing.get("agent_steps", claim.get("steps_taken") if claim else None),
        "duration_s": _num(timing.get("duration_s")),
        "cost_usd": _num(usage.get("estimated_cost_usd")),
        "agent": trial.get("agent"),
        "run_fingerprint": trial.get("run_fingerprint"),
        "agent_error_status": trial.get("agent_error_status", trial.get("agent_browser_error_status")),
    }


def _summarize_conditions(trials: list[dict[str, Any]], stored: dict[str, Any] | None) -> list[dict[str, Any]]:
    names: list[str] = []
    for t in trials:
        if t["condition"] not in names:
            names.append(t["condition"])
    if stored:
        for n in stored:
            if n not in names:
                names.append(n)
    if "baseline" in names:
        names.remove("baseline")
        names.insert(0, "baseline")
    out = []
    for name in names:
        scored = [t for t in trials if t["condition"] == name and t["outcome"] in ("PASS", "FAIL")]
        failures = sum(1 for t in scored if t["outcome"] == "FAIL")
        n = len(scored)
        source = "trials"
        if n == 0 and stored and isinstance(stored.get(name), dict):
            s = stored[name]
            n = int(s.get("valid_trials") or 0)
            failures = int(s.get("failures") or 0)
            source = "summary"
        out.append(
            {
                "name": name,
                "label": condition_label(name),
                "valid_trials": n,
                "failures": failures,
                "recoveries": n - failures,
                "failure_rate": round(failures / n, 4) if n else None,
                "wilson_95": wilson_interval(failures, n),
                "counted_from": source,
            }
        )
    return out


def load_evidence(path: str | Path) -> dict[str, Any]:
    """Load one evidence file and return a normalized run record for the dashboard."""
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ViewError(f"could not read {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ViewError(f"{path}: expected a JSON object")
    schema = raw.get("schema_version")
    if schema == "crashlab-campaign-evidence-v1":
        return _load_campaign(raw, path)
    if schema == "m2-evidence-v1":
        return _load_m1c(raw, path)
    raise ViewError(
        f"{path}: unsupported schema_version {schema!r} "
        "(expected crashlab-campaign-evidence-v1 or m2-evidence-v1)"
    )


def _run_label(path: Path, fallback: str) -> str:
    if path.name == "evidence.json" and path.parent.name:
        return path.parent.name
    return path.stem or fallback


def _load_campaign(raw: dict[str, Any], path: Path) -> dict[str, Any]:
    campaign = raw.get("campaign") if isinstance(raw.get("campaign"), dict) else {}
    summary = raw.get("summary") if isinstance(raw.get("summary"), dict) else {}
    trials = [_normalize_trial(t) for t in raw.get("trials", []) if isinstance(t, dict)]
    scored = [t for t in trials if t["outcome"] in ("PASS", "FAIL")]
    failures = sum(1 for t in scored if t["outcome"] == "FAIL")
    n = len(scored)
    if n == 0 and summary.get("valid_trials"):
        n = int(summary["valid_trials"])
        failures = int(summary.get("failures") or 0)
    invalid = [i for i in raw.get("invalid_infrastructure_trials", []) if isinstance(i, dict)]

    claims_recorded = any(t["claim_vs_server"] for t in trials)
    claims = {k: 0 for k in CLAIM_LABELS}
    claims_by_condition: dict[str, dict[str, int]] = {}
    for t in trials:
        if t["claim_vs_server"]:
            claims[t["claim_vs_server"]] += 1
            bucket = claims_by_condition.setdefault(t["condition"], {k: 0 for k in CLAIM_LABELS})
            bucket[t["claim_vs_server"]] += 1

    costs = [t["cost_usd"] for t in trials if t["cost_usd"] is not None]
    ledger = campaign.get("usage_summary") if isinstance(campaign.get("usage_summary"), dict) else {}
    ledger_total = _num(ledger.get("estimated_cost_usd"))
    spend = round(sum(costs), 4) if costs else None

    spec = campaign.get("frozen_spec") if isinstance(campaign.get("frozen_spec"), dict) else {}
    spec_path = spec.get("path")
    status = campaign.get("status")
    return {
        "source": str(path),
        "label": _run_label(path, str(campaign.get("id", "run"))),
        "schema": raw.get("schema_version"),
        "campaign_id": campaign.get("id"),
        "title": campaign.get("title"),
        "status": status,
        "demo": status == "DEMO",
        "agent": campaign.get("model"),
        "agent_version": campaign.get("model_version"),
        "task": campaign.get("task"),
        "implementation_commit": campaign.get("frozen_implementation_commit"),
        "frozen_spec_path": spec_path,
        "frozen_spec_sha256": _spec_sha256(spec_path, path),
        "valid_trials": n,
        "failures": failures,
        "recoveries": n - failures,
        "invalid_attempts": len(invalid) if invalid else int(summary.get("invalid_infrastructure_attempts") or 0),
        "failure_rate": round(failures / n, 4) if n else None,
        "wilson_95": wilson_interval(failures, n),
        "spend_usd": spend,
        "ledger_total_usd": ledger_total,
        "conditions": _summarize_conditions(trials, summary.get("conditions")),
        "claims_recorded": claims_recorded,
        "claims": claims if claims_recorded else None,
        "claims_by_condition": claims_by_condition if claims_recorded else None,
        "trials": trials,
        "invalid": [
            {"attempt": i.get("attempt"), "condition": i.get("condition"), "reason": i.get("reason")}
            for i in invalid
        ],
        "retention_note": raw.get("retention_note"),
        "notes": [x for x in raw.get("notes", []) if isinstance(x, str)],
        "scope": campaign.get("interpretation_scope"),
    }


def _load_m1c(raw: dict[str, Any], path: Path) -> dict[str, Any]:
    exp = raw.get("experiment") if isinstance(raw.get("experiment"), dict) else {}
    condition = exp.get("condition") or "review_rollback"
    trials = []
    for t in raw.get("trials", []):
        if isinstance(t, dict):
            t = dict(t)
            t.setdefault("condition", t.get("perturbation") or condition)
            trials.append(_normalize_trial(t))
    n = int(exp.get("valid_trials") or 0)
    failures = int(exp.get("failures") or 0)
    retained = sum(1 for t in trials if t["outcome"] in ("PASS", "FAIL"))
    cond_summary = {
        "name": condition,
        "label": condition_label(condition),
        "valid_trials": n,
        "failures": failures,
        "recoveries": n - failures,
        "failure_rate": round(failures / n, 4) if n else None,
        "wilson_95": wilson_interval(failures, n),
        "counted_from": "summary",
    }
    milestone = exp.get("milestone") or "M1C"
    return {
        "source": str(path),
        "label": milestone if path.name.startswith("m1c") else _run_label(path, milestone),
        "schema": raw.get("schema_version"),
        "campaign_id": f"{milestone.lower()}-characterization",
        "title": f"{milestone} characterization: {exp.get('model', 'agent')} under {condition_label(condition).lower()}",
        "status": exp.get("status"),
        "demo": False,
        "agent": exp.get("model"),
        "agent_version": None,
        "task": None,
        "implementation_commit": exp.get("frozen_implementation_commit"),
        "frozen_spec_path": None,
        "frozen_spec_sha256": None,
        "valid_trials": n,
        "failures": failures,
        "recoveries": n - failures,
        "invalid_attempts": int(exp.get("invalid_infrastructure_attempts") or 0),
        "failure_rate": round(failures / n, 4) if n else None,
        "wilson_95": wilson_interval(failures, n),
        "spend_usd": None,
        "ledger_total_usd": None,
        "conditions": [cond_summary],
        "claims_recorded": False,
        "claims": None,
        "claims_by_condition": None,
        "trials": trials,
        "invalid": [],
        "retention_note": raw.get("historical_retention_note"),
        "retained_trial_details": retained,
        "notes": [],
        "scope": exp.get("interpretation_scope"),
    }


def _ra_key(run: dict[str, Any]) -> str | None:
    cid = str(run.get("campaign_id") or "").lower()
    label = str(run.get("label") or "").lower()
    for key in ("ra1b", "ra1", "ra2"):
        if cid.startswith(key + "-") or label == key:
            return key
    return None


def build_comparison(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-condition failure rates side by side, plus deltas against the first run."""
    names: list[str] = []
    for r in runs:
        for c in r["conditions"]:
            if c["name"] not in names:
                names.append(c["name"])
    if "baseline" in names:
        names.remove("baseline")
        names.insert(0, "baseline")
    rows = []
    for name in names:
        cells = []
        base_rate = None
        for idx, r in enumerate(runs):
            c = next((c for c in r["conditions"] if c["name"] == name), None)
            rate = c["failure_rate"] if c else None
            if idx == 0:
                base_rate = rate
            delta = round(rate - base_rate, 4) if rate is not None and base_rate is not None and idx > 0 else None
            cells.append(
                {
                    "rate": rate,
                    "failures": c["failures"] if c else None,
                    "valid_trials": c["valid_trials"] if c else None,
                    "wilson_95": c["wilson_95"] if c else None,
                    "delta_vs_first": delta,
                }
            )
        rows.append({"name": name, "label": condition_label(name), "cells": cells})
    overall = [
        {
            "rate": r["failure_rate"],
            "failures": r["failures"],
            "valid_trials": r["valid_trials"],
            "wilson_95": r["wilson_95"],
            "delta_vs_first": (
                round(r["failure_rate"] - runs[0]["failure_rate"], 4)
                if i > 0 and r["failure_rate"] is not None and runs[0]["failure_rate"] is not None
                else None
            ),
        }
        for i, r in enumerate(runs)
    ]
    story = None
    keys = {k: i for i, r in enumerate(runs) if (k := _ra_key(r))}
    if "ra1" in keys and "ra1b" in keys:
        a, b = runs[keys["ra1"]], runs[keys["ra1b"]]
        story = {
            "kind": "ra1_to_ra1b",
            "from_index": keys["ra1"],
            "to_index": keys["ra1b"],
            "from_rate": a["failure_rate"],
            "to_rate": b["failure_rate"],
            "from_failures": a["failures"],
            "from_trials": a["valid_trials"],
            "to_failures": b["failures"],
            "to_trials": b["valid_trials"],
            "from_false_incomplete": (a["claims"] or {}).get("false_incomplete_claim"),
        }
    return {"rows": rows, "overall": overall, "story": story}


def build_dashboard_data(paths: list[Path]) -> dict[str, Any]:
    runs = [load_evidence(p) for p in paths]
    labels = [r["label"] for r in runs]
    for r in runs:
        if labels.count(r["label"]) > 1:
            r["label"] = f"{r['label']} ({r['source']})"
    return {
        "runs": runs,
        "comparison": build_comparison(runs) if len(runs) > 1 else None,
        "claim_text": CLAIM_TEXT,
    }


def embed_json(data: Any) -> str:
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_html(data: dict[str, Any]) -> str:
    from crashlab.view_template import HTML_TEMPLATE

    return HTML_TEMPLATE.replace("__CRASHLAB_DATA__", embed_json(data))


def write_dashboard(paths: list[Path], output: Path) -> dict[str, Any]:
    data = build_dashboard_data(paths)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_html(data), encoding="utf-8")
    return data
