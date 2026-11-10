"""THE JOB MUST KEEP ITS OWN CONVERSATION.

v2.2.275. Found LIVE, by the customer, on the deployed product.

They opened a finished job and both the conversation tab and the log
tab said:

    Nothing has been said on this job yet.

which is a lie. The job said plenty. The company's message log is a
ROTATING log -- it is capped at 64 MB and the oldest generation is
overwritten -- and by the time the customer looked, the log had been
rotated away. The live proof on the deployed product:

    messages.jsonl      37 MB, 4625 lines, ALL of one job (cf48e821)
    messages.jsonl.1    65 MB,  528 lines, ALL of the same job

Both generations held ONE job's messages. Every other job's
conversation was gone, and the endpoint scanned 1172 lines and matched
NONE of them -- so 358 of 359 jobs read as "nothing has been said".

So the job keeps its own conversation, next to its deliverable, where
nothing rotates it away.

These tests fail on the old tree, on the ASSERTION and not on an import:
the old bus wrote every message to the company's rotating log and
nothing else.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import bus as bus_module
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.task import Task
from agentkernel.task_store import TaskStore

# The OLD tree has no conversation file at all, so these names are read
# with getattr: the old tree must fail on an ASSERTION, never on an
# import. The values are the contract the new tree has to honour.
JOB_CONVERSATION_NAME = getattr(bus_module, "JOB_CONVERSATION_NAME",
                                 "conversation.jsonl")
JOB_CONVERSATION_MAX_BYTES = getattr(bus_module, "JOB_CONVERSATION_MAX_BYTES",
                                     32 * 1024 * 1024)


class TestTheJobKeepsItsConversation(unittest.TestCase):
    """The bus writes every message into the JOB's own folder."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "co-test"
        self.company = self.root / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.bus = MessageBus(self.company / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.task = Task.new("a job", spec={"brief": "do it"},
                             created_by="OWNER")
        self.store.save(self.task)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _conversation_file(self) -> Path:
        from agentkernel import paths as job_paths
        return (job_paths.job_dir(self.cid, self.task.id)
                / JOB_CONVERSATION_NAME)

    def _read_conversation(self, path: Path) -> str:
        """Read a job's conversation, or '' when there is none.

        The OLD tree writes no conversation at all, so the reader must not
        raise on a missing file: the old tree has to fail on an
        ASSERTION about what the job kept, not on a FileNotFoundError.
        """
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def _publish(self, text: str = "the plan is ready") -> None:
        asyncio.run(self.bus.publish(Message.new(
            from_role="COO", to_role="Programmer",
            kind=MessageKind.REQUEST,
            body={"text": text},
            task_id=self.task.id, company_id=self.cid)))

    # -- the checks ------------------------------------------------------

    def test_a_published_message_lands_in_the_jobs_own_conversation(self):
        """THE FIX: the job keeps the conversation."""
        self._publish()
        path = self._conversation_file()
        self.assertTrue(
            path.exists(),
            "the job kept no conversation of its own, so the only copy was "
            "in the log that rotates away",
        )
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines()
                 if ln.strip()]
        self.assertEqual(1, len(lines))
        record = json.loads(lines[0])
        self.assertEqual(self.task.id, record.get("task_id"))
        self.assertEqual("COO", record.get("from_role"))
        self.assertEqual("the plan is ready",
                         (record.get("body") or {}).get("text"))

    def test_the_conversation_is_kept_next_to_the_deliverable(self):
        """The conversation lives in the JOB's folder, not in the log."""
        self._publish()
        path = self._conversation_file()
        self.assertIn(str(self.task.id), str(path))
        self.assertTrue(str(path).endswith(
            os.path.join("workspace", "jobs", self.task.id,
                         JOB_CONVERSATION_NAME)))
        self.assertTrue(path.exists(),
                        "the job kept its conversation somewhere else, or "
                        "nowhere at all")

    def test_every_message_is_kept_in_order(self):
        """The conversation is the whole exchange, in order."""
        for index in range(4):
            self._publish(f"message {index}")
        lines = [ln for ln in self._read_conversation(self._conversation_file())
                 .splitlines() if ln.strip()]
        self.assertEqual(4, len(lines))
        texts = [(json.loads(ln).get("body") or {}).get("text")
                 for ln in lines]
        self.assertEqual(["message 0", "message 1", "message 2", "message 3"],
                         texts)

    def test_two_jobs_keep_two_conversations(self):
        """A conversation belongs to ITS job."""
        other = Task.new("another job", spec={"brief": "do that"},
                         created_by="OWNER")
        self.store.save(other)
        self._publish("for the first job")
        asyncio.run(self.bus.publish(Message.new(
            from_role="CEO", to_role="Sales", kind=MessageKind.REQUEST,
            body={"text": "for the second job"},
            task_id=other.id, company_id=self.cid)))
        first = self._read_conversation(self._conversation_file())
        from agentkernel import paths as job_paths
        second = self._read_conversation(job_paths.job_dir(self.cid, other.id)
                                         / JOB_CONVERSATION_NAME)
        self.assertIn("for the first job", first)
        self.assertNotIn("for the second job", first)
        self.assertIn("for the second job", second)
        self.assertNotIn("for the first job", second)

    def test_a_message_with_no_task_belongs_to_no_job(self):
        """A message that names no job does not invent one."""
        asyncio.run(self.bus.publish(Message.new(
            from_role="CEO", to_role="OWNER", kind=MessageKind.STATUS,
            body={"text": "a general note"}, task_id="", company_id=self.cid)))
        self.assertFalse(self._conversation_file().exists(),
                         "a message with no job must not be filed under one")

    def test_the_conversation_is_capped_and_the_cap_is_known(self):
        """A cut that is named is honest; a file that quietly stops is not."""
        self.assertGreater(JOB_CONVERSATION_MAX_BYTES, 0)
        path = self._conversation_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * (JOB_CONVERSATION_MAX_BYTES + 10))
        self._publish("this one is over the cap")
        text = path.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("this one is over the cap", text)

    # -- the old cases ---------------------------------------------------

    def test_the_company_log_still_holds_every_message(self):
        """The old case must not change: the audit log is still written."""
        self._publish("the plan is ready")
        log = (self.company / "messages.jsonl").read_text(encoding="utf-8")
        self.assertIn("the plan is ready", log)


if __name__ == "__main__":
    unittest.main()
