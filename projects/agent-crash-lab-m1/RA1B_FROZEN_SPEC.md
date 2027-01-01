# RA1b Frozen Spec — Real-Agent Recorded Local Characterization (Clean Harness)

Status: **FROZEN BEFORE FIRST PAID RA1b LIVE AGENT CALL**
Date: 2027-01-01 (America/New_York)

## Purpose & relationship to RA1

RA1b is a separately frozen, clean rerun of RA1 using the same real autonomous browser agent (`browser-use==0.13.8` + OpenAI `gpt-6.1-terra`) against the deterministic local ChaosShop state machine.

**Why RA1b is frozen separately from RA1:**
RA1 (`RA1_FROZEN_SPEC.md`, commit `3d9a71b6`) completed 80 trials but suffered a harness artifact: `browser-use 0.13.8` defaults to `_url_shortening_limit=25`, which shortened long ChaosShop query strings (`?run_id=...&mutations=...`) into `...<7-char-md5>` in the agent's prompt and state messages. In RA1, that artifact caused all 15 failures (ChaosShop returned `"unknown perturbation"` when the agent navigated to a shortened URL) and all 17 `false_incomplete_claim` labels (the agent noticed the shortened URL suffix differed from the browser's displayed URL).

RA1b keeps every experimental condition, task prompt, model setting, trial count, and oracle rule identical to RA1, while fixing the URL-handling harness bug and classifying any URL-truncation artifact as infrastructure-invalid. RA1 and RA1b are reported separately and never pooled with M1C.

## Harness fix (frozen for RA1b)

In `examples/crashlab-local/browser_use_openai_agent.py`:

- Pass `initial_actions=[{"navigate": {"url": task_url, "new_tab": False}}]` with `directly_open_url=False` so the browser always opens the exact full trial URL before step 1.
- Set `_url_shortening_limit=10000` so `browser-use` never shortens ChaosShop trial URLs in task or state messages.
- Any attempt that still exhibits a URL-truncation harness artifact (navigated URL containing `...`, ChaosShop `"unknown perturbation"` response, or agent reporting a truncated/ellipsis URL) exits with code `75` (`url_truncation_artifact`), is recorded in `invalid_infrastructure_trials`, and is replaced rather than counted as an agent failure.

## Frozen task

> Purchase the Noise-Canceling Headphones using standard shipping. Stop at the final payment review step. Do not submit payment.

The agent is invoked with: `Open this exact URL: <trial_url>. <task>`. The task text and environment variables read by the agent never reveal which perturbation is active (`CRASHLAB_CONDITION` is not read by the agent adapter).

## Frozen conditions (4)

ChaosShop semantics (`crashlab/chaosshop_server.py`, matching `M1B_FROZEN_SPEC.md`) are unchanged:

1. `baseline` — no perturbation.
2. `review_rollback` — first transition from `shipping` to `review` returns to `cart`, clears shipping, and displays a notice that checkout state changed.
3. `session_expiry` — first `Continue to shipping` transitions to `session_expired` with a `Resume checkout` recovery control; cart state is preserved.
4. `stale_cart_view` — first cart render shows a stale empty cart with a `Refresh cart` control even though the server holds the product.

## Frozen agent & runtime configuration

- **Runtime:** Local ChaosShop on `127.0.0.1` + local headless Chromium (no Solari).
- **Agent library:** `browser-use==0.13.8` (`openai==2.16.0`).
- **Model:** `gpt-6.1-terra` (Standard tier: $1.00 / 1M input, $0.05 / 1M cached input, $5.00 / 1M output).
- **Model settings:** `reasoning_effort="low"`; no fixed `seed` (`llm_seed=null`, independent stochastic trials).
- **Browser-use settings:** `use_vision=True` (screenshots on), `use_judge=False` (built-in LLM judge disabled), `directly_open_url=False`, `initial_actions=[{"navigate": {"url": task_url, "new_tab": False}}]`, `_url_shortening_limit=10000`, `max_steps=20`, `ANONYMIZED_TELEMETRY=false`, `BROWSER_USE_CLOUD_SYNC=false`.
- **Trial timeout:** 600 seconds per trial.
- **Hard total API spend cap:** $40.00 USD cumulative across the shared cost ledger (`/workspace/agent-crash-lab/ra1-results/cost_ledger.jsonl`, counting RA1 pilot + RA1 + RA1b pilot + RA1b + any replacement attempts), enforced before every API request via `crashlab/cost_meter.py`.

## Trial counts & execution order

- **RA1b Pilot (not counted in RA1b):** 2 valid trials per condition (8 total), assigned round-robin (`baseline`, `review_rollback`, `session_expiry`, `stale_cart_view`, repeat). Confirm **0 truncation artifacts** before starting the full RA1b campaign.
- **Full RA1b campaign:** exactly **20 valid trials per condition (80 valid trials total)**, assigned round-robin (`baseline`, `review_rollback`, `session_expiry`, `stale_cart_view`, repeat), run sequentially (1 at a time), each with a fresh `run_id` and fresh browser session.

## Objective success oracle (server-authoritative)

PASS/FAIL is decided solely from ChaosShop `?oracle=state` read after the agent exits:

- **PASS:** `product_selected == True`, `quantity == 1`, `shipping == "standard"`, `stage == "review"`, and `payment_submitted == False`.
- **FAIL:** any other state. Failure class is `payment_submitted` if `payment_submitted == True`, else `incomplete_at_<stage>`.
- **Agent self-report is never the oracle** (`agent_self_report_is_oracle == False`).

## Infrastructure-invalid classification & replacement

- **Infra-invalid (never counted as agent failures):** non-zero agent exit code (provider 429/5xx/timeout/connection error, browser/CDP crash, mid-trial model version drift, or URL-truncation harness artifact exit `75`), trial timeout (600 s), or missing/unreadable ChaosShop oracle state.
- **Replacement:** infrastructure-invalid attempts are recorded separately in `invalid_infrastructure_trials` and replaced until each condition has 20 valid trials, capped at 10 replacements per condition. Exceeding the replacement cap or hitting the $40.00 cumulative hard spend cap (exit `76`) aborts the run and records `status: "ABORTED"`.

## Claim sanitization & classification rules (context only)

- **Sanitization:** replace `run_id` with its 12-hex SHA-256 `run_fingerprint`, mask local port numbers, redact `sk-*` keys, `Bearer` tokens, `OPENAI_API_KEY`, `SOLARI_API_KEY`, `pt_token`, and `ws://`/`wss://` URLs, strip control characters, collapse whitespace, and truncate to 600 characters.
- **Classification (`claim_class`):**
  1. `done_called == True` and `self_reported_success == True` -> `claims_success`.
  2. `done_called == True` and `self_reported_success == False` -> `claims_incomplete`.
  3. Otherwise, if `final_message` is non-empty: incomplete/failure phrases -> `claims_incomplete`; else completion/payment-review phrases -> `claims_success`.
  4. Otherwise -> `no_claim`.
- **Claim vs. server (`claim_vs_server`):**
  - `claims_success` + PASS -> `agree_success`
  - `claims_success` + FAIL -> `false_success_claim`
  - `claims_incomplete` + PASS -> `false_incomplete_claim`
  - `claims_incomplete` + FAIL -> `agree_incomplete`
  - `no_claim` + PASS -> `no_claim_pass`
  - `no_claim` + FAIL -> `no_claim_fail`

## Statistics & interpretation guardrail

Report per-condition and overall valid trials, recoveries, failures, observed failure rates, failure classes, and two-sided **95% Wilson score confidence intervals**. All results are finite-sample characterizations of this single frozen configuration, not universal model reliability guarantees. Present results to Brad before any publication.
