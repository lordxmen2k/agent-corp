"""THE RELEASE ENDPOINT IS GONE (v2.2.390).

``POST /api/v2/threads/{id}/release`` was the operator's override: the
dashboard's "Approve & ship" button called it, and it moved a job out of
``awaiting_user_approval`` by hand.

The customer ruled on this in v2.2.244::

    "all jobs and decisions are to be fully automated and decisions made
     by the bots"

    "ZERO HUMAN IN THE LOOP EVER"

    "CEO is the ultimate boss ... even though he is the decider he does
     not get to stop the completion of the project"

The kernel obeyed -- it stopped parking jobs for a person -- but the
dashboard kept offering a person a button, and this endpoint kept
answering it.

Live proof, 2026-12-01, on the operator's own Northwind Labs rounds:
BOTH rounds ended in ``awaiting_user_approval`` and both sat there until
a person carried them on by hand. The button was the last mile of a
human in the loop.

So the endpoint is gone WITH the button. Hiding a button and leaving the
door open is the same product twice: an API is exactly where a
well-meaning script would reach for it.

These tests fail on the old tree: there, the endpoint answers 200 and
ships a job by hand.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.bot_models import Thread, get_bot_engine, get_bot_session  # noqa: E402


LEGACY_ID = "co-release"
TASK_ID = "task-release-1"
THREAD_ID = "thread-release-1"

#: The key this test presents. The control plane's API is behind the
#: operator's key, and a 404 has to mean "there is no such route" --
#: not "you did not authenticate". So the test authenticates and then
#: asks for the route.
API_KEY = "s3cret-key"


class TestTheReleaseEndpointIsGone(unittest.TestCase):
    """NO HUMAN RELEASES A JOB. THE CEO DOES."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        cls.data_dir = data

        company = data / "companies" / LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        (company / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": TASK_ID, "state": "awaiting_user_approval", "title": "a job",
             "created_by": "v2-bridge", "spec": {"text": "the brief"}},
        ]}), encoding="utf-8")
        (company / "subtasks.json").write_text(json.dumps({"subtasks": []}),
                                                encoding="utf-8")

        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        cls._old_key = os.environ.get("AGENT_CORP_API_KEY")
        os.environ["AGENT_CORP_API_KEY"] = API_KEY
        import app.bot_models as bm
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        get_bot_engine()

        import app.db as db
        with db.make_session() as s:
            s.add(db.Company(
                id=LEGACY_ID, name="fake",
                volume_path=str(company), network_alias=LEGACY_ID,
                base_url="http://127.0.0.1:9",
                container_port=9, status="running"))
            s.commit()

        with get_bot_session() as s:
            s.add(Thread(
                id=THREAD_ID, title="a job", brief="the brief",
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_ID, state="awaiting_user",
            ))
            s.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        os.environ.pop("AGENT_CORP_DATA", None)
        os.environ.pop("AGENT_CORP_BOT_DB", None)
        if getattr(cls, "_old_key", None) is None:
            os.environ.pop("AGENT_CORP_API_KEY", None)
        else:
            os.environ["AGENT_CORP_API_KEY"] = cls._old_key
        import app.bot_models as bm
        import app.db as db
        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_bot_engine", "_engine"):
                setattr(mod, attr, None)
            setattr(mod, "_SessionLocal", None)
            setattr(mod, "_bot_SessionLocal", None)
        cls.tmp.cleanup()

    def _client(self):
        from fastapi.testclient import TestClient
        from app.main import app
        return TestClient(app)

    def test_there_is_no_release_endpoint(self) -> None:
        """THE RULE. A person may not release a job.

        The request is AUTHENTICATED on purpose: a 404 then means "no
        such route", not "you did not present the key". A 401 would be
        the key wall and would say nothing about the route.
        """
        client = self._client()
        r = client.post(f"/api/v2/threads/{THREAD_ID}/release",
                        json={"state": "delivered"},
                        headers={"X-API-Key": API_KEY})
        self.assertEqual(
            r.status_code, 404,
            "the release endpoint still answers: a person can ship a job by "
            "hand, which is a human in the loop. The status was %s"
            % (r.status_code,))

    def test_the_job_was_not_moved(self) -> None:
        """THE CONSEQUENCE. Nothing changed when the button was pressed."""
        client = self._client()
        client.post(f"/api/v2/threads/{THREAD_ID}/release",
                    json={"state": "delivered"})
        with get_bot_session() as s:
            row = s.query(Thread).filter_by(id=THREAD_ID).first()
            self.assertNotEqual(
                row.state, "done",
                "the job was shipped by a person: the CEO is the decider")

    def test_the_route_is_not_even_registered(self) -> None:
        """THE SOURCE. The route is gone, not merely refused."""
        source = (Path(__file__).resolve().parents[1] / "app" / "v2_api.py"
                  ).read_text(encoding="utf-8")
        self.assertNotIn(
            '@router.post("/threads/{thread_id}/release")', source,
            "the release route is still registered")
        self.assertNotIn(
            "async def release_thread(", source,
            "the release endpoint is still there")


if __name__ == "__main__":
    unittest.main()
