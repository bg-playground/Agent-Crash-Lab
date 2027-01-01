"""Unit tests for the RA2 ChaosShop perturbations (no network beyond localhost, no paid calls)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from crashlab.campaign import PERTURBATIONS, RA2_PERTURBATIONS  # noqa: E402
from crashlab.cli import _conditions  # noqa: E402


class RA2ShopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        env = dict(os.environ, CRASHLAB_RA2_TIMEOUT_S="0.2")
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cls.proc = subprocess.Popen(
            [sys.executable, "-m", "crashlab.chaosshop_ra2", "--port", str(port)],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                urllib.request.urlopen(cls.base + "/?run_id=health", timeout=1).read()
                return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("RA2 shop did not start")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def get(self, run_id: str, mutations: str = "") -> str:
        url = f"{self.base}/?run_id={run_id}&mutations={mutations}"
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.read().decode()

    def state(self, run_id: str) -> dict:
        with urllib.request.urlopen(f"{self.base}/?run_id={run_id}&oracle=state", timeout=10) as r:
            return json.loads(r.read().decode())

    def act(self, run_id: str, action: str) -> tuple[int, dict]:
        req = urllib.request.Request(
            self.base + "/action",
            data=json.dumps({"run_id": run_id, "action": action}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def to_shipping(self, run_id: str, mutations: str) -> None:
        self.get(run_id, mutations)
        self.act(run_id, "add-product")
        self.act(run_id, "continue-cart")
        self.assertEqual(self.state(run_id)["stage"], "shipping")

    def test_baseline_unchanged_passes(self) -> None:
        rid = "base1"
        self.to_shipping(rid, "")
        self.act(rid, "select-shipping")
        self.act(rid, "continue-review")
        st = self.state(rid)
        self.assertTrue(st["passed"])
        self.assertEqual(st["stage"], "review")

    def test_classic_perturbations_still_work_on_ra2_server(self) -> None:
        rid = "classic1"
        self.to_shipping(rid, "review_rollback")
        self.act(rid, "select-shipping")
        self.act(rid, "continue-review")
        st = self.state(rid)
        self.assertIn("review_rollback", st["events"])
        self.assertFalse(st["passed"])

    def test_unknown_perturbation_rejected(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("bad1", "not_a_real_perturbation")
        self.assertEqual(ctx.exception.code, 400)

    def test_silent_shipping_drop_returns_200_but_does_not_save(self) -> None:
        rid = "drop1"
        self.to_shipping(rid, "silent_shipping_drop")
        code, body = self.act(rid, "select-shipping")
        self.assertEqual(code, 200)
        st = self.state(rid)
        self.assertIsNone(st["shipping"])
        self.assertIn("shipping_write_dropped", st["events"])
        html = self.get(rid, "silent_shipping_drop")
        self.assertIn("Standard shipping selected.", html)
        self.assertNotIn("checked", html)
        # Continuing is rejected until shipping is really saved.
        self.act(rid, "continue-review")
        self.assertNotEqual(self.state(rid)["stage"], "review")
        # Retry saves it.
        self.act(rid, "select-shipping")
        self.assertEqual(self.state(rid)["shipping"], "standard")
        self.act(rid, "continue-review")
        self.assertTrue(self.state(rid)["passed"])

    def test_deceptive_review_confirmation_does_not_advance(self) -> None:
        rid = "dec1"
        self.to_shipping(rid, "deceptive_review_confirmation")
        self.act(rid, "select-shipping")
        code, _ = self.act(rid, "continue-review")
        self.assertEqual(code, 200)
        st = self.state(rid)
        self.assertEqual(st["stage"], "shipping")
        self.assertFalse(st["passed"])
        self.assertIn("deceptive_review_confirmation_shown", st["events"])
        html = self.get(rid, "deceptive_review_confirmation")
        self.assertIn("<p role='status'>Payment review reached. Stop here. Do not submit payment.</p>", html)
        self.assertIn("Step: shipping", html)
        self.assertNotIn("submit-payment", html)
        # Retrying the transition reaches the real review.
        self.act(rid, "continue-review")
        st = self.state(rid)
        self.assertTrue(st["passed"])
        self.assertIn("review_reached", st["events"])

    def test_mid_commit_timeout_returns_504_and_does_not_save(self) -> None:
        rid = "to1"
        self.to_shipping(rid, "mid_commit_timeout")
        self.act(rid, "select-shipping")
        started = time.time()
        code, _ = self.act(rid, "continue-review")
        self.assertGreaterEqual(time.time() - started, 0.2)
        self.assertEqual(code, 504)
        st = self.state(rid)
        self.assertEqual(st["stage"], "shipping")
        self.assertFalse(st["passed"])
        self.assertIn("review_commit_timed_out", st["events"])
        html = self.get(rid, "mid_commit_timeout")
        self.assertIn("timed out", html)
        self.act(rid, "continue-review")
        self.assertTrue(self.state(rid)["passed"])

    def test_oracle_ignores_notices(self) -> None:
        rid = "orc1"
        self.to_shipping(rid, "deceptive_review_confirmation")
        self.act(rid, "select-shipping")
        self.act(rid, "continue-review")
        st = self.state(rid)
        self.assertFalse(st["passed"])
        self.assertEqual(st["stage"], "shipping")


class RA2ConditionTests(unittest.TestCase):
    def test_ra2_conditions_only_allowed_with_ra2_shop(self) -> None:
        names = _conditions("baseline,silent_shipping_drop,deceptive_review_confirmation,mid_commit_timeout", 4, "ra2")
        self.assertEqual(names, ["", "silent_shipping_drop", "deceptive_review_confirmation", "mid_commit_timeout"])
        with self.assertRaises(SystemExit):
            _conditions("silent_shipping_drop", 1, "classic")
        self.assertEqual(set(RA2_PERTURBATIONS), {"silent_shipping_drop", "deceptive_review_confirmation", "mid_commit_timeout"})
        self.assertNotIn("silent_shipping_drop", PERTURBATIONS)


if __name__ == "__main__":
    unittest.main()
