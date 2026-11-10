"""v2.2.242: a declared file is a PATH, and the kernel compares paths.

Found LIVE on the deployed v2.2.241 build, on the LumiGreet job
(``8d350c8a-39b8-4680-9aeb-b1727c11b4fe``).

    "jobs need to finnish there is no getting stuck unless its something
    like the API key stops working bots dont get to decide the
    completion of the job."

    "why do I keep seeing the same old files on the lumigreet project
    and not the production stuff that should be generated"

The customer was right on both counts, and the reason was the kernel's.

LumiGreet is a TWENTY-EIGHT file deliverable: a real service, with
``frontend/src/App.tsx``, ``backend/src/server.ts``,
``backend/migrations/001_initial.sql`` and the rest. The plan owed
twenty-four of those files. Five of them reached the disk, and the
other nineteen never would, because of ONE line of code that made the
kernel keep calling a PATH a NAME.

**The first defect: the folder of the set was the folder of the PIN.**

``_declared_set`` built the set of paths a deliverable may be written to
by joining each DECLARED NAME onto the DIRECTORY OF THE PINNED FILE::

    folder = _norm_rel(pinned).rsplit("/", 1)[0]

The pinned file of the piece being worked was
``jobs/<job>/frontend/index.html``, so the folder became
``jobs/<job>/frontend`` -- and the declared name ``backend/src/config.ts``
was joined onto it to make::

    jobs/<job>/frontend/backend/src/config.ts

A path that does not exist and never will. So the set of paths the
worker was ALLOWED to write was a set of nonsense, and the kernel
refused its own instruction::

    jobs/<job>/backend/src/config.ts is not one of this deliverable's
    files. It was NOT written. ... Hand the deliverable over to the QC.

Twice refused is the end of a turn (v2.2.222), so the Programmer wrote
no bytes at all: the tool cap fired, the force-progress takeover found
nothing produced, the piece was re-dispatched, and the job walked back
into the same wall. The ONLY files that reached the disk were the ones
a piece wrote at EXACTLY its own pinned path -- because a write at the
pinned path skips the set gate altogether. That is why the customer
kept seeing the same old files: those were the only ones the kernel
would let anybody write.

The docstring above that line already said the truth -- "The folder is
the JOB's folder -- ``jobs/<task id>`` -- which does not depend on a
pin, a plan or a composition" -- and the code did the opposite.

**The second defect: a CLAIM is a path and a NAME is a basename.**

``_piece_file_claims`` reduced every piece's path to its basename, and
``_piece_ownable_files`` compared that basename with the contract's
declared names. The contract declares ``backend/src/config.ts``; the
basename is ``config.ts``; they are never equal. So a piece that wrote
a file owned NOTHING, and the refusal the worker received had no list
of the deliverable's files in it -- because the kernel could not tell
which files the piece owned. The missing-file check was empty, the
hand-over was allowed, and the reviewer was handed a file that was not
there.

So ONE key decides "the same file" here, and it is the PATH inside the
job folder. This test pins that key down:

* a declared file in a subdirectory may be written;
* a file outside the declared set is still refused;
* a PASSED file in a subdirectory is still protected;
* a piece owns the file it declared;
* the set's entry is resolved in the job's folder;
* a set of ROOT-level files behaves exactly as it always did.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import (  # noqa: E402
    Subtask, SubtaskState, Task, TaskState)
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _write_file  # noqa: E402

DECLARED = [
    "compose.yaml",
    "README.md",
    "frontend/index.html",
    "frontend/src/main.tsx",
    "frontend/src/App.tsx",
    "backend/src/config.ts",
    "backend/src/server.ts",
    "docs/tone-guide.md",
]


class _StubState:
    def get(self, *args, **kwargs):
        return None

    def set(self, *args, **kwargs):
        return None


class _LumiGreetJob(unittest.TestCase):
    """A nested deliverable: the piece being worked lives in a folder."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.task = Task.new(
            "LumiGreet",
            spec={"brief": "build the LumiGreet service",
                  "deliverable_spec": {"required_files": list(DECLARED),
                                       "entry": "compose.yaml"}},
            created_by="test")
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)

        # The piece BEING WORKED. Its pin is in a subdirectory, which is
        # the shape that broke the kernel.
        self.cur = self._piece("Programmer", "frontend/index.html")
        # A live piece that claims a declared file.
        self.writer = self._piece("Writer", "README.md")

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env
        self.tmp.cleanup()

    # -- helpers -----------------------------------------------------

    def _piece(self, role: str, out: str) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to=role,
            title=f"write {out}",
            spec={"brief": "b", "assignment": "a",
                  "output_path": f"jobs/{self.task.id}/{out}"})
        self.store.save_subtask(sub)
        return sub

    def _passed_piece(self, out: str) -> Subtask:
        sub = self._piece("Programmer", out)
        sub.state = SubtaskState.PASSED
        self.store.save_subtask(sub)
        return sub

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=None,
            current_task_id=self.task.id,
            current_subtask_id=self.cur.id,
            turn_written_paths=set(),
            turn_draft_attempts={},
            turn_draft_rejected=set())

    def _write(self, path: str, content: str) -> dict:
        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(_write_file.fn(
                {"path": path, "content": content}, self._ctx()))
        finally:
            loop.close()
        return out if isinstance(out, dict) else {}

    def _job_dir(self) -> Path:
        return (self.root / "companies" / self.cid / "workspace" / "jobs"
                / self.task.id)

    def _write_direct(self, name: str, content: str) -> None:
        target = self._job_dir() / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    @staticmethod
    def _body() -> str:
        """A body that PASSES the Programmer card's checks.

        The card wants a file that exists, at least thirty words, and no
        banned phrase. A body that failed them would be refused by
        keep-the-best, and the test would prove nothing about the gate.
        """
        return ("export const config = {\n"
                "  port: Number(process.env.PORT ?? 8080),\n"
                "  databaseUrl: process.env.DATABASE_URL ?? 'postgres://db',\n"
                "  environment: process.env.NODE_ENV ?? 'production',\n"
                "};\n"
                "export default config;\n") + (
            "// the configuration of the service is read once at startup\n"
            * 8)


class TestTheFolderIsTheJobFolder(_LumiGreetJob):
    """The write gate, with a LIVE shipper (so nothing is protected)."""

    def setUp(self) -> None:
        super().setUp()
        # A PASSED piece that claims a declared file in a subdirectory.
        self.passed = self._passed_piece("frontend/src/main.tsx")
        self._write_direct("frontend/src/main.tsx",
                           "export const main = (): void => undefined;\n")
        # The LAST claimant is the shipper (v2.2.160), and it is LIVE,
        # so the whole set is not protected from being written.
        self.shipper = self._piece("Programmer", "backend/src/server.ts")

    def test_a_declared_file_in_a_subdirectory_may_be_written(self) -> None:
        """THE regression: the kernel refused its own instruction.

        The kernel told the Programmer "Write backend/src/config.ts ...
        it is OWED and it is yours" and then refused the write, because
        the allowed set had been built on the pinned file's DIRECTORY.
        """
        out = self._write(f"jobs/{self.task.id}/backend/src/config.ts",
                          self._body())
        self.assertNotIn("error", out,
                         "a declared file must be writable: %r" % (out,))
        self.assertTrue(
            (self._job_dir() / "backend" / "src" / "config.ts").is_file(),
            "the declared file did not reach the disk")

    def test_the_refusal_names_the_files_of_the_deliverable(self) -> None:
        """A refusal must say WHICH files the deliverable is made of.

        Before this the refusal came with no list at all, because the
        kernel could not tell which files the piece owned: the piece's
        claim was a path and the declared name was a basename.
        """
        out = self._write(f"jobs/{self.task.id}/probe.txt", "scratch\n")
        self.assertIn("error", out, "a file outside the set is refused")
        message = str(out.get("error", ""))
        self.assertIn("frontend/index.html", message,
                      "the refusal must name the deliverable's own files: "
                      "%r" % (message,))

    def test_a_file_outside_the_declared_set_is_still_refused(self) -> None:
        """The gate must still hold. This fix is not 'open the floodgates'."""
        out = self._write(f"jobs/{self.task.id}/probe.txt", "scratch\n")
        self.assertIn("error", out,
                      "a file the job does not declare must be refused")
        self.assertFalse((self._job_dir() / "probe.txt").exists(),
                         "the refused file must not reach the disk")

    def test_a_passed_file_keeps_its_bytes(self) -> None:
        """The passed file is not rewritten."""
        before = (self._job_dir() / "frontend" / "src" / "main.tsx").read_text(
            encoding="utf-8")
        self._write(f"jobs/{self.task.id}/frontend/src/main.tsx",
                    self._body())
        after = (self._job_dir() / "frontend" / "src" / "main.tsx").read_text(
            encoding="utf-8")
        self.assertEqual(before, after, "a passed file was overwritten")

    # -- the readers -------------------------------------------------

    def test_the_piece_owns_the_file_it_declared(self) -> None:
        """The piece owns its own file -- the name the contract uses."""
        from agentkernel.tools import _piece_ownable_files
        names = list(DECLARED)
        owned = [str(n) for n in _piece_ownable_files(
            self._ctx(), self.task.id, self.cur, names)]
        self.assertIn("frontend/index.html", owned,
                      "the piece must own the file it wrote (owned: %r)"
                      % (owned,))

    def test_the_entry_of_the_set_is_in_the_jobs_folder(self) -> None:
        """The entry is the job's entry, not the pinned file's folder."""
        from agentkernel.tools import _declared_set
        pinned = f"jobs/{self.task.id}/frontend/index.html"
        _paths, entry = _declared_set(self._ctx(), pinned, self.cur)
        self.assertEqual(f"jobs/{self.task.id}/compose.yaml", entry,
                         "the entry must be resolved in the job's folder")

    def test_the_set_of_paths_is_the_jobs_folder(self) -> None:
        """Every declared path hangs off the job's folder."""
        from agentkernel.tools import _declared_set
        pinned = f"jobs/{self.task.id}/frontend/index.html"
        paths, _entry = _declared_set(self._ctx(), pinned, self.cur)
        self.assertIn(f"jobs/{self.task.id}/backend/src/config.ts", paths,
                      "the set must hold the declared paths")
        for path in paths:
            self.assertTrue(
                str(path).startswith(f"jobs/{self.task.id}/"),
                "a path outside the job's folder is in the set: %r"
                % (path,))


class TestAPassedShipperProtectsTheSet(_LumiGreetJob):
    """A PASSED shipper owns the set, and the set is not rewritten."""

    def setUp(self) -> None:
        super().setUp()
        # The LAST claimant is the shipper, and it has PASSED.
        self.passed = self._passed_piece("frontend/src/main.tsx")
        self._write_direct("frontend/src/main.tsx",
                           "export const main = (): void => undefined;\n")

    def test_a_declared_file_the_passed_shipper_owns_is_protected(self) -> None:
        """The shipper's set is protected: a PASSED file is not rewritten.

        The passed piece owns the whole declared set, so every declared
        file is its business. Before this the protection was looked up
        in a set of nonsense paths, so nothing matched and a shipped
        file could be overwritten.
        """
        out = self._write(f"jobs/{self.task.id}/backend/src/config.ts",
                          self._body())
        self.assertIn("error", out,
                      "a file the passed shipper owns must be protected: "
                      "%r" % (out,))


class TestARootLevelSetIsUnchanged(unittest.TestCase):
    """A set of files at the root of the job folder behaves as always."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.task = Task.new(
            "Tico Coffee",
            spec={"brief": "build the brew calculator",
                  "deliverable_spec": {"required_files": ["index.html",
                                                           "styles.css",
                                                           "app.js"],
                                       "entry": "index.html"}},
            created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write the app", final=True,
            spec={"brief": "b", "assignment": "a",
                  "output_path": f"jobs/{self.task.id}/index.html"})
        self.store.save_subtask(self.sub)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env
        self.tmp.cleanup()

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=None,
            current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
            turn_written_paths=set(),
            turn_draft_attempts={},
            turn_draft_rejected=set())

    def test_the_entry_is_unchanged(self) -> None:
        from agentkernel.tools import _declared_set
        pinned = f"jobs/{self.task.id}/index.html"
        paths, entry = _declared_set(self._ctx(), pinned, self.sub)
        self.assertEqual(f"jobs/{self.task.id}/index.html", entry)
        self.assertEqual(
            {f"jobs/{self.task.id}/{n}" for n in
             ("index.html", "styles.css", "app.js")},
            set(str(p) for p in paths))

    def test_a_declared_file_may_still_be_written(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(_write_file.fn(
                {"path": f"jobs/{self.task.id}/app.js",
                 "content": "// the application\n" * 40}, self._ctx()))
        finally:
            loop.close()
        self.assertNotIn("error", out, "a declared file must be writable")


if __name__ == "__main__":
    unittest.main()
