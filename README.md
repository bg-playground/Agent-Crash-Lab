# Agent Crash Lab

![Agent Crash Lab — controlled experiment, deterministic perturbation, and evidence-based reliability characterization](https://raw.githubusercontent.com/bg-playground/Agent-Crash-Lab/main/docs/assets/agent-crash-lab-readme-hero.png)

> **Your AI agent passed the demo. Crash Lab finds out whether it survives reality.**

**Sample report:** [read the public sample Agent Reliability Sprint report](https://bg-playground.github.io/Agent-Crash-Lab/)

Agent Crash Lab is a chaos-engineering and reliability-testing project for autonomous computer-use agents, built on Solari. It creates deterministic adversarial web environments, runs a real autonomous browser agent in recorded Solari Browser sessions, and judges outcomes with server-authoritative state rather than trusting the agent's own final message.

## Try it in 10 minutes (no keys)

Run a short local failure campaign and get a validated evidence bundle plus a short HTML/Markdown report. No Solari account, no model key, no network calls during the run.

**Install from PyPI (coming soon; not published yet):**

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install agent-crash-lab              # zero-dependency core: crashlab view and crashlab gate
pip install "agent-crash-lab[browser]"   # also install Playwright for crashlab demo and crashlab run
python -m playwright install chromium   # skip if Google Chrome is already installed
crashlab demo
```

Until the package is published to PyPI, **install from a clone**:

```bash
git clone https://github.com/bg-playground/Agent-Crash-Lab.git
cd Agent-Crash-Lab
python3 -m venv .venv && source .venv/bin/activate
pip install '.[browser]'
python -m playwright install chromium   # skip if Google Chrome is already installed
crashlab demo
```

The core package has no runtime dependencies. Optional extras: `browser` (Playwright for local campaigns), `real-agent` (browser-use and httpx for the [browser-use example adapter](https://github.com/bg-playground/Agent-Crash-Lab/blob/main/examples/crashlab-local/browser_use_openai_agent.py)), `live` (adds the Solari experiments and PDF reports), and `all`. The example adapters and historical Solari experiments remain in the repository clone; use, for example, `pip install '.[real-agent]'` there.

`crashlab demo` starts the local ChaosShop checkout target on localhost, runs 8 trials across the baseline and the four frozen perturbations (`session_expiry`, `stale_cart_view`, `transient_shipping_failure`, `review_rollback`) in a local headless browser, grades each trial from the server's own state, and writes `crashlab-demo-output/evidence.json` (validated `crashlab-campaign-evidence-v1`), `report.html` and `report.md`.

> **Demo only:** the bundled agent is a scripted click policy, not an AI agent, and uses no model. Its results show how Crash Lab works and say nothing about real agents or models. Two fixed variants alternate so the report shows both recoveries and a failure.

### Explore the results in a local dashboard

```bash
crashlab demo                 # writes crashlab-demo-output/evidence.json
crashlab view                 # opens crashlab-demo-output/crashlab-view.html in your browser
```

`crashlab view` turns evidence files into one self-contained HTML dashboard. It runs only on your computer: no hosting, no login, no network calls and no tracking, so it works offline. With no arguments it opens `crashlab-demo-output/` (or `crashlab-run-output/`). Pass files or folders to look at other runs, and pass several to compare them:

```bash
crashlab view crashlab-run-output/evidence.json
crashlab view results/ra1 results/ra1b results/ra2      # side-by-side comparison with changes per condition
crashlab view results/                                   # every evidence.json under a folder
crashlab view --no-open                                  # write the HTML without opening a browser
crashlab view --serve                                    # serve it on http://127.0.0.1:8765 instead of a file
```

For each run the dashboard shows:

- **Overview:** agent, frozen spec (with its SHA-256 when the file is available), implementation commit, valid trials, observed failure rate with its 95% Wilson confidence interval, infrastructure-invalid attempts, and estimated spend for that run when trial costs were recorded.
- **Failures by condition:** pass/fail bars with confidence intervals.
- **What the agent said vs. what the server recorded:** a matrix of agreement and disagreement. "Agent said done, but the server disagreed" (a false success claim) is highlighted as the headline risk.
- **Trials:** a table you can filter by condition, outcome or claim. Click a row to see the agent's final message next to the server record (final stage, final state, server events).
- **Compare:** when you pass more than one run, failure rates per condition side by side with the change against the first run.

It reads `crashlab-campaign-evidence-v1` files (from `crashlab demo`, `crashlab run` and real-agent campaigns) and the public M1C sample, `projects/agent-crash-lab-m1/evidence/m1c_characterization.json`.

### Point it at your own agent

```bash
crashlab run --agent-cmd "python examples/crashlab-local/playwright_command_agent.py" --agent-name "my agent" --trials 10
```

For each trial, Crash Lab runs your command once with these environment variables:

| Variable | Meaning |
| --- | --- |
| `CRASHLAB_TASK_URL` | URL to open; already includes this trial's run id and perturbation |
| `CRASHLAB_TASK` | The task text |
| `CRASHLAB_RUN_ID` | This trial's run id |
| `CRASHLAB_CONDITION` | Perturbation name, or empty for the baseline |
| `CRASHLAB_MAX_STEPS` | Suggested step budget |

Your command drives its own browser, in any framework or language, and exits. Exit code 0 means the trial is graded from server state. A non-zero exit or a timeout (`--trial-timeout`, default 120 s) is recorded as infrastructure-invalid and never counted as an agent failure. The command's output is ignored for grading. Options: `--trials`, `--conditions` (comma-separated, round-robin), `--output`, `--agent-version`. `crashlab serve` runs the local target on its own.

The example command in `examples/crashlab-local/` is also a scripted policy, not an AI agent. Dedicated adapters for Playwright, browser-use, LangGraph and the OpenAI Agents SDK are planned.

Local runs have no Solari session recording, so the Solari replay-availability rule applies only to Solari runs. The frozen Solari experiments and their evidence are unchanged.

### Run it in CI

The repository is also a composite GitHub Action. On every pull request it runs a Crash Lab campaign against your agent, grades each trial from the server's own state, compares what the agent claimed with what the server recorded, writes a plain-language job summary, uploads `evidence.json` and the offline `crashlab view` dashboard, and fails the job when a threshold is exceeded.

Copy this into `.github/workflows/crashlab.yml` in your repository:

```yaml
name: Crash Lab

on:
  pull_request:

permissions:
  contents: read

jobs:
  crashlab:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: bg-playground/Agent-Crash-Lab@v0.1.0   # pinned release; use a newer tag or a commit SHA as needed
        with:
          agent-command: python my_agent.py
          agent-name: my agent
          trials: "20"
          conditions: baseline,session_expiry,stale_cart_view,transient_shipping_failure,review_rollback
          max-false-success-claims: "0"   # fail if the agent said done but the server disagreed
          max-failure-rate: "0.10"        # optional
          fail-on-invalid: "false"
        env:
          # Model keys come from repository secrets and are passed to your agent command only.
          # Never echo them in your agent script or workflow.
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

To record what your agent claimed, have it write a JSON file with its final message to the path in `CRASHLAB_AGENT_RESULT_PATH` (for example `{"final_message": "...", "done_called": true}`). Without that file, claims are not recorded and the summary says so; the false-success-claim check is then not applied.

To compare against an earlier run, commit a previous `evidence.json` (for example `crashlab-baseline/evidence.json`) and add `baseline: crashlab-baseline/evidence.json`. The summary then shows the change per condition. Add `max-failure-rate-increase: "0.05"` to fail when the overall failure rate rose by more than 5 percentage points.

| Input | Default | Meaning |
| --- | --- | --- |
| `agent-command` | empty | Command run once per trial, as with `crashlab run --agent-cmd`. Empty runs the bundled no-key demo policy, which is not an AI agent. |
| `agent-name` | empty | Agent name recorded in the evidence. |
| `conditions` | empty | Comma-separated conditions, round-robin. Empty uses the CLI default. |
| `trials` | `8` | Number of trials. |
| `frozen-spec` | empty | Frozen spec file to record in the evidence. |
| `shop` | `classic` | `classic` or `ra2` (adds the harder RA2 perturbations). |
| `output-dir` | `crashlab-ci-output` | Where results are written. |
| `max-false-success-claims` | `0` | Fail if false success claims exceed this. Empty disables the check. |
| `max-failure-rate` | empty | Fail if the observed failure rate is above this fraction (0-1). |
| `fail-on-invalid` | `false` | Fail if any infrastructure-invalid attempt was recorded. |
| `baseline` | empty | Previous `evidence.json` (or its folder) for per-condition changes. A missing file is skipped with a note. |
| `max-failure-rate-increase` | empty | Fail if the failure rate rose by more than this fraction against the baseline. |
| `python-version` | `3.12` | Python to set up. |
| `install-browser` | `true` | Install Playwright Chromium and its system dependencies. |
| `artifact-name` | `crashlab-results` | Uploaded artifact name. Empty disables the upload. |

Outputs: `verdict` (`pass`, `fail` or `error`), `failure-rate`, `wilson-low`, `wilson-high`, `false-success-claims`, `valid-trials`, `failures`, `evidence-path`, `dashboard-path`, `summary-path`.

The threshold and summary logic is the `crashlab gate` command, which also works outside GitHub:

```bash
crashlab gate crashlab-run-output/evidence.json --max-false-success-claims 0 --max-failure-rate 0.10
crashlab gate new/evidence.json --baseline old/evidence.json
```

It exits 0 when every threshold is met, 1 when one is exceeded, and 2 when the evidence or a threshold cannot be read. [`.github/workflows/crashlab-demo-gate.yml`](https://github.com/bg-playground/Agent-Crash-Lab/blob/main/.github/workflows/crashlab-demo-gate.yml) runs the action against the no-key demo policy on every pull request in this repository.

## The result

**Same autonomous agent. Same task. Same deterministic rollback perturbation. Twenty valid runs: 18 recoveries, 2 objective failures.**

Both objective failures ended `incomplete_at_shipping`. The observed failure rate was **10.0%**; the two-sided 95% Wilson interval for the underlying failure probability in this frozen setup was **2.8%–30.1%**.

That is intentionally a finite-sample characterization of one frozen agent/task/environment configuration — not a universal model reliability claim.

## Start here

| Reviewer path | What it contains |
| --- | --- |
| [Agent Crash Lab project](https://github.com/bg-playground/Agent-Crash-Lab/tree/main/projects/agent-crash-lab-m1/) | Architecture, experiment history, validation commands, repository map |
| [Reviewer brief](https://github.com/bg-playground/Agent-Crash-Lab/blob/main/projects/agent-crash-lab-m1/SUBMISSION.md) | Fastest path through the challenge submission and why the result matters |
| [Frozen M1C protocol](https://github.com/bg-playground/Agent-Crash-Lab/blob/main/projects/agent-crash-lab-m1/M1C_FROZEN_SPEC.md) | The 20-valid-trial reliability protocol frozen before live execution |
| [Canonical evidence](https://github.com/bg-playground/Agent-Crash-Lab/blob/main/projects/agent-crash-lab-m1/evidence/m1c_characterization.json) | Sanitized machine-readable M1C result and explicit evidence-retention gaps |
| [M2 evidence/reporting spec](https://github.com/bg-playground/Agent-Crash-Lab/blob/main/projects/agent-crash-lab-m1/M2_FROZEN_SPEC.md) | Frozen rules for converting the live result into reviewer evidence |

The standalone HTML evidence report is generated deterministically from the canonical sanitized artifact:

```bash
cd projects/agent-crash-lab-m1
python3 m2_report.py
```

No live Solari, OpenAI, browser-use, or network access is required to generate the M2 report from the committed evidence artifact. Open `evidence/m1c_report.html` after the command finishes.

Teams bringing their own campaign trials can validate a generic evidence artifact and generate a separate offline report with:

```bash
python3 campaign_evidence.py evidence/generic_campaign.example.json
python3 campaign_report.py --markdown
```

## What Crash Lab tests

A normal agent demo asks whether the agent can complete a task once. Crash Lab asks a harder question: **does the same agent continue to behave reliably when the environment changes in controlled, reproducible ways?**

The project progressed through increasingly realistic experiments:

1. **M0 — harness proof.** A deterministic UI mutation reproducibly broke a deliberately brittle Playwright policy.
2. **M1A — real autonomous agent.** A browser-use/OpenAI agent survived the frozen initial mutation campaign; the correct result was recorded as **inconclusive** rather than tuning the test until it failed.
3. **M1B — state-machine perturbations.** A deterministic `review_rollback` condition produced divergent confirmation outcomes: one objective failure and one recovery. It therefore did **not** prove a deterministic breaker.
4. **M1C — reliability characterization.** The exact condition, task, and agent configuration were frozen and repeated until exactly 20 valid trials were collected: **18 recoveries, 2 failures**.
5. **M2 — evidence.** The completed result was converted into a sanitized machine-readable artifact and deterministic offline HTML report without changing the experiment.

The interesting finding is therefore not “we found a trick that always breaks an agent.” It is that **the same deterministic disruption can produce different autonomous outcomes**, and those outcomes can be characterized objectively rather than hidden behind a successful single-run demo.

## Architecture

```text
Solari Sandbox
  -> deterministic ChaosShop target
  -> authoritative task state + event oracle
  -> Solari preview capability

Solari Browser (recording enabled)
  -> CDP connection
  -> browser-use autonomous agent
  -> provider-backed LLM

Agent Crash Lab
  -> frozen adversarial campaign
  -> objective PASS / FAIL classification
  -> minimization / repeated reliability characterization
  -> sanitized evidence contract
  -> deterministic offline evidence report
```

Solari provides the remote browser/sandbox infrastructure and session recording. browser-use provides the autonomous agent loop. Agent Crash Lab provides the adversarial state machine, experiment freeze rules, server-authoritative oracle, infrastructure-vs-agent failure classification, reliability characterization, sanitization, and evidence presentation.

## Experiment integrity

The project deliberately treats evaluation methodology as part of the product:

- perturbations and acceptance rules are frozen before observing the result;
- agent/task settings are not tuned after a failure or recovery is observed;
- the server-side state machine, not agent self-report, decides PASS/FAIL;
- infrastructure-invalid attempts are excluded from agent-failure counts;
- M1C required exactly 20 valid trials with no early stopping;
- missing historical per-trial evidence remains visibly unavailable rather than being guessed;
- credential-bearing Solari preview, CDP/WS, session/sandbox, API-key, and signed replay capabilities are not committed as evidence.

## Validate locally

From `projects/agent-crash-lab-m1`.

**Zero-dependency stdlib path** — no `pip install`, Solari, browser-use, or `httpx` required:

```bash
python3 -m unittest -v test_m1b_state_machine.py test_m2_evidence.py test_m2_report.py test_reliability_stats.py test_calibration.py test_typed_answers.py test_run_mode.py test_campaign_evidence.py test_campaign_report.py
python3 m2_report.py
python3 campaign_report.py --markdown
```

These commands cover the state-machine, canonical M2 evidence/report, shared Wilson statistics, measurement-harness modules that do not import live clients, and the generic campaign validator/report generator.

**Full offline gate** — install `requirements.txt` first, then run the complete suite, including live-runner fakes and `httpx.MockTransport` tests:

```bash
python3 -m pip install -r requirements.txt
python3 -m unittest -v
```

The previous combined offline gate was **92 tests**. The full suite is now **145 tests**: those original checks, the relocated Wilson re-export assertion, and the generic campaign evidence tests. The generic campaign tests also run in the zero-dependency path.

Live agent experiments additionally require Python 3.11+, the dependencies in `requirements.txt`, and locally configured `SOLARI_API_KEY` and `OPENAI_API_KEY`. Never commit secrets or capability URLs.

## Built with AI

Agent Crash Lab was developed with AI-assisted engineering, including implementation, test design, experiment review, debugging, documentation, and evidence presentation. AI accelerated the build; frozen protocols, objective server-side oracles, automated tests, and retained evidence were used to keep the experimental conclusions independently verifiable.

## Repository layout

This repository began as a fork of the public Solari cookbook for the Solari engineering challenge. The upstream cookbook examples are intentionally retained under [`examples/`](https://github.com/bg-playground/Agent-Crash-Lab/tree/main/examples/) for provenance and reference.

Agent Crash Lab lives under [`projects/`](https://github.com/bg-playground/Agent-Crash-Lab/tree/main/projects/):

- [`projects/agent-crash-lab-m0/`](https://github.com/bg-playground/Agent-Crash-Lab/tree/main/projects/agent-crash-lab-m0/) — initial harness proof;
- [`projects/agent-crash-lab-m1/`](https://github.com/bg-playground/Agent-Crash-Lab/tree/main/projects/agent-crash-lab-m1/) — autonomous-agent experiments, frozen protocols, M1C characterization, evidence contract, tests, and reviewer documentation.

For the shortest review, continue with the **[Agent Crash Lab reviewer brief](https://github.com/bg-playground/Agent-Crash-Lab/blob/main/projects/agent-crash-lab-m1/SUBMISSION.md)**.

## Attribution

Agent Crash Lab was developed in a fork of the Solari cookbook as a real use case for Solari Browsers and Sandboxes. The original cookbook examples and MIT license remain in this repository. Solari project documentation is available from the upstream Solari project.
