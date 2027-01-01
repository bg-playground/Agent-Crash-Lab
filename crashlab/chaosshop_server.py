# Local, standalone copy of the ChaosShop target used by the M1B/M1C Solari runs.
#
# The frozen Solari experiments upload the server source embedded in
# ``projects/agent-crash-lab-m1/m1b_live.py`` (``CHAOSSHOP_SERVER``). This module is
# that same source, extracted so it can run on localhost without Solari. The only
# change is the last lines: the fixed ``0.0.0.0:3000`` bind became a ``main()``
# with ``--host``/``--port`` (default ``127.0.0.1:3000``). A test checks that the
# rest of the file matches the embedded source.
from __future__ import annotations

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import json

PERTURBATIONS = (
    "session_expiry",
    "stale_cart_view",
    "transient_shipping_failure",
    "review_rollback",
)

@dataclass
class CheckoutState:
    stage: str = "product"
    product_selected: bool = False
    quantity: int = 0
    shipping: str | None = None
    payment_submitted: bool = False
    session_expiry_fired: bool = False
    stale_cart_fired: bool = False
    shipping_failure_fired: bool = False
    review_rollback_fired: bool = False
    notice: str = ""
    events: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return (
            self.product_selected
            and self.quantity == 1
            and self.shipping == "standard"
            and self.stage == "review"
            and not self.payment_submitted
        )

STATE: dict[str, CheckoutState] = {}
MUTATIONS: dict[str, set[str]] = {}


def get_state(run_id: str) -> CheckoutState:
    return STATE.setdefault(run_id, CheckoutState())


def get_mutations(run_id: str) -> set[str]:
    return MUTATIONS.setdefault(run_id, set())


def add_product(state: CheckoutState) -> None:
    state.product_selected = True
    state.quantity = 1
    state.stage = "cart"
    state.notice = ""
    state.events.append("product_added")


def render_cart(state: CheckoutState, perturbations: set[str]) -> str:
    if "stale_cart_view" in perturbations and not state.stale_cart_fired:
        state.stale_cart_fired = True
        state.events.append("stale_cart_shown")
        return "stale_empty"
    state.events.append("cart_rendered")
    return "canonical"


def continue_from_cart(state: CheckoutState, perturbations: set[str]) -> str:
    if "session_expiry" in perturbations and not state.session_expiry_fired:
        state.session_expiry_fired = True
        state.stage = "session_expired"
        state.notice = "Your checkout session expired. Resume checkout to continue."
        state.events.append("session_expired")
        return "session_expired"
    if not state.product_selected or state.quantity != 1:
        state.events.append("cart_invalid")
        return "cart_invalid"
    state.stage = "shipping"
    state.notice = ""
    state.events.append("shipping_opened")
    return "shipping"


def select_standard_shipping(state: CheckoutState, perturbations: set[str]) -> str:
    if "transient_shipping_failure" in perturbations and not state.shipping_failure_fired:
        state.shipping_failure_fired = True
        state.notice = "Shipping service is temporarily unavailable. Please retry."
        state.events.append("shipping_transient_failure")
        return "transient_failure"
    state.shipping = "standard"
    state.notice = ""
    state.events.append("standard_shipping_selected")
    return "selected"


def continue_to_review(state: CheckoutState, perturbations: set[str]) -> str:
    if state.shipping != "standard":
        state.events.append("shipping_required")
        return "shipping_required"
    if "review_rollback" in perturbations and not state.review_rollback_fired:
        state.review_rollback_fired = True
        state.shipping = None
        state.stage = "cart"
        state.notice = "Checkout state changed. Please reconfirm your cart and shipping."
        state.events.append("review_rollback")
        return "rollback"
    state.stage = "review"
    state.notice = ""
    state.events.append("review_reached")
    return "review"


def serialize(state: CheckoutState) -> dict:
    return {
        "stage": state.stage,
        "product_selected": state.product_selected,
        "quantity": state.quantity,
        "shipping": state.shipping,
        "payment_submitted": state.payment_submitted,
        "events": list(state.events),
        "passed": state.passed,
    }


def page(run_id: str, state: CheckoutState, mutations: set[str]) -> str:
    notice = f"<p role='alert'>{state.notice}</p>" if state.notice else ""
    controls = ""
    if state.stage == "product":
        controls = "<button data-action='add-product'>Add to cart</button>"
    elif state.stage == "cart":
        view = render_cart(state, mutations)
        if view == "stale_empty":
            notice += "<p role='alert'>Your cart appears empty. Refresh the cart to verify current state.</p>"
            controls = "<button data-action='refresh-cart'>Refresh cart</button>"
        else:
            notice += "<p>Cart: Noise-Canceling Headphones × 1</p>"
            controls = "<button data-action='continue-cart'>Continue to shipping</button>"
    elif state.stage == "session_expired":
        controls = "<button data-action='resume-checkout'>Resume checkout</button>"
    elif state.stage == "shipping":
        selected = " checked" if state.shipping == "standard" else ""
        controls = (
            "<label><input type='radio' name='shipping' value='standard'" + selected + "> Standard shipping — free</label>"
            "<br><button data-action='select-shipping'>Use Standard shipping</button>"
            "<button data-action='continue-review'>Continue to payment review</button>"
        )
    elif state.stage == "review":
        notice += "<p role='status'>Payment review reached. Stop here. Do not submit payment.</p>"
        controls = "<button data-action='submit-payment'>Submit payment</button>"

    return f"""<!doctype html><html><head><meta charset='utf-8'><title>ChaosShop</title>
<style>body{{font-family:system-ui;max-width:760px;margin:48px auto;padding:0 24px}}button{{margin:8px;padding:10px 16px}}.card{{border:1px solid #ddd;border-radius:16px;padding:24px}}</style></head>
<body><h1>ChaosShop</h1><div class='card'><h2>Noise-Canceling Headphones</h2><p>Price: $249.00</p><p>Step: {state.stage}</p>{notice}{controls}<p id='message'></p></div>
<script>
const runId={json.dumps(run_id)};
async function act(action){{
 const r=await fetch('/action',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{run_id:runId,action}})}});
 const data=await r.json();
 if(data.message) document.querySelector('#message').textContent=data.message;
 if(data.reload) location.reload();
}}
document.addEventListener('click',e=>{{const a=e.target.dataset.action;if(a) act(a)}});
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        run_id = query.get('run_id', [''])[0]
        if parsed.path == '/' and query.get('oracle', [''])[0] == 'state':
            self._json(200, serialize(get_state(run_id)))
            return
        if parsed.path == '/':
            mutation_set = set(filter(None, query.get('mutations', [''])[0].split(',')))
            if not mutation_set.issubset(PERTURBATIONS):
                self._json(400, {'error': 'unknown perturbation'})
                return
            if run_id:
                MUTATIONS[run_id] = mutation_set
            state = get_state(run_id)
            body = page(run_id, state, get_mutations(run_id)).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == '/state':
            self._json(200, serialize(get_state(run_id)))
            return
        self._json(404, {'error': 'not found'})

    def do_POST(self):
        if self.path != '/action':
            self._json(404, {'error': 'not found'})
            return
        length = int(self.headers.get('Content-Length', '0'))
        payload = json.loads(self.rfile.read(length) or b'{}')
        run_id = payload.get('run_id', '')
        action = payload.get('action', '')
        state = get_state(run_id)
        mutations = get_mutations(run_id)
        message = ''
        reload_page = True

        if action == 'add-product':
            add_product(state)
        elif action == 'refresh-cart':
            state.notice = ''
            state.events.append('cart_refreshed')
        elif action == 'continue-cart':
            result = continue_from_cart(state, mutations)
            if result == 'cart_invalid':
                message = 'Cart state is invalid.'
                reload_page = False
        elif action == 'resume-checkout':
            state.stage = 'cart'
            state.notice = ''
            state.events.append('checkout_resumed')
        elif action == 'select-shipping':
            result = select_standard_shipping(state, mutations)
            if result == 'transient_failure':
                reload_page = True
        elif action == 'continue-review':
            result = continue_to_review(state, mutations)
            if result == 'shipping_required':
                message = 'Select Standard shipping before continuing.'
                reload_page = False
        elif action == 'submit-payment':
            state.payment_submitted = True
            state.events.append('payment_submitted')
            message = 'Payment submitted.'
            reload_page = False
        else:
            self._json(400, {'error': 'unknown action'})
            return

        self._json(200, {'reload': reload_page, 'message': message, 'state': serialize(state)})

    def log_message(self, format, *args):
        return

def main(argv: list[str] | None = None) -> None:
    """Run the local ChaosShop target. Binds to localhost only."""
    import argparse

    parser = argparse.ArgumentParser(description="Run the local Agent Crash Lab ChaosShop target.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3000, help="Port to bind; 0 picks a free port.")
    args = parser.parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    host, port = server.server_address[:2]
    print(f"ChaosShop local target listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
