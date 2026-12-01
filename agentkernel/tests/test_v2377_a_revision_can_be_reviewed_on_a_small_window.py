"""A REVISION CAN BE REVIEWED ON A SMALL WINDOW (v2.2.377).

THE LIVE DEFECT, measured on the operator's own Northwind Labs job
(``48f3ba8f``), round 3, 2026-12-01.

The customer asked for a change to ``server/main.py``. The Engineer
repaired it -- the file went from 9,605 bytes that raise on import to
9,261 bytes that RUN -- and handed it to the reviewer. The reviewer
answered::

    QC request for revision 2: I cannot judge this. The
    `deliverable_content` in the review request is empty ("0 of 9261
    characters of main.py"). This is a REVISION ...

THE FILE UNDER REVIEW ARRIVED WITH (ALMOST) NO CHARACTERS.

WHY
---

The company's model is a LOCAL one with a 16,384-token window, and the
review request for that revision carried 103,887 characters:

    deliverable_content          9,261   the file under review
    deliverable_files_content   74,617   the other five files of the set
    deliverable_previous_content 17,200   the "BEFORE" map
    brief + manifest + rest       6,009
    --------------------------------------
                                 102,887

The kernel trims the request to the provider's window. The measured
numbers, on the deployed build:

    budget   25,884   (16,384 tokens x 0.85 x 2.0 chars/token,
                        less the QC's 1,968-character tool schema)
    overhead 24,732   the shell of the body -- and 17,200 of those
                        characters are the "BEFORE" map
    room       752   what was left for the file under review

So the file under review -- the ONE thing the reviewer has to judge --
was cut to 752 of its 9,261 characters, and the "BEFORE" map was
charged IN FULL, ahead of it, and was never cut at all.

AND THE "BEFORE" MAP WAS THE WRONG THING. It is built by walking the
version snapshot in sorted order, and ``conversation.jsonl`` sorts
FIRST -- so the map held 8,213 characters of the job's CHAT LOG and
8,231 characters of a draft sidecar. The previous version of
``server/main.py`` -- the one file the reviewer had to compare against
-- was not in it at all.

THE RULES
---------

1. **THE FILE UNDER REVIEW GETS THE ROOM. THE CONTEXT GIVES WAY.**
   The "before" map is context: it is trimmed, like the other files,
   AFTER the file under review has been given what it needs.
2. **THE "BEFORE" OF A REVISION IS THE DELIVERABLE'S FILES.** The chat
   log, the archives and the draft sidecars are not the deliverable,
   and they are not what a reviewer compares a change against. The file
   under review's own previous version comes FIRST, so it is never
   crowded out.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import ModelResponse, Usage  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


#: The operator's local server: a 16,384-token window.
MODEL = "custom:ternary-bonsai-2.5-27b"
CONTEXT_TOKENS = "16384"

#: The file under review: 9,261 characters, marked at BOTH ends so the
#: test can tell "whole" from "cut".
FILE_CHARS = 9261
THE_FILE_HEAD = "PRICE_MARKER_9F3A"
THE_FILE_TAIL = " END_MARKER_7C21"
THE_FILE = ("PRICE_MARKER_9F3A -- " + "the server under review. " * 400)
THE_FILE = THE_FILE[:FILE_CHARS - len(THE_FILE_TAIL)] + THE_FILE_TAIL

#: The other files of the set -- context, 74,617 characters.
THE_OTHERS = {"data/fetcher.py": "X" * 30_000,
              "frontend/index.html": "Y" * 30_000,
              "frontend/styles.css": "Z" * 14_617}

#: The "before" map the kernel ACTUALLY built for that revision: the
#: job's chat log and a draft sidecar, 17,200 characters.
THE_BEFORE = {"conversation.jsonl": "C" * 8_213,
               "data/.revisions/fetcher.candidate-1.py": "D" * 8_231}


class _ScriptedModel:
    def __init__(self) -> None:
        self.calls = 0

    async def call(self, *args: Any, **kwargs: Any) -> ModelResponse:
        self.calls += 1
        return ModelResponse(text="", tool_calls=[], usage=Usage(
            input_tokens=10, output_tokens=5), model="mock", finish_reason="stop")


class TestTheBeforeMapIsTheDeliverablesFiles(unittest.TestCase):
    """RULE 2: THE BEFORE OF A REVISION IS THE DELIVERABLE'S FILES."""

    def _the_reader(self) -> Any:
        from agentkernel import tools as tools_mod
        reader = getattr(tools_mod, "_previous_version_files", None)
        self.assertIsNotNone(
            reader,
            "the kernel has ONE reader for the before of a revision "
            "(tools._previous_version_files) and it is missing")
        return reader

    def _a_snapshot(self, tmp: str) -> Path:
        prev = Path(tmp)
        (prev / "conversation.jsonl").write_text("C" * 20_000, encoding="utf-8")
        (prev / "deliverable.zip").write_bytes(b"PK\x03\x04")
        (prev / "deliverable.zip.manifest.json").write_text(
            json.dumps({"contract": {"required_files": ["server/main.py",
                                                        "data/fetcher.py"]},
                        "files": [{"path": "server/main.py", "kind": "text"},
                                  {"path": "data/fetcher.py", "kind": "text"}]}),
            encoding="utf-8")
        (prev / "server").mkdir(parents=True, exist_ok=True)
        (prev / "server" / "main.py").write_text("the old server", encoding="utf-8")
        (prev / "data").mkdir(parents=True, exist_ok=True)
        (prev / "data" / "fetcher.py").write_text("the old fetcher", encoding="utf-8")
        (prev / "data" / "__pycache__").mkdir(parents=True, exist_ok=True)
        (prev / "data" / "__pycache__" / "fetcher.cpython-312.pyc").write_bytes(
            b"\x00\x01\x02")
        (prev / "data" / ".revisions").mkdir(parents=True, exist_ok=True)
        (prev / "data" / ".revisions" / "fetcher.candidate-1.py").write_text(
            "a draft", encoding="utf-8")
        return prev

    def test_the_before_map_is_the_deliverables_files(self) -> None:
        reader = self._the_reader()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            prev = self._a_snapshot(tmp)
            out = reader(prev, "server/main.py")
        self.assertIn("server/main.py", out,
                      f"the file under review's old version must be there: "
                      f"{sorted(out)}")
        self.assertIn("data/fetcher.py", out,
                      f"the deliverable's other files must be there: {sorted(out)}")

    def test_the_chat_log_is_not_in_the_before_map(self) -> None:
        reader = self._the_reader()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            prev = self._a_snapshot(tmp)
            out = reader(prev, "server/main.py")
        self.assertNotIn("conversation.jsonl", out,
                         f"the chat log is not the deliverable: {sorted(out)}")

    def test_the_archives_and_draft_sidecars_are_not_in_the_before_map(self) -> None:
        reader = self._the_reader()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            prev = self._a_snapshot(tmp)
            out = reader(prev, "server/main.py")
        for junk in ("deliverable.zip", "deliverable.zip.manifest.json",
                     "data/__pycache__/fetcher.cpython-312.pyc",
                     "data/.revisions/fetcher.candidate-1.py"):
            self.assertNotIn(junk, out,
                             f"{junk} is not the deliverable: {sorted(out)}")

    def test_the_file_under_review_comes_first(self) -> None:
        reader = self._the_reader()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            prev = Path(tmp)
            (prev / "conversation.jsonl").write_text("C" * 20_000, encoding="utf-8")
            (prev / "aaa-first.py").write_text("A" * 9_000, encoding="utf-8")
            (prev / "zzz-last.py").write_text("Z" * 9_000, encoding="utf-8")
            out = reader(prev, "zzz-last.py")
        self.assertTrue(out, "the before map must not be empty")
        self.assertEqual("zzz-last.py", list(out)[0],
                         f"the file under review must come first: {list(out)}")


class TestTheFileUnderReviewKeepsItsRoom(unittest.TestCase):
    """RULE 1: THE FILE UNDER REVIEW GETS THE ROOM. THE CONTEXT GIVES WAY."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(root)
        self._old_tokens = os.environ.get("CUSTOM_CONTEXT_TOKENS")
        os.environ["CUSTOM_CONTEXT_TOKENS"] = CONTEXT_TOKENS
        self.bus = MessageBus(root / "messages.jsonl")
        self.store = TaskStore(root / "tasks.json")
        cfg = AgentConfig(
            role="QC", company_id="c1", system_prompt="reviewer",
            inbox=self.bus.subscribe("QC"), preferred_model=MODEL,
            max_iterations=2,
        )
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=Meter(root / "meter.json"),
                           model_client=_ScriptedModel())

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env
        if self._old_tokens is None:
            os.environ.pop("CUSTOM_CONTEXT_TOKENS", None)
        else:
            os.environ["CUSTOM_CONTEXT_TOKENS"] = self._old_tokens
        self.tmp.cleanup()

    def _the_window(self) -> int:
        """The window this provider can take, from the kernel's own reader."""
        from agentkernel import context_budget
        from agentkernel.prompts import ROLE_TOOL_ALLOWLIST
        from agentkernel.tools import BUILTIN_TOOLS, to_openai_tool_schema
        allow = ROLE_TOOL_ALLOWLIST.get("QC") or []
        schema = [to_openai_tool_schema(t, compact=False)
                   for t in BUILTIN_TOOLS if t.name in allow]
        tools_chars = len(json.dumps(schema, ensure_ascii=False, default=str))
        return context_budget.prompt_char_budget(MODEL, tools_chars)

    def _the_review_request(self) -> Message:
        body = {
            "deliverable_path": "jobs/j1/server/main.py",
            "subtask_id": "s1",
            "brief": "B" * 4_810,
            "deliverable_manifest": {"files": [{"path": "server/main.py"}],
                                      "contract": {"required_files": ["server/main.py"]}},
            "requirements": "R" * 548,
            "deliverable_content": THE_FILE,
            "deliverable_files_content": dict(THE_OTHERS),
            "deliverable_previous_content": dict(THE_BEFORE),
        }
        return Message.new(
            from_role="Engineer", to_role="QC", kind=MessageKind.REQUEST,
            body=body, task_id="j1", company_id="c1")

    def _the_trimmed_request(self) -> str:
        from agentkernel.agent import _format_event
        event = self._the_review_request()
        rendered = _format_event(event, dict(event.body))
        turn_input = [{"role": "user", "content": rendered}]
        self.agent._turn_event = event
        self.agent._turn_input_anchor = turn_input[0]
        out = self.agent._trim_the_turn_input(turn_input, self._the_window())
        return str(out[0].get("content") or "")

    def test_the_file_under_review_arrives_whole(self) -> None:
        """The reviewer has to be able to read the file it judges."""
        text = self._the_trimmed_request()
        self.assertIn(
            THE_FILE_HEAD, text,
            "the file under review arrived with nothing: %s" % text[:400])
        self.assertIn(
            THE_FILE_TAIL, text,
            "the file under review arrived CUT: %s" % text[-600:])

    def test_the_before_map_gives_way_before_the_file(self) -> None:
        """The before map is CONTEXT: it is cut to fit, and it says so."""
        text = self._the_trimmed_request()
        self.assertIn(
            THE_FILE_TAIL, text,
            "the file under review must be whole before the context is cut")
        before = text.split("deliverable_previous_content", 1)[-1]
        self.assertIn(
            "CUT BY THE KERNEL", before,
            "the before map must be cut to fit the window, and it must say "
            "so: %s" % before[:400])

    def test_the_request_fits_the_window(self) -> None:
        """Whatever else happens, the request fits the provider."""
        window = self._the_window()
        text = self._the_trimmed_request()
        self.assertLessEqual(
            len(text), window,
            "the trimmed request is %d characters and the window is %d"
            % (len(text), window))


if __name__ == "__main__":
    unittest.main()
