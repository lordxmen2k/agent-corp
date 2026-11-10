"""v2.2.253: THE REDO ASK IS TOLD ONCE, AND IT IS TRUE.

THE LIVE PROOF -- the LumiGreet job (8d350c8a), the Programmer's own
inbox, 21:19-21:20 (the customer's paste):

    This is a REVISION. The file at that path is still the version the
    QC REJECTED -- it has not changed since the QC ruled on it. Redo the
    work: address every point in the QC's feedback, write the file
    again, and only then send it to the QC. ...
    There are no reviewer notes for this file. Redo it from the
    deliverable's own requirements.

...and again, and again -- FIFTEEN times in two minutes, all identical.

Two defects in one message:

1. IT IS A LIE. The file was never rejected: the piece was
   ``tests/integration/api.test.ts``, the file was never on disk, and the
   QC never ruled on it. A worker told to replace a verdict that does
   not exist has nothing to replace.
2. IT FLOODS. Every refused hand-over published another copy, so the
   worker spent its turns reading copies of the same instruction instead
   of writing the file.

So the message says what is TRUE, and it is told once per file per
round -- counted on the JOB, like the "which file is owed" ask.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import set_nudges  # noqa: E402
from agentkernel.paths import revision_redo_note  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class TestTheRedoAskIsTrue(unittest.TestCase):
    def test_a_file_the_qc_never_rejected_is_not_called_a_rejection(self) -> None:
        """THE FIX. The message says what is true."""
        note = revision_redo_note("", wrote_nothing=True,
                                  path="jobs/t/tests/integration/api.test.ts")
        self.assertNotIn("REJECTED", note,
                         "the message calls an unjudged file a rejection")
        self.assertIn("tests/integration/api.test.ts", note,
                      "the message does not name the file")
        self.assertIn("write_file", note,
                      "the message does not name the action")

    def test_a_rejected_file_still_says_it_was_rejected(self) -> None:
        """THE FIX. The real revision keeps its wording and its notes."""
        note = revision_redo_note("the DOMAIN value contradicts the comment",
                                  path="jobs/t/.env.example")
        self.assertIn("REJECTED", note, "the real revision lost its wording")
        self.assertIn("the DOMAIN value contradicts the comment", note,
                      "the notes are not in the message")


class TestTheRedoAskIsCounted(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        root = Path(self._tmp.name) / "companies" / "companies" / "c1"
        root.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new("LumiGreet", spec={"brief": "build it"},
                             created_by="OWNER")
        self.store.save(self.task)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def test_one_ask_per_file_per_round(self) -> None:
        """THE FIX. The second refusal in the same turn is the same ask."""
        path = "jobs/t/tests/integration/api.test.ts"
        first = set_nudges.redo_record(self.store, self.task.id, path,
                                       "Programmer", round_id="r1")
        again = set_nudges.redo_record(self.store, self.task.id, path,
                                       "Programmer", round_id="r1")
        self.assertTrue(first, "the first ask was not counted")
        self.assertFalse(again, "the same ask was counted twice")

    def test_a_later_round_is_a_new_ask(self) -> None:
        """THE FIX. The worker may be asked again in a later turn."""
        path = "jobs/t/tests/integration/api.test.ts"
        set_nudges.redo_record(self.store, self.task.id, path, "Programmer",
                               round_id="r1")
        later = set_nudges.redo_record(self.store, self.task.id, path,
                                       "Programmer", round_id="r2")
        self.assertTrue(later, "the second round was not counted")
        task = self.store.get(self.task.id)
        self.assertEqual(set_nudges.redo_counts(task).get(path), 2)

    def test_the_count_survives_the_agent_being_recreated(self) -> None:
        """THE FIX. The count lives on the JOB, not in the agent."""
        path = "jobs/t/tests/integration/api.test.ts"
        for i in range(4):
            set_nudges.redo_record(self.store, self.task.id, path,
                                   "Programmer", round_id="r%d" % i)
        task = self.store.get(self.task.id)
        self.assertEqual(set_nudges.redo_counts(task).get(path), 4)
        self.assertGreater(set_nudges.redo_counts(task).get(path, 0),
                           set_nudges.MAX_REDO_ASKS,
                           "the flood is not bounded")


if __name__ == "__main__":
    unittest.main()
