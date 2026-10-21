"""v2.2.26: the kernel must not trust the path the model reports.

Live symptom: the MiraTent deliverable was written CORRECTLY to
``jobs/<task>/miratent-translation.md`` -- write_file rewrote the
model's misspelling to the pinned path -- but the worker then reported
"mirentent-translation.md" in its hand-off message, and the kernel
recorded THAT.

The subtask pointed at a file that did not exist. The QC was asked to
review a missing file. The auto-deliver watchdog looked for the wrong
name. And the final verification could not find the deliverable at all,
even though it was on disk, correctly named, all along.

The same is true of the QC's own report of the path it reviewed.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class TestReportedPathIsNotTrusted(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={
            "deliverable_filename": "miratent-translation.md",
        }, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="Translate the manual", final=True,
            spec={"output_path": f"jobs/{self.task.id}/miratent-translation.md"},
        )
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        # The deliverable is on disk, correctly named. The body is long
        # enough to clear the role card's deterministic word-count check.
        ws = (self.root / "companies" / "c1" / "workspace"
              / "jobs" / self.task.id)
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "miratent-translation.md").write_text(
            "Paso 1. Desempaque la tienda MiraTent y coloque los componentes "
            "sobre una superficie plana, extender las estacas y comprobar "
            "que todas las cremalleras queden cerradas.\n",
            encoding="utf-8",
        )
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.ctx = ToolContext(
            role="Copywriter", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _resolve(self, reported: str) -> str:
        from agentkernel.tools import _resolve_deliverable_path
        return _resolve_deliverable_path(self.ctx, self.sub, reported)

    def test_a_misspelt_path_is_corrected_to_the_pinned_path(self) -> None:
        misspelt = f"jobs/{self.task.id}/mirentent-translation.md"
        self.assertFalse(
            (self.root / "companies" / "c1" / "workspace" / misspelt).exists()
        )
        self.assertEqual(
            self._resolve(misspelt),
            f"jobs/{self.task.id}/miratent-translation.md",
        )

    def test_a_correct_path_is_left_alone(self) -> None:
        right = f"jobs/{self.task.id}/miratent-translation.md"
        self.assertEqual(self._resolve(right), right)

    def test_a_bare_filename_is_resolved_to_the_pinned_path(self) -> None:
        self.assertEqual(
            self._resolve("mirentent-translation.md"),
            f"jobs/{self.task.id}/miratent-translation.md",
        )

    def test_the_correction_is_counted(self) -> None:
        before = self.bus.crutch_counters.get("deliverable_path_corrected", 0)
        self._resolve(f"jobs/{self.task.id}/mirentent-translation.md")
        after = self.bus.crutch_counters.get("deliverable_path_corrected", 0)
        self.assertEqual(after, before + 1)

    def test_the_worker_hand_off_records_the_correct_path(self) -> None:
        """The legacy hand-off must not record a path that does not exist."""
        from agentkernel.tools import _send_message
        asyncio.new_event_loop().run_until_complete(
            _send_message.fn({
                "to": "QC",
                "kind": "request",
                "task_id": self.task.id,
                "subtask_id": self.sub.id,
                "body": {
                    "text": "ready for review",
                    # the model's misspelling
                    "deliverable_path":
                        f"jobs/{self.task.id}/mirentent-translation.md",
                },
            }, self.ctx)
        )
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(
            sub.deliverable_path,
            f"jobs/{self.task.id}/miratent-translation.md",
            "the subtask must point at the file that actually exists",
        )


if __name__ == "__main__":
    unittest.main()
