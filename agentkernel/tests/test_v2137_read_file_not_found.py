"""THE MISS MUST NOT TEACH THE MODEL A PATH THAT IS NOT THERE.

v2.2.137. Found live, on the deployed product, by the CFO of a job.

The CFO called ``read_file`` for seven files that never existed --
``state.json``, ``messages.json``, ``inbox.json``, ``jobs/index.json``,
``ledger.json``, ``memory/CFO.md``, ``tasks.ndjson`` -- and every answer
said the same thing::

    file not found: /tmp/agent-corp-data/<cid>/workspace/state.json

That folder holds nothing in the deployed product, so the message named
a path that DOES NOT EXIST. The model read the consistent prefix as the
truth and kept probing inside it, until "v3 stuck-on-errors: 4
consecutive error results" ended the turn. It happened twice.

So the miss is now reported against the truth:

* ONE company root -- ``agentkernel.paths.resolve_company_root`` -- so
  the reader, the writer, the job folder and the workspace root cannot
  disagree about where this company's files live;
* the error names what the worker asked for, lists the REAL paths that
  were tried, lists what IS really there, and points at the company
  workspace root.

These tests fail on the old code: the reader built the path itself,
fell back to a hard-coded folder that does not exist, and answered with
that folder's path.
"""
from __future__ import annotations

import asyncio
import os
import re
import tempfile
import unittest
from pathlib import Path

from agentkernel import paths
from agentkernel.bus import MessageBus
from agentkernel.task import Subtask, SubtaskState, Task
from agentkernel.task_store import TaskStore
from agentkernel.tools import ToolContext, _read_file, _write_file

#: An absolute path in running text (POSIX or Windows).
_ABS_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|[\\/])[^\s\"'<>,;]+")

#: The legacy data root, in EITHER separator: pathlib renders
#: ``/tmp/agent-corp-data`` as ``\tmp\agent-corp-data`` on Windows, so a
#: check that only looks for the POSIX spelling would pass on the old
#: code there.
_LEGACY_ROOT = re.compile(r"[/\\]tmp[/\\]agent-corp-data")


def _paths_in(text: str) -> list[str]:
    """Every absolute path named in a piece of text."""
    return _ABS_PATH.findall(text or "")


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class _Company:
    """One company whose files live in the NESTED layout.

    The control plane's own layout nests one more ``companies``
    (``<data>/companies/companies/<company_id>``). The env-derived path
    (``<data>/companies/<company_id>``) does NOT exist there -- and the
    old reader only ever looked at the env-derived path, so it could
    not read this company's files at all.

    That is the case the resolver exists for, and the case these tests
    pin down.
    """

    def __init__(self, tmp: str, cid: str = "co-v2137"):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = cid
        self.company = self.root / "companies" / "companies" / cid
        self.workspace = self.company / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        (self.workspace / "README.md").write_text(
            "# the company\n", encoding="utf-8")
        (self.workspace / "index.html").write_text(
            "<html><body>hi</body></html>", encoding="utf-8")
        self.store = TaskStore(self.company / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = cid
        self.task = Task.new("job", spec={"brief": "do the thing."},
                              created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="CFO", title="read the thing",
            final=True, spec={"brief": "read the thing."})
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self, role: str = "CFO") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=set(),
        )

    def read(self, path: str, ctx: ToolContext | None = None) -> dict:
        return asyncio.run(_read_file.fn({"path": path}, ctx or self.ctx()))

    def write(self, path: str, content: str,
              ctx: ToolContext | None = None) -> dict:
        return asyncio.run(_write_file.fn(
            {"path": path, "content": content}, ctx or self.ctx()))


class _CompanyCase(unittest.TestCase):
    """A company in the nested layout, with AGENT_CORP_DATA pointed at it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Company(self._tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()


class TestTheFileThatIsThereIsRead(_CompanyCase):
    def test_a_file_in_the_company_root_is_read(self) -> None:
        """THE OLD CASE MUST KEEP WORKING -- in the RIGHT folder.

        On the old code the reader built the path from AGENT_CORP_DATA
        and looked in a folder that does not exist, so this company was
        unreadable: the answer was "file not found" for a file that was
        sitting right there.
        """
        out = self.h.read("README.md")
        self.assertNotIn("error", out, out)
        self.assertIn("the company", str(out.get("content") or ""))
        self.assertEqual(out.get("path"), str(self.h.workspace / "README.md"))

    def test_the_company_root_is_the_one_the_resolver_gives(self) -> None:
        """ONE answer to "where does this company live"."""
        self.assertEqual(paths.resolve_company_root(self.h.cid), self.h.company)


class TestAMissIsReportedHonestly(_CompanyCase):
    def setUp(self) -> None:
        super().setUp()
        self.out = self.h.read("state.json")

    def test_the_miss_is_an_error(self) -> None:
        self.assertIn("error", self.out, self.out)
        self.assertIn("file not found", str(self.out.get("error")))

    def test_every_path_it_looked_in_is_under_the_real_company_root(self) -> None:
        """THE DEFECT. Every path named is a REAL location.

        On the old code the answer named
        ``/tmp/agent-corp-data/<cid>/workspace/state.json`` -- a folder
        that holds nothing in the deployed product.
        """
        looked_in = list(self.out.get("looked_in") or [])
        self.assertTrue(looked_in, "the miss must say where it looked")
        for entry in looked_in:
            self.assertTrue(
                entry.startswith(str(self.h.company)),
                "the miss named %r, which is NOT under the company root "
                "%r" % (entry, str(self.h.company)))
            self.assertIsNone(
                _LEGACY_ROOT.search(entry),
                "the miss named the hard-coded folder %r" % entry)

    def test_the_error_does_not_name_the_hard_coded_folder(self) -> None:
        """THE DEFECT, in the string the model reads.

        The old error was "file not found:
        /tmp/agent-corp-data/<cid>/workspace/state.json" -- a path that
        does not exist, told to the model as if it were the truth.
        """
        self.assertIsNone(_LEGACY_ROOT.search(str(self.out.get("error"))),
                          "the error still names the hard-coded folder: %r"
                          % self.out.get("error"))
        self.assertIsNone(_LEGACY_ROOT.search(str(self.out)),
                          "the answer still names the hard-coded folder: %r"
                          % self.out)

    def test_available_lists_the_files_that_are_really_there(self) -> None:
        """The model gets ONE honest correction: here is what IS here."""
        available = list(self.out.get("available") or [])
        self.assertIn("README.md", available, available)
        self.assertIn("index.html", available, available)
        self.assertEqual(available, sorted(available))

    def test_the_note_names_the_real_workspace_root(self) -> None:
        note = str(self.out.get("note") or "")
        self.assertIn(str(self.h.workspace), note)
        self.assertTrue(self.h.workspace.exists(),
                        "the note must name a workspace root that EXISTS")

    def test_the_note_does_not_send_the_model_anywhere_else(self) -> None:
        """The note may only point at the company it belongs to."""
        note = str(self.out.get("note") or "")
        self.assertTrue(note, "a miss must carry a note: %r" % self.out)
        for token in _paths_in(note):
            self.assertTrue(
                token.startswith(str(self.h.company)),
                "the note sent the model to %r, which is outside the "
                "company folder %r" % (token, str(self.h.company)))

    def test_the_miss_does_not_count_as_a_refusal(self) -> None:
        """A file that is not there is not a containment breach."""
        self.assertIsNone(self.out.get("refused"), self.out)
        self.assertEqual(
            self.h.bus.crutch_counters.get("absolute_read_refused", 0), 0)


class TestTheWriterAndTheReaderAgree(_CompanyCase):
    def test_a_file_written_by_write_file_is_read_by_read_file(self) -> None:
        """ONE answer, so the reader finds what the writer wrote.

        On the old code the writer put the file under
        ``<data>/companies/<cid>/workspace`` and the reader looked
        there too -- but that is a DIFFERENT company folder from the
        one the resolver names, so the file the worker wrote was in a
        folder nobody was reading.
        """
        ctx = self.h.ctx()
        rel = "jobs/%s/notes.md" % self.h.task.id
        out = self.h.write(rel, "the note", ctx)
        self.assertNotIn("error", out, out)
        landed = self.h.workspace / "jobs" / self.h.task.id / "notes.md"
        self.assertTrue(landed.is_file(),
                        "write_file put the file somewhere else: %s" % landed)
        back = self.h.read(rel, ctx)
        self.assertNotIn("error", back, back)
        self.assertIn("the note", str(back.get("content") or ""))


class TestTheContainmentRulesStillHold(_CompanyCase):
    def test_an_absolute_path_outside_the_company_is_refused(self) -> None:
        """THE OLD RULE MUST KEEP WORKING.

        A read is contained by the COMPANY: an absolute path anywhere
        else is refused, and the refusal is counted.
        """
        outside = Path(os.environ.get("SYSTEMROOT", "C:/Windows")) / "hosts"
        out = self.h.read(str(outside))
        self.assertEqual(out.get("refused"), "path_outside_company", out)
        self.assertNotIn("content", out, out)
        self.assertEqual(
            self.h.bus.crutch_counters.get("absolute_read_refused", 0), 1,
            "a refused read was not counted: a refusal nobody can see is "
            "not a refusal")

    def test_a_repeat_read_still_gets_the_hint(self) -> None:
        """THE OLD RULE MUST KEEP WORKING: the repeat-read counter."""
        ctx = self.h.ctx()
        first = self.h.read("README.md", ctx)
        second = self.h.read("README.md", ctx)
        self.assertNotIn("_hint", first, first)
        self.assertIn("_hint", second, second)
        self.assertIn("already read this file", str(second.get("_hint")))


class TestACompanyInAnotherLayoutIsStillReadable(unittest.TestCase):
    """A company whose files live in another REAL layout is readable."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "co-v2137"
        # The first candidate holds company files (so the resolver picks
        # it) ...
        first = self.root / "companies" / self.cid
        first.mkdir(parents=True)
        (first / "company.json").write_text("{}", encoding="utf-8")
        # ... and the deliverable lives in the nested layout.
        other = self.root / "companies" / "companies" / self.cid
        (other / "workspace").mkdir(parents=True)
        (other / "workspace" / "notes.md").write_text("in here", encoding="utf-8")

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self._tmp.cleanup()

    def test_the_file_is_found_in_the_other_layout(self) -> None:
        from agentkernel.tools import ToolContext as _TC
        ctx = _TC(role="CFO", company_id=self.cid, bus=None, tasks=None,
                  state=_StubState(), meter=None, current_task_id="job-1")
        out = asyncio.run(_read_file.fn({"path": "notes.md"}, ctx))
        self.assertNotIn("error", out, out)
        self.assertIn("in here", str(out.get("content") or ""))


class TestAnEmptyWorkspaceSaysSo(unittest.TestCase):
    """A company folder with nothing in it is not a dead end."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "co-v2137"
        self.company = self.root / "companies" / self.cid
        self.workspace = self.company / "workspace"
        self.workspace.mkdir(parents=True)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self._tmp.cleanup()

    def test_the_note_says_the_folder_is_empty(self) -> None:
        from agentkernel.tools import ToolContext as _TC
        ctx = _TC(role="CFO", company_id=self.cid, bus=None, tasks=None,
                  state=_StubState(), meter=None, current_task_id="job-1")
        out = asyncio.run(_read_file.fn({"path": "state.json"}, ctx))
        self.assertIn("error", out, out)
        self.assertEqual(out.get("available"), [], out)
        self.assertIn("empty", str(out.get("note")))


if __name__ == "__main__":
    unittest.main()
