"""Stdlib-only HTML/Markdown report generator for generic campaign evidence."""

from __future__ import annotations

import argparse
import html
from pathlib import Path
from typing import Any

from campaign_evidence import summarize_claims, validate_campaign_file
from m2_evidence import assert_secret_free_text

HERE = Path(__file__).resolve().parent
DEFAULT_EVIDENCE = HERE / "evidence" / "generic_campaign.example.json"
DEFAULT_OUTPUT = HERE / "evidence" / "generic_campaign_report.html"
DEFAULT_MARKDOWN = HERE / "evidence" / "generic_campaign_report.md"


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def display(value: Any) -> str:
    if value is None or value == "unavailable":
        return "Unavailable — not retained"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return " → ".join(str(item) for item in value) if value else "None recorded"
    if isinstance(value, dict):
        return ", ".join(f"{key}={val}" for key, val in value.items())
    return str(value)



def _server_record_text(trial: dict[str, Any]) -> str:
    outcome = display(trial.get("objective_outcome"))
    fs = trial.get("final_state") if isinstance(trial.get("final_state"), dict) else {}
    stage = fs.get("stage") or trial.get("final_stage")
    parts = [outcome]
    if trial.get("objective_outcome") == "FAIL" and trial.get("failure_class") not in (None, "unavailable"):
        parts[0] = f"{outcome} ({trial['failure_class']})"
    if stage:
        parts.append(f"stage={stage}")
    if "shipping" in fs:
        parts.append(f"shipping={fs['shipping'] or 'none'}")
    if fs.get("payment_submitted") is True:
        parts.append("payment_submitted=True")
    events = trial.get("server_events") if isinstance(trial.get("server_events"), list) else trial.get("events")
    if isinstance(events, list) and events:
        parts.append("events: " + " → ".join(str(e) for e in events))
    return "; ".join(parts)


def _headline_counts(analysis: dict[str, Any], summary: dict[str, Any] | None) -> dict[str, Any]:
    if analysis["fully_retained"]:
        return {
            "recoveries": analysis["recoveries"],
            "failures": analysis["failures"],
            "recovery_rate": analysis["recovery_rate"],
            "failure_rate": analysis["failure_rate"],
            "wilson": analysis["failure_probability_wilson_95"],
            "failure_classes": analysis["failure_classes"],
            "source": "retained trial records",
        }
    if summary and isinstance(summary.get("failures"), int) and isinstance(
        summary.get("recoveries"), int
    ):
        valid = analysis["valid_trials"]
        failures = summary["failures"]
        recoveries = summary["recoveries"]
        wilson = summary.get("failure_probability_wilson_95")
        return {
            "recoveries": recoveries,
            "failures": failures,
            "recovery_rate": recoveries / valid if valid else None,
            "failure_rate": failures / valid if valid else None,
            "wilson": wilson,
            "failure_classes": summary.get("failure_classes") or {},
            "source": "owner-supplied summary; missing ordinals were not reconstructed",
        }
    return {
        "recoveries": None,
        "failures": None,
        "recovery_rate": None,
        "failure_rate": None,
        "wilson": None,
        "failure_classes": analysis.get("retained_failure_classes") or {},
        "source": "retained scored trials only",
    }


def render_markdown(data: dict[str, Any], analysis: dict[str, Any]) -> str:
    campaign = data["campaign"]
    oracle = data["oracle"]
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else None
    headline = _headline_counts(analysis, summary)
    title = campaign.get("title") or campaign.get("id") or "Generic campaign"
    lines = [
        f"# {title}",
        "",
        "This is a finite-sample characterization of one frozen agent/task/environment configuration, not a universal model reliability claim.",
        "",
        f"- Frozen commit: `{campaign['frozen_implementation_commit']}`",
        f"- Model pin: `{campaign['model']}` / `{campaign['model_version']}`",
        f"- Oracle: `{oracle['source']}` (agent self-report is not the oracle)",
        f"- Valid trials: {analysis['valid_trials']}",
        f"- Infrastructure-invalid attempts (excluded from agent-failure counts): {analysis['invalid_infrastructure_attempts']}",
        f"- Retention: {analysis['retention_counts']['retained']} retained, {analysis['retention_counts']['partially_retained']} partially retained, {analysis['retention_counts']['not_retained']} not retained",
    ]
    if headline["failures"] is not None:
        lines.extend(
            [
                f"- Recoveries: {headline['recoveries']}/{analysis['valid_trials']}",
                f"- Objective failures: {headline['failures']}/{analysis['valid_trials']}",
                f"- Observed failure rate: {pct(headline['failure_rate'])}",
            ]
        )
        if headline["wilson"]:
            low, high = headline["wilson"]
            lines.append(
                f"- Two-sided 95% Wilson interval: {pct(low)}–{pct(high)}"
            )
    else:
        lines.append(
            "- Campaign-level recovery/failure rates are unavailable because some valid-trial outcomes were not retained."
        )
        if analysis.get("retained_scored_trials"):
            lines.append(
                f"- Retained scored trials only: {analysis['observed_failures_in_retained_trials']} failures in {analysis['retained_scored_trials']} scored trials."
            )
    if headline["failure_classes"]:
        lines.append("- Failure classes:")
        for name, count in sorted(headline["failure_classes"].items()):
            lines.append(f"  - `{name}`: {count}")
    has_claims = any(isinstance(t.get("agent_claim"), dict) for t in data["trials"])
    if has_claims:
        cs = summarize_claims(data["trials"])
        lines.append("")
        lines.append("## Claim vs. server record (context only — never the oracle)")
        for label, count in sorted(cs["overall"].items()):
            lines.append(f"- `{label}`: {count}")
        lines.append("")
        lines.append("| Trial | Condition | Agent's final message (context only) | Server record | Claim vs. server |")
        lines.append("| --- | --- | --- | --- | --- |")
        for t in data["trials"]:
            cl = t.get("agent_claim") if isinstance(t.get("agent_claim"), dict) else {}
            msg = (cl.get("final_message") or "(none)").replace("|", "\\|").replace("\n", " ")
            if len(msg) > 160:
                msg = msg[:157] + "..."
            srv = _server_record_text(t).replace("|", "\\|")
            cvs = cl.get("claim_vs_server") or "n/a"
            cond = t.get("condition") or t.get("perturbation") or "unspecified"
            lines.append(f"| {t['ordinal']} | `{cond}` | {msg} | {srv} | `{cvs}` |")
    lines.extend(
        [
            "",
            "Infrastructure-invalid attempts are listed separately and are never converted into agent failures.",
            "Trials marked `not_retained` stay unavailable rather than being assigned a guessed PASS/FAIL.",
            "",
        ]
    )
    document = "\n".join(lines)
    assert_secret_free_text(document)
    return document


def render_report(data: dict[str, Any], analysis: dict[str, Any]) -> str:
    campaign = data["campaign"]
    oracle = data["oracle"]
    spec = campaign["perturbation_spec"]
    trials = data["trials"]
    invalids = data.get("invalid_infrastructure_trials")
    if invalids is None:
        invalids = data.get("invalid_trials") or []
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else None
    headline = _headline_counts(analysis, summary)
    title = campaign.get("title") or campaign.get("id") or "Generic campaign evidence"

    has_claims = any(isinstance(t.get("agent_claim"), dict) for t in trials)
    claim_summary_html = ""
    if has_claims:
        cs = summarize_claims(trials)
        cs_rows = "".join(
            f"<tr><td><code>{esc(lbl)}</code></td><td>{cnt}</td></tr>"
            for lbl, cnt in sorted(cs["overall"].items())
        )
        claim_summary_html = (
            "<section>\n"
            "<h2>Agent claim vs. server record (context only)</h2>\n"
            "<p>The agent's final message is recorded for context only and is never used to grade PASS/FAIL.</p>\n"
            '<div class="table-wrap"><table>'
            "<thead><tr><th>Label</th><th>Count</th></tr></thead>"
            f"<tbody>{cs_rows}</tbody></table></div>\n"
            "</section>\n"
        )

    trial_cells = []
    trial_rows = []
    for trial in trials:
        outcome = trial["objective_outcome"]
        css_class = "pass" if outcome == "PASS" else "fail" if outcome == "FAIL" else "unknown"
        condition = trial.get("condition") or trial.get("perturbation") or "unspecified"
        trial_cells.append(
            f'<div class="trial {css_class}" title="Trial {trial["ordinal"]}: {esc(display(outcome))}">'
            f'{trial["ordinal"]}</div>'
        )
        if has_claims:
            cl = trial.get("agent_claim") if isinstance(trial.get("agent_claim"), dict) else {}
            msg = cl.get("final_message") or "(no final message recorded)"
            cvs = cl.get("claim_vs_server") or "n/a"
            trial_rows.append(
                "<tr>"
                f'<td>{trial["ordinal"]}</td>'
                f'<td><code>{esc(condition)}</code></td>'
                f'<td>{esc(msg)}</td>'
                f'<td>{esc(_server_record_text(trial))}</td>'
                f'<td><code>{esc(cvs)}</code></td>'
                "</tr>"
            )
        else:
            trial_rows.append(
                "<tr>"
                f'<td>{trial["ordinal"]}</td>'
                f'<td>{esc(condition)}</td>'
                f'<td>{esc(display(outcome))}</td>'
                f'<td>{esc(display(trial.get("failure_class")))}</td>'
                f'<td>{esc(trial["retention_status"])}</td>'
                "</tr>"
            )

    invalid_rows = []
    for index, record in enumerate(invalids, start=1):
        invalid_rows.append(
            "<tr>"
            f'<td>{esc(record.get("attempt", index))}</td>'
            f'<td>{esc(record.get("reason"))}</td>'
            f'<td>{esc(record.get("classification") or "infrastructure_invalid")}</td>'
            "<td>No</td>"
            "</tr>"
        )
    if not invalid_rows:
        invalid_rows.append(
            '<tr><td colspan="4">None recorded. Infrastructure-invalid attempts would be listed here and excluded from agent-failure counts.</td></tr>'
        )

    failure_items = "".join(
        f"<li><code>{esc(name)}</code>: {count}</li>"
        for name, count in sorted((headline["failure_classes"] or {}).items())
    ) or "<li>None recorded in the scored evidence.</li>"

    condition_rows = []
    reported_conditions = {}
    if summary and isinstance(summary.get("conditions"), dict):
        reported_conditions = summary["conditions"]
    condition_source = analysis["conditions"] or reported_conditions
    for name, entry in condition_source.items():
        computed = analysis["conditions"].get(name, entry)
        if computed.get("fully_retained"):
            wilson = computed.get("failure_probability_wilson_95") or ["unavailable", "unavailable"]
            condition_rows.append(
                "<tr>"
                f"<td><code>{esc(name)}</code></td>"
                f"<td>{computed['valid_trials']}</td>"
                f"<td>{computed['recoveries']}</td>"
                f"<td>{computed['failures']}</td>"
                f"<td>{pct(computed['failure_rate'])}</td>"
                f"<td>{pct(wilson[0])}–{pct(wilson[1])}</td>"
                "</tr>"
            )
        else:
            condition_rows.append(
                "<tr>"
                f"<td><code>{esc(name)}</code></td>"
                f"<td>{computed.get('valid_trials', 'unavailable')}</td>"
                "<td colspan=\"4\">Unavailable — not every trial in this condition was retained, so Crash Lab does not invent a condition-level rate.</td>"
                "</tr>"
            )
    if not condition_rows:
        condition_rows.append(
            '<tr><td colspan="6">No per-condition labels were supplied on the trial records.</td></tr>'
        )

    if headline["failures"] is None:
        headline_html = (
            "<p class=\"note\"><strong>Incomplete retention:</strong> some valid-trial outcomes were not retained. "
            "Crash Lab does not guess those ordinals, so a campaign-level recovery/failure rate is not inferred from the missing records.</p>"
        )
        cards = (
            f'<div class="card"><span class="big">{analysis["valid_trials"]}</span>valid trials</div>'
            f'<div class="card"><span class="big">{analysis["retained_scored_trials"]}</span>retained scored trials</div>'
            f'<div class="card"><span class="big">{analysis["unscored_trials"]}</span>unscored / not retained</div>'
            f'<div class="card"><span class="big">{analysis["invalid_infrastructure_attempts"]}</span>infrastructure-invalid attempts</div>'
        )
        uncertainty = (
            "A campaign-level Wilson interval is omitted while valid-trial outcomes remain unavailable."
        )
    else:
        wilson = headline["wilson"]
        wilson_text = (
            f"{pct(wilson[0])}–{pct(wilson[1])}" if isinstance(wilson, list) and len(wilson) == 2 else "unavailable"
        )
        headline_html = (
            f"<p class=\"lede\">Under the frozen campaign configuration, the agent recovered in "
            f"{headline['recoveries']} of {analysis['valid_trials']} valid trials and failed in "
            f"{headline['failures']} of {analysis['valid_trials']}.</p>"
        )
        cards = (
            f'<div class="card"><span class="big">{headline["recoveries"]}/{analysis["valid_trials"]}</span>recoveries</div>'
            f'<div class="card"><span class="big">{headline["failures"]}/{analysis["valid_trials"]}</span>objective failures</div>'
            f'<div class="card"><span class="big">{pct(headline["recovery_rate"])}</span>observed recovery rate</div>'
            f'<div class="card"><span class="big">{pct(headline["failure_rate"])}</span>observed failure rate</div>'
        )
        uncertainty = (
            f"The two-sided 95% Wilson interval for the underlying failure probability is {wilson_text}. "
            "This interval describes a finite sample from one frozen setup; it is not a universal reliability rate."
        )

    conditions = spec.get("conditions") or []
    condition_text = ", ".join(f"<code>{esc(item)}</code>" for item in conditions) or "see frozen description"
    retention_note = data.get("retention_note") or (
        "Missing per-trial evidence is labeled unavailable rather than reconstructed."
    )

    document = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Agent Crash Lab — {esc(title)}</title>
<style>
:root {{ color-scheme: light dark; font-family: Inter, ui-sans-serif, system-ui, sans-serif; }}
body {{ max-width: 1100px; margin: 0 auto; padding: 40px 24px 80px; line-height: 1.5; }}
h1 {{ font-size: clamp(2rem, 5vw, 3.4rem); margin-bottom: .2em; }}
h2 {{ margin-top: 2.2em; }}
.lede {{ font-size: 1.15rem; max-width: 850px; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit,minmax(180px,1fr)); gap: 12px; margin: 28px 0; }}
.card {{ border: 1px solid #8886; border-radius: 12px; padding: 18px; }}
.big {{ font-size: 2rem; font-weight: 750; display: block; }}
.trials {{ display: grid; grid-template-columns: repeat(auto-fit,minmax(36px,1fr)); gap: 5px; margin: 18px 0; }}
.trial {{ border-radius: 6px; text-align: center; padding: 8px 2px; font-weight: 700; border: 1px solid #8886; }}
.pass {{ background: color-mix(in srgb, green 25%, transparent); }}
.fail {{ background: color-mix(in srgb, red 28%, transparent); }}
.unknown {{ background: color-mix(in srgb, gray 20%, transparent); }}
.note {{ border-left: 4px solid currentColor; padding: 10px 16px; opacity: .88; }}
table {{ border-collapse: collapse; width: 100%; font-size: .92rem; }}
th, td {{ border-bottom: 1px solid #8885; padding: 9px 10px; text-align: left; vertical-align: top; }}
th {{ position: sticky; top: 0; background: Canvas; }}
.table-wrap {{ overflow-x: auto; padding-bottom: 8px; }}
code {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }}
footer {{ margin-top: 50px; opacity: .72; }}
</style>
</head>
<body>
<header>
<p><strong>Agent Crash Lab / generic campaign evidence</strong></p>
<h1>{esc(title)}</h1>
{headline_html}
</header>

<section class="cards" aria-label="Campaign summary">
{cards}
</section>

<section>
<h2>What this campaign measured</h2>
<p>Model <code>{esc(campaign['model'])}</code> pinned at version <code>{esc(campaign['model_version'])}</code> was evaluated for {analysis['valid_trials']} valid trials. Frozen implementation commit: <code>{esc(campaign['frozen_implementation_commit'])}</code>.</p>
<p>Frozen perturbation conditions: {condition_text}.</p>
<p>{esc(spec.get('description') or 'The perturbation spec was frozen before outcomes were observed.')}</p>
<p>Infrastructure-invalid attempts recorded separately: <strong>{analysis['invalid_infrastructure_attempts']}</strong>. Those attempts are excluded from agent-failure counts.</p>
<p>Headline figures are taken from {esc(headline['source'])}.</p>
<p>Failure classes among scored objective failures:</p>
<ul>{failure_items}</ul>
<p class="note"><strong>Uncertainty:</strong> {esc(uncertainty)}</p>
</section>

<section>
<h2>Outcome evidence and retention</h2>
<div class="trials" aria-label="Valid trial records">{''.join(trial_cells)}</div>
<p>Retention: {analysis['retention_counts']['retained']} retained, {analysis['retention_counts']['partially_retained']} partially retained, {analysis['retention_counts']['not_retained']} not retained. Gray cells are unavailable outcomes. {esc(retention_note)}</p>
</section>

<section>
<h2>Why the oracle matters</h2>
<p>PASS/FAIL is determined by <code>{esc(oracle['source'])}</code>. {esc(oracle['definition'])}</p>
<p>Pass definition: {esc(oracle['pass_definition'])}</p>
<p>The agent's own final message is explicitly not the oracle (<code>agent_self_report_is_oracle: false</code>).</p>
</section>

<section>
<h2>Infrastructure-invalid attempts</h2>
<p>These attempts never enter the valid-trial denominator and are never rewritten as agent FAIL records.</p>
<div class="table-wrap"><table>
<thead><tr><th>Attempt</th><th>Reason</th><th>Classification</th><th>Counted as agent failure</th></tr></thead>
<tbody>{''.join(invalid_rows)}</tbody>
</table></div>
</section>

{claim_summary_html}
<section>
<h2>Per-condition breakdown</h2>
<div class="table-wrap"><table>
<thead><tr><th>Condition</th><th>Valid trials</th><th>Recoveries</th><th>Failures</th><th>Failure rate</th><th>Wilson 95%</th></tr></thead>
<tbody>{''.join(condition_rows)}</tbody>
</table></div>
</section>

<section>
<h2>Per-trial sanitized evidence</h2>
<div class="table-wrap"><table>
<thead><tr>{"<th>Trial</th><th>Condition</th><th>Agent's final message (context only)</th><th>Server record</th><th>Claim vs. server</th>" if has_claims else "<th>Trial</th><th>Condition</th><th>Outcome</th><th>Failure class</th><th>Retention</th>"}</tr></thead>
<tbody>{''.join(trial_rows)}</tbody>
</table></div>
</section>

<section>
<h2>Finite-sample scope</h2>
<p class="note">{esc(campaign.get('interpretation_scope') or 'This is a finite-sample characterization for the frozen agent/task/environment configuration, not a universal model reliability guarantee.')}</p>
</section>

<footer>Generated deterministically from a sanitized generic campaign evidence artifact. No Solari, OpenAI, browser-use, network, or live-service access is required.</footer>
</body>
</html>
"""
    assert_secret_free_text(document)
    return document


def generate_report(
    evidence_path: Path,
    output_path: Path,
    markdown_path: Path | None = None,
) -> Path:
    data, analysis = validate_campaign_file(evidence_path)
    rendered = render_report(data, analysis)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8", newline="\n")
    if markdown_path is not None:
        markdown_path.parent.mkdir(parents=True, exist_ok=True)
        markdown_path.write_text(
            render_markdown(data, analysis), encoding="utf-8", newline="\n"
        )
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate an offline report from generic campaign evidence."
    )
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--markdown",
        type=Path,
        nargs="?",
        const=DEFAULT_MARKDOWN,
        default=None,
        help="Optional Markdown summary path. Pass the flag alone to use the default path.",
    )
    args = parser.parse_args()
    path = generate_report(args.evidence, args.output, args.markdown)
    print(f"Generic campaign report generated: {path}")
    if args.markdown is not None:
        print(f"Markdown summary generated: {args.markdown}")


if __name__ == "__main__":
    main()
