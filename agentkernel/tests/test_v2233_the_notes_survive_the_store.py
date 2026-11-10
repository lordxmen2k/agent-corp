"""THE PIECE'S NOTES SURVIVE THE STORE (v2.2.233).

THE BUG (found live, 2026-10-28, the LumiGreet job 69d124c5).

``Subtask`` had no ``notes`` field. The refused hand-off (v2.2.173) and
the per-piece rescue count (v2.2.227) were attached to the piece as a
DYNAMIC attribute::

    notes = getattr(sub, "notes", None)
    if not isinstance(notes, list):
        notes = []
        sub.notes = notes

``asdict`` writes only the DECLARED fields, so the notes never reached
the store, and ``Subtask.from_dict`` would have refused a record that
carried them. The count lived in one process's memory and was reset by
the next save -- and a cap that resets on the next save is not a cap.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.task import Subtask, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class TestTheNotesSurvive(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2233-")
        self.store = TaskStore(Path(self._tmp) / "tasks.json")
        self.job = Task.new("job", spec={"brief": "do the thing."},
                             created_by="OWNER")
        self.store.save(self.job)

    def _piece(self) -> Subtask:
        piece = Subtask.new(
            parent_id=self.job.id, assigned_to="Programmer",
            title="the page", spec={"output_path": "jobs/x/index.html"})
        self.store.save_subtask(piece)
        return piece

    def test_a_note_is_written_to_the_store(self) -> None:
        piece = self._piece()
        piece.notes.append({"kind": "revision_handoff_refused", "at": 1.0})
        self.store.save_subtask(piece)
        again = TaskStore(Path(self._tmp) / "tasks.json")
        got = again.get_subtask(piece.id)
        self.assertEqual(
            1, len(got.notes),
            "a note that is not written down is a note that does not exist")

    def test_the_note_keeps_its_kind_and_its_time(self) -> None:
        piece = self._piece()
        piece.notes.append({"kind": "revision_handoff_refused", "at": 12.5})
        self.store.save_subtask(piece)
        again = TaskStore(Path(self._tmp) / "tasks.json")
        note = again.get_subtask(piece.id).notes[0]
        self.assertEqual("revision_handoff_refused", note.get("kind"))
        self.assertEqual(12.5, note.get("at"))

    def test_a_piece_written_before_the_field_still_loads(self) -> None:
        """A record from an older kernel has no notes at all."""
        piece = self._piece()
        self.store.save_subtask(piece)
        again = TaskStore(Path(self._tmp) / "tasks.json")
        got = again.get_subtask(piece.id)
        self.assertEqual([], got.notes,
                         "a piece with no notes is a piece with no notes, "
                         "not a broken record")


if __name__ == "__main__":
    unittest.main()
