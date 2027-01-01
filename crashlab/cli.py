"""``crashlab`` command line.

  crashlab demo                         no-key local demo with the bundled scripted policy
  crashlab run --agent-cmd "<command>"  run your own agent command against the local target
  crashlab serve                        serve the local ChaosShop target only
  crashlab view [evidence ...]          open a local results dashboard (offline, one HTML file)
  crashlab gate evidence.json           check results against thresholds (for CI) and summarize them
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from crashlab import __version__
from crashlab.campaign import (
    PERTURBATIONS,
    RA2_PERTURBATIONS,
    InfrastructureInvalid,
    build_evidence,
    run_campaign,
    write_outputs,
)
from crashlab.demo_agent import DEMO_LABEL, ScriptedDemoAgent
from crashlab.gate import add_gate_parser, cmd_gate


def _conditions(spec: str, trials: int, shop: str = "classic") -> list[str]:
    names = [s.strip() for s in spec.split(",") if s.strip()]
    allowed = set(PERTURBATIONS) | (set(RA2_PERTURBATIONS) if shop == "ra2" else set())
    bad = [n for n in names if n not in allowed and n != "baseline"]
    if bad or not names:
        raise SystemExit(
            f"unknown condition(s): {', '.join(bad) or '(none)'}. "
            f"Choose from: baseline, {', '.join(sorted(allowed))}"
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
    print(f"Explore it locally: crashlab view {paths['evidence']}")
    if result.aborted_reason:
        print(f"ABORTED: {result.aborted_reason}")
        return 3
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    started = time.time()
    print("Agent Crash Lab demo (no keys, runs locally)")
    print(DEMO_LABEL)
    conditions = _conditions(args.conditions, args.trials, getattr(args, "shop", "classic"))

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
        agent_version=f"crashlab {__version__} scripted demo",
        conditions=conditions,
        demo=True,
        notes=[
            DEMO_LABEL,
            "Alternates two fixed click policies (careful vs no-stale-refresh) so the report shows both recoveries and an objective failure.",
            "Local runs have no Solari session recording; the Solari replay rule is not applied.",
        ],
    )
    return _finish(result, data, Path(args.output), started)


def cmd_run(args: argparse.Namespace) -> int:
    from crashlab.command_agent import CommandAgent

    started = time.time()
    cost_ledger = Path(args.cost_ledger) if args.cost_ledger else None
    checkpoint = Path(args.checkpoint) if args.checkpoint else None
    agent = CommandAgent(
        args.agent_cmd,
        name=args.agent_name,
        version=args.agent_version,
        cost_ledger_path=cost_ledger,
        spend_cap_usd=args.spend_cap,
    )
    conditions = _conditions(args.conditions, args.trials, getattr(args, "shop", "classic"))
    print(f"Agent Crash Lab local run: {agent.name}")
    print("Graded by ChaosShop server state; the agent's own claims are never the oracle.")
    try:
        result = run_campaign(
            lambda index: agent,
            conditions,
            max_steps=args.max_steps,
            trial_timeout_s=args.trial_timeout,
            needs_browser=False,
            replace_invalid=args.replace_invalid,
            max_invalid_per_condition=args.max_invalid_per_condition,
            cost_ledger_path=cost_ledger,
            spend_cap_usd=args.spend_cap,
            checkpoint_path=checkpoint,
            shop=args.shop,
        )
    except InfrastructureInvalid as exc:
        print(f"Run could not start: {exc}")
        return 2
    frozen_spec = {"path": args.frozen_spec} if args.frozen_spec else None
    data = build_evidence(
        result,
        campaign_id=args.campaign_id,
        title=args.campaign_title or f"Crash Lab local campaign: {agent.name}",
        agent_label=agent.name,
        agent_version=agent.version,
        conditions=conditions,
        demo=False,
        notes=[
            "Agent supplied as an external command; it drove its own browser.",
            "Local runs have no Solari session recording; the Solari replay rule is not applied.",
            "A non-zero exit or timeout from the command is recorded as infrastructure-invalid.",
        ],
        evidence_profile=args.evidence_profile,
        frozen_spec=frozen_spec,
        cost_ledger_path=cost_ledger,
    )
    return _finish(result, data, Path(args.output), started)


def cmd_serve(args: argparse.Namespace) -> int:
    from crashlab.chaosshop_server import main as serve

    serve(["--port", str(args.port)])
    return 0


def cmd_view(args: argparse.Namespace) -> int:
    import functools
    import http.server
    import webbrowser

    from crashlab.view import ViewError, resolve_inputs, write_dashboard

    try:
        files = resolve_inputs(args.paths)
    except ViewError as exc:
        print(f"crashlab view: {exc}", file=sys.stderr)
        return 2
    output = Path(args.output) if args.output else files[0].parent / "crashlab-view.html"
    try:
        data = write_dashboard(files, output)
    except ViewError as exc:
        print(f"crashlab view: {exc}", file=sys.stderr)
        return 2
    print(f"Dashboard ({len(files)} evidence file{'s' if len(files) != 1 else ''}): {output.resolve()}")
    for run in data["runs"]:
        rate = f"{run['failure_rate']:.1%}" if run["failure_rate"] is not None else "n/a"
        print(f"  {run['label']}: {run['valid_trials']} valid trials, observed failure rate {rate}")
    url = output.resolve().as_uri()
    server = None
    if args.serve:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(output.resolve().parent))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler)
        url = f"http://127.0.0.1:{server.server_address[1]}/{output.name}"
    print(f"Open: {url}")
    if not args.no_open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    if server is not None:
        print("Serving on localhost only. Press Ctrl+C to stop.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    return 0


def _add_campaign_args(p: argparse.ArgumentParser, default_out: str) -> None:
    p.add_argument("--trials", type=int, default=8, help="number of trials (default 8)")
    p.add_argument(
        "--conditions",
        default="baseline," + ",".join(PERTURBATIONS),
        help="comma-separated conditions, assigned round-robin",
    )
    p.add_argument("--output", default=default_out, help="output directory")
    p.add_argument("--trial-timeout", type=float, default=600.0, help="seconds per trial (default 600)")
    p.add_argument("--max-steps", type=int, default=20, help="max agent steps per trial (default 20)")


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
    run.add_argument("--evidence-profile", default=None, help="optional evidence profile, e.g. real-agent-recorded-v1")
    run.add_argument("--replace-invalid", action="store_true", help="replace infrastructure-invalid attempts up to cap")
    run.add_argument("--max-invalid-per-condition", type=int, default=10, help="replacement cap per condition (default 10)")
    run.add_argument("--cost-ledger", default=None, help="path to shared JSONL cost ledger")
    run.add_argument("--spend-cap", type=float, default=None, help="hard cumulative USD spend cap")
    run.add_argument("--campaign-id", default="crashlab-local-run-v1", help="campaign id recorded in evidence")
    run.add_argument("--campaign-title", default=None, help="campaign title recorded in evidence")
    run.add_argument("--frozen-spec", default=None, help="path to frozen spec recorded in evidence")
    run.add_argument("--checkpoint", default=None, help="optional path to write incremental progress JSON")
    run.add_argument(
        "--shop",
        choices=("classic", "ra2"),
        default="classic",
        help="local ChaosShop target: classic (frozen) or ra2 (adds harder RA2 perturbations)",
    )
    _add_campaign_args(run, "crashlab-run-output")

    serve = sub.add_parser("serve", help="serve the local ChaosShop target")
    serve.add_argument("--port", type=int, default=3000)

    view = sub.add_parser(
        "view",
        help="write a local, offline results dashboard from evidence.json files and open it",
        description=(
            "Build a single self-contained HTML dashboard from one or more evidence.json files "
            "(or folders containing them). Works offline: no hosting, no login, no network calls."
        ),
    )
    view.add_argument(
        "paths",
        nargs="*",
        help="evidence.json files or folders (default: crashlab-demo-output, then crashlab-run-output)",
    )
    view.add_argument("--output", default=None, help="HTML file to write (default: crashlab-view.html next to the first evidence file)")
    view.add_argument("--no-open", action="store_true", help="do not open the dashboard in a browser")
    view.add_argument("--serve", action="store_true", help="also serve the dashboard on 127.0.0.1 until Ctrl+C")
    view.add_argument("--port", type=int, default=8765, help="port for --serve (default 8765)")

    add_gate_parser(sub)

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if getattr(args, "trials", 1) < 1:
        raise SystemExit("--trials must be at least 1")
    return {"demo": cmd_demo, "run": cmd_run, "serve": cmd_serve, "view": cmd_view, "gate": cmd_gate}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
