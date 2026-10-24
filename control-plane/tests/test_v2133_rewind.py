"""The rewind must be SCOPED to the job's owner.

v2.2.133. ``POST /api/v2/threads/{id}/rewind`` puts a job back to an
earlier checkpoint and runs it again.  That is a DESTRUCTIVE operation
on somebody's job: it restores old state over the state that is there
now.  A route that does not check who is asking is the worst kind of
hole -- a customer who guessed (or enumerated) a job id could undo
another tenant's work.

The rule: a rewind is a rewind of YOUR job.  Somebody else's job is a
404, not a 403 -- a 403 would tell the caller that the job exists.

These tests fail on the old code: the route did not exist at all, so
the scoping could not be there.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "agentkernel", ROOT / "control-plane"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agentkernel import rewind  # noqa: E402
from agentkernel.task import Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

OPERATOR_KEY = "operator-key-for-the-rewind-tests"
COMPANY_ID = "co_rewind_scope"


class _RewindScopeTestCase(unittest.TestCase):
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
        self.company_root = Path(self.tmp.name) / "companies" / COMPANY_ID
        self.company_root.mkdir(parents=True, exist_ok=True)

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
                         "could not open a job: %s %s" % (r.status_code,
                                                          r.text[:200]))
        return r.json()["id"]

    def _a_dispatched_job(self, key: str, title: str) -> tuple[str, str]:
        """A thread that runs as a job in a company, with a checkpoint.

        Returns (thread id, checkpoint id).
        """
        thread_id = self._open_thread(key, title)
        job_id = f"task-{thread_id[:8]}"

        tasks = TaskStore(self.company_root / "tasks.json")
        task = Task(id=job_id, title=title,
                    spec={"brief": "the original brief"},
                    state=TaskState.IN_PROGRESS,
                    created_at=1000.0, updated_at=1000.0, created_by="owner")
        tasks.save(task)
        store = rewind.CheckpointStore(self.company_root / "checkpoints")
        cp = rewind.take_checkpoint(tasks, job_id, label="qc_verdict",
                                    reason="QC ruled", store=store)
        # and then the job shipped
        t = tasks.get(job_id)
        t.transition(TaskState.DELIVERED, by="CEO", note="shipped")
        tasks.save(t)

        # bind the thread to the company and the job, the way the
        # dispatcher does.
        from app.bot_models import Thread, get_bot_session

        with get_bot_session() as s:
            row = s.query(Thread).filter_by(id=thread_id).first()
            row.assigned_bots = [f"legacy:{COMPANY_ID}"]
            row.legacy_job_id = job_id
            row.state = "done"
            s.commit()
        return thread_id, cp.id

    def _task_state_on_disk(self, job_id: str) -> str:
        data = json.loads(
            (self.company_root / "tasks.json").read_text(encoding="utf-8"))
        for rec in data["tasks"]:
            if rec["id"] == job_id:
                return rec["state"]
        return ""


class TestTheRewindIsScopedToTheOwner(_RewindScopeTestCase):
    """A customer may not rewind another customer's job."""

    def test_a_customer_cannot_rewind_another_customers_job(self) -> None:
        """THE hole. Rewinding somebody else's job undoes their work."""
        alice = self._make_customer("Alice Ltd")
        bob = self._make_customer("Bob Ltd")
        job, checkpoint = self._a_dispatched_job(bob["key"], "Bob's landing page")
        job_id = f"task-{job[:8]}"

        r = self.client.post(f"/api/v2/threads/{job}/rewind",
                             json={"checkpoint": checkpoint},
                             headers=self._headers(alice["key"]))

        self.assertEqual(
            r.status_code, 404,
            "a customer rewound another customer's job: %s %s"
            % (r.status_code, r.text[:200]),
        )
        # and the job was NOT touched
        self.assertEqual(self._task_state_on_disk(job_id), "delivered")

    def test_a_customer_cannot_read_another_customers_checkpoints(self) -> None:
        """The LIST is scoped too: a checkpoint carries the job's history."""
        alice = self._make_customer("Alice Ltd")
        bob = self._make_customer("Bob Ltd")
        job, _ = self._a_dispatched_job(bob["key"], "Bob's landing page")

        r = self.client.get(f"/api/v2/threads/{job}/checkpoints",
                            headers=self._headers(alice["key"]))

        self.assertEqual(
            r.status_code, 404,
            "a customer read another customer's checkpoints: %s %s"
            % (r.status_code, r.text[:200]),
        )

    def test_the_owner_can_rewind_their_own_job(self) -> None:
        """The rewind that IS allowed still works.

        A scope check that breaks the feature is not a fix.
        """
        bob = self._make_customer("Bob Ltd")
        job, checkpoint = self._a_dispatched_job(bob["key"], "Bob's landing page")
        job_id = f"task-{job[:8]}"

        r = self.client.post(f"/api/v2/threads/{job}/rewind",
                             json={"checkpoint": checkpoint,
                                   "input": "a new brief",
                                   "rerun": False},
                             headers=self._headers(bob["key"]))

        self.assertEqual(r.status_code, 200,
                         "the owner could not rewind their own job: %s %s"
                         % (r.status_code, r.text[:300]))
        body = r.json()
        self.assertTrue(body.get("rewound"))
        self.assertEqual(body.get("restored_from"), checkpoint)
        # The way back: the state that was there before the rewind.
        self.assertTrue(body.get("pre_rewind_checkpoint"))
        # The job is back where the checkpoint found it.
        self.assertEqual(self._task_state_on_disk(job_id), "in_progress")

    def test_the_owner_can_list_their_own_checkpoints(self) -> None:
        bob = self._make_customer("Bob Ltd")
        job, checkpoint = self._a_dispatched_job(bob["key"], "Bob's landing page")

        r = self.client.get(f"/api/v2/threads/{job}/checkpoints",
                            headers=self._headers(bob["key"]))

        self.assertEqual(r.status_code, 200,
                         "the owner could not list their checkpoints: %s %s"
                         % (r.status_code, r.text[:300]))
        body = r.json()
        self.assertEqual(body.get("count"), 1)
        self.assertEqual(body["checkpoints"][0]["id"], checkpoint)
        self.assertEqual(body["checkpoints"][0]["label"], "qc_verdict")

    def test_a_rewind_with_a_new_brief_changes_the_job(self) -> None:
        """The new input is what the job runs on again."""
        bob = self._make_customer("Bob Ltd")
        job, checkpoint = self._a_dispatched_job(bob["key"], "Bob's landing page")
        job_id = f"task-{job[:8]}"

        r = self.client.post(f"/api/v2/threads/{job}/rewind",
                             json={"checkpoint": checkpoint,
                                   "input": "a new brief",
                                   "rerun": False},
                             headers=self._headers(bob["key"]))

        self.assertEqual(r.status_code, 200, r.text[:300])
        data = json.loads(
            (self.company_root / "tasks.json").read_text(encoding="utf-8"))
        record = [rec for rec in data["tasks"] if rec["id"] == job_id][0]
        self.assertEqual(record["spec"]["brief"], "a new brief")

    def test_the_operator_can_rewind_any_job(self) -> None:
        """The operator keeps the whole view: a 403 here would be a bug."""
        bob = self._make_customer("Bob Ltd")
        job, checkpoint = self._a_dispatched_job(bob["key"], "Bob's landing page")

        r = self.client.post(f"/api/v2/threads/{job}/rewind",
                             json={"checkpoint": checkpoint,
                                   "rerun": False},
                             headers=self._operator())

        self.assertEqual(r.status_code, 200,
                         "the operator could not rewind a job: %s %s"
                         % (r.status_code, r.text[:300]))

    def test_a_rewind_of_an_unknown_checkpoint_is_a_404(self) -> None:
        bob = self._make_customer("Bob Ltd")
        job, _ = self._a_dispatched_job(bob["key"], "Bob's landing page")

        r = self.client.post(f"/api/v2/threads/{job}/rewind",
                             json={"checkpoint": "cp-999999"},
                             headers=self._headers(bob["key"]))

        self.assertEqual(r.status_code, 404, r.text[:300])


if __name__ == "__main__":
    unittest.main()
