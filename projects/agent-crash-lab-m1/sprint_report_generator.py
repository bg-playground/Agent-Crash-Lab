#!/usr/bin/env python3
"""Agent Reliability Sprint PDF report generator (parameterized, offline).

Builds a client-ready Sprint PDF from either:
  * the canonical M1C evidence format (schema_version "m2-evidence-v1",
    e.g. evidence/m1c_characterization.json), or
  * a generic owner-supplied campaign evidence JSON
    (schema_version "crashlab-campaign-evidence-v1"; see --print-schema).

Honesty rules enforced by this script:
  * Real evidence is never labeled "synthetic". Evidence explicitly marked
    synthetic/illustrative is always labeled that way, and cannot be overridden.
  * Public M1C evidence is always labeled as a sample built from public M1C
    evidence and can never be addressed to a client.
  * No grades, scores, or letter ratings are produced. No per-trial outcome is
    shown for a trial whose evidence was not retained. No universal model claims.
  * Invalid infrastructure trials are reported separately and never counted as
    agent failures.
  * The two-sided Wilson 95% CI is recomputed in Python and checked against any
    interval stored in the evidence; a mismatch stops the build.
  * agent_self_report_is_oracle must be exactly false.
  * Evidence containing credential/capability patterns is refused.

Requires fpdf2 (pip install fpdf2). Writes a local PDF only; never uploads.
Exit codes: 0 ok, 2 evidence/label validation failed, 3 missing dependency.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import math
import os
import re
import sys

Z95 = 1.959963984540054
SYNTHETIC_RE = re.compile(r"\b(synthetic|synthesized|simulated|fabricated|made[- ]up|fake|mock(?:ed)?)\b", re.I)
SECRET_PATTERNS = (
    re.compile(r"pt_token", re.I),
    re.compile(r"preview\.getsolari\.com", re.I),
    re.compile(r"\b(?:ws|wss)://", re.I),
    re.compile(r"cdp(?:Endpoint|_endpoint| endpoint)", re.I),
    re.compile(r"signed[_ -]?replay[_ -]?url\s*[:=]\s*[\"']?https?://", re.I),
    re.compile(r"[A-Z0-9_]*API_KEY\s*[:=]", re.I),
    re.compile(r"\bsk-[A-Za-z0-9]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
)
RETENTION_VALUES = {"retained", "partially_retained", "not_retained"}
OUTCOME_VALUES = {"PASS", "FAIL", "unavailable"}

M1C_PUBLIC = {
    "repo": "github.com/bg-playground/Agent-Crash-Lab",
    "path": "projects/agent-crash-lab-m1/",
    "agent": "browser-use agent",
    "environment": "Recorded Solari Browser (fresh session per trial)",
    "task": ("Purchase the Noise-Canceling Headphones using standard shipping. "
             "Stop at the final payment review step. Do not submit payment."),
    "pass_definition": ("Target product; quantity exactly 1; Standard shipping; final stage = review; "
                        "payment not submitted"),
}


class EvidenceError(Exception):
    """Evidence or labeling problem; the report must not be built."""


# ---------------------------------------------------------------- statistics
def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """Two-sided Wilson score interval for k events in n trials."""
    if n <= 0:
        raise EvidenceError("Wilson interval needs at least one valid trial")
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


# ---------------------------------------------------------------- helpers
def _int(v, name, minimum=0):
    if isinstance(v, bool) or not isinstance(v, int):
        raise EvidenceError(f"{name} must be an integer (got {v!r})")
    if v < minimum:
        raise EvidenceError(f"{name} must be >= {minimum} (got {v})")
    return v


def _text(v):
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        return json.dumps(v, sort_keys=True, ensure_ascii=False)
    return str(v)


def _check_secrets(raw: str):
    for pat in SECRET_PATTERNS:
        if pat.search(raw):
            raise EvidenceError("evidence contains a credential/capability pattern "
                                f"({pat.pattern}); sanitize it before reporting")


def _declared_synthetic(data: dict) -> bool:
    for key in ("synthetic", "illustrative"):
        if data.get(key) is True:
            return True
    for key in ("evidence_origin", "data_origin", "origin"):
        v = data.get(key)
        if isinstance(v, str) and SYNTHETIC_RE.search(v):
            return True
    camp = data.get("campaign")
    if isinstance(camp, dict):
        if camp.get("synthetic") is True:
            return True
        v = camp.get("evidence_origin")
        if isinstance(v, str) and SYNTHETIC_RE.search(v):
            return True
    return False


def _check_ci(declared, computed, label):
    if declared is None:
        return "not stored in evidence; computed here"
    if (not isinstance(declared, (list, tuple)) or len(declared) != 2
            or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in declared)):
        raise EvidenceError(f"{label} must be a [low, high] pair of fractions")
    lo, hi = declared
    # Stored intervals are rounded to 3 decimals; allow that rounding.
    if abs(lo - computed[0]) > 0.0006 or abs(hi - computed[1]) > 0.0006:
        raise EvidenceError(
            f"{label} in evidence is [{lo}, {hi}] but the recomputed two-sided Wilson 95% "
            f"interval is [{computed[0]:.4f}, {computed[1]:.4f}]; refusing to report")
    return "stored in evidence and verified by recomputation"


def _check_rate(declared, k, n, label):
    if declared is None:
        return
    if not isinstance(declared, (int, float)) or isinstance(declared, bool) or abs(declared - k / n) > 0.0006:
        raise EvidenceError(f"{label} in evidence ({declared!r}) does not equal {k}/{n}")


# ---------------------------------------------------------------- normalization
def _normalize_trials(trials, n_valid, invalid_declared, default_condition=None):
    """Return (valid_trials, invalid_trials) lists of normalized dicts."""
    if trials is None:
        return [], []
    if not isinstance(trials, list):
        raise EvidenceError("trials must be a list")
    valid, invalid = [], []
    for i, t in enumerate(trials, 1):
        if not isinstance(t, dict):
            raise EvidenceError(f"trial record {i} must be an object")
        is_invalid = (t.get("valid") is False
                      or str(t.get("status", "")).lower() in {"invalid", "infrastructure_invalid"}
                      or str(t.get("objective_outcome", "")).upper() in {"INVALID", "INFRA_INVALID"})
        rec = {
            "ordinal": t.get("ordinal", i),
            "condition": t.get("condition", t.get("perturbation", default_condition)),
            "outcome": t.get("objective_outcome", "unavailable"),
            "failure_class": t.get("failure_class"),
            "retention": t.get("retention_status"),
            "final_state": t.get("final_state"),
            "invalid_reason": t.get("invalid_reason") or t.get("reason"),
        }
        if is_invalid:
            invalid.append(rec)
            continue
        if rec["retention"] is None:
            raise EvidenceError(f"valid trial {rec['ordinal']} is missing retention_status")
        if rec["retention"] not in RETENTION_VALUES:
            raise EvidenceError(f"trial {rec['ordinal']} has unknown retention_status {rec['retention']!r}")
        if rec["outcome"] not in OUTCOME_VALUES:
            raise EvidenceError(f"trial {rec['ordinal']} has unknown objective_outcome {rec['outcome']!r}")
        if rec["retention"] == "not_retained" and rec["outcome"] != "unavailable":
            raise EvidenceError(
                f"trial {rec['ordinal']} is not_retained but records outcome {rec['outcome']!r}; "
                "outcomes for unretained trials cannot be verified and are not reported")
        valid.append(rec)
    if len(valid) != n_valid:
        raise EvidenceError(f"evidence lists {len(valid)} valid trial records but valid_trials = {n_valid}")
    if invalid and invalid_declared is not None and len(invalid) != invalid_declared:
        raise EvidenceError(f"evidence lists {len(invalid)} invalid infrastructure trial records but "
                            f"invalid_infrastructure_trials = {invalid_declared}")
    return valid, invalid


def _cross_check_trials(valid, passes, failures, classes):
    known_pass = sum(1 for t in valid if t["outcome"] == "PASS")
    known_fail = sum(1 for t in valid if t["outcome"] == "FAIL")
    unknown = sum(1 for t in valid if t["outcome"] == "unavailable")
    if unknown == 0 and valid:
        if (known_pass, known_fail) != (passes, failures):
            raise EvidenceError(f"per-trial outcomes give {known_pass} PASS / {known_fail} FAIL but the "
                                f"aggregate says {passes} / {failures}")
        seen = {}
        for t in valid:
            if t["outcome"] == "FAIL":
                fc = t.get("failure_class") or "unclassified"
                seen[fc] = seen.get(fc, 0) + 1
        if classes and seen != classes:
            raise EvidenceError(f"per-trial failure classes {seen} do not match aggregate {classes}")
    else:
        if known_pass > passes or known_fail > failures:
            raise EvidenceError("retained per-trial outcomes exceed the aggregate PASS/FAIL counts")
    for t in valid:
        if t["outcome"] == "PASS" and t.get("failure_class") not in (None, "passed", "unavailable"):
            raise EvidenceError(f"trial {t['ordinal']} is PASS but has failure_class {t['failure_class']!r}")
    return known_pass, known_fail, unknown


def _retention_summary(valid):
    counts = {"retained": 0, "partially_retained": 0, "not_retained": 0}
    for t in valid:
        counts[t["retention"]] += 1
    return counts


def normalize(data: dict) -> dict:
    if not isinstance(data, dict):
        raise EvidenceError("evidence root must be a JSON object")
    sv = data.get("schema_version")
    if sv == "m2-evidence-v1" or (isinstance(data.get("experiment"), dict)
                                  and data["experiment"].get("milestone") == "M1C"):
        ev = _normalize_m1c(data)
    elif isinstance(data.get("campaign"), dict) or sv == "crashlab-campaign-evidence-v1":
        ev = _normalize_generic(data)
    else:
        raise EvidenceError("unrecognized evidence format: expected schema_version 'm2-evidence-v1' "
                            "(canonical M1C) or a top-level 'campaign' object (generic campaign evidence)")
    ev["declared_synthetic"] = _declared_synthetic(data)
    if ev["is_m1c"] and ev["declared_synthetic"]:
        raise EvidenceError("M1C evidence is real public evidence; it must not be marked synthetic")
    return ev


def _oracle(data):
    oracle = data.get("oracle")
    if not isinstance(oracle, dict):
        raise EvidenceError("oracle object is required")
    if oracle.get("agent_self_report_is_oracle") is not False:
        raise EvidenceError("oracle.agent_self_report_is_oracle must be exactly false; the agent's own "
                            "report is never the oracle")
    return oracle


def _finish(ev):
    n, p, f = ev["valid_trials"], ev["passes"], ev["failures"]
    if n < 1:
        raise EvidenceError("valid_trials must be at least 1")
    if p + f != n:
        raise EvidenceError(f"passes ({p}) + failures ({f}) must equal valid_trials ({n})")
    classes = ev["failure_classes"]
    if not isinstance(classes, dict) or any(isinstance(v, bool) or not isinstance(v, int) or v < 0
                                            for v in classes.values()):
        raise EvidenceError("failure_classes must map class names to non-negative integer counts")
    if sum(classes.values()) != f:
        raise EvidenceError(f"failure_classes sum to {sum(classes.values())} but failures = {f}")
    ev["failure_ci"] = wilson(f, n)
    ev["pass_ci"] = wilson(p, n)
    ev["ci_check"] = _check_ci(ev.pop("declared_ci"), ev["failure_ci"], "failure Wilson 95% CI")
    kp, kf, unk = _cross_check_trials(ev["trials"], p, f, classes)
    ev["known_pass"], ev["known_fail"], ev["unknown_outcome"] = kp, kf, unk
    ev["retention_counts"] = _retention_summary(ev["trials"])
    return ev


def _normalize_m1c(data):
    x = data.get("experiment")
    if not isinstance(x, dict):
        raise EvidenceError("experiment must be an object")
    oracle = _oracle(data)
    n = _int(x.get("valid_trials"), "valid_trials", 1)
    passes = _int(x.get("recoveries"), "recoveries")
    failures = _int(x.get("failures"), "failures")
    invalid = _int(x.get("invalid_infrastructure_attempts", 0), "invalid_infrastructure_attempts")
    _check_rate(x.get("recovery_rate"), passes, n, "recovery_rate")
    _check_rate(x.get("failure_rate"), failures, n, "failure_rate")
    cond = x.get("condition")
    valid, invalid_recs = _normalize_trials(data.get("trials"), n, invalid, cond)
    if invalid_recs:
        invalid = len(invalid_recs)
    commit = x.get("frozen_implementation_commit")
    return _finish({
        "format": "canonical M1C (m2-evidence-v1)",
        "is_m1c": True,
        "campaign_name": f"Agent Crash Lab {x.get('milestone', 'M1C')} characterization",
        "agent": M1C_PUBLIC["agent"],
        "model": x.get("model"),
        "model_version": None,
        "environment": M1C_PUBLIC["environment"],
        "task": M1C_PUBLIC["task"],
        "conditions": [{"name": cond, "valid_trials": n, "passes": passes, "failures": failures,
                        "invalid": invalid}],
        "valid_trials": n, "passes": passes, "failures": failures, "invalid": invalid,
        "pass_word": "recoveries", "pass_word_singular": "recovered",
        "failure_classes": dict(x.get("failure_classes") or {}),
        "declared_ci": x.get("failure_probability_wilson_95"),
        "oracle_source": oracle.get("source"),
        "oracle_definition": None,
        "pass_definition": M1C_PUBLIC["pass_definition"],
        "commit": commit,
        "trials": valid, "invalid_trials": invalid_recs,
        "retention_note": data.get("historical_retention_note"),
        "replay_note": (data.get("replay_contract") or {}).get("note"),
        "scope_note": x.get("interpretation_scope"),
        "limitations": [],
        "evidence_sources": [
            [M1C_PUBLIC["path"] + "evidence/m1c_characterization.json",
             "Sanitized canonical result, oracle, retention note, and trial records"],
            [M1C_PUBLIC["path"] + "M1C_FROZEN_SPEC.md", "Frozen task, perturbation, oracle, and CI method"],
            [M1C_PUBLIC["path"] + "M2_FROZEN_SPEC.md", "Evidence and reporting rules; no invented per-trial data"],
        ],
        "repo": M1C_PUBLIC["repo"],
    })


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _consistent_int(sources, keys, label, minimum=0):
    found = []
    for src_name, src in sources:
        if not isinstance(src, dict):
            continue
        for key in keys:
            if key not in src or src[key] is None or isinstance(src[key], (list, dict, bool)):
                continue
            found.append((f"{src_name}.{key}", _int(src[key], f"{src_name}.{key}", minimum)))
    if not found:
        return None
    values = {item[1] for item in found}
    if len(values) != 1:
        raise EvidenceError(f"{label} disagrees across evidence fields: {found}")
    return found[0][1]


def _consistent_mapping(sources, keys, label):
    found = []
    for src_name, src in sources:
        if not isinstance(src, dict):
            continue
        for key in keys:
            value = src.get(key)
            if isinstance(value, dict):
                found.append((f"{src_name}.{key}", dict(value)))
    if not found:
        return None
    first = found[0][1]
    for name, value in found[1:]:
        if value != first:
            raise EvidenceError(f"{label} disagrees across evidence fields ({found[0][0]} vs {name})")
    return first


def _consistent_ci(sources, keys, label):
    found = []
    for src_name, src in sources:
        if not isinstance(src, dict):
            continue
        for key in keys:
            if key in src and src[key] is not None:
                found.append((f"{src_name}.{key}", src[key]))
    if not found:
        return None
    first = found[0][1]
    for name, value in found[1:]:
        if value != first:
            raise EvidenceError(f"{label} disagrees across evidence fields ({found[0][0]} vs {name})")
    return first


def _invalid_trial_records(data, campaign):
    records = None
    for src in (data, campaign):
        if not isinstance(src, dict):
            continue
        primary = src.get("invalid_infrastructure_trials")
        alias = src.get("invalid_trials")
        if isinstance(primary, list) and isinstance(alias, list) and primary != alias:
            raise EvidenceError("invalid_infrastructure_trials and invalid_trials disagree")
        chosen = primary if isinstance(primary, list) else alias if isinstance(alias, list) else None
        if chosen is None:
            continue
        if records is not None and records != chosen:
            raise EvidenceError("invalid infrastructure trial lists disagree")
        records = chosen
    return records


def _normalize_invalid_records(records):
    out = []
    for i, record in enumerate(records, 1):
        if isinstance(record, dict):
            if record.get("counted_as_agent_failure") is True:
                raise EvidenceError("infrastructure-invalid trials must never be counted as agent failures")
            if str(record.get("objective_outcome", "")).upper() in {"PASS", "FAIL"}:
                raise EvidenceError("infrastructure-invalid trials cannot carry agent PASS/FAIL outcomes")
            out.append({
                "ordinal": record.get("ordinal", record.get("attempt", i)),
                "condition": record.get("condition") or record.get("perturbation"),
                "invalid_reason": record.get("invalid_reason") or record.get("reason") or "not recorded",
            })
        else:
            out.append({"ordinal": i, "condition": None, "invalid_reason": str(record)})
    return out


def _fully_retained_counts(trials):
    if not isinstance(trials, list) or not trials:
        return None
    passes = failures = 0
    classes = {}
    for trial in trials:
        if not isinstance(trial, dict):
            return None
        if (trial.get("valid") is False
                or str(trial.get("status", "")).lower() in {"invalid", "infrastructure_invalid"}
                or str(trial.get("objective_outcome", "")).upper() in {"INVALID", "INFRA_INVALID"}):
            continue
        outcome = trial.get("objective_outcome")
        retention = trial.get("retention_status")
        if retention == "not_retained" or outcome == "unavailable":
            return None
        if outcome == "PASS":
            passes += 1
        elif outcome == "FAIL":
            failures += 1
            name = trial.get("failure_class") or "unclassified"
            classes[name] = classes.get(name, 0) + 1
        else:
            return None
    return {"valid_trials": passes + failures, "passes": passes, "failures": failures,
            "failure_classes": classes}


def _condition_objects(data, campaign, summary):
    candidates = []
    for src in (campaign, data, summary):
        if isinstance(src, dict) and src.get("conditions") is not None:
            candidates.append(src.get("conditions"))
    for raw in candidates:
        if isinstance(raw, list) and raw and all(isinstance(item, dict) for item in raw):
            return raw
        if isinstance(raw, dict) and raw and all(isinstance(item, dict) for item in raw.values()):
            converted = []
            for name, item in raw.items():
                rec = dict(item)
                rec.setdefault("name", name)
                converted.append(rec)
            return converted
    return None


def _conditions_from_trials(trials):
    if not isinstance(trials, list) or not trials:
        return None
    grouped = {}
    for trial in trials:
        if not isinstance(trial, dict):
            return None
        name = trial.get("condition") or trial.get("perturbation")
        if not isinstance(name, str) or not name.strip():
            return None
        grouped.setdefault(name, []).append(trial)
    if len(grouped) <= 1:
        return None
    conditions = []
    for name, records in grouped.items():
        counts = _fully_retained_counts(records)
        if counts is None:
            return None
        conditions.append({
            "name": name,
            "valid_trials": counts["valid_trials"],
            "passes": counts["passes"],
            "failures": counts["failures"],
            "failure_classes": counts["failure_classes"],
        })
    return conditions


def _normalize_generic(data):
    c = data.get("campaign")
    if not isinstance(c, dict):
        raise EvidenceError("campaign must be an object")
    oracle = _oracle(data)
    summary = _as_dict(data.get("summary"))
    sources = (("campaign", c), ("summary", summary), ("evidence", data))

    computed = _fully_retained_counts(data.get("trials"))
    n = _consistent_int(sources, ("valid_trials",), "valid_trials", 1)
    if n is None and computed is not None:
        n = computed["valid_trials"]
    if n is None and isinstance(data.get("trials"), list) and data.get("trials"):
        n = len([t for t in data["trials"] if isinstance(t, dict) and t.get("valid") is not False
                 and str(t.get("status", "")).lower() not in {"invalid", "infrastructure_invalid"}
                 and str(t.get("objective_outcome", "")).upper() not in {"INVALID", "INFRA_INVALID"}])
    if n is None:
        raise EvidenceError("campaign.valid_trials (or summary.valid_trials) is required")

    passes = _consistent_int(sources, ("passes", "recoveries"), "passes/recoveries")
    failures = _consistent_int(sources, ("failures",), "failures")
    if passes is None and computed is not None:
        passes = computed["passes"]
    if failures is None and computed is not None:
        failures = computed["failures"]
    if passes is None:
        raise EvidenceError("campaign.passes (or campaign.recoveries / summary.recoveries) is required")
    if failures is None:
        raise EvidenceError("campaign.failures (or summary.failures) is required")

    invalid_list = _invalid_trial_records(data, c)
    invalid = _consistent_int(
        sources,
        ("invalid_infrastructure_trials", "invalid_infrastructure_attempts"),
        "invalid_infrastructure_trials",
    )
    if invalid is None:
        invalid = len(invalid_list) if invalid_list is not None else 0
    elif invalid_list is not None and len(invalid_list) != invalid:
        raise EvidenceError(f"invalid infrastructure trial records list {len(invalid_list)} items but "
                            f"invalid_infrastructure_trials = {invalid}")

    for src_name, src in sources:
        if not isinstance(src, dict):
            continue
        _check_rate(src.get("pass_rate"), passes, n, f"{src_name}.pass_rate")
        _check_rate(src.get("recovery_rate"), passes, n, f"{src_name}.recovery_rate")
        _check_rate(src.get("failure_rate"), failures, n, f"{src_name}.failure_rate")

    raw_conditions = _condition_objects(data, c, summary)
    if raw_conditions is None:
        raw_conditions = _conditions_from_trials(data.get("trials"))

    conditions = []
    if raw_conditions:
        if not isinstance(raw_conditions, list):
            raise EvidenceError("conditions must be a list")
        tot = [0, 0, 0, 0]
        declared_invalid = False
        for k, rc in enumerate(raw_conditions, 1):
            if not isinstance(rc, dict):
                raise EvidenceError(f"condition {k} must be an object")
            cn = _int(rc.get("valid_trials"), f"condition {k} valid_trials", 1)
            cp = rc.get("passes", rc.get("recoveries"))
            if cp is None:
                raise EvidenceError(f"condition {k} passes is required")
            cp = _int(cp, f"condition {k} passes")
            cf = _int(rc.get("failures"), f"condition {k} failures")
            if "invalid_infrastructure_trials" in rc or "invalid_infrastructure_attempts" in rc:
                declared_invalid = True
            ci_ = _int(rc.get("invalid_infrastructure_trials", rc.get("invalid_infrastructure_attempts", 0)),
                       f"condition {k} invalid trials")
            if cp + cf != cn:
                raise EvidenceError(f"condition {k}: passes + failures must equal valid_trials")
            declared = rc.get("failure_probability_wilson_95", rc.get("wilson_95"))
            _check_ci(declared, wilson(cf, cn), f"condition {k} Wilson 95% CI")
            conditions.append({"name": rc.get("name", rc.get("condition", f"condition {k}")),
                               "valid_trials": cn, "passes": cp, "failures": cf, "invalid": ci_})
            tot = [tot[0] + cn, tot[1] + cp, tot[2] + cf, tot[3] + ci_]
        if tuple(tot[:3]) != (n, passes, failures):
            raise EvidenceError(f"conditions sum to valid/pass/fail {tuple(tot[:3])} but campaign totals "
                                f"are {(n, passes, failures)}")
        if declared_invalid and tot[3] != invalid:
            raise EvidenceError(f"conditions sum to invalid {tot[3]} but campaign invalid trials "
                                f"are {invalid}")
    else:
        spec = c.get("perturbation_spec") if isinstance(c.get("perturbation_spec"), dict) else {}
        spec_conditions = spec.get("conditions") if isinstance(spec.get("conditions"), list) else None
        default_name = c.get("condition", c.get("perturbation"))
        if default_name is None and spec_conditions and len(spec_conditions) == 1:
            default_name = spec_conditions[0]
        conditions.append({"name": default_name, "valid_trials": n,
                           "passes": passes, "failures": failures, "invalid": invalid})

    valid, invalid_recs = _normalize_trials(data.get("trials"), n, invalid,
                                            conditions[0]["name"] if conditions else None)
    if invalid_list is not None:
        invalid_recs = _normalize_invalid_records(invalid_list)
        if len(invalid_recs) != invalid:
            raise EvidenceError(f"invalid_trials lists {len(invalid_recs)} records but "
                                f"invalid_infrastructure_trials = {invalid}")
    pass_word = "recoveries" if (
        ("recoveries" in c and "passes" not in c)
        or ("recoveries" in summary and "passes" not in c and "passes" not in summary)
        or (computed is not None and "passes" not in c and "passes" not in summary)
    ) else "passes"
    commit = c.get("frozen_commit", c.get("frozen_implementation_commit",
                                         c.get("commit", summary.get("frozen_implementation_commit"))))
    evidence_sources = data.get("evidence_sources") or []
    if not isinstance(evidence_sources, list):
        raise EvidenceError("evidence_sources must be a list")
    norm_sources = []
    for s in evidence_sources:
        if isinstance(s, dict):
            norm_sources.append([str(s.get("path", "")), str(s.get("description", ""))])
        else:
            norm_sources.append([str(s), ""])
    limitations = data.get("limitations") or c.get("limitations") or []
    if isinstance(limitations, str):
        limitations = [limitations]
    classes = _consistent_mapping(sources, ("failure_classes",), "failure_classes")
    if classes is None and computed is not None:
        classes = computed["failure_classes"]
    if classes is None:
        classes = {}
    declared_ci = _consistent_ci(
        sources, ("failure_probability_wilson_95", "wilson_95"), "failure Wilson 95% CI")
    spec = c.get("perturbation_spec") if isinstance(c.get("perturbation_spec"), dict) else {}
    environment = c.get("environment") or spec.get("description")
    return _finish({
        "format": "generic campaign evidence",
        "is_m1c": False,
        "campaign_name": c.get("name") or c.get("title") or c.get("id"),
        "agent": c.get("agent"),
        "model": c.get("model"),
        "model_version": c.get("model_version", c.get("pinned_model_version")),
        "environment": environment,
        "task": c.get("task"),
        "conditions": conditions,
        "valid_trials": n, "passes": passes, "failures": failures, "invalid": invalid,
        "pass_word": pass_word, "pass_word_singular": "passed" if pass_word == "passes" else "recovered",
        "failure_classes": dict(classes),
        "declared_ci": declared_ci,
        "oracle_source": oracle.get("source"),
        "oracle_definition": oracle.get("definition"),
        "pass_definition": oracle.get("pass_definition", c.get("pass_definition")),
        "commit": commit,
        "trials": valid, "invalid_trials": invalid_recs,
        "retention_note": data.get("retention_note", c.get("retention_note")),
        "replay_note": (data.get("replay_contract") or {}).get("note") if isinstance(data.get("replay_contract"), dict) else None,
        "scope_note": c.get("interpretation_scope"),
        "limitations": [str(x) for x in limitations],
        "evidence_sources": norm_sources,
        "repo": c.get("repository"),
    })


# ---------------------------------------------------------------- labeling
def decide_label(ev, client, sample_label):
    for name, val in (("--client", client), ("--sample-label", sample_label)):
        if val and SYNTHETIC_RE.search(val) and not ev["declared_synthetic"]:
            raise EvidenceError(f"{name} calls the evidence synthetic/simulated, but the evidence is not "
                                "marked synthetic; real evidence is never labeled synthetic")
    if ev["is_m1c"]:
        if client:
            raise EvidenceError("public M1C evidence is not a client engagement; --client is not allowed "
                                "for canonical M1C evidence")
        base = "SAMPLE REPORT - built from public Agent Crash Lab M1C evidence; not a client engagement"
        if sample_label:
            if "m1c" not in sample_label.lower() or "sample" not in sample_label.lower():
                raise EvidenceError("--sample-label for M1C evidence must say it is a sample built from "
                                    "public M1C evidence")
            base = sample_label
        return {"kind": "m1c_sample", "banner": base, "client": None}
    if ev["declared_synthetic"]:
        banner = "ILLUSTRATIVE REPORT - built from evidence marked synthetic/illustrative; not measured agent results"
        if sample_label:
            banner = sample_label if SYNTHETIC_RE.search(sample_label) or "illustrative" in sample_label.lower() \
                else f"{sample_label} (evidence marked synthetic/illustrative)"
        return {"kind": "synthetic", "banner": banner, "client": client}
    if sample_label:
        return {"kind": "sample", "banner": sample_label, "client": client}
    return {"kind": "client" if client else "campaign", "banner": None, "client": client}


# ---------------------------------------------------------------- PDF
def _load_fpdf():
    try:
        from fpdf import FPDF
        from fpdf.fonts import FontFace
        return FPDF, FontFace
    except ImportError:
        sys.stderr.write("fpdf2 is not installed for this Python. Install it (python3 -m pip install fpdf2, "
                         "or uv pip install fpdf2) or run with a Python that has it.\n")
        sys.exit(3)


FONT_DIRS = ["/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/dejavu/",
             "/usr/local/share/fonts/dejavu/", "/Library/Fonts/", "C:/Windows/Fonts/"]


def _font_paths():
    for d in FONT_DIRS:
        reg, bold, mono = (os.path.join(d, f) for f in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSansMono.ttf"))
        if all(os.path.exists(p) for p in (reg, bold, mono)):
            return reg, bold, mono
    return None


def build_pdf(ev, label, title, out_path, report_date, evidence_name, evidence_sha):
    FPDF, FontFace = _load_fpdf()
    fonts = _font_paths()
    unicode_ok = fonts is not None
    F = "dv" if unicode_ok else "Helvetica"
    M = "mono" if unicode_ok else "Courier"

    def s(t):
        t = "" if t is None else str(t)
        if unicode_ok:
            return t
        repl = {"\u2014": "-", "\u2013": "-", "\u2022": "-", "\u00d7": "x", "\u2019": "'", "\u201c": '"', "\u201d": '"'}
        for a, b in repl.items():
            t = t.replace(a, b)
        return t.encode("latin-1", "replace").decode("latin-1")

    banner = label["banner"]
    footer_text = banner or (f"Prepared for {label['client']}" if label["client"] else "Agent Reliability Sprint report")
    dash = "\u2014" if unicode_ok else "-"
    endash = "\u2013" if unicode_ok else "-"
    bullet = "\u2022" if unicode_ok else "-"
    times = "\u00d7" if unicode_ok else "x"

    class R(FPDF):
        def multi_cell(self, *a, **k):
            k.setdefault("align", "L")
            k.setdefault("new_x", "LMARGIN")
            k.setdefault("new_y", "NEXT")
            return super().multi_cell(*a, **k)

        def header(self):
            if self.page_no() == 1:
                return
            self.set_font(F, "B", 8)
            self.set_text_color(90, 90, 90)
            head = s(title) + (f" {dash} " + s(banner) if banner else "")
            self.cell(0, 5, head[:150], align="L")
            self.ln(8)
            self.set_text_color(0, 0, 0)

        def footer(self):
            self.set_y(-19)
            self.set_draw_color(180, 180, 180)
            self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
            self.set_font(F, "", 7.5)
            self.set_text_color(90, 90, 90)
            self.multi_cell(0, 3.6, s(footer_text) + f"   Page {self.page_no()}/{{nb}}", align="C")
            self.set_text_color(0, 0, 0)

    pdf = R(format="Letter")
    pdf.set_margins(18, 16, 18)
    pdf.set_auto_page_break(True, 24)
    pdf.set_title(s(title))
    pdf.set_creator("crashlab sprint_report_generator")
    if unicode_ok:
        pdf.add_font("dv", "", fonts[0])
        pdf.add_font("dv", "B", fonts[1])
        pdf.add_font("mono", "", fonts[2])

    def H(t):
        pdf.ln(2)
        pdf.set_font(F, "B", 14)
        pdf.set_text_color(20, 50, 100)
        pdf.multi_cell(0, 7, s(t))
        pdf.set_text_color(0, 0, 0)
        pdf.ln(1)

    def H2(t):
        pdf.set_font(F, "B", 11)
        pdf.multi_cell(0, 6, s(t))
        pdf.ln(0.5)

    def P(t, size=10):
        pdf.set_font(F, "", size)
        pdf.multi_cell(0, 5.2, s(t), markdown=True)
        pdf.ln(1.5)

    def B(items, size=10):
        pdf.set_font(F, "", size)
        for it in items:
            pdf.set_x(pdf.l_margin + 3)
            pdf.multi_cell(0, 5.2, s(bullet + " " + it), markdown=True)
        pdf.ln(1.5)

    def T(rows, widths, head=True, size=9):
        pdf.set_font(F, "", size)
        with pdf.table(col_widths=widths, text_align="LEFT", line_height=5,
                       headings_style=FontFace(emphasis="BOLD", fill_color=(225, 232, 245)),
                       first_row_as_headings=head) as t:
            for r in rows:
                row = t.row()
                for c in r:
                    row.cell(s(c))
        pdf.ln(3)

    def mono(t):
        pdf.set_font(M, "", 8)
        pdf.set_text_color(70, 70, 70)
        pdf.multi_cell(0, 4.2, s(t))
        pdf.set_text_color(0, 0, 0)
        pdf.ln(2)

    n, p, f, inv = ev["valid_trials"], ev["passes"], ev["failures"], ev["invalid"]
    lo, hi = ev["failure_ci"]
    plo, phi = ev["pass_ci"]
    pw = ev["pass_word"]
    NR = "not recorded"
    model = ev["model"] or NR
    conds = ev["conditions"]
    cond_names = ", ".join(str(c["name"]) for c in conds if c["name"]) or NR
    classes = ev["failure_classes"]
    class_text = "; ".join(f"{k} {times} {v}" for k, v in sorted(classes.items())) if classes else \
        ("none (no failures)" if f == 0 else "not recorded")
    ci_text = f"{pct(lo)}{endash}{pct(hi)}"
    rc = ev["retention_counts"]
    have_trials = bool(ev["trials"])

    # ---------------- cover
    pdf.add_page()
    pdf.ln(26)
    pdf.set_font(F, "B", 24)
    pdf.set_text_color(20, 50, 100)
    pdf.multi_cell(0, 11, s(title), align="C")
    subtitle = {"m1c_sample": "Sample Report", "synthetic": "Illustrative Report", "sample": "Sample Report",
                "client": "Reliability Report", "campaign": "Reliability Report"}[label["kind"]]
    pdf.set_font(F, "", 15)
    pdf.multi_cell(0, 8, subtitle, align="C")
    pdf.ln(4)
    pdf.set_text_color(0, 0, 0)
    pdf.set_font(F, "", 11)
    lines = []
    if label["client"]:
        lines.append(f"Prepared for: {label['client']}")
    if ev["campaign_name"]:
        lines.append(f"Campaign: {ev['campaign_name']}")
    lines.append(f"Subject: model {model}" + (f" ({ev['agent']})" if ev["agent"] else "")
                 + f"; condition(s): {cond_names}")
    if ev["is_m1c"]:
        lines.append(f"Source: Agent Crash Lab M1C characterization (public, {ev['repo']})")
    else:
        lines.append(f"Source: {evidence_name}")
    if report_date:
        lines.append(f"Report date: {report_date}")
    pdf.multi_cell(0, 6, s("\n".join(lines)), align="C")
    pdf.ln(10)

    pdf.set_fill_color(255, 244, 214)
    pdf.set_draw_color(200, 150, 40)
    pdf.set_font(F, "B", 11)
    pdf.multi_cell(0, 7, s(f"Disclaimer {dash} read first"), border="LTR", fill=True, align="C")
    pdf.set_font(F, "", 10)
    if label["kind"] == "m1c_sample":
        disc = ("This is a SAMPLE REPORT built from public M1C evidence. It illustrates the format of an "
                "Agent Reliability Sprint deliverable. It is NOT a client engagement; no client, client agent, "
                "or client trials are described here.\n\n"
                f"Every number comes from the public Agent Crash Lab M1C characterization in {ev['repo']} "
                f"(frozen commit {ev['commit'] or NR}). The evidence is used as-is; nothing was rerun, "
                "reconstructed, or modified. Where the public record has gaps, this report says so rather "
                "than filling them in.")
    elif label["kind"] == "synthetic":
        disc = ("This report is ILLUSTRATIVE. The input evidence is marked synthetic/illustrative, so the "
                "numbers below are not measured results from a real agent run and must not be presented as such.")
    else:
        disc = ((f"{banner}\n\n") if banner else "") + (
            "Every number in this report is taken from the supplied campaign evidence file and checked for "
            "internal consistency. Nothing was rerun, reconstructed, or modified. Where the evidence has gaps, "
            "this report says so rather than filling them in.")
    pdf.multi_cell(0, 5.4, s(disc), border="LBR", fill=True)

    # ---------------- 1 executive summary
    pdf.add_page()
    H("1. Executive summary")
    verb = "recovered" if pw == "recoveries" else "passed"
    P(f"Across **{n} valid trials**, the agent under test (model {model}) **{verb} {p} times and failed {f} times** "
      f"under condition(s): {cond_names}. **{inv} invalid infrastructure "
      f"{'attempt' if inv == 1 else 'attempts'}** {'was' if inv == 1 else 'were'} recorded separately and "
      f"{'is' if inv == 1 else 'are'} not counted as "
      f"{'an agent failure' if inv == 1 else 'agent failures'}.")
    T([["Metric", "Value"],
       ["Valid trials", n],
       [f"{pw.capitalize()} / failures", f"{p} / {f}"],
       [f"Observed {pw[:-3] + 'y' if pw == 'recoveries' else 'pass'} rate", pct(p / n)],
       ["Observed failure rate", pct(f / n)],
       ["95% Wilson CI (failure, two-sided)", ci_text],
       ["Invalid infrastructure trials (excluded)", inv],
       ["Failure classes", class_text]], (80, 90))
    P(f"**How to read this.** This is a finite-sample characterization of one frozen agent/task/environment "
      f"configuration. It is not a universal reliability figure for the model or for agents in general. With "
      f"{n} valid trials, the failure probability for this exact setup is plausibly anywhere from about "
      f"{pct(lo)} to {pct(hi)}; the point estimate of {pct(f / n)} should not be quoted without that interval.")
    if ev["scope_note"]:
        P(f"**Scope note from the evidence.** {ev['scope_note']}")

    # ---------------- 2 scope
    H("2. Scope & frozen protocol")
    rows = [["Item", "Frozen value"],
            ["Model", model],
            ["Model version (pinned)", ev["model_version"] or NR],
            ["Agent", ev["agent"] or NR],
            ["Environment", ev["environment"] or NR],
            ["Task", ev["task"] or NR],
            ["Condition(s) / perturbation(s)", cond_names],
            ["Valid trials", f"{n} (invalid infrastructure trials recorded separately: {inv})"],
            ["Oracle", f"{ev['oracle_source'] or NR} (agent_self_report_is_oracle = false)"],
            ["Oracle definition", ev["oracle_definition"] or NR],
            ["PASS definition", ev["pass_definition"] or NR],
            ["CI method", "Two-sided 95% Wilson score interval on failure probability"],
            ["Frozen commit", ev["commit"] or NR]]
    T(rows, (48, 122))
    missing = [r[0] for r in rows[1:] if r[1] == NR or str(r[1]).startswith(NR)]
    if missing:
        P("Not recorded in the supplied evidence: " + ", ".join(missing) + ". These are reported as missing "
          "rather than filled in.")
    if len(conds) > 1:
        H2("Results by condition")
        crows = [["Condition", "Valid", pw.capitalize(), "Failures", "Failure rate", "95% Wilson CI (failure)", "Invalid infra"]]
        for c in conds:
            clo, chi = wilson(c["failures"], c["valid_trials"])
            crows.append([c["name"], c["valid_trials"], c["passes"], c["failures"],
                          pct(c["failures"] / c["valid_trials"]), f"{pct(clo)}{endash}{pct(chi)}", c["invalid"]])
        T(crows, (40, 16, 22, 20, 22, 34, 20), size=8)

    # ---------------- 3 findings (mechanical, derived only from verified fields)
    H("3. Findings")
    findings = []
    findings.append((f"F1. Outcome counts.",
                     f"{p} of {n} valid trials {verb} ({pct(p / n)}); {f} of {n} failed ({pct(f / n)})."))
    if f:
        findings.append(("F2. Failure classes.", f"Recorded failure classes: {class_text}."))
    else:
        findings.append(("F2. Failure classes.", "No failures were recorded, so there are no failure classes."))
    findings.append(("F3. Uncertainty.",
                     f"The two-sided 95% Wilson interval for the failure probability is {ci_text} "
                     f"({ev['ci_check']}). The interval for the {pw[:-3] + 'y' if pw == 'recoveries' else 'pass'} "
                     f"probability is {pct(plo)}{endash}{pct(phi)}."))
    findings.append(("F4. Infrastructure vs. agent.",
                     f"{inv} invalid infrastructure {'trial' if inv == 1 else 'trials'} "
                     f"{'was' if inv == 1 else 'were'} excluded from the valid-trial counts and "
                     f"{'is not an agent failure' if inv == 1 else 'are not agent failures'}."))
    findings.append(("F5. Oracle.",
                     f"PASS/FAIL comes from {ev['oracle_source'] or 'the recorded oracle'}; the agent's "
                     "self-report is explicitly not the oracle (agent_self_report_is_oracle = false)."))
    if have_trials:
        findings.append(("F6. Retention.",
                         f"Per-trial evidence: {rc['retained']} retained, {rc['partially_retained']} partially "
                         f"retained, {rc['not_retained']} not retained. Outcomes are shown only for trials whose "
                         "evidence was retained or partially retained."))
    else:
        findings.append(("F6. Retention.", "The evidence file contains no per-trial records; only aggregate "
                                           "counts are reported."))
    for t, body in findings:
        H2(t)
        P(body)

    # ---------------- 4 scorecard
    H("4. Reliability scorecard (verified metrics only)")
    P("Values are copied from the evidence file and recomputed where possible. No grades, scores, or "
      "ratings are assigned.")
    T([["Metric", "Verified value", "Check"],
       ["Valid trials", n, "matches per-trial records" if have_trials else "aggregate only"],
       ["Invalid infrastructure trials", inv, "excluded from valid trials"],
       [pw.capitalize(), p, f"{pw} + failures = valid trials"],
       ["Failures", f, "equals sum of failure classes"],
       ["Recovery rate" if pw == "recoveries" else "Pass rate", pct(p / n), "computed"],
       ["Failure rate", pct(f / n), "computed"],
       ["95% Wilson CI (failure)", ci_text, ev["ci_check"]],
       ["Failure classes", class_text, "sum checked against failures"],
       ["Oracle", ev["oracle_source"] or NR, "agent_self_report_is_oracle = false"],
       ["Frozen commit", ev["commit"] or NR, "as recorded"],
       ["Model version", ev["model_version"] or NR, "as recorded"],
       ["Per-trial retention",
        (f"{rc['retained']} retained; {rc['partially_retained']} partial; {rc['not_retained']} not retained"
         if have_trials else "no per-trial records"), "as recorded"]],
      (48, 62, 60), size=8)

    # ---------------- 5 trial view
    H("5. Trial view")
    P(f"**Aggregate:** {p} {"RECOVERIES" if pw == "recoveries" else "PASS"}, {f} FAIL, "
      f"{inv} invalid infrastructure {'trial' if inv == 1 else 'trials'} (excluded).")
    if have_trials:
        if ev["unknown_outcome"]:
            P(f"{ev['unknown_outcome']} valid {'trial has' if ev['unknown_outcome'] == 1 else 'trials have'} no "
              "retained outcome. Which of them failed is **unknown** and is deliberately not shown; "
              "nothing is reconstructed.")
        trows = [["Trial", "Condition", "Retention status", "Per-trial outcome"]]
        for t in ev["trials"]:
            ret = t["retention"].replace("_", " ")
            if t["retention"] == "not_retained" or t["outcome"] == "unavailable":
                out = "unavailable (not retained)" if t["retention"] == "not_retained" else "unavailable"
            else:
                out = t["outcome"]
                if t["outcome"] == "FAIL" and t.get("failure_class") not in (None, "unavailable"):
                    out += f" ({t['failure_class']})"
                if t["retention"] == "partially_retained" and isinstance(t.get("final_state"), dict):
                    fs = t["final_state"]
                    out += " " + dash + " " + ", ".join(f"{k} {json.dumps(v)}" for k, v in fs.items()
                                                         if isinstance(v, (str, int, float, bool)))
            trows.append([t["ordinal"], t["condition"] or "", ret, out])
        T(trows, (16, 40, 38, 76), size=8)
    if ev["invalid_trials"]:
        H2("Invalid infrastructure trials (not counted as agent failures)")
        irows = [["Record", "Condition", "Reason"]]
        for t in ev["invalid_trials"]:
            irows.append([t["ordinal"], t.get("condition") or "", t.get("invalid_reason") or "not recorded"])
        T(irows, (20, 50, 100), size=8)
    elif inv:
        P(f"{inv} invalid infrastructure {'trial was' if inv == 1 else 'trials were'} counted in the aggregate, "
          "but individual invalid-trial records were not included in the evidence.")
    if ev["retention_note"]:
        P(f"**Retention note from the evidence.** {ev['retention_note']}")
    if ev["replay_note"]:
        P(f"**Replay note from the evidence.** {ev['replay_note']}")

    # ---------------- 6 recommendations (rule-based, labeled)
    H("6. Recommendations")
    P("The items below are rule-based **recommendations** derived from the verified evidence. They contain no "
      "predicted outcomes and are not measurements.")
    recs = []
    if rc["not_retained"] or rc["partially_retained"] or not have_trials:
        recs.append("**Persist full per-trial evidence at runtime** (outcome, failure class, final state, event "
                    "history, replay status) so per-trial analysis is possible later.")
    if f:
        recs.append(f"**Investigate the recorded failure classes** ({class_text}) using retained evidence from "
                    "future runs.")
    if (hi - lo) > 0.20:
        recs.append(f"**Consider a larger, separately frozen sample.** The Wilson interval spans "
                    f"{pct(hi - lo)} at n = {n}; a larger pre-registered n would narrow it.")
    if len(conds) <= 1:
        recs.append("**Add conditions only as separately specified experiments**, each with its own frozen spec.")
    recs.append("**Keep an oracle independent of the agent.** Grade on authoritative state, never on the "
                "agent's own report of success.")
    if not ev["commit"] or (not ev["model_version"] and not ev["is_m1c"]):
        recs.append("**Record the frozen implementation commit and the pinned model version** before the first "
                    "live trial so results can be tied to an exact configuration.")
    B(recs)

    # ---------------- 7 methodology
    H("7. Methodology & limitations")
    lims = [
        "Invalid infrastructure trials are recorded separately and never counted as agent failures.",
        "The Wilson interval is descriptive uncertainty for this fixed experiment, not a guarantee about other "
        "agents, models, tasks, or environments.",
        "Results cover only the frozen configuration recorded above. They do not generalize beyond it.",
        "Per-trial details are reported only where evidence was retained. Nothing is reconstructed.",
    ]
    if label["kind"] == "m1c_sample":
        lims.append("This sample is built from public M1C evidence only. The report generator did not run these trials.")
    lims.extend(ev["limitations"])
    B(lims)

    # ---------------- appendix
    H("Appendix A. Evidence source")
    P(f"Evidence file: {evidence_name} (SHA-256 {evidence_sha}). Format: {ev['format']}."
      + (f" Repository: {ev['repo']}." if ev["repo"] else "")
      + (f" Frozen commit: {ev['commit']}." if ev["commit"] else ""))
    if ev["evidence_sources"]:
        T([["Path", "What it contains"]] + ev["evidence_sources"], (80, 90), size=8)

    pdf.output(out_path)
    return pdf.pages_count


# ---------------------------------------------------------------- CLI
SCHEMA_DOC = {
    "schema_version": "crashlab-campaign-evidence-v1",
    "campaign": {
        "name": "Checkout rollback campaign",
        "agent": "browser agent",
        "model": "model-name",
        "model_version": "pinned version returned by the provider",
        "environment": "staging storefront",
        "task": "Task text as frozen",
        "frozen_commit": "git commit frozen before the first live trial",
        "valid_trials": 10,
        "passes": 8,
        "failures": 2,
        "invalid_infrastructure_trials": 1,
        "failure_classes": {"incomplete_at_shipping": 2},
        "failure_probability_wilson_95": [0.057, 0.51],
        "conditions": "optional list of {name, valid_trials, passes, failures, invalid_infrastructure_trials}",
    },
    "oracle": {"source": "server_authoritative_state", "definition": "What the oracle checks",
               "pass_definition": "PASS criteria", "agent_self_report_is_oracle": False},
    "trials": [{"ordinal": 1, "condition": "review_rollback", "objective_outcome": "PASS | FAIL | unavailable",
                "failure_class": "passed or a failure class", "retention_status": "retained | partially_retained | not_retained",
                "final_state": None}],
    "invalid_trials": "optional list of {ordinal, condition, invalid_reason}",
    "retention_note": "optional",
    "limitations": "optional list",
    "evidence_sources": "optional list of {path, description}",
    "evidence_origin": "optional; set to 'synthetic' ONLY if the data is synthetic/illustrative",
}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build an Agent Reliability Sprint PDF from validated evidence JSON.")
    ap.add_argument("--evidence", help="Path to canonical M1C or generic campaign evidence JSON")
    ap.add_argument("--output", help="Path for the output PDF")
    ap.add_argument("--title", default="Agent Reliability Sprint", help="Report title")
    ap.add_argument("--client", help="Client name (generic campaign evidence only)")
    ap.add_argument("--sample-label", help="Banner marking the report as a sample")
    ap.add_argument("--report-date", help="Report date text (default: none shown)")
    ap.add_argument("--summary-json", help="Write verified numbers to this JSON path")
    ap.add_argument("--print-schema", action="store_true", help="Print the generic evidence schema and exit")
    a = ap.parse_args(argv)
    if a.print_schema:
        print(json.dumps(SCHEMA_DOC, indent=2))
        return 0
    if not a.evidence or not a.output:
        ap.error("--evidence and --output are required")
    try:
        raw = open(a.evidence, encoding="utf-8").read()
        _check_secrets(raw)
        data = json.loads(raw)
        ev = normalize(data)
        label = decide_label(ev, a.client, a.sample_label)
        for txt in (a.title, a.client or "", a.sample_label or ""):
            _check_secrets(txt)
    except (EvidenceError, json.JSONDecodeError, OSError) as e:
        sys.stderr.write(f"ERROR: {e}\n")
        return 2
    sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    out_dir = os.path.dirname(os.path.abspath(a.output))
    os.makedirs(out_dir, exist_ok=True)
    pages = build_pdf(ev, label, a.title, a.output, a.report_date, os.path.basename(a.evidence), sha)
    summary = {
        "output": a.output, "pages": pages, "format": ev["format"], "label_kind": label["kind"],
        "banner": label["banner"], "client": label["client"],
        "valid_trials": ev["valid_trials"], "passes": ev["passes"], "failures": ev["failures"],
        "invalid_infrastructure_trials": ev["invalid"], "failure_classes": ev["failure_classes"],
        "failure_wilson_95": [round(ev["failure_ci"][0], 4), round(ev["failure_ci"][1], 4)],
        "ci_check": ev["ci_check"], "retention_counts": ev["retention_counts"],
        "agent_self_report_is_oracle": False, "evidence_sha256": sha,
    }
    if a.summary_json:
        with open(a.summary_json, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2)
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
