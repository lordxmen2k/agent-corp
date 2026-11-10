"""THE REVISION CAP ASKS THE CEO. NO HUMAN IS EVER ASKED.

v2.2.244, and it REPLACES v2.2.133.

v2.2.133 raised a **typed interrupt** at the revision cap and told the
job it was waiting for a person to answer it. The customer has ruled:

    "all jobs and decisions are to be fully automated and decisions made
    by the bots"

    "ZERO HUMAN IN THE LOOP EVER"

    "CEO is the ultimate boss if you want to make it hierarchical he can
    act as the decider unless you have some other frame to make
    decisions"

    "even though he is the decider he does not get to stop the completion
    of the project, that is the ultimate goal, to deliver a complete and
    working project, nothing else matters more than that"

So the revision cap no longer asks a person anything. The question goes
to the CEO, who is a bot and the boss, and the DEFAULT answer is the
bots' own: retry with the QC's notes -- the kernel's rescue plan already
carries those notes into the replacement, so the work carries on by
itself.

And the CEO's answer may not stop the completion: a complete and working
project outranks a tidy decision channel.

These tests fail on the old code: the old code raised an interrupt and
told the job it was waiting for a human.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import task_flow  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _record_qc_verdict  # noqa: E402

try:
    from agentkernel.interrupts import open_interrupts, store_for  # noqa: E402
    _HAVE_INTERRUPTS = True
except Exception:  # pragma: no cover - the old code
    open_interrupts = store_for = None
    _HAVE_INTERRUPTS = False


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _StubMeter:
    def record(self, *a, **k):
        pass

    def is_over_budget(self):
        return False

    def summary(self):
        return {}


class TestTheRevisionCapAsksTheCEO(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.company = "c-int"
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("the brief", {"deliverable_filename": "out.md"},
                             "OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        self.sub = Subtask.new(self.task.id, "Writer", "the piece",
                                {"output_path": f"jobs/{self.task.id}/out.md"},
                                final=True)
        self.sub.state = SubtaskState.IN_QC
        self.store.save_subtask(self.sub)
        ws = Path(self.tmp.name) / "companies" / self.company / "workspace"
        (ws / "jobs" / self.task.id).mkdir(parents=True, exist_ok=True)
        (ws / "jobs" / self.task.id / "out.md").write_text(
            "# Out\n" + "x " * 90, encoding="utf-8")
        self.ctx = ToolContext(
            role="QC", company_id=self.company, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=_StubMeter(),
            current_task_id=self.task.id,
        )

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _fail(self, notes: str = "the section is missing"):
        # A verdict is tied to the CONTENT it judged, so a second
        # rejection of the same bytes is refused. In the real loop the
        # worker rewrites the file and the QC rejects the NEW version --
        # so the test rewrites it too.
        ws = Path(self.tmp.name) / "companies" / self.company / "workspace"
        path = ws / "jobs" / self.task.id / "out.md"
        path.write_text(f"# Out\n{notes}\n" + "x " * 90, encoding="utf-8")
        return asyncio.run(_record_qc_verdict(
            self.sub, "fail", notes,
            f"jobs/{self.task.id}/out.md", self.ctx))

    def _sent(self) -> list:
        """Every message the bus published."""
        path = Path(self.tmp.name) / "messages.jsonl"
        out = []
        if not path.exists():
            return out
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:  # noqa: BLE001
                continue
        return out

    def _to_the_ceo(self) -> list:
        return [m for m in self._sent()
                if str(m.get("to_role") or "") == "CEO"]

    def _to_a_person(self) -> list:
        return [m for m in self._sent()
                if str(m.get("to_role") or "") in ("OWNER", "USER")]

    # ---- the rule -------------------------------------------------------

    def test_the_cap_asks_the_ceo(self) -> None:
        """THE FIX. The decision goes to the CEO, who is a bot."""
        self._fail("first")
        self._fail("second")
        self._fail("third")
        asked = self._to_the_ceo()
        self.assertTrue(
            asked,
            "the revision cap asked NOBODY: the decider is the CEO, and "
            "the CEO is a bot")
        body = json.dumps(asked[-1])
        self.assertIn("second", body,
                      "the CEO is not told what the QC said")

    def test_no_human_is_ever_asked(self) -> None:
        """THE FIX. Not one message goes to a person."""
        self._fail("first")
        self._fail("second")
        self._fail("third")
        self.assertEqual(
            [], self._to_a_person(),
            "a person was asked to decide: ZERO HUMAN IN THE LOOP EVER")

    def test_no_question_is_raised_for_a_person_to_answer(self) -> None:
        """THE FIX. There is no typed question waiting for a person."""
        self._fail("first")
        self._fail("second")
        self._fail("third")
        if _HAVE_INTERRUPTS:
            self.assertEqual(
                [], open_interrupts(store_for(self.company), self.task.id),
                "a question for a human was raised: the decision belongs to "
                "the CEO")

    def test_the_job_does_not_say_it_is_waiting_for_a_person(self) -> None:
        """THE FIX. The job is never held for a human."""
        self._fail("first")
        self._fail("second")
        self._fail("third")
        marker = task_flow.waiting_on(self.store, self.task.id)
        self.assertIsNone(
            marker,
            "the job says it is waiting for an answer: nobody is asked, so "
            "nobody is waiting")

    def test_a_verdict_below_the_cap_asks_nobody(self) -> None:
        """The guard. A converging piece needs no decision at all.

        A kernel that asks for a decision on every rejection is a kernel
        nobody answers.
        """
        self._fail("first")
        self._fail("second")
        self.assertEqual(
            [], self._to_the_ceo(),
            "the CEO was asked while the piece was still converging")
        self.assertEqual([], self._to_a_person(),
                         "a person was asked while the piece was converging")


if __name__ == "__main__":
    unittest.main()
