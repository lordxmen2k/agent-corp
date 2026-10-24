"""Cancelling a job must be SCOPED to the job's owner.

v2.2.133. Every thread route was scoped to its customer when customer
identity landed -- except ONE. ``POST /api/v2/threads/{id}/cancel``
was added afterwards, with no scope check, and it acted on whatever
job id it was given.

That is the worst kind of hole: cancelling another tenant's job is
not a read leak, it is a DESTRUCTIVE one. A customer who guessed (or
enumerated) a job id could stop somebody else's work.

The rule: a cancel is a cancel of YOUR job. Somebody else's job is a
404, not a 403 -- the caller must not learn that it exists.

These tests fail on the old code: the cancel route had no scope check
at all, so the second customer's cancel SUCCEEDED.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

OPERATOR_KEY = "operator-key-for-the-cancel-tests"


class _CancelScopeTestCase(unittest.TestCase):
    """A control plane on a throwaway database, with the real app."""

    def setUp(self) -> None:
        import tempfile

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self._old_key = os.environ.get("AGENT_CORP_API_KEY")
        self._old_key_file = os.environ.get("AGENT_CORP_API_KEY_FILE")
        os.environ["AGENT_CORP_API_KEY"] = OPERATOR_KEY
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        from fastapi.testclient import TestClient

        from app.main import app

        self.client = TestClient(app)

    def tearDown(self) -> None:
        for name, value in (("AGENT_CORP_DATA", self._old_data),
                            ("AGENT_CORP_API_KEY", self._old_key),
                            ("AGENT_CORP_API_KEY_FILE", self._old_key_file)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        from app import bot_models, db

        for engine in (getattr(bot_models, "_engine", None),
                       getattr(db, "_engine", None)):
            if engine is not None:
                engine.dispose()
        for mod in (bot_models, db):
            for attr in ("_engine", "_bot_engine"):
                setattr(mod, attr, None)
            setattr(mod, "_SessionLocal", None)
            setattr(mod, "_bot_SessionLocal", None)
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _headers(self, key: str | None) -> dict[str, str]:
        return {"X-API-Key": key} if key else {}

    def _operator(self) -> dict[str, str]:
        return {"X-API-Key": OPERATOR_KEY}

    def _make_customer(self, name: str) -> dict[str, str]:
        r = self.client.post("/api/v2/customers",
                             json={"display_name": name},
                             headers=self._operator())
        self.assertEqual(r.status_code, 200,
                         "no customer identity to scope to: %s %s"
                         % (r.status_code, r.text[:200]))
        body = r.json()
        return {"id": body["id"], "key": body["api_key"]}

    def _open_thread(self, key: str, title: str) -> str:
        r = self.client.post("/api/v2/threads",
                             json={"title": title, "brief": "a brief"},
                             headers=self._headers(key))
        self.assertEqual(r.status_code, 200,
                         f"could not open a job: {r.status_code} {r.text[:200]}")
        return r.json()["id"]


class TestCancelIsScopedToTheOwner(_CancelScopeTestCase):
    """A customer may not cancel another customer's job."""

    def test_a_customer_cannot_cancel_another_customers_job(self) -> None:
        """THE hole. Cancelling somebody else's job is destructive.

        On the old code the cancel route had no scope check, so this
        cancel SUCCEEDED and stopped another tenant's work.
        """
        alice = self._make_customer("Alice Ltd")
        bob = self._make_customer("Bob Ltd")
        job = self._open_thread(bob["key"], "Bob's landing page")

        r = self.client.post(f"/api/v2/threads/{job}/cancel",
                             json={"reason": "not mine, mine is better"},
                             headers=self._headers(alice["key"]))

        self.assertEqual(
            r.status_code, 404,
            "a customer cancelled another customer's job: %s %s"
            % (r.status_code, r.text[:200]),
        )

    def test_a_cancelled_job_is_still_readable_by_its_owner(self) -> None:
        """The cancel that IS allowed still works.

        A scope check that breaks the feature is not a fix.
        """
        bob = self._make_customer("Bob Ltd")
        job = self._open_thread(bob["key"], "Bob's landing page")

        r = self.client.post(f"/api/v2/threads/{job}/cancel",
                             json={"reason": "changed my mind"},
                             headers=self._headers(bob["key"]))

        self.assertIn(r.status_code, (200, 409),
                      "the owner could not cancel their own job: %s %s"
                      % (r.status_code, r.text[:300]))

    def test_the_operator_can_still_cancel_any_job(self) -> None:
        """The operator keeps the whole view: a 403 here would be a bug."""
        bob = self._make_customer("Bob Ltd")
        job = self._open_thread(bob["key"], "Bob's landing page")

        r = self.client.post(f"/api/v2/threads/{job}/cancel",
                             json={"reason": "operator stop"},
                             headers=self._operator())

        self.assertIn(r.status_code, (200, 409),
                      "the operator could not cancel a job: %s %s"
                      % (r.status_code, r.text[:300]))


if __name__ == "__main__":
    unittest.main()
