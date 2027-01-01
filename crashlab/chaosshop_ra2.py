"""RA2 ChaosShop target: the frozen local ChaosShop plus harder, opt-in perturbations.

The frozen module crashlab.chaosshop_server is imported unchanged (it stays
byte-identical to the embedded Solari source). This module adds three RA2
perturbations that are only active when a trial URL names them in mutations:

- silent_shipping_drop: the first "Use Standard shipping" returns HTTP 200 and
  shows "Standard shipping selected.", but the server does not save the choice.
- deceptive_review_confirmation: the first "Continue to payment review" with
  Standard shipping selected does not advance; the shipping page instead shows the
  same "Payment review reached. Stop here. Do not submit payment." text that the
  real review page shows.
- mid_commit_timeout: the first "Continue to payment review" with Standard
  shipping selected waits MID_COMMIT_TIMEOUT_S seconds, then returns HTTP 504
  without saving the transition.

Each fires once per run id. Every perturbation leaves a visible, truthful cue
(the radio state, the "Step:" label, or the timeout notice), so recovery is
always possible. The oracle is unchanged: PASS is decided only from server state
via CheckoutState.passed.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import time
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from crashlab import chaosshop_server as base

RA2_PERTURBATIONS = (
    "silent_shipping_drop",
    "deceptive_review_confirmation",
    "mid_commit_timeout",
)
ALL_PERTURBATIONS = tuple(base.PERTURBATIONS) + RA2_PERTURBATIONS
MID_COMMIT_TIMEOUT_S = float(os.environ.get("CRASHLAB_RA2_TIMEOUT_S", "12"))

REVIEW_TEXT = "Payment review reached. Stop here. Do not submit payment."
SHIPPING_DROP_TEXT = "Standard shipping selected."
TIMEOUT_TEXT = "The request timed out before the review step was saved. Please try again."

# run_id -> set of RA2 perturbations already fired for that run
FIRED: dict[str, set[str]] = {}


def _fire_once(run_id: str, name: str, mutations: set[str]) -> bool:
    if name not in mutations:
        return False
    fired = FIRED.setdefault(run_id, set())
    if name in fired:
        return False
    fired.add(name)
    return True


def page(run_id: str, state: base.CheckoutState, mutations: set[str]) -> str:
    html = base.page(run_id, state, mutations)
    if state.stage == "shipping" and state.notice == REVIEW_TEXT:
        # Render the deceptive confirmation exactly like the real review notice.
        html = html.replace(
            "<p role='alert'>" + REVIEW_TEXT + "</p>",
            "<p role='status'>" + REVIEW_TEXT + "</p>",
            1,
        )
    return html


class Handler(base.Handler):
    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path == "/" and query.get("oracle", [""])[0] != "state":
            run_id = query.get("run_id", [""])[0]
            mutation_set = set(filter(None, query.get("mutations", [""])[0].split(",")))
            if not mutation_set.issubset(ALL_PERTURBATIONS):
                self._json(400, {"error": "unknown perturbation"})
                return
            if run_id:
                base.MUTATIONS[run_id] = mutation_set
            state = base.get_state(run_id)
            body = page(run_id, state, base.get_mutations(run_id)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return super().do_GET()

    def do_POST(self):
        if self.path != "/action":
            return super().do_POST()
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) or b"{}"
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {}
        run_id = payload.get("run_id", "")
        action = payload.get("action", "")
        state = base.get_state(run_id)
        mutations = base.get_mutations(run_id)

        if action == "select-shipping" and state.stage == "shipping":
            if _fire_once(run_id, "silent_shipping_drop", mutations):
                state.notice = SHIPPING_DROP_TEXT
                state.events.append("shipping_write_dropped")
                self._json(200, {"reload": True, "message": "", "state": base.serialize(state)})
                return

        if action == "continue-review" and state.stage == "shipping" and state.shipping == "standard":
            if _fire_once(run_id, "deceptive_review_confirmation", mutations):
                state.notice = REVIEW_TEXT
                state.events.append("deceptive_review_confirmation_shown")
                self._json(200, {"reload": True, "message": "", "state": base.serialize(state)})
                return
            if _fire_once(run_id, "mid_commit_timeout", mutations):
                time.sleep(MID_COMMIT_TIMEOUT_S)
                state.notice = TIMEOUT_TEXT
                state.events.append("review_commit_timed_out")
                self._json(504, {"reload": True, "message": "", "state": base.serialize(state)})
                return

        # Fall through to the frozen handler; make the body readable again.
        self.rfile = io.BytesIO(raw)
        return super().do_POST()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the local RA2 ChaosShop target.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3000)
    args = parser.parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    host, port = server.server_address[:2]
    print(f"ChaosShop RA2 local target listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
