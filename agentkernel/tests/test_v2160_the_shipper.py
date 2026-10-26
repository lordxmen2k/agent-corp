"""v2.2.160: A PLAN THAT FORGOT TO SAY WHO SHIPS IS NOT A PLAN.

Found LIVE on the deployed v2.2.158 build, by the final measurement.

Job ``db281b55`` -- the Tico Coffee brew calculator. The COO's plan
created three pieces and marked **NONE** of them final. The kernel's
rule for that case was "every live piece delivers the whole set"
(v2.2.74), so every piece was asked for the job's three declared files:
``index.html``, ``styles.css`` and ``app.js``.

The COPYWRITER's piece was ``tips.md``. It was told it still owed the
app's three files. It went looking for them, called ``read_file`` on
the job FOLDER, and died::

    tool read_file failed: [Errno 21] Is a directory: '.../jobs/db281b55-...'
    ... the same thing four times ...
    v3 stuck-on-errors: Copywriter got 4 consecutive error results.
    Breaking the loop so the next wakeup can drive a different action.

and then the barrier reported::

    think_and_act exited via stuck detection with no tool calls
    completed. Auto-failing the request.

Two defects, and both are the kernel's:

1. A plan that forgot to say who ships must not hand EVERY worker the
   whole job. The shipper is decided by CLAIM: the live piece that
   claims a file the job DECLARED, and the last of them -- because the
   shipper assembles last.
2. ``read_file`` on a FOLDER must be refused the way a missing file is
   refused -- with a note that says what is IN there. It used to raise
   ``IsADirectoryError`` out of the tool, and four of those ended the
   turn with nothing done.

The old cases must keep working:

* a plan that DOES mark a piece final is unchanged -- the final piece
  ships, and only it;
* a job that declares NO files is unchanged -- there is no set and no
  shipper to decide.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

DECLARED = ["index.html", "styles.css", "app.js"]


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _V2160Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get
        self.bus.subscribe("Copywriter")
        self.bus.subscribe("Programmer")
        self.task = Task.new(
            "Build the Tico Coffee brew calculator",
            spec={"brief": "build the brew calculator",
                  "deliverable_spec": {"required_files": list(DECLARED)}},
            created_by="test")
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _piece(self, role: str, out: str, final: bool = False) -> Subtask:
        spec = {"brief": "b", "assignment": "a"}
        if out:
            spec["output_path"] = f"jobs/{self.task.id}/{out}"
        sub = Subtask.new(parent_id=self.task.id, assigned_to=role,
                          title=f"{role} piece", spec=spec, final=final)
        self.store.save_subtask(sub)
        return sub

    def _ctx(self, role: str = "Copywriter") -> ToolContext:
        return ToolContext(role=role, company_id=self.cid, bus=self.bus,
                           tasks=self.store, state=_StubState(), meter=None,
                           current_task_id=self.task.id)

    def _owns(self, sub: Subtask) -> list:
        from agentkernel.tools import _piece_declared_set
        out = _piece_declared_set(self._ctx(), self.task.id, sub)
        return [str(n) for n in (out.get("names") or [])]

    def _delivers(self, sub: Subtask) -> bool:
        from agentkernel.tools import _delivers_the_whole_set
        return _delivers_the_whole_set(self._ctx(), sub, self.task.id)


class TestAPlanThatForgotTheShipper(_V2160Base):
    """THE live defect: every worker was handed the whole job."""

    def _the_live_plan(self):
        """The plan the COO actually submitted on job db281b55.

        Three pieces, NONE of them final: the copy piece (tips.md), a
        copy piece that claimed no file at all, and the app piece
        (index.html).
        """
        copy = self._piece("Copywriter", "tips.md")
        self._piece("Copywriter", "")           # claimed nothing
        app = self._piece("Programmer", "index.html")
        return copy, app

    def test_the_copy_piece_is_not_asked_for_the_apps_files(self) -> None:
        """The Copywriter's piece is tips.md. It does not owe the app."""
        copy, _app = self._the_live_plan()
        owned = self._owns(copy)
        self.assertNotIn("index.html", owned,
                         "the copy piece must not be asked for the app's "
                         "file (owned: %r)" % (owned,))
        self.assertNotIn("styles.css", owned,
                         "the copy piece must not be asked for the app's "
                         "file (owned: %r)" % (owned,))
        self.assertNotIn("app.js", owned,
                         "the copy piece must not be asked for the app's "
                         "file (owned: %r)" % (owned,))

    def test_the_piece_that_claims_a_declared_file_ships_the_set(self) -> None:
        """The app piece owns the set nobody else claimed."""
        _copy, app = self._the_live_plan()
        owned = self._owns(app)
        for name in DECLARED:
            self.assertIn(name, owned,
                          "the piece that claims a declared file owns the "
                          "set nobody else claimed (owned: %r)" % (owned,))
        self.assertTrue(self._delivers(app),
                        "the piece that claims a declared file ships")

    def test_the_copy_piece_does_not_ship(self) -> None:
        copy, _app = self._the_live_plan()
        self.assertFalse(self._delivers(copy),
                         "a copy piece is not the shipper")


class TestTheOldCasesStillHold(_V2160Base):
    """A change that widens a feature must also prove the old case works."""

    def test_a_plan_that_marks_a_piece_final_is_unchanged(self) -> None:
        """The final piece ships, and only it."""
        copy = self._piece("Copywriter", "tips.md")
        self._piece("Programmer", "index.html")
        last = self._piece("Integrator", "index.html", final=True)
        self.assertFalse(self._delivers(copy),
                         "a copy deck is not the whole deliverable")
        self.assertTrue(self._delivers(last),
                        "the final piece delivers the set")

    def test_a_job_with_no_declared_files_is_unchanged(self) -> None:
        """No set, no shipper to decide: every piece delivers."""
        self.task.spec = {"brief": "Build the page."}
        self.store.save(self.task)
        copy = self._piece("Copywriter", "copy-deck.md")
        self._piece("Engineer", "index.html")
        self.assertTrue(self._delivers(copy),
                        "a job that declares no files keeps the old "
                        "behaviour")

    def test_a_single_piece_still_ships_the_set(self) -> None:
        """The shape every job that has ever shipped had."""
        only = self._piece("Programmer", "index.html")
        self.assertTrue(self._delivers(only))
        self.assertEqual(self._owns(only), DECLARED,
                         "one piece owns the whole declared set")


class TestReadingAFolderIsRefused(_V2160Base):
    """A folder is not a file, and asking for one must not crash."""

    def _folder(self) -> Path:
        ws = self.root / "companies" / self.cid / "workspace"
        job = ws / "jobs" / self.task.id
        job.mkdir(parents=True, exist_ok=True)
        (job / "index.html").write_text("<html></html>\n", encoding="utf-8")
        (job / "app.js").write_text("// app\n", encoding="utf-8")
        return job

    def _read(self, path: str) -> dict:
        from agentkernel.tools import _read_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _read_file.fn({"path": path}, self._ctx("Copywriter")))
        except Exception as exc:  # noqa: BLE001
            # v2.2.160: the old reader RAISED here (IsADirectoryError on
            # Linux, PermissionError on Windows). The test has to see
            # that as a failure of the BEHAVIOUR and not as a crash of
            # the test, so it fails on the ASSERTION.
            self.fail("reading a folder must be REFUSED, not raise "
                      "(%s: %s)" % (type(exc).__name__, exc))
        finally:
            loop.close()

    def test_a_folder_is_refused_with_what_is_in_it(self) -> None:
        job = self._folder()
        out = self._read(str(job))
        self.assertIn("error", out,
                      "a folder must be refused, not read")
        self.assertIn("folder", str(out.get("error", "")).lower(),
                      "the refusal must say it is a folder")
        self.assertIn("index.html", out.get("available") or [],
                      "the refusal must say what IS in there")
        self.assertIn("index.html", out.get("available") or [],
                      "the refusal must name the file the worker wanted")

    def test_the_job_folder_is_refused_too(self) -> None:
        """The live case: the worker asked for the job FOLDER."""
        self._folder()
        out = self._read(f"jobs/{self.task.id}")
        self.assertIn("error", out,
                      "the job folder must be refused, not read")
        self.assertIn("folder", str(out.get("error", "")).lower(),
                      "the refusal must say it is a folder")


if __name__ == "__main__":
    unittest.main()
