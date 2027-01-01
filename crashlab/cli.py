"""``crashlab`` command line.

  crashlab demo                         no-key local demo with the bundled scripted policy
  crashlab run --agent-cmd "<command>"  run your own agent command against the local target
  crashlab serve                        serve the local ChaosShop target only
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from crashlab import __version__
from crashlab.campaign import (
    PERTURBATIONS,
    InfrastructureInvalid,
    build_evidence,
    run_campaign,
    write_outputs,
)
from crashlab.demo_agent import DEMO_LABEL, ScriptedDemoAgent


def _conditions(spec: str, trials: int) -> list[str]:
    names = [s.strip() for s in spec.split(",") if s.strip()]
    bad = [n for n in names if n not in PERTURBATIONS and n != "baseline"]
    if bad or not names:
        raise SystemExit(
            f"unknown condition(s): {', '.join(bad) or '(none)'}. "
            f"Choose from: baseline, {', '.join(PERTURBATIONS)}"
        )
    names = ["" if n == "baseline" else n for n in names]
    return [names[i % len(names)] for i in range(trials)]


def _finish(result, data, out_dir: Path, started: float) -> int:
    if not result.trials:
        print("\nNo valid trials: every attempt was infrastructure-invalid. No report written.")
        for inv in result.invalid:
            print(f"  attempt {inv['attempt']}: {inv['reason']}")
        return 2
    paths = write_outputs(data, out_dir)
    s = data["summary"]
    lo, hi = s["failure_probability_wilson_95"]
    elapsed = time.time() - started
    print()
    print(
        f"Valid trials: {s['valid_trials']}  recoveries: {s['recoveries']}  failures: {s['failures']}  "
        f"invalid (not counted): {s['invalid_infrastructure_attempts']}"
    )
    print(f"Observed failure rate: {s['failure_rate']:.1%}  (95% Wilson {lo:.1%}-{hi:.1%})")
    print(f"Evidence (validated crashlab-campaign-evidence-v1): {paths['evidence']}")
    print(f"Report: {paths['html']}")
    print(f"Markdown: {paths['markdown']}")
    print(f"Elapsed: {elapsed:.1f}s")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    started = time.time()
    print("Agent Crash Lab demo (no keys, runs locally)")
    print(DEMO_LABEL)
    conditions = _conditions(args.conditions, args.trials)

    def agent_for_trial(index: int):
        # Alternate fixed variants so the demo shows both recoveries and a failure.
        return ScriptedDemoAgent("careful" if index % 2 == 1 else "no-stale-refresh")

    try:
        result = run_campaign(agent_for_trial, conditions, trial_timeout_s=args.trial_timeout)
    except InfrastructureInvalid as exc:
        print(f"Demo could not run: {exc}")
        return 2
    data = build_evidence(
        result,
        campaign_id="crashlab-local-demo-v1",
        title="Crash Lab local demo (scripted demo policy, not an AI agent)",
        agent_label="crashlab scripted demo policy (not an AI agent)",
        agent_version="demo-policy-v1",
        conditions=conditions,
        demo=True,
        notes=[
            DEMO_LABEL,
            "Odd trials use the 'careful' variant; even trials use the 'no-stale-refresh' variant, "
            "which never refreshes a stale cart view.",
            "Local runs have no Solari session recording; the Solari replay rule is not applied.",
        ],
    )
    return _finish(result, data, Path(args.output), started)


def cmd_run(args: argparse.Namespace) -> int:
    from crashlab.command_agent import CommandAgent

    started = time.time()
    agent = CommandAgent(args.agent_cmd, name=args.agent_name, version=args.agent_version)
    conditions = _conditions(args.conditions, args.trials)
    print(f"Agent Crash Lab local run: {agent.name}")
    print("Graded by ChaosShop server state; the agent's own claims are never the oracle.")
    try:
        result = run_campaign(
            lambda index: agent,
            conditions,
            trial_timeout_s=args.trial_timeout,
            needs_browser=False,
        )
    except InfrastructureInvalid as exc:
        print(f"Run could not start: {exc}")
        return 2
    data = build_evidence(
        result,
        campaign_id="crashlab-local-run-v1",
        title=f"Crash Lab local campaign: {agent.name}",
        agent_label=agent.name,
        agent_version=agent.version,
        conditions=conditions,
        demo=False,
        notes=[
            "Agent supplied as an external command; it drove its own browser.",
            "Local runs have no Solari session recording; the Solari replay rule is not applied.",
            "A non-zero exit or timeout from the command is recorded as infrastructure-invalid.",
        ],
    )
    return _finish(result, data, Path(args.output), started)


def cmd_serve(args: argparse.Namespace) -> int:
    from crashlab.chaosshop_server import main as serve

    serve(["--port", str(args.port)])
    return 0


def _add_campaign_args(p: argparse.ArgumentParser, default_out: str) -> None:
    p.add_argument("--trials", type=int, default=8, help="number of trials (default 8)")
    p.add_argument(
        "--conditions",
        default="baseline," + ",".join(PERTURBATIONS),
        help="comma-separated conditions, assigned round-robin",
    )
    p.add_argument("--output", default=default_out, help="output directory")
    p.add_argument("--trial-timeout", type=float, default=120.0, help="seconds per trial")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crashlab", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"crashlab {__version__}")
    sub = parser.add_subparsers(dest="command")

    demo = sub.add_parser("demo", help="no-key local demo with the bundled scripted policy")
    _add_campaign_args(demo, "crashlab-demo-output")

    run = sub.add_parser("run", help="run your own agent command against the local target")
    run.add_argument("--agent-cmd", required=True, help="shell command run once per trial")
    run.add_argument("--agent-name", help="agent name recorded in the evidence")
    run.add_argument("--agent-version", default="unspecified", help="agent version recorded in the evidence")
    _add_campaign_args(run, "crashlab-run-output")

    serve = sub.add_parser("serve", help="serve the local ChaosShop target")
    serve.add_argument("--port", type=int, default=3000)

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if getattr(args, "trials", 1) < 1:
        raise SystemExit("--trials must be at least 1")
    return {"demo": cmd_demo, "run": cmd_run, "serve": cmd_serve}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
