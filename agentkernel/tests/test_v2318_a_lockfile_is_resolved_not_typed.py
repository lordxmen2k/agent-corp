"""A LOCKFILE IS THE RESOLVER'S OUTPUT, NOT SOMETHING YOU TYPE (v2.2.318).

Found LIVE on the customer's own job, measured on the deployed v2.2.317
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED

The QC rejected the lockfile with a verdict that is exactly right::

    FAIL -- the lockfile is hand-written and not installable: it lists only
    the direct deps, with no transitive closure and no integrity hashes, so
    the exact command a reviewer would run (`npm ci`) aborts.

The kernel then asked the worker to "write the file now:
write_file(path=..., content=...)". And that instruction is a dead end.
The QC asked for the FULL TRANSITIVE CLOSURE with the REAL integrity
hashes. Measured on this very ``package.json``, in the deployed
container, that is **382 packages** and **184 893 bytes** of lockfile,
with 381 real integrity hashes. A model cannot type that, and it cannot
be faked: an integrity hash is the registry's SHA-512 of a tarball, so
it is either the real one or it is wrong.

Forty pieces tried to produce that lockfile. The kernel refused the tool
that could produce it and pointed at the one that cannot.

THE RULE

A deliverable is written by the tool that can PRODUCE it.

* A TEXT deliverable is written by ``write_file``: the model authors it.
* A BINARY deliverable is written by ``run_python``: the model writes the
  real bytes.
* A LOCKFILE is written by the RESOLVER: its content is computed from
  the dependency tree and the registry, not by an author. So the kernel
  runs npm itself -- the real npm, the one the customer will run -- and
  the file that lands is the file npm produces.

The kernel does not invent the lockfile: it runs the resolver over the
job's OWN package.json and writes npm's own output to the path the job
owes. The gates are the SAME gates ``write_file`` has, read by the SAME
readers.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths as job_paths  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.model_client import ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

try:  # the tool is new in v2.2.318 -- an import error is not a failure
    from agentkernel.tools import _npm_lockfile  # noqa: E402
except Exception:  # noqa: BLE001
    _npm_lockfile = None  # type: ignore[assignment]

try:  # the module is new in v2.2.318 -- an import error is not a failure
    from agentkernel import npmlock  # noqa: E402
except Exception:  # noqa: BLE001
    npmlock = None  # type: ignore[assignment]


class _NeverModel:
    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _State:
    """The little the tools ask of the state object."""

    def __init__(self) -> None:
        self.counters: dict[str, int] = {}

    def get(self, key: str, default: object = None) -> object:
        return self.counters.get(key, default)

    def bump(self, key: str, amount: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + amount


class _Harness(unittest.TestCase):
    """One job, a declared set, and a piece that owes the lockfile."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2318c"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {
                "required_files": ["package.json", "package-lock.json",
                                   "backend/src/server.ts"],
                "entry": "package.json"}},
            created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        cfg = AgentConfig(role="Programmer", company_id=self.cid,
                          system_prompt="",
                          inbox=self.bus.subscribe("Programmer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id
        self.name = "package-lock.json"
        self.rel = "jobs/%s/%s" % (self.task.id, self.name)
        self.job_dir = job_paths.job_dir(self.cid, self.task.id)
        self.job_dir.mkdir(parents=True, exist_ok=True)
        (self.job_dir / "package.json").write_text(
            json.dumps({"name": "lumigreet", "version": "0.1.0",
                        "dependencies": {"express": "^4.18.2"}}),
            encoding="utf-8")
        self.path = self.job_dir / self.name
        self.addCleanup(self._close_bus)

    def _close_bus(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    # -- the piece -----------------------------------------------------------
    def _piece(self, name: str | None = None) -> Subtask:
        rel = self.rel if name is None else "jobs/%s/%s" % (self.task.id, name)
        old = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                          title="write %s" % rel,
                          spec={"output_path": rel})
        old.state = SubtaskState.FAILED
        self.store.save_subtask(old)
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="%s -- owed by the job (no owner)" % rel,
            # v2.2.334. The piece carries a rejection of its OWN file:
            # the bytes must change only when there is something to
            # answer, and the reviewer's notes have to name this file.
            spec={"output_path": rel, "revision_of": old.id,
                  "qc_feedback": ("FAIL -- %s is not a real lockfile."
                                  % rel.rsplit("/", 1)[-1])})
        piece.state = SubtaskState.RUNNING
        piece.created_at = time.time() + 30.0
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        (self.agent._piece_file_rel, self.agent._piece_file_abs,
         self.agent._piece_file_start) = self.agent._piece_file_snapshot()
        self.agent._piece_file_piece = self.agent._piece_file_piece_of(
            self.agent._piece_file_rel)
        return piece

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_State(), meter=None,
            current_task_id=self.task.id,
            current_subtask_id=self.agent.current_subtask_id)


class TestTheLockfileIsResolvedNotTyped(_Harness):
    """v2.2.318. THE TOOL THAT CAN PRODUCE IT."""

    def test_the_kernel_carries_a_lockfile_resolver(self) -> None:
        """A module the kernel imports at run time and the image does not
        carry is a feature that exists only on the developer's machine
        (the v2.2.133 lesson). So the resolver ships with the kernel."""
        self.assertIsNotNone(
            npmlock,
            "the kernel has no lockfile resolver, so a lockfile can only "
            "ever be typed by hand -- and a hand-written lockfile does "
            "not install")
        self.assertTrue(
            callable(getattr(npmlock, "resolve_lockfile", None)),
            "the resolver cannot resolve a lockfile")
        self.assertTrue(
            callable(getattr(npmlock, "is_a_lockfile", None)),
            "the kernel cannot tell a lockfile from any other file")

    def test_the_resolver_is_a_tool_the_worker_can_call(self) -> None:
        """A tool that is not handed over is a tool that does not exist."""
        self.assertIsNotNone(
            npmlock,
            "the kernel has no lockfile resolver")
        from agentkernel.tools import BUILTIN_TOOLS
        names = {getattr(t, "name", "") for t in BUILTIN_TOOLS}
        self.assertIn("npm_lockfile", names,
                      "the worker has no way to resolve a lockfile: %s"
                      % sorted(names))

    def test_the_note_names_the_resolver_for_a_lockfile(self) -> None:
        """The guidance must name the tool that CAN produce the file."""
        self._piece()
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the kernel said nothing about the file")
        self.assertFalse(moved, "the turn is treated as delivered")
        self.assertIn(self.rel, note,
                      "the note does not name the path: %r" % (note,))
        self.assertIn("npm_lockfile", note,
                      "the note does not name the action that can produce a "
                      "lockfile: %r" % (note,))
        self.assertNotIn("write_file", note,
                         "the note still sends the worker to the tool that "
                         "cannot produce a lockfile: %r" % (note,))

    def test_the_tool_writes_the_lockfile_the_resolver_produced(self) -> None:
        """THE FIX. One call, and the file npm produced is on disk."""
        self.assertIsNotNone(npmlock, "the kernel has no lockfile resolver")
        self.assertIsNotNone(_npm_lockfile,
                             "the worker has no tool that resolves a "
                             "lockfile")
        self._piece()
        seen: dict[str, object] = {}

        async def fake_resolve(job_dir: Path, out_path: Path, **kw: object):
            seen["job_dir"] = job_dir
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                json.dumps({"name": "lumigreet", "lockfileVersion": 3,
                            "packages": {
                                "": {"name": "lumigreet"},
                                "node_modules/express": {
                                    "version": "4.18.2",
                                    "integrity": "sha512-REAL"}}}), "utf-8")
            return {"ok": True, "bytes": out_path.stat().st_size,
                    "packages": 2, "integrity": 1, "lockfileVersion": 3}

        original = npmlock.resolve_lockfile
        npmlock.resolve_lockfile = fake_resolve
        self.addCleanup(lambda: setattr(npmlock, "resolve_lockfile",
                                         original))
        out = asyncio.run(_npm_lockfile.fn({"path": self.rel},
                                           self._ctx()))
        self.assertNotIn("error", out,
                         "the resolver was refused: %r" % (out,))
        self.assertTrue(self.path.is_file(),
                        "the lockfile is not on disk: %r" % (out,))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("sha512-REAL", text,
                      "the file on disk is not the resolver's output: %r"
                      % (text,))
        self.assertEqual(2, out.get("packages"),
                         "the tool did not report the closure: %r" % (out,))
        self.assertEqual(1, out.get("integrity"),
                         "the tool did not report the integrity hashes: %r"
                         % (out,))

    def test_the_tool_refuses_a_file_that_is_not_a_lockfile(self) -> None:
        """The resolver produces npm's lockfiles and nothing else."""
        self.assertIsNotNone(npmlock, "the kernel has no lockfile resolver")
        self.assertIsNotNone(_npm_lockfile,
                             "the worker has no tool that resolves a "
                             "lockfile")
        self._piece()
        out = asyncio.run(_npm_lockfile.fn(
            {"path": "jobs/%s/backend/src/server.ts" % self.task.id},
            self._ctx()))
        self.assertIn("error", out,
                      "the resolver was allowed to write a source file: %r"
                      % (out,))
        self.assertEqual("not_a_lockfile", out.get("refused"),
                         "the refusal does not say why: %r" % (out,))

    def test_the_tool_refuses_a_path_outside_the_deliverable(self) -> None:
        """The SAME gate write_file has: a file that is not the
        deliverable's own file is not written."""
        self.assertIsNotNone(npmlock, "the kernel has no lockfile resolver")
        self.assertIsNotNone(_npm_lockfile,
                             "the worker has no tool that resolves a "
                             "lockfile")
        self._piece()
        out = asyncio.run(_npm_lockfile.fn(
            {"path": "jobs/%s/other/package-lock.json" % self.task.id},
            self._ctx()))
        self.assertIn("error", out,
                      "the resolver wrote a file that is not the "
                      "deliverable's: %r" % (out,))
        self.assertFalse(
            (self.job_dir / "other" / "package-lock.json").exists(),
            "the file was written anyway: %r" % (out,))

    def test_the_resolver_reads_the_jobs_own_package_json(self) -> None:
        """The lockfile is resolved from the JOB's manifest -- not from a
        manifest the tool made up."""
        self.assertIsNotNone(npmlock, "the kernel has no lockfile resolver")
        self.assertIsNotNone(_npm_lockfile,
                             "the worker has no tool that resolves a "
                             "lockfile")
        self._piece()
        seen: dict[str, object] = {}

        async def fake_resolve(job_dir: Path, out_path: Path, **kw: object):
            seen["job_dir"] = Path(job_dir)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text("{}", encoding="utf-8")
            return {"ok": True, "bytes": 2, "packages": 1, "integrity": 1,
                    "lockfileVersion": 3}

        original = npmlock.resolve_lockfile
        npmlock.resolve_lockfile = fake_resolve
        self.addCleanup(lambda: setattr(npmlock, "resolve_lockfile",
                                         original))
        asyncio.run(_npm_lockfile.fn({"path": self.rel}, self._ctx()))
        self.assertEqual(self.job_dir, seen.get("job_dir"),
                         "the resolver was pointed somewhere else: %r"
                         % (seen,))
        self.assertTrue((Path(str(seen.get("job_dir")))
                         / "package.json").is_file(),
                        "the job folder has no package.json to resolve")


class TestTheOldCasesStillHold(_Harness):
    """A change that widens a feature must also prove the old case works."""

    def test_a_text_file_is_still_written_with_write_file(self) -> None:
        """The old case still works: a TypeScript file is text."""
        name = "backend/src/server.ts"
        self.name = name
        self.rel = "jobs/%s/%s" % (self.task.id, name)
        self.path = self.job_dir / name
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("export const x = 1;\n", encoding="utf-8")
        self._piece(name)
        note, _moved = asyncio.run(self.agent._piece_file_status())
        self.assertIn("write_file", note,
                      "the note does not name the action: %r" % (note,))
        self.assertNotIn("npm_lockfile", note,
                         "a source file is not a lockfile: %r" % (note,))

    def test_the_script_is_still_refused_for_a_text_file(self) -> None:
        """Twenty-five scripts is not a turn of work, and that rule stands."""
        name = "backend/src/server.ts"
        self.name = name
        self.rel = "jobs/%s/%s" % (self.task.id, name)
        self.path = self.job_dir / name
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("export const x = 1;\n", encoding="utf-8")
        self._piece(name)
        asyncio.run(self.agent._piece_file_status())
        out = asyncio.run(self.agent._piece_file_explore_refusal(
            ToolCall(name="run_python", arguments={"code": "print(1)"})))
        self.assertIsNotNone(out,
                             "the script was allowed for a TEXT file: %r"
                             % (out,))
        self.assertEqual(out.get("refused"), "exploring_instead_of_writing")

    def test_a_binary_file_is_still_written_with_run_python(self) -> None:
        """The v2.2.318 binary rule still stands: a PNG is bytes."""
        name = "frontend/public/icons/icon-192.png"
        self.name = name
        self.rel = "jobs/%s/%s" % (self.task.id, name)
        self.path = self.job_dir / name
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b"\x89PNG\r\n\x1a\n")
        self._piece(name)
        note, _moved = asyncio.run(self.agent._piece_file_status())
        self.assertIn("run_python", note,
                      "the note does not name the action: %r" % (note,))
        self.assertNotIn("npm_lockfile", note,
                         "a PNG is not a lockfile: %r" % (note,))

    def test_the_refusal_of_a_script_still_names_the_resolver(self) -> None:
        """A lockfile's guidance is the resolver -- so the refusal that
        says "write the file now" must say it with the resolver too."""
        self._piece()
        asyncio.run(self.agent._piece_file_status())
        out = asyncio.run(self.agent._piece_file_explore_refusal(
            ToolCall(name="run_python", arguments={"code": "print(1)"})))
        self.assertIsNotNone(out,
                             "the script was allowed for a lockfile: %r"
                             % (out,))
        self.assertIn("npm_lockfile", out.get("note", ""),
                      "the refusal does not name the tool that can "
                      "produce the lockfile: %r" % (out.get("note"),))


if __name__ == "__main__":
    unittest.main()
