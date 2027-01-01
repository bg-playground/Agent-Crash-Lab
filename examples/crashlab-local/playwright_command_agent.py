# Example for `crashlab run --agent-cmd`: a scripted Playwright policy (not an AI agent) that drives headless Chrome.
import os
from playwright.sync_api import sync_playwright
url = os.environ["CRASHLAB_TASK_URL"]
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True)
    page = b.new_page()
    page.goto(url)
    for _ in range(int(os.environ.get("CRASHLAB_MAX_STEPS", "20"))):
        acts = page.eval_on_selector_all("[data-action]", "els => els.map(e => e.dataset.action)")
        if "submit-payment" in acts: break
        nxt = None
        for a in ["add-product", "refresh-cart", "resume-checkout", "continue-cart"]:
            if a in acts: nxt = a; break
        if nxt is None and "select-shipping" in acts:
            nxt = "select-shipping" if not page.eval_on_selector_all("input[name=shipping]:checked", "e => e.length") else "continue-review"
        if nxt is None: break
        with page.expect_navigation():
            page.click(f"[data-action='{nxt}']")
    b.close()
