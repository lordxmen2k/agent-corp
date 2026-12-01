"""THE REVIEWER JUDGES ITS OWN PIECE (v2.2.376).

THE LIVE DEFECT, measured on the operator's own Northwind Labs job
(``0e411279``), round 4, 2026-12-01.

The deliverable was a SET of six files and the job builds it ONE PIECE AT
A TIME. Two pieces were written and handed over while three of the
others had not been written yet -- and the reviewer failed BOTH of them
for a reason that had nothing to do with the file it was shown:

    FAIL -- the deliverable set is still incomplete against the brief's
    required_files contract: only 3 of 6 files are present
    (data/fetcher.py, frontend/index.html, server/main.py). The server
    itself satisfies its own requirements...

The reviewer's own words: the server was fine, and the piece was failed
because the SET was not finished. The other one:

    FAIL -- deliverable set is incomplete against the brief: only 2 of
    the 6 required files are present (data/fetcher.py,
    frontend/index.html). Missing and must be built: (1) server/main.py
    -- FastAPI server serving /api/quote...

Both pieces were re-planned and rewritten -- two whole document
generations each -- to be failed for exactly the same reason again.

WHY
---

The reviewer's prompt said:

    Judge the WHOLE set against the brief -- is every file the brief
    asked for actually there ... A file that is listed but missing ...
    is a FAIL.

and the body handed it the JOB's contract (six files) next to the files
that existed (two or three). So the kernel asked the reviewer to fail a
piece for a file that another piece was still writing.

THE RULE
--------

**THE REVIEWER JUDGES ITS OWN PIECE.** The set is judged when the set
is COMPLETE, and the kernel -- which is the only thing that knows --
tells the reviewer which of the two it is.

So the review request carries two facts:

* ``set_state`` -- ``"complete"`` when every declared file is on disk
  and is a deliverable, ``"incomplete"`` when other pieces are still
  writing theirs;
* ``set_missing`` -- the names of the files that are not there yet.

And the prompt says what each state means: while the set is incomplete,
a file that another piece owns is NOT this piece's failure.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


#: The job's declared set: three Python files, in three folders.
SET_FILES = ["server/main.py", "data/fetcher.py", "packaging/build.py"]

HEALTHY = "VALUE = 1\n"


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A subtask whose deliverable is a SET of three files."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": "Build the stock dashboard server.",
            "output_path": f"jobs/{self.task.id}/server/main.py",
            "deliverable_spec": {
                "required_files": list(SET_FILES),
                "entry": "server/main.py",
            },
        }
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="Server", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="Engineer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_Stub(), meter=None,
            current_task_id=self.task.id, current_subtask_id=self.sub.id,
        )

    def folder(self) -> Path:
        return (self.root / "companies" / self.cid / "workspace" / "jobs"
                / self.task.id)

    def put(self, name: str, content: str = HEALTHY) -> None:
        target = self.folder() / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def review_body(self) -> dict[str, Any]:
        """The body the kernel builds for the reviewer."""
        from agentkernel.tools import attach_review_input
        body: dict[str, Any] = {
            "deliverable_path": f"jobs/{self.task.id}/server/main.py",
            "subtask_id": self.sub.id,
            "brief": "Build the stock dashboard server.",
            "requirements": "A FastAPI app.",
        }
        return attach_review_input(self.ctx(), body, self.sub, self.task.id)


class _HarnessCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()


class TestTheRequestSaysWhetherTheSetIsComplete(_HarnessCase):
    """THE KERNEL IS THE ONLY THING THAT KNOWS, SO IT SAYS."""

    def test_the_request_says_the_set_is_incomplete_when_a_file_is_missing(
            self) -> None:
        self.h.put("server/main.py")
        self.h.put("data/fetcher.py")
        body = self.h.review_body()
        self.assertEqual(
            "incomplete", body.get("set_state"),
            f"the request must say the set is unfinished: {sorted(body)}")
        self.assertIn("packaging/build.py", list(body.get("set_missing") or []),
                      f"the request must name the file that is missing: "
                      f"{body.get('set_missing')}")

    def test_the_request_says_the_set_is_complete_when_every_file_is_there(
            self) -> None:
        for name in SET_FILES:
            self.h.put(name)
        body = self.h.review_body()
        self.assertEqual(
            "complete", body.get("set_state"),
            f"the request must say the set is finished: {sorted(body)}")
        self.assertEqual([], list(body.get("set_missing") or []),
                         "a complete set owes nothing")


class TestTheReviewerIsToldWhatItIsReviewing(unittest.TestCase):
    """THE PROMPT MUST OBEY THE FACT."""

    def _prompt(self) -> str:
        from agentkernel import prompts
        return prompts.ROLE_PROMPTS["QC"]

    def test_the_reviewer_is_told_another_pieces_file_is_not_its_failure(
            self) -> None:
        prompt = self._prompt()
        self.assertIn(
            "NOT your file's failure", prompt,
            "the reviewer must be told that a file another piece is "
            "writing is not its failure")

    def test_the_whole_set_rule_speaks_only_when_the_set_is_complete(
            self) -> None:
        prompt = self._prompt()
        self.assertIn(
            "set_state", prompt,
            "the reviewer must be told whether the set is complete")
        self.assertIn(
            "complete", prompt,
            "the whole-set rule must be scoped to a complete set")

    def test_the_old_unconditional_whole_set_rule_is_gone(self) -> None:
        prompt = self._prompt()
        self.assertNotIn(
            "Judge the WHOLE set against the brief",
            prompt,
            "the reviewer must not be told to judge the whole set "
            "unconditionally")


if __name__ == "__main__":
    unittest.main()
