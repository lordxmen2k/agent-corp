"""A JOB FOLLOWS ITS COMPANY. (v2.2.282)

Live proof -- the customer's own job.

The customer's LumiGreet job (``8d350c8a``) was dispatched on 2026-11-10
to the company ``cd08aa95e7e7``. That company was then RECREATED (the box
went down; the stack came back; the company was replaced), which gave the
job a new sibling company and left the job itself in the old volume. The
old company was marked ``superseded`` -- and boot recovery skips
superseded companies -- so the job:

* could not be resumed (the company it belonged to was not running);
* could not be seen (the dashboard reads the LIVE company's volume);
* and nothing said so: it simply sat there, parked, for ever.

The recreate carried over the CONVERSATION and nothing else. The jobs --
``tasks.json``, the workspace, the files already written -- stayed in the
old volume. So the customer had work that no living company could see and
no living company could finish.

Three parts, one rule:

1. a RECREATED company inherits its jobs (they are copied into the new
   volume BEFORE it starts, so it boots with the work and the kernel's
   own boot recovery resumes it);
2. the jobs STRANDED by an earlier recreate are ADOPTED (the company that
   replaces a chain of companies inherits the work of all of them);
3. the RESUME follows the chain (a thread whose company was replaced
   resumes against the company that replaced it).

Every rule is idempotent: the adoption runs at every boot, so a job that
is already in the live volume is not copied again, and a record that is
already there is not overwritten.

Every check in this file drives an ENDPOINT that existed before the fix
(the recreate and the resume), so on the old tree each one fails on its
ASSERTION -- not on an import of a module that was not there yet.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.bot_models as bm  # noqa: E402
import app.db as db  # noqa: E402

TASK_ID = "job-8d350c8a"
OLD = "cd08aa95e7e7"
LIVE = "b0882d0f5ac3"


class _Base(unittest.TestCase):
    """A control plane on a throwaway data root."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        self._saved = {k: os.environ.get(k) for k in
                       ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB",
                        "AGENT_CORP_API_KEY", "AGENT_CORP_API_KEY_FILE")}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        os.environ["AGENT_CORP_API_KEY"] = ""
        os.environ["AGENT_CORP_API_KEY_FILE"] = ""
        self._reset_engines()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)

    def _restore_env(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _reset_engines(self) -> None:
        for mod in (bm, db):
            for attr in ("_engine", "_bot_engine"):
                engine = getattr(mod, attr, None)
                if engine is not None and hasattr(engine, "dispose"):
                    try:
                        engine.dispose()
                    except Exception:  # noqa: BLE001
                        pass
                setattr(mod, attr, None)
            for attr in ("_SessionLocal", "_bot_SessionLocal", "_ScopedSession"):
                setattr(mod, attr, None)

    # -- fixtures ---------------------------------------------------------

    def _company(self, cid: str, status: str = "running",
                 replaced_by: str = "") -> Path:
        volume = self.data / "companies" / cid
        volume.mkdir(parents=True, exist_ok=True)
        with db.make_session() as s:
            s.add(db.Company(
                id=cid, name="Co " + cid, volume_path=str(volume),
                network_alias="company-" + cid, base_url="http://localhost:1",
                container_port=1, status=status, replaced_by=replaced_by))
            s.commit()
        return volume

    def _job(self, volume: Path, task_id: str = TASK_ID,
             state: str = "parked") -> None:
        """A job in a company volume: the task, the files, the park."""
        job_dir = volume / "workspace" / "jobs" / task_id
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "deliverable.md").write_text(
            "# the work the customer paid for\n", encoding="utf-8")
        (volume / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": task_id, "state": state, "created_by": "v2-bridge",
            "spec": {"text": "the brief"},
        }]}), encoding="utf-8")

    def _thread(self, tid: str, company_id: str, task_id: str = TASK_ID) -> None:
        with bm.get_bot_session() as s:
            now = time.time()
            s.add(bm.Thread(
                id=tid, title="a job", brief="the brief",
                assigned_bots=["legacy:%s" % company_id],
                legacy_job_id=task_id, state="open",
                created_at=now - 60.0, updated_at=now))
            s.commit()

    def _thread_bots(self, tid: str) -> list:
        with bm.get_bot_session() as s:
            row = s.query(bm.Thread).filter_by(id=tid).first()
            return list(getattr(row, "assigned_bots", None) or [])

    # -- the recreate -----------------------------------------------------

    def _recreate(self, company_id: str) -> str:
        """The REAL recreate endpoint, with the docker calls mocked."""
        from fastapi.testclient import TestClient
        from app import docker_ops
        from app import main as mainmod

        # The boot-time secrets loader exports config/secrets.env into the
        # environment AT IMPORT TIME, so the key is cleared again here:
        # the API is open in this test, as it is in CI.
        os.environ["AGENT_CORP_API_KEY"] = ""
        os.environ["AGENT_CORP_API_KEY_FILE"] = ""

        def fake_stop(volume):
            return True

        def fake_create_volume(cid, base_data_dir):
            vol = base_data_dir / "companies" / cid
            vol.mkdir(parents=True, exist_ok=True)
            return vol

        def fake_write_company_config(volume, cfg):
            (volume / "config.json").write_text(json.dumps(cfg))

        def fake_write_providers(volume, providers):
            (volume / "providers.json").write_text(json.dumps(providers))

        def fake_spawn(company_id, volume, network_alias, port):
            from app.docker_ops import ContainerInfo
            return ContainerInfo(
                container_id="docker-" + company_id,
                network_alias=network_alias, port=port, backend="docker",
                base_url="http://%s:%s" % (network_alias, port))

        with patch.object(docker_ops, "stop_company_container", fake_stop), \
             patch.object(docker_ops, "create_volume", fake_create_volume), \
             patch.object(docker_ops, "find_free_port", lambda: 7000), \
             patch.object(docker_ops, "write_company_config",
                          fake_write_company_config), \
             patch.object(docker_ops, "write_providers",
                          fake_write_providers), \
             patch.object(docker_ops, "spawn_company_container", fake_spawn):
            client = TestClient(mainmod.app)
            r = client.post("/api/companies/%s/recreate" % company_id)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["new_id"]


class TestARecreatedCompanyInheritsItsJobs(_Base):
    """The recreate carries the JOBS, not just the conversation."""

    def test_the_jobs_come_with_the_company(self) -> None:
        """THE FIX. The old tree carried over log.jsonl and nothing else,
        so every job of the old company was stranded in the old volume."""
        old_volume = self._company(OLD)
        self._job(old_volume)
        self._thread("th-1", OLD)

        new_id = self._recreate(OLD)
        new_volume = self.data / "companies" / new_id

        self.assertTrue(
            (new_volume / "workspace" / "jobs" / TASK_ID
             / "deliverable.md").exists(),
            "the job did NOT come with the company: the customer's work is "
            "stranded in a volume nobody reads")
        tasks = json.loads(
            (new_volume / "tasks.json").read_text(encoding="utf-8"))
        self.assertTrue(
            any(t.get("id") == TASK_ID for t in (tasks.get("tasks") or [])),
            "the job's task record did not come with the company, so the new "
            "company boots with an empty store and the work never resumes")
        self.assertIn("legacy:%s" % new_id, self._thread_bots("th-1"),
                      "the thread still names the company that is gone, so "
                      "the dashboard reads a company that is not running")

    def test_the_old_volume_keeps_its_copy(self) -> None:
        """The old volume is the customer's inspection copy: the work is
        COPIED, not moved."""
        old_volume = self._company(OLD)
        self._job(old_volume)
        new_id = self._recreate(OLD)
        new_volume = self.data / "companies" / new_id
        self.assertTrue(
            (old_volume / "workspace" / "jobs" / TASK_ID
             / "deliverable.md").exists(),
            "the old volume was emptied: the customer's copy is gone")
        self.assertTrue(
            (new_volume / "workspace" / "jobs" / TASK_ID
             / "deliverable.md").exists(),
            "the job did not reach the new company")


class TestTheJobsStrandedByAnEarlierRecreateAreAdopted(_Base):
    """The jobs an EARLIER recreate left behind are not dropped."""

    def test_the_stranded_job_follows_the_chain(self) -> None:
        """THE FIX: the customer's LumiGreet job, stranded on 2026-11-10.

        The chain: ``cd08aa95e7e7`` was replaced by ``b0882d0f5ac3``, and
        ``b0882d0f5ac3`` is now replaced too. The job that ``cd08aa95e7e7``
        was working on must arrive with the company that replaces
        ``b0882d0f5ac3`` -- it is the same work, not a new job.
        """
        old_volume = self._company(OLD, status="superseded",
                                   replaced_by=LIVE)
        self._job(old_volume)
        live_volume = self._company(LIVE)
        self._thread("th-1", OLD)

        new_id = self._recreate(LIVE)
        new_volume = self.data / "companies" / new_id

        self.assertTrue(
            (new_volume / "workspace" / "jobs" / TASK_ID
             / "deliverable.md").exists(),
            "the stranded job was dropped: the customer's work cannot be "
            "resumed and nobody can see its files")
        tasks = json.loads(
            (new_volume / "tasks.json").read_text(encoding="utf-8"))
        self.assertTrue(
            any(t.get("id") == TASK_ID for t in (tasks.get("tasks") or [])),
            "the stranded job's task record was dropped, so the company "
            "boots without it and never resumes it")
        self.assertIn("legacy:%s" % new_id, self._thread_bots("th-1"),
                      "the thread still names a company that was replaced, "
                      "so the dashboard reads a company that is not running")


class TestTheResumeFollowsTheChain(_Base):
    """A thread whose company was replaced resumes against the live one."""

    def test_the_resume_goes_to_the_live_company(self) -> None:
        """THE FIX: the old tree posted the resume into the dark."""
        old_volume = self._company(OLD, status="superseded",
                                   replaced_by=LIVE)
        self._job(old_volume)
        self._company(LIVE)
        self._thread("th-1", OLD)
        with db.make_session() as s:
            row = s.query(db.Company).filter_by(id=LIVE).first()
            row.base_url = "http://live-company:9999"
            s.commit()

        posted = {}

        class _Resp:
            status_code = 200

            def json(self):
                return {"resumed": True}

        class _Client:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def post(self, url):
                posted["url"] = url
                return _Resp()

        import httpx
        with patch.object(httpx, "Client", _Client):
            from app.v2_api import thread_resume
            out = thread_resume("th-1")

        self.assertIn("http://live-company:9999", posted.get("url", ""),
                      "the resume was posted to %s, not to the company that "
                      "replaced the old one"
                      % posted.get("url", "nowhere"))
        self.assertEqual(LIVE, out.get("company_id"),
                         "the resume did not say which company it went to")
        self.assertEqual(OLD, out.get("company_replaced"),
                         "the resume did not say that the company it names "
                         "was replaced")


if __name__ == "__main__":
    unittest.main()
