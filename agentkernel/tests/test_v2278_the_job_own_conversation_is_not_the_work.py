"""THE JOB'S OWN CONVERSATION IS NOT THE WORK.

v2.2.278. Found LIVE, by the FINAL measurement's own Neuragreet job
(5b317440), on the build that ships.

The COO read ``conversation.jsonl`` -- the job's own transcript, which
v2.2.275 keeps next to the deliverable so the customer can always read
it -- and got **28,158,740 bytes**. The read RESULT is a message, so the
conversation grew by the size of the read: **51,342,384 bytes** in three
minutes, and the second read was 12,322,218 bytes. The job's own
transcript was eating the job.

So the transcript is the kernel's file and not the customer's, and an
agent that reads it is reading the transcript of its own conversation:
not work, and not free. The read is refused, with the reason and with
what to do instead.

These tests fail on the old tree, on the ASSERTION and not on an
import: the old reader returned the file.
"""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import paths as job_paths
from agentkernel.bus import MessageBus
from agentkernel.task import Task
from agentkernel.task_store import TaskStore
from agentkernel.tools import ToolContext, _read_file


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class TestTheJobsOwnConversationIsNotTheWork(unittest.TestCase):
    """An agent may read the deliverable; it may not read the transcript."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-v2278"
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        # The control plane's own layout nests one more ``companies``.
        self.company = self.root / "companies" / "companies" / self.cid
        self.workspace = self.company / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.task = Task.new("job", spec={"brief": "do the thing."},
                              created_by="OWNER")
        self.store.save(self.task)

        # The job's folder: the customer's file AND the kernel's transcript.
        self.job_dir = job_paths.job_dir(self.cid, self.task.id)
        self.job_dir.mkdir(parents=True, exist_ok=True)
        (self.job_dir / "deliverable.md").write_text("the work\n",
                                                      encoding="utf-8")
        (self.job_dir / "conversation.jsonl").write_text(
            '{"id": "m1", "body": {"text": "the agents talking"}}\n',
            encoding="utf-8")

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="COO", company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id="", turn_written_paths=set(),
        )

    def _read(self, path: str) -> dict:
        return asyncio.run(_read_file.fn({"path": path}, self._ctx()))

    # -- the checks ------------------------------------------------------

    def test_the_jobs_own_transcript_is_refused(self):
        """THE FIX: the transcript is the kernel's file, not the work."""
        out = self._read("conversation.jsonl")
        self.assertEqual(
            "kernel_own_file", out.get("refused"),
            "an agent read the job's own conversation transcript: %r" % (out,))
        self.assertNotIn("content", out,
                         "the transcript was handed to the agent, so every "
                         "read makes the file bigger")

    def test_the_refusal_names_what_to_do_instead(self):
        """A refusal that does not say what to do is a dead end."""
        out = self._read("conversation.jsonl")
        note = str(out.get("note") or "")
        self.assertTrue(note,
                        "the refusal says nothing about what to read instead")
        self.assertIn("plan", note.lower(),
                      "the refusal does not point the agent at the work")

    def test_the_customers_own_file_is_still_readable(self):
        """The old case must not change: the deliverable is readable."""
        out = self._read("deliverable.md")
        self.assertNotIn("error", out, out)
        self.assertIn("the work", str(out.get("content") or ""))

    def test_a_file_of_the_same_name_outside_the_job_is_readable(self):
        """Only the JOB's transcript is refused, not a name."""
        other = self.workspace / "conversation.jsonl"
        other.write_text('{"id": "other"}\n', encoding="utf-8")
        out = self._read("jobs/%s/deliverable.md" % self.task.id)
        self.assertNotIn("error", out, out)


if __name__ == "__main__":
    unittest.main()
