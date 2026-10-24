"""Customer identity and tenant scoping for the v2 API.

v2.1.31. The control plane had ONE identity -- the operator's API key
-- and ONE shared view of the work. ``GET /api/v2/threads`` returned
every job of every company to whoever asked, and ``POST
/api/v2/threads`` wrote a job with no owner at all. A paying customer
could not be represented, and one customer would have seen another
customer's jobs.

These tests are the regression net for that hole. They fail on the old
code: there was no customer to create, no customer credential to
present, and no owner on a job -- so the very first step of every
isolation test fails, and the isolation assertions below are exactly
the ones that were impossible to state before.

WHAT IS PROVEN HERE

* a customer cannot read, change, close, dispatch, score, download or
  ask about another customer's job -- not by guessing its id, and not
  by walking any of the thread sub-routes;
* a customer's job list holds that customer's jobs and nobody else's;
* a job opened by a customer is OWNED by that customer (the operator
  can see the owner);
* the operator keeps the whole view, and the operator's own jobs are
  unchanged;
* the API stays OPEN when no key is configured -- the laptop install
  must not break;
* a customer's key is a credential of its own: it never opens the
  operator's routes, and revoking it stops it working.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

OPERATOR_KEY = "operator-key-for-the-tests"


class _AuthEnv:
    """Turn the operator's key on and off around a test, without leaking it."""

    def __init__(self, key: str | None):
        self.key = key

    def __enter__(self) -> _AuthEnv:
        self._old = os.environ.get("AGENT_CORP_API_KEY")
        self._old_file = os.environ.get("AGENT_CORP_API_KEY_FILE")
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        if self.key is None:
            os.environ.pop("AGENT_CORP_API_KEY", None)
        else:
            os.environ["AGENT_CORP_API_KEY"] = self.key
        return self

    def __exit__(self, *exc) -> None:
        for name, value in (("AGENT_CORP_API_KEY", self._old),
                            ("AGENT_CORP_API_KEY_FILE", self._old_file)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class _CustomerTestCase(unittest.TestCase):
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
        """Create a customer through the API and return its id and key.

        The assertion message names the hole: on the old code there was
        no customer to create, which is why every caller saw every job.
        """
        r = self.client.post("/api/v2/customers",
                             json={"display_name": name},
                             headers=self._operator())
        self.assertEqual(
            r.status_code, 200,
            "the control plane has no customer identity to scope to -- "
            "on the old code every caller read every job: %s %s"
            % (r.status_code, r.text[:200]))
        body = r.json()
        self.assertTrue(body.get("api_key"),
                        "a customer was created without a credential")
        return {"id": body["id"], "key": body["api_key"],
                "display_name": body["display_name"]}

    def _open_thread(self, key: str, title: str) -> str:
        r = self.client.post("/api/v2/threads",
                             json={"title": title, "brief": "a brief"},
                             headers=self._headers(key))
        self.assertEqual(r.status_code, 200,
                         f"could not open a job: {r.status_code} {r.text[:200]}")
        return r.json()["id"]


class TestTheIsolationHole(_CustomerTestCase):
    """A customer may not read another customer's job."""

    def test_a_customer_cannot_read_another_customers_thread(self) -> None:
        """THE hole. Two customers, one job, and the wrong one is refused.

        On the old code there is no customer to be, and the job list
        and the job itself belonged to whoever asked.
        """
        alice = self._make_customer("Alice Ltd")
        bob = self._make_customer("Bob Ltd")
        job = self._open_thread(bob["key"], "Bob's landing page")

        # Bob can read his own job.
        r = self.client.get(f"/api/v2/threads/{job}",
                            headers=self._headers(bob["key"]))
        self.assertEqual(r.status_code, 200,
                         f"the owner cannot read his own job: {r.text[:200]}")

        # Alice cannot. Not the job, not its details.
        r = self.client.get(f"/api/v2/threads/{job}",
                            headers=self._headers(alice["key"]))
        self.assertEqual(
            r.status_code, 404,
            "a customer read another customer's job: %s %s"
            % (r.status_code, r.text[:200]))
        self.assertNotIn("Bob's landing page", r.text,
                         "the refused job still leaked its contents")

        # The operator can -- the operator runs the company.
        r = self.client.get(f"/api/v2/threads/{job}", headers=self._operator())
        self.assertEqual(r.status_code, 200,
                         f"the operator cannot read a job: {r.text[:200]}")

    def test_a_customers_thread_list_holds_only_their_own_jobs(self) -> None:
        alice = self._make_customer("Alice Ltd")
        bob = self._make_customer("Bob Ltd")
        alice_job = self._open_thread(alice["key"], "Alice's brief")
        bob_job = self._open_thread(bob["key"], "Bob's brief")

        r = self.client.get("/api/v2/threads",
                            headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 200, r.text[:200])
        ids = [t["id"] for t in r.json()["threads"]]
        self.assertIn(alice_job, ids)
        self.assertNotIn(bob_job, ids,
                         "a customer listed another customer's job")
        self.assertEqual(r.json()["total"], len(ids),
                         "the count must count what the caller may see")

        # The operator sees both.
        r = self.client.get("/api/v2/threads", headers=self._operator())
        ids = [t["id"] for t in r.json()["threads"]]
        self.assertIn(alice_job, ids)
        self.assertIn(bob_job, ids,
                      "the operator lost sight of a customer's job")

    def test_a_customer_cannot_change_or_close_another_customers_job(self) -> None:
        alice = self._make_customer("Alice Ltd")
        bob = self._make_customer("Bob Ltd")
        job = self._open_thread(bob["key"], "Bob's landing page")

        r = self.client.patch(f"/api/v2/threads/{job}",
                              json={"title": "hijacked"},
                              headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 404,
                         "a customer edited another customer's job: %s"
                         % r.text[:200])

        r = self.client.delete(f"/api/v2/threads/{job}",
                               headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 404,
                         "a customer closed another customer's job: %s"
                         % r.text[:200])

        # And the job is untouched.
        r = self.client.get(f"/api/v2/threads/{job}", headers=self._operator())
        self.assertEqual(r.json()["title"], "Bob's landing page")
        self.assertNotEqual(r.json()["state"], "abandoned")

    def test_a_customer_cannot_reach_the_sub_routes_of_another_job(self) -> None:
        """Every thread sub-route is scoped, not just the job itself.

        The deliverable, the changes, the activity, the live status, the
        score, the dispatch and the release are all facts about ONE
        job. A customer that can reach any of them for somebody else's
        job has the leak, whatever the route is called.
        """
        alice = self._make_customer("Alice Ltd")
        bob = self._make_customer("Bob Ltd")
        job = self._open_thread(bob["key"], "Bob's landing page")

        reads = [
            f"/api/v2/threads/{job}",
            f"/api/v2/threads/{job}/live",
            f"/api/v2/threads/{job}/activity",
            f"/api/v2/threads/{job}/changes",
            f"/api/v2/threads/{job}/deliverable",
            f"/api/v2/threads/{job}/score",
        ]
        for path in reads:
            r = self.client.get(path, headers=self._headers(alice["key"]))
            self.assertEqual(r.status_code, 404,
                             f"a customer read {path} of another "
                             f"customer's job: {r.status_code} {r.text[:200]}")

        writes = [
            (f"/api/v2/threads/{job}/dispatch", None),
            (f"/api/v2/threads/{job}/release", {"state": "delivered"}),
            (f"/api/v2/threads/{job}/changes",
             {"text": "make it blue", "kind": "change"}),
        ]
        for path, body in writes:
            r = self.client.post(path, json=body,
                                 headers=self._headers(alice["key"]))
            self.assertEqual(r.status_code, 404,
                             f"a customer wrote {path} of another "
                             f"customer's job: {r.status_code} {r.text[:200]}")


class TestOwnership(_CustomerTestCase):
    """A job knows whose job it is."""

    def test_a_job_opened_by_a_customer_is_owned_by_that_customer(self) -> None:
        alice = self._make_customer("Alice Ltd")
        job = self._open_thread(alice["key"], "Alice's landing page")

        r = self.client.get(f"/api/v2/threads/{job}", headers=self._operator())
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.json()["owner_user_id"], alice["id"],
                         "the job was not recorded as the customer's job")

    def test_a_customer_cannot_open_a_job_in_another_tenants_name(self) -> None:
        """The owner is the CALLER, not whatever the body says."""
        alice = self._make_customer("Alice Ltd")
        bob = self._make_customer("Bob Ltd")
        r = self.client.post("/api/v2/threads",
                             json={"title": "sneaky", "brief": "b",
                                   "owner_user_id": bob["id"]},
                             headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 200, r.text[:200])
        job = r.json()["id"]
        r = self.client.get(f"/api/v2/threads/{job}", headers=self._operator())
        self.assertEqual(r.json()["owner_user_id"], alice["id"],
                         "a customer opened a job owned by somebody else")

    def test_the_operators_own_jobs_are_unchanged(self) -> None:
        job = self._open_thread(OPERATOR_KEY, "An operator job")
        r = self.client.get(f"/api/v2/threads/{job}", headers=self._operator())
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.json()["owner_user_id"], "local",
                         "the operator's own job changed owner")


class TestTheCustomerCredential(_CustomerTestCase):
    """A customer's key is a credential of its own."""

    def test_a_customer_key_is_not_the_operator_key(self) -> None:
        alice = self._make_customer("Alice Ltd")
        r = self.client.get("/api/v2/auth/key",
                            headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 401,
                         "a customer read the operator's key: %s" % r.text[:200])
        self.assertNotIn(OPERATOR_KEY, r.text)

    def test_a_customer_cannot_manage_the_customers(self) -> None:
        alice = self._make_customer("Alice Ltd")
        r = self.client.get("/api/v2/customers",
                            headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 403,
                         "a customer listed the customers: %s" % r.text[:200])
        r = self.client.post("/api/v2/customers",
                             json={"display_name": "Another one"},
                             headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 403,
                         "a customer created a customer: %s" % r.text[:200])

    def test_the_customer_list_never_carries_a_credential(self) -> None:
        alice = self._make_customer("Alice Ltd")
        r = self.client.get("/api/v2/customers", headers=self._operator())
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertNotIn(alice["key"], r.text,
                         "the customer list leaked a credential")

    def test_a_revoked_key_stops_working(self) -> None:
        alice = self._make_customer("Alice Ltd")
        job = self._open_thread(alice["key"], "Alice's landing page")

        r = self.client.delete(f"/api/v2/customers/{alice['id']}",
                               headers=self._operator())
        self.assertEqual(r.status_code, 200, r.text[:200])

        r = self.client.get("/api/v2/threads",
                            headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 401,
                         "a revoked key still opens the API: %s" % r.text[:200])

        # The job is still there -- it was paid for. The operator sees it.
        r = self.client.get(f"/api/v2/threads/{job}", headers=self._operator())
        self.assertEqual(r.status_code, 200, r.text[:200])

    def test_a_rotated_key_works_and_the_old_one_does_not(self) -> None:
        alice = self._make_customer("Alice Ltd")
        old_key = alice["key"]
        r = self.client.post(f"/api/v2/customers/{alice['id']}/rotate-key",
                             headers=self._operator())
        self.assertEqual(r.status_code, 200, r.text[:200])
        new_key = r.json()["api_key"]
        self.assertNotEqual(new_key, old_key)

        r = self.client.get("/api/v2/threads",
                            headers=self._headers(new_key))
        self.assertEqual(r.status_code, 200, r.text[:200])

        r = self.client.get("/api/v2/threads",
                            headers=self._headers(old_key))
        self.assertEqual(r.status_code, 401,
                         "the old key still works: %s" % r.text[:200])

    def test_a_customer_knows_who_it_is(self) -> None:
        alice = self._make_customer("Alice Ltd")
        r = self.client.get("/api/v2/customers/me",
                            headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.json()["kind"], "customer")
        self.assertEqual(r.json()["customer_id"], alice["id"])


class TestTheLeakItself(_CustomerTestCase):
    """The leak, shown as a leak and not as a missing feature.

    The tests above prove the isolation by asking for a customer
    through the API -- which does not exist on the old code, so they
    fail there at the first step.

    This one does not use the customer API at all. It puts a customer
    row and a credential straight into the database and asks for
    somebody else's job with that credential. On the old code the
    credential means nothing, the job comes back, and the test fails
    with the leak itself in the message. On the new code the
    credential means the customer, and the job does not come back.
    """

    _CUSTOMER_KEY = "cust_leak_key_for_the_tests"

    def _put_customer_row(self, customer_id: str, key: str) -> None:
        """A customer row in the database, however this code stores one.

        The ORM is used when it exists. When it does not (the old
        code), the table is created with the same columns, so the test
        can run against the old code as well.
        """
        import hashlib
        import time

        from sqlalchemy import text

        from app.bot_models import make_bot_session

        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        now = time.time()
        try:
            from app.bot_models import Customer  # noqa: F401
        except ImportError:
            with make_bot_session() as s:
                s.execute(text(
                    "CREATE TABLE IF NOT EXISTS customer ("
                    "id VARCHAR(64) PRIMARY KEY, "
                    "display_name VARCHAR(128), "
                    "api_key_hash VARCHAR(64), "
                    "api_key_prefix VARCHAR(16), "
                    "status VARCHAR(16), "
                    "created_at FLOAT, updated_at FLOAT)"))
                s.commit()
        with make_bot_session() as s:
            s.execute(text(
                "INSERT OR REPLACE INTO customer (id, display_name, "
                "api_key_hash, api_key_prefix, status, created_at, "
                "updated_at) VALUES (:id, :name, :hash, :prefix, "
                "'active', :now, :now)"),
                {"id": customer_id, "name": "Leak Ltd", "hash": digest,
                 "prefix": key[:12], "now": now})
            s.commit()

    def _put_job_row(self, thread_id: str, owner: str) -> None:
        """A job that belongs to somebody else."""
        from app.bot_models import Thread, make_bot_session

        with make_bot_session() as s:
            s.add(Thread(id=thread_id, owner_user_id=owner,
                         title="Somebody else's job", brief="b",
                         state="open", assigned_bots=[],
                         created_at=0.0, updated_at=0.0))
            s.commit()

    def test_a_credential_that_is_not_the_operators_cannot_read_another_job(self) -> None:
        """A job belongs to its owner, whoever is holding the credential.

        This is the leak in its plainest form: on the old code the
        credential is ignored, the API hands over the job, and the
        assertion below is what fails."""
        os.environ.pop("AGENT_CORP_API_KEY", None)
        self._put_customer_row("cust_leak", self._CUSTOMER_KEY)
        self._put_job_row("job-of-another-customer", "cust_somebody_else")

        r = self.client.get("/api/v2/threads/job-of-another-customer",
                            headers={"X-API-Key": self._CUSTOMER_KEY})
        self.assertEqual(
            r.status_code, 404,
            "a customer read another customer's job: %s %s"
            % (r.status_code, r.text[:200]))
        self.assertNotIn("Somebody else's job", r.text,
                         "the refused job still leaked its contents")

        # The owner (the operator, which in the open mode is the
        # caller with no credential) still sees it.
        r = self.client.get("/api/v2/threads/job-of-another-customer")
        self.assertEqual(r.status_code, 200,
                         f"the operator lost the job: {r.text[:200]}")


class TestTheOpenModeIsUntouched(_CustomerTestCase):
    """No key configured: the API stays open, exactly as it was."""
    def setUp(self) -> None:
        super().setUp()
        os.environ.pop("AGENT_CORP_API_KEY", None)

    def test_the_api_stays_open_without_a_key(self) -> None:
        r = self.client.get("/api/v2/threads")
        self.assertEqual(r.status_code, 200,
                         f"the API stopped being open: {r.text[:200]}")

    def test_a_job_can_still_be_opened_without_a_key(self) -> None:
        r = self.client.post("/api/v2/threads",
                             json={"title": "a laptop job", "brief": "b"})
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.json()["owner_user_id"], "local",
                         "an unauthenticated job is not the operator's")

    def test_a_customer_key_still_scopes_in_the_open_mode(self) -> None:
        """The open mode is open for the OPERATOR. A customer that
        presents its own credential is still that customer."""
        alice = self._make_customer("Alice Ltd")
        bob = self._make_customer("Bob Ltd")
        job = self._open_thread(bob["key"], "Bob's landing page")

        r = self.client.get(f"/api/v2/threads/{job}",
                            headers=self._headers(alice["key"]))
        self.assertEqual(r.status_code, 404,
                         "a customer read another customer's job in the "
                         "open mode: %s %s" % (r.status_code, r.text[:200]))

        # And the operator (no credential at all) still sees everything.
        r = self.client.get(f"/api/v2/threads/{job}")
        self.assertEqual(r.status_code, 200,
                         f"the open mode lost the operator's view: {r.text[:200]}")


if __name__ == "__main__":
    unittest.main()
