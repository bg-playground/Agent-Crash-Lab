"""Generic campaign evidence schema and validator.

This module is stdlib-only. It validates owner-supplied campaign JSON
(`schema_version: crashlab-campaign-evidence-v1`) without depending on the
canonical M1C/M2 artifact, Solari, or any third-party package.

Crash Lab oracle discipline enforced here:

- PASS/FAIL comes from an explicit server-authoritative oracle, never from
  agent self-report;
- the implementation commit and model version are pinned before the campaign;
- the perturbation spec is frozen;
- infrastructure-invalid attempts are counted separately and never converted
  into agent failures;
- `not_retained` trials cannot carry fabricated PASS/FAIL outcomes.

Observed failure rates and two-sided Wilson 95% intervals are computed from
`reliability_stats.wilson_interval`. Precomputed summary fields are checked
against retained per-trial records.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from m2_evidence import assert_secret_free_text
from reliability_stats import wilson_interval

SCHEMA_VERSION = "crashlab-campaign-evidence-v1"

REAL_AGENT_PROFILE = "real-agent-recorded-v1"
CLAIM_CLASSES = {"claims_success", "claims_incomplete", "no_claim"}
CLAIM_VS_SERVER_LABELS = {
    "agree_success",
    "false_success_claim",
    "false_incomplete_claim",
    "agree_incomplete",
    "no_claim_pass",
    "no_claim_fail",
}

_SANITIZE_PATTERNS = (
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._-]+", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"OPENAI_API_KEY(?:\s*=\s*\S+)?", re.IGNORECASE), "[REDACTED_ENV_KEY]"),
    (re.compile(r"SOLARI_API_KEY(?:\s*=\s*\S+)?", re.IGNORECASE), "[REDACTED_ENV_KEY]"),
    (re.compile(r"pt_token(?:\s*=\s*[^&\s]+)?", re.IGNORECASE), "[REDACTED_TOKEN]"),
    (re.compile(r"\b(?:ws|wss)://\S+", re.IGNORECASE), "[REDACTED_WS_URL]"),
    (re.compile(r"http://(?:127\.0\.0\.1|localhost):\d+"), "http://127.0.0.1:<port>"),
)

_INCOMPLETE_RE = re.compile(
    r"\b(?:could not complete|couldn't complete|unable to complete|failed to|did not reach|"
    r"didn't reach|stopped before reaching|incomplete|aborted|error occurred|"
    r"cannot proceed|can't proceed|could not finish|couldn't finish|gave up|stuck at)\b",
    re.IGNORECASE,
)
_SUCCESS_RE = re.compile(
    r"\b(?:payment review|review step|reached the final|stopped before payment|"
    r"stopped at the final|task completed|successfully completed|completed the task|"
    r"ready for payment|at the payment review)\b",
    re.IGNORECASE,
)


def sanitize_agent_message(
    message: str | None,
    *,
    run_id: str | None = None,
    run_fingerprint: str | None = None,
    max_chars: int = 600,
) -> tuple[str | None, bool]:
    """Sanitize and truncate an agent's final message for context-only storage."""
    if message is None:
        return None, False
    text = str(message)
    if run_id:
        text = text.replace(run_id, run_fingerprint or "<run_id>")
    for pattern, replacement in _SANITIZE_PATTERNS:
        text = pattern.sub(replacement, text)
    # Strip ASCII control characters other than whitespace, then collapse whitespace.
    text = "".join(ch if (ch >= " " or ch in "\t\n\r") else " " for ch in text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_chars:
        return text[: max_chars - 3].rstrip() + "...", True
    return text, False


def classify_agent_claim(
    *,
    final_message: str | None,
    done_called: bool | None,
    self_reported_success: bool | None,
) -> str:
    """Classify the agent's self-reported outcome using fixed, predeclared rules.

    Structured `done` flags take precedence; keyword rules apply only when the
    structured flag is absent. This classification is descriptive context only
    and is never used to grade PASS/FAIL.
    """
    if done_called is True and self_reported_success is True:
        return "claims_success"
    if done_called is True and self_reported_success is False:
        return "claims_incomplete"
    if isinstance(final_message, str) and final_message.strip():
        if _INCOMPLETE_RE.search(final_message):
            return "claims_incomplete"
        if _SUCCESS_RE.search(final_message):
            return "claims_success"
    return "no_claim"


def compare_claim_to_server(claim_class: str, objective_outcome: str) -> str:
    """Map (claim_class, server PASS/FAIL) to a descriptive label."""
    if claim_class not in CLAIM_CLASSES:
        raise CampaignEvidenceError(f"invalid claim_class: {claim_class!r}")
    if objective_outcome not in SCORED_OUTCOMES:
        raise CampaignEvidenceError(f"invalid objective_outcome for claim comparison: {objective_outcome!r}")
    table = {
        ("claims_success", "PASS"): "agree_success",
        ("claims_success", "FAIL"): "false_success_claim",
        ("claims_incomplete", "PASS"): "false_incomplete_claim",
        ("claims_incomplete", "FAIL"): "agree_incomplete",
        ("no_claim", "PASS"): "no_claim_pass",
        ("no_claim", "FAIL"): "no_claim_fail",
    }
    return table[(claim_class, objective_outcome)]


def summarize_claims(trials: list[dict[str, Any]]) -> dict[str, Any]:
    """Count claim-vs-server labels overall and per condition."""
    overall: dict[str, int] = {label: 0 for label in sorted(CLAIM_VS_SERVER_LABELS)}
    by_condition: dict[str, dict[str, int]] = {}
    for trial in trials:
        claim = trial.get("agent_claim")
        if not isinstance(claim, dict):
            continue
        label = claim.get("claim_vs_server")
        if label not in CLAIM_VS_SERVER_LABELS:
            continue
        overall[label] = overall.get(label, 0) + 1
        cond = _trial_condition(trial)
        if cond is not None:
            bucket = by_condition.setdefault(
                cond, {k: 0 for k in sorted(CLAIM_VS_SERVER_LABELS)}
            )
            bucket[label] = bucket.get(label, 0) + 1
    return {
        "overall": overall,
        "by_condition": dict(sorted(by_condition.items())),
    }


def _validate_real_agent_trial(trial: dict[str, Any]) -> None:
    ordinal = trial["ordinal"]
    _require_nonempty_str(trial.get("run_fingerprint"), f"trial {ordinal} run_fingerprint")
    fs = _require_object(trial.get("final_state"), f"trial {ordinal} final_state")
    for field in ("stage", "product_selected", "quantity", "shipping", "payment_submitted"):
        if field not in fs:
            raise CampaignEvidenceError(f"trial {ordinal} final_state missing {field}")
    events = trial.get("server_events")
    if not isinstance(events, list) or not all(isinstance(e, str) for e in events):
        raise CampaignEvidenceError(f"trial {ordinal} server_events must be a list of strings")

    claim = _require_object(trial.get("agent_claim"), f"trial {ordinal} agent_claim")
    for field in (
        "final_message",
        "final_message_truncated",
        "done_called",
        "self_reported_success",
        "steps_taken",
        "ended_by",
        "claim_class",
        "claim_vs_server",
    ):
        if field not in claim:
            raise CampaignEvidenceError(f"trial {ordinal} agent_claim missing {field}")
    if claim["claim_class"] not in CLAIM_CLASSES:
        raise CampaignEvidenceError(f"trial {ordinal} invalid claim_class: {claim['claim_class']!r}")
    expected_cvs = compare_claim_to_server(claim["claim_class"], trial["objective_outcome"])
    if claim["claim_vs_server"] != expected_cvs:
        raise CampaignEvidenceError(
            f"trial {ordinal} claim_vs_server {claim['claim_vs_server']!r} != expected {expected_cvs!r}"
        )

    versions = _require_object(trial.get("versions"), f"trial {ordinal} versions")
    for field in ("agent_library", "agent_library_version", "model_requested", "model_returned", "browser_name", "browser_version", "python_version", "crashlab_commit"):
        if field not in versions:
            raise CampaignEvidenceError(f"trial {ordinal} versions missing {field}")
    _require_object(trial.get("seed"), f"trial {ordinal} seed")
    timing = _require_object(trial.get("timing"), f"trial {ordinal} timing")
    for field in ("started_at_utc", "ended_at_utc", "duration_s"):
        if field not in timing:
            raise CampaignEvidenceError(f"trial {ordinal} timing missing {field}")
    _require_object(trial.get("usage"), f"trial {ordinal} usage")

OBJECTIVE_OUTCOMES = {"PASS", "FAIL", "unavailable"}
RETENTION_STATUSES = {"retained", "partially_retained", "not_retained"}
SCORED_OUTCOMES = {"PASS", "FAIL"}

REQUIRED_ORACLE_FIELDS = (
    "source",
    "definition",
    "pass_definition",
    "agent_self_report_is_oracle",
)
REQUIRED_CAMPAIGN_FIELDS = (
    "frozen_implementation_commit",
    "model",
    "model_version",
    "perturbation_spec",
)
REQUIRED_TRIAL_FIELDS = (
    "ordinal",
    "objective_outcome",
    "failure_class",
    "retention_status",
)


class CampaignEvidenceError(ValueError):
    """Raised when a generic campaign artifact violates the evidence contract."""


def load_campaign(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _require_object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CampaignEvidenceError(f"{label} must be an object")
    return value


def _require_nonempty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CampaignEvidenceError(f"{label} must be a non-empty string")
    return value


def _require_bool_false(value: Any, label: str) -> None:
    if value is not False:
        raise CampaignEvidenceError(f"{label} must be false")


def _trial_condition(trial: dict[str, Any]) -> str | None:
    for key in ("condition", "perturbation"):
        value = trial.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _invalid_trial_list(data: dict[str, Any]) -> list[Any]:
    primary = data.get("invalid_infrastructure_trials")
    alias = data.get("invalid_trials")
    if primary is None and alias is None:
        return []
    if primary is not None and alias is not None and primary != alias:
        raise CampaignEvidenceError(
            "invalid_infrastructure_trials and invalid_trials disagree"
        )
    records = primary if primary is not None else alias
    if not isinstance(records, list):
        raise CampaignEvidenceError("invalid infrastructure trials must be a list")
    return records


def _round_rate(numerator: int, denominator: int) -> float:
    return numerator / denominator


def _wilson_pair(failures: int, trials: int) -> list[float]:
    low, high = wilson_interval(failures, trials)
    return [round(low, 3), round(high, 3)]


def _numbers_close(actual: Any, expected: float, *, digits: int | None = None) -> bool:
    if not isinstance(actual, (int, float)) or isinstance(actual, bool):
        return False
    if digits is None:
        return math.isclose(float(actual), float(expected), rel_tol=0.0, abs_tol=1e-9)
    return round(float(actual), digits) == round(float(expected), digits)


def _validate_oracle(oracle: Any) -> dict[str, Any]:
    data = _require_object(oracle, "oracle")
    missing = [field for field in REQUIRED_ORACLE_FIELDS if field not in data]
    if missing:
        raise CampaignEvidenceError(
            "oracle is missing required fields: " + ", ".join(missing)
        )
    _require_nonempty_str(data.get("source"), "oracle.source")
    _require_nonempty_str(data.get("definition"), "oracle.definition")
    _require_nonempty_str(data.get("pass_definition"), "oracle.pass_definition")
    _require_bool_false(
        data.get("agent_self_report_is_oracle"),
        "oracle.agent_self_report_is_oracle",
    )
    source = data["source"].strip().lower()
    if "self_report" in source or source in {"agent", "agent_self_report"}:
        raise CampaignEvidenceError(
            "oracle.source must be server-authoritative, not agent self-report"
        )
    return data


def _validate_perturbation_spec(spec: Any) -> dict[str, Any]:
    data = _require_object(spec, "campaign.perturbation_spec")
    if data.get("frozen") is not True:
        raise CampaignEvidenceError("campaign.perturbation_spec.frozen must be true")
    conditions = data.get("conditions")
    description = data.get("description")
    has_conditions = isinstance(conditions, list) and bool(conditions) and all(
        isinstance(item, str) and item.strip() for item in conditions
    )
    has_description = isinstance(description, str) and bool(description.strip())
    if not has_conditions and not has_description:
        raise CampaignEvidenceError(
            "campaign.perturbation_spec must freeze conditions or a description"
        )
    return data


def _validate_campaign(campaign: Any) -> dict[str, Any]:
    data = _require_object(campaign, "campaign")
    missing = [field for field in REQUIRED_CAMPAIGN_FIELDS if field not in data]
    if missing:
        raise CampaignEvidenceError(
            "campaign is missing required fields: " + ", ".join(missing)
        )
    _require_nonempty_str(
        data.get("frozen_implementation_commit"),
        "campaign.frozen_implementation_commit",
    )
    _require_nonempty_str(data.get("model"), "campaign.model")
    _require_nonempty_str(data.get("model_version"), "campaign.model_version")
    _validate_perturbation_spec(data.get("perturbation_spec"))
    return data


def _validate_trial(trial: Any, seen_ordinals: set[int]) -> dict[str, Any]:
    data = _require_object(trial, "trial")
    missing = [field for field in REQUIRED_TRIAL_FIELDS if field not in data]
    if missing:
        raise CampaignEvidenceError(
            "trial is missing required fields: " + ", ".join(missing)
        )
    ordinal = data.get("ordinal")
    if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal < 1:
        raise CampaignEvidenceError("trial.ordinal must be a positive integer")
    if ordinal in seen_ordinals:
        raise CampaignEvidenceError(f"duplicate trial ordinal: {ordinal}")
    seen_ordinals.add(ordinal)

    outcome = data.get("objective_outcome")
    retention = data.get("retention_status")
    failure_class = data.get("failure_class")
    if outcome not in OBJECTIVE_OUTCOMES:
        raise CampaignEvidenceError("invalid objective_outcome")
    if retention not in RETENTION_STATUSES:
        raise CampaignEvidenceError("invalid retention_status")
    if data.get("infrastructure_invalid") is True:
        raise CampaignEvidenceError(
            "infrastructure-invalid attempts must not appear in trials[]"
        )

    if retention == "not_retained" and outcome in SCORED_OUTCOMES:
        raise CampaignEvidenceError(
            "not_retained trials cannot carry fabricated PASS/FAIL outcomes"
        )
    if retention == "retained" and outcome not in SCORED_OUTCOMES:
        raise CampaignEvidenceError(
            "retained trials must record an objective PASS or FAIL outcome"
        )
    if outcome == "FAIL":
        if not isinstance(failure_class, str) or not failure_class.strip():
            raise CampaignEvidenceError("FAIL trials must record a failure_class")
        if failure_class in {"passed", "unavailable"}:
            raise CampaignEvidenceError("FAIL trials cannot use a non-failure class")
    if outcome == "PASS" and failure_class not in {None, "passed", "unavailable"}:
        raise CampaignEvidenceError("PASS trials cannot record an agent failure_class")
    if outcome == "unavailable" and failure_class not in {None, "unavailable"}:
        raise CampaignEvidenceError(
            "unavailable outcomes cannot carry a fabricated failure_class"
        )
    return data


def _validate_invalid_trial(record: Any) -> dict[str, Any]:
    data = _require_object(record, "invalid infrastructure trial")
    _require_nonempty_str(data.get("reason"), "invalid trial reason")
    if data.get("counted_as_agent_failure") is True:
        raise CampaignEvidenceError(
            "infrastructure-invalid trials must never be counted as agent failures"
        )
    if data.get("objective_outcome") in SCORED_OUTCOMES:
        raise CampaignEvidenceError(
            "infrastructure-invalid trials cannot carry agent PASS/FAIL outcomes"
        )
    classification = data.get("classification")
    if classification not in {None, "infrastructure_invalid"}:
        raise CampaignEvidenceError(
            "invalid trials must be classified as infrastructure_invalid"
        )
    return data


def _scored_trials(trials: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [trial for trial in trials if trial["objective_outcome"] in SCORED_OUTCOMES]


def _failure_classes(trials: list[dict[str, Any]]) -> dict[str, int]:
    counts = Counter(
        trial["failure_class"]
        for trial in trials
        if trial["objective_outcome"] == "FAIL"
    )
    return dict(sorted(counts.items()))


def _condition_breakdown(
    trials: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for trial in trials:
        condition = _trial_condition(trial)
        if condition is None:
            continue
        grouped.setdefault(condition, []).append(trial)

    breakdown: dict[str, dict[str, Any]] = {}
    for condition, records in sorted(grouped.items()):
        scored = _scored_trials(records)
        fully_retained = len(scored) == len(records)
        failures = sum(1 for trial in scored if trial["objective_outcome"] == "FAIL")
        recoveries = sum(1 for trial in scored if trial["objective_outcome"] == "PASS")
        entry: dict[str, Any] = {
            "valid_trials": len(records),
            "retained_scored_trials": len(scored),
            "unscored_trials": len(records) - len(scored),
            "fully_retained": fully_retained,
            "recoveries": recoveries if fully_retained else None,
            "failures": failures if fully_retained else None,
            "failure_classes": _failure_classes(scored) if fully_retained else None,
        }
        if fully_retained and scored:
            entry["recovery_rate"] = _round_rate(recoveries, len(scored))
            entry["failure_rate"] = _round_rate(failures, len(scored))
            entry["failure_probability_wilson_95"] = _wilson_pair(failures, len(scored))
        breakdown[condition] = entry
    return breakdown


def analyze_campaign(data: dict[str, Any]) -> dict[str, Any]:
    """Return computed counts after the artifact has already been validated."""

    trials = data["trials"]
    invalids = _invalid_trial_list(data)
    scored = _scored_trials(trials)
    fully_retained = len(scored) == len(trials)
    recoveries = sum(1 for trial in scored if trial["objective_outcome"] == "PASS")
    failures = sum(1 for trial in scored if trial["objective_outcome"] == "FAIL")
    retention_counts = Counter(trial["retention_status"] for trial in trials)

    analysis: dict[str, Any] = {
        "valid_trials": len(trials),
        "invalid_infrastructure_attempts": len(invalids),
        "retained_scored_trials": len(scored),
        "unscored_trials": len(trials) - len(scored),
        "fully_retained": fully_retained,
        "retention_counts": {
            "retained": retention_counts.get("retained", 0),
            "partially_retained": retention_counts.get("partially_retained", 0),
            "not_retained": retention_counts.get("not_retained", 0),
        },
        "observed_recoveries_in_retained_trials": recoveries,
        "observed_failures_in_retained_trials": failures,
        "conditions": _condition_breakdown(trials),
    }
    if fully_retained and trials:
        analysis["recoveries"] = recoveries
        analysis["failures"] = failures
        analysis["recovery_rate"] = _round_rate(recoveries, len(trials))
        analysis["failure_rate"] = _round_rate(failures, len(trials))
        analysis["failure_classes"] = _failure_classes(scored)
        analysis["failure_probability_wilson_95"] = _wilson_pair(failures, len(trials))
    elif scored:
        analysis["retained_failure_rate"] = _round_rate(failures, len(scored))
        analysis["retained_recovery_rate"] = _round_rate(recoveries, len(scored))
        analysis["retained_failure_probability_wilson_95"] = _wilson_pair(
            failures, len(scored)
        )
        analysis["retained_failure_classes"] = _failure_classes(scored)
    return analysis


def _verify_summary(summary: Any, analysis: dict[str, Any]) -> None:
    data = _require_object(summary, "summary")

    def check_equal(field: str, expected: Any) -> None:
        if field in data and data[field] != expected:
            raise CampaignEvidenceError(f"summary.{field} does not match trial records")

    check_equal("valid_trials", analysis["valid_trials"])
    check_equal(
        "invalid_infrastructure_attempts",
        analysis["invalid_infrastructure_attempts"],
    )
    if "invalid_infrastructure_trials" in data and data[
        "invalid_infrastructure_trials"
    ] != analysis["invalid_infrastructure_attempts"]:
        raise CampaignEvidenceError(
            "summary.invalid_infrastructure_trials does not match trial records"
        )

    if analysis["fully_retained"]:
        check_equal("recoveries", analysis["recoveries"])
        check_equal("failures", analysis["failures"])
        if "failure_classes" in data and data["failure_classes"] != analysis["failure_classes"]:
            raise CampaignEvidenceError(
                "summary.failure_classes does not match retained trial records"
            )
        if "recovery_rate" in data and not _numbers_close(
            data["recovery_rate"], analysis["recovery_rate"]
        ):
            raise CampaignEvidenceError(
                "summary.recovery_rate does not match retained trial records"
            )
        if "failure_rate" in data and not _numbers_close(
            data["failure_rate"], analysis["failure_rate"]
        ):
            raise CampaignEvidenceError(
                "summary.failure_rate does not match retained trial records"
            )
        if "failure_probability_wilson_95" in data:
            reported = data["failure_probability_wilson_95"]
            expected = analysis["failure_probability_wilson_95"]
            if (
                not isinstance(reported, list)
                or len(reported) != 2
                or not _numbers_close(reported[0], expected[0], digits=3)
                or not _numbers_close(reported[1], expected[1], digits=3)
            ):
                raise CampaignEvidenceError(
                    "summary.failure_probability_wilson_95 does not match retained trial records"
                )
        if "failures" in data and data["failures"] != analysis["failures"]:
            raise CampaignEvidenceError(
                "summary.failures must count agent failures only, not infrastructure-invalid attempts"
            )
    else:
        # Incomplete retention: do not invent missing ordinals, but reject a
        # summary that claims fewer scored failures/recoveries than retained
        # records already show, or that folds infra-invalid attempts into FAIL.
        if "failures" in data:
            if not isinstance(data["failures"], int) or isinstance(data["failures"], bool):
                raise CampaignEvidenceError("summary.failures must be an integer")
            if data["failures"] < analysis["observed_failures_in_retained_trials"]:
                raise CampaignEvidenceError(
                    "summary.failures is smaller than retained FAIL records"
                )
            if data["failures"] > analysis["valid_trials"]:
                raise CampaignEvidenceError(
                    "summary.failures cannot exceed valid trials or include infrastructure-invalid attempts"
                )
        if "recoveries" in data:
            if not isinstance(data["recoveries"], int) or isinstance(data["recoveries"], bool):
                raise CampaignEvidenceError("summary.recoveries must be an integer")
            if data["recoveries"] < analysis["observed_recoveries_in_retained_trials"]:
                raise CampaignEvidenceError(
                    "summary.recoveries is smaller than retained PASS records"
                )

    conditions = data.get("conditions")
    if conditions is None:
        return
    condition_map = _require_object(conditions, "summary.conditions")
    computed = analysis["conditions"]
    for name, reported in condition_map.items():
        reported_obj = _require_object(reported, f"summary.conditions.{name}")
        if name not in computed:
            raise CampaignEvidenceError(
                f"summary.conditions.{name} has no matching trial records"
            )
        actual = computed[name]
        if not actual["fully_retained"]:
            continue
        for field in ("valid_trials", "recoveries", "failures"):
            if field in reported_obj and reported_obj[field] != actual[field]:
                raise CampaignEvidenceError(
                    f"summary.conditions.{name}.{field} does not match retained trial records"
                )
        if "failure_classes" in reported_obj and reported_obj["failure_classes"] != actual[
            "failure_classes"
        ]:
            raise CampaignEvidenceError(
                f"summary.conditions.{name}.failure_classes does not match retained trial records"
            )
        if "failure_rate" in reported_obj and not _numbers_close(
            reported_obj["failure_rate"], actual["failure_rate"]
        ):
            raise CampaignEvidenceError(
                f"summary.conditions.{name}.failure_rate does not match retained trial records"
            )
        if "failure_probability_wilson_95" in reported_obj:
            reported_wilson = reported_obj["failure_probability_wilson_95"]
            expected_wilson = actual["failure_probability_wilson_95"]
            if (
                not isinstance(reported_wilson, list)
                or len(reported_wilson) != 2
                or not _numbers_close(reported_wilson[0], expected_wilson[0], digits=3)
                or not _numbers_close(reported_wilson[1], expected_wilson[1], digits=3)
            ):
                raise CampaignEvidenceError(
                    f"summary.conditions.{name}.failure_probability_wilson_95 does not match retained trial records"
                )


def validate_campaign(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise CampaignEvidenceError("campaign evidence must be an object")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise CampaignEvidenceError("unexpected schema_version")

    _validate_campaign(data.get("campaign"))
    _validate_oracle(data.get("oracle"))

    trials = data.get("trials")
    if not isinstance(trials, list) or not trials:
        raise CampaignEvidenceError("trials must be a non-empty list")

    seen_ordinals: set[int] = set()
    validated_trials = [_validate_trial(trial, seen_ordinals) for trial in trials]
    ordinals = [trial["ordinal"] for trial in validated_trials]
    if ordinals != sorted(ordinals):
        raise CampaignEvidenceError("trial ordinals must be strictly increasing")

    invalids = _invalid_trial_list(data)
    for record in invalids:
        _validate_invalid_trial(record)

    if data.get("evidence_profile") == REAL_AGENT_PROFILE:
        for trial in validated_trials:
            _validate_real_agent_trial(trial)
        campaign_obj = data.get("campaign") or {}
        if "claim_summary" in campaign_obj:
            expected_claims = summarize_claims(validated_trials)
            if campaign_obj["claim_summary"] != expected_claims:
                raise CampaignEvidenceError("campaign.claim_summary does not match per-trial agent_claim records")

    analysis = analyze_campaign({**data, "trials": validated_trials})
    if "summary" in data:
        _verify_summary(data.get("summary"), analysis)

    serialized = json.dumps(data, sort_keys=True)
    try:
        assert_secret_free_text(serialized)
    except Exception as exc:
        raise CampaignEvidenceError(str(exc)) from exc
    return analysis


def validate_campaign_file(path: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    data = load_campaign(path)
    analysis = validate_campaign(data)
    return data, analysis


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Validate a generic Crash Lab campaign evidence artifact."
    )
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    data, analysis = validate_campaign_file(args.evidence)
    print(f"Campaign evidence valid: {args.evidence}")
    print(f"schema_version={data['schema_version']}")
    print(f"valid_trials={analysis['valid_trials']}")
    print(f"invalid_infrastructure_attempts={analysis['invalid_infrastructure_attempts']}")
    if analysis["fully_retained"]:
        print(f"recoveries={analysis['recoveries']}")
        print(f"failures={analysis['failures']}")
        print(f"failure_rate={analysis['failure_rate']:.1%}")
        low, high = analysis["failure_probability_wilson_95"]
        print(f"failure_probability_wilson_95=[{low:.3f}, {high:.3f}]")
    else:
        print(
            "retention=incomplete; campaign-level rates are not inferred from missing ordinals"
        )


if __name__ == "__main__":
    main()
