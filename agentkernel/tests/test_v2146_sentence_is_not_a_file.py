"""v2.2.146: A SENTENCE IS NOT A FILE NAME, AND AN ASK IS CAPPED.

THE LIVE DEFECT
---------------
The Tico Coffee brew calculator (task ``1ae2a1bb``, 2026-10-25, on the
deployed v2.2.145 build) was a SET of three files: ``index.html``,
``styles.css`` and ``app.js``. The Programmer wrote all three -- they
are on disk, 14,310 bytes between them -- and the job still burned its
whole budget and shipped nothing.

The reason is in the job's own message log: the kernel sent the worker
**233** "your deliverable is a SET of 5 files and it is not finished"
asks, **229** of them the same ask. And the file it named was this:

    jobs/1ae2a1bb-.../index.html and jobs/1ae2a1bb-.../app.js (plus a
    work report at work/1ae2a1bb/app-build.md). The page must open and
    work by double-clicking index.html from disk (file://)

...which is a SENTENCE. No write can ever produce a file with that
name, so the ask could never be satisfied, and the kernel asked again
on every turn, for 40 minutes.

Where the sentence came from: the Programmer's subtask carried no file
contract of its own, so the contract was parsed out of the COO's
requirements sentence -- and the parser split that sentence on commas.
So the deliverable's file list was:

    "jobs/.../index.html and jobs/.../app.js (plus a work report at
     work/.../app-build.md). The page must open and work by
     double-clicking index.html from disk (file://)"
    "with no build step"
    "no network calls"
    "no frameworks"
    "and zero console errors."

Five prose fragments, read as five files. And because the subtask's
GUESSED contract won, the parent's real contract (the brief's own
"Deliverable contract: files: index.html, styles.css, app.js") was never
asked.

THE RULE
--------
* **A declared file must LOOK like a file.** No whitespace in it, and
  it carries an extension. Prose in a declaration line is prose. The
  customer's words are data, never a format string.
* **An ask is capped, and the cap is per FILE.** A five-file set needs
  one ask per file, so a cap that counted asks would fail every
  legitimate multi-file deliverable. A cap that counts nothing is the
  loop this version was written for.

These tests fail on the pre-fix tree (v2.2.145).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import RealModelClient  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

#: The COO's requirements sentence, verbatim from the live job.
COO_SENTENCE = (
    "REQUIRED deliverable files: jobs/1ae2a1bb-d547-4cb6-a527-d1c72a401955/"
    "index.html and jobs/1ae2a1bb-d547-4cb6-a527-d1c72a401955/app.js (plus a "
    "work report at work/1ae2a1bb/app-build.md). The page must open and "
    "work by double-clicking index.html from disk (file://), with no build "
    "step, no network calls, no frameworks, and zero console errors."
)

#: The parent's real contract: the brief's own declaration block.
PARENT_BRIEF = (
    "Build the Tico Coffee brew calculator.\n"
    "\n"
    "Deliverable contract:\n"
    "  files: index.html, styles.css, app.js\n"
    "  entry: index.html\n"
    "  contains: Calculate, Brew ratio, Dose, Water, Brew time, Grind\n"
    "  package: zip\n"
)

try:
    from agentkernel import brief as brief_contract  # noqa: E402
except ImportError:  # pragma: no cover - the pre-v2.2.146 tree
    brief_contract = None  # type: ignore[assignment]

try:
    from agentkernel.agent import _SET_NUDGE_MAX  # noqa: E402
except ImportError:  # pragma: no cover - the pre-v2.2.146 tree
    _SET_NUDGE_MAX = 3


class TestASentenceIsNotAFileName(unittest.TestCase):
    """The root cause: the contract parser."""

    def test_the_coos_sentence_is_not_a_file_list(self) -> None:
        """THE defect. Prose does not become a deliverable's file list."""
        files = brief_contract.declared_files(COO_SENTENCE)
        self.assertEqual(
            files, [],
            f"a requirements sentence became the file list: {files}",
        )

    def test_the_subtask_gets_no_guessed_contract(self) -> None:
        """And so the parent's real contract is the one that is used."""
        spec = {"brief": COO_SENTENCE, "output_path": "work/x/app-build.md"}
        contract = brief_contract.contract_for(spec)
        self.assertFalse(
            contract.get("required_files"),
            f"the subtask guessed a file list: {contract.get('required_files')}",
        )

    def test_a_real_declaration_still_parses(self) -> None:
        """The old case: a brief that declares its files properly."""
        self.assertEqual(
            brief_contract.declared_files(
                "Required files: index.html, styles.css, app.js"),
            ["index.html", "styles.css", "app.js"],
        )

    def test_the_contract_block_still_parses(self) -> None:
        """The old case: the block form, which is what the brief used."""
        contract = brief_contract.declared_contract(PARENT_BRIEF)
        self.assertEqual(
            contract.get("required_files"),
            ["index.html", "styles.css", "app.js"],
        )
        self.assertEqual(contract.get("entry"), "index.html")

    def test_the_elements_a_file_must_contain_are_not_files(self) -> None:
        """``contains`` is a list of THINGS, and things have spaces.

        The file rule must not leak into it: "Brew ratio" and "Grind"
        are perfectly good elements.
        """
        contract = brief_contract.declared_contract(PARENT_BRIEF)
        self.assertEqual(
            contract.get("contains"),
            ["Calculate", "Brew ratio", "Dose", "Water", "Brew time", "Grind"],
            "the elements a file must contain were filtered as file names",
        )

    def test_a_file_name_with_a_space_is_not_silently_accepted(self) -> None:
        """The trade-off, stated: the declaration syntax has no spaces.

        A brief that needs one must declare it in the structured
        ``deliverable_spec``, where the name is data and not a guess.
        """
        self.assertFalse(
            brief_contract.looks_like_file_name("my report.md"),
            "a file name with a space was accepted as a file name",
        )
        self.assertTrue(
            brief_contract.looks_like_file_name("jobs/abc/my-report.md"),
            "a real file name was rejected",
        )

    def test_the_whole_eval_corpus_still_parses(self) -> None:
        """The corpus guard: the rule was chosen against the corpus.

        Every brief in the eval set must still declare exactly the files
        its own rubric names -- otherwise the rule broke a brief.
        """
        briefs = json.loads(
            (REPO / "evals" / "briefs.json").read_text(encoding="utf-8"))
        briefs = briefs["briefs"] if isinstance(briefs, dict) else briefs
        checked = 0
        for b in briefs:
            want = list((b.get("rubric") or {}).get("required_files") or [])
            if not want:
                continue
            got = brief_contract.contract_for(b).get("required_files") or []
            self.assertEqual(
                sorted(got), sorted(want),
                f"{b.get('id')}: the contract changed",
            )
            checked += 1
        self.assertGreaterEqual(checked, 10,
                                "the corpus guard checked too few briefs")


class _SetJob:
    """A job whose deliverable is a SET of three files."""

    def __init__(self, tmp: str, *, subtask_spec: dict[str, Any] | None = None):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("the brew calculator", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": PARENT_BRIEF,
            "output_path": f"jobs/{self.task.id}/index.html",
            "deliverable_spec": {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
            },
        }
        if subtask_spec is not None:
            spec = subtask_spec
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.worker_inbox = self.bus.subscribe("Programmer")

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def folder(self) -> Path:
        return (self.root / "companies" / self.cid / "workspace" / "jobs"
                / self.task.id)

    def put(self, name: str, content: str) -> None:
        self.folder().mkdir(parents=True, exist_ok=True)
        (self.folder() / name).write_text(content, encoding="utf-8")

    def agent(self) -> Agent:
        cfg = AgentConfig(
            role="Programmer",
            company_id=self.cid,
            system_prompt="test",
            inbox=asyncio.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=8,
            max_iterations=8,
            preferred_model="MiniMax-M3",
        )
        agent = Agent(
            config=cfg,
            bus=self.bus,
            tasks=self.store,
            meter=Meter(self.root / "meter.json"),
            model_client=RealModelClient(),
        )
        agent.current_task_id = self.task.id
        agent.current_subtask_id = self.sub.id
        return agent

    def event(self) -> Message:
        return Message.new(
            from_role="OWNER", to_role="Programmer", kind=MessageKind.REQUEST,
            body={"text": "build it", "task_id": self.task.id,
                  "subtask_id": self.sub.id},
            task_id=self.task.id, company_id=self.cid,
        )

    def asks(self) -> list[str]:
        """Every ask the kernel sent to the worker."""
        out: list[str] = []
        while not self.worker_inbox.empty():
            msg = self.worker_inbox.get_nowait()
            body = msg.body if isinstance(msg.body, dict) else {}
            text = str(body.get("text") or "")
            if "is a SET of" in text:
                out.append(text)
        return out

    def nudge_notes(self) -> list[dict[str, Any]]:
        task = self.store.get(self.task.id)
        return [n for n in (getattr(task, "notes", None) or [])
                if isinstance(n, dict) and n.get("kind") == "set_nudge"]


class TestTheAskIsCapped(unittest.TestCase):
    """The loop guard."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _SetJob(self.tmp.name)
        self.addCleanup(self.job.close)

    def _hand_over(self) -> bool:
        agent = self.job.agent()
        return asyncio.run(agent._hand_off_code_deliverable(self.job.event()))

    def test_the_ask_names_the_missing_file(self) -> None:
        """The old case: the ask must still say WHICH file is owed."""
        self.job.put("index.html", "<html></html>")
        self.job.put("styles.css", "body{}")
        self._hand_over()
        asks = self.job.asks()
        self.assertTrue(asks, "the worker was not asked at all")
        self.assertIn("app.js", asks[0],
                      f"the ask did not name the missing file: {asks[0]}")

    def test_the_ask_is_counted_on_the_job(self) -> None:
        """The counter lives on the JOB, not on the turn."""
        self.job.put("index.html", "<html></html>")
        self.job.put("styles.css", "body{}")
        self._hand_over()
        notes = self.job.nudge_notes()
        self.assertEqual(len(notes), 1,
                         f"the ask was not counted on the job: {notes}")
        self.assertIn("app.js", str(notes[0].get("file") or ""),
                      f"the ask was counted against the wrong file: {notes}")

    def test_the_ask_stops_after_the_cap(self) -> None:
        """THE loop. The kernel must stop asking for the same file."""
        self.job.put("index.html", "<html></html>")
        for _ in range(2 * _SET_NUDGE_MAX + 2):
            self._hand_over()
        asks = self.job.asks()
        # Two files are missing, and the cap is PER FILE: three asks
        # for each, and then the kernel stops.
        self.assertLessEqual(
            len(asks), 2 * _SET_NUDGE_MAX,
            f"the kernel asked {len(asks)} time(s); the cap is "
            f"{_SET_NUDGE_MAX} per file",
        )
        self.assertEqual(
            self.job.store.get_subtask(self.job.sub.id).state,
            SubtaskState.FAILED,
            "the piece was not failed when the kernel ran out of asks",
        )
        self.assertEqual(
            self.job.bus.crutch_counters.get("piece_failed_set_incomplete"), 1,
            "the capped ask was not counted",
        )

    def test_the_cap_is_per_file(self) -> None:
        """A five-file set needs one ask per file.

        A cap that counted ASKS instead of FILES would fail every
        legitimate multi-file deliverable -- so this is the case the cap
        must NOT catch. Here TWO files are missing: once the first one
        has been asked for too often, the kernel moves on to the second
        one instead of giving up on the set.
        """
        self.job.sub.spec["deliverable_spec"] = {
            "required_files": ["index.html", "styles.css", "app.js", "extra.md"],
            "entry": "index.html",
        }
        self.job.store.save_subtask(self.job.sub)
        self.job.put("index.html", "<html></html>")
        self.job.put("styles.css", "body{}")
        for _ in range(_SET_NUDGE_MAX + 1):
            self._hand_over()
        asks = self.job.asks()
        self.assertTrue(
            any("extra.md" in a for a in asks),
            f"the cap stopped the ask for a DIFFERENT file: {asks}",
        )
        asked_for_app = [a for a in asks if "THE NEXT FILE IS" in a
                         and "app.js" in a]
        self.assertLessEqual(
            len(asked_for_app), _SET_NUDGE_MAX,
            f"app.js was asked for {len(asked_for_app)} time(s)",
        )
        self.assertNotEqual(
            self.job.store.get_subtask(self.job.sub.id).state,
            SubtaskState.FAILED,
            "the cap failed a piece that still had another file to write",
        )

    def test_a_complete_set_is_still_handed_over(self) -> None:
        """The old case: a finished set is not asked about."""
        self.job.put("index.html", "<html></html>")
        self.job.put("styles.css", "body{}")
        self.job.put("app.js", "console.log(1)")
        handed = self._hand_over()
        self.assertTrue(handed, "a complete set was not handed over")
        self.assertEqual(self.job.asks(), [],
                         "a complete set was still asked about")


if __name__ == "__main__":
    unittest.main()
