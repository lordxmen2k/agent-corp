"""A deliverable SET that is not FINISHED is not a BROKEN deliverable.

v2.2.104.

THE LIVE DEFECT
---------------
The Verdem Coffee Works landing page (task ``dc1c9104``) was a SET of
three files: ``index.html``, ``styles.css`` and ``app.js``. The Programmer
wrote ``index.html`` and handed the set over. The kernel's own
``send_message(to="QC")`` gate answered with this:

    the deliverable does NOT hang together yet, so it was NOT handed to
    the reviewer. Fix every problem below, write the file again, and
    then hand it over:
    - the page loads 'app.js' with <script> but that file is not part
      of the deliverable, so the browser gets a 404

Read as a worker, that sentence has one meaning: ``app.js`` is NOT part
of my deliverable, so I should take it out of the page. And "write the
file again" says to rewrite the file it already had. So the worker did
exactly that -- four rewrites of ``index.html`` (8461 -> 11082 -> 11826
-> 12373 bytes), ninety-five ``run_python`` calls, ten ``read_file``
calls, and NOT ONE ``write_file`` call for ``app.js``. The turn died on
the tool cap, the stall watchdog gave up, the job FAILED, and the
customer got nothing.

THE RULE
--------
While a declared file of the deliverable SET is missing, the ONLY thing
the kernel tells the worker is WHICH FILES ARE MISSING (by path). The
consistency check does not run, and no message may ever describe a
declared file as "not part of the deliverable".

A set that is missing a file cannot be judged for consistency: the CSS
and the JS are not there to agree with the HTML. Running the check on a
partial set produces findings that restate the missing file as a
DEFECT, and that is what sent the worker round in circles.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.changes import (  # noqa: E402
    STATUS_FAILED, ChangeRequest, ChangeRequestStore, job_folder,
    store_path, version_dir,
)
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter, Usage  # noqa: E402
from agentkernel.model_client import ModelResponse, ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


# The live page, as the company wrote it: two vocabularies. The page
# loads a stylesheet and a script, so the set is three files.
BROKEN_HTML = """<!doctype html>
<html><head>
<link rel="stylesheet" href="styles.css">
<script src="app.js" defer></script>
</head><body>
<nav class="site-nav"><ul class="site-nav-list"><li>Farms</li></ul></nav>
<div class="container"><h1 class="hero-title">Coffee</h1>
<section class="section-farms"><div class="farm"><h3 class="farm-name">F</h3></div></section>
</div>
</body></html>
"""

BROKEN_CSS = """.wrap { max-width: 1100px; margin: 0 auto; }
.primary-nav { display: flex; }
.primary-nav-list { list-style: none; }
.farm-card { padding: 1rem; }
"""

BROKEN_JS = """document.querySelector('.site-nav-list').classList.add('open');
"""

SET_FILES = ["index.html", "styles.css", "app.js"]


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _OnlyInspects:
    """A model that never writes. It only looks."""

    def __init__(self) -> None:
        self.calls = 0

    async def call(self, *args: Any, **kwargs: Any) -> ModelResponse:
        self.calls += 1
        return ModelResponse(
            text="",
            tool_calls=[ToolCall(name="run_python",
                                 arguments={"code": "print('looking')"})],
            usage=Usage(input_tokens=10, output_tokens=5),
            model="mock",
            finish_reason="stop",
        )


def _result_text(out: Any) -> str:
    """Every word the worker can read in a tool result.

    v2.2.104. The worker reads ONE result, and the kernel may put the
    refusal in ``error``, in ``note``, in ``message`` or in a list of
    paths. The test asks about the MESSAGE, so it looks at all of it.
    """
    if not isinstance(out, dict):
        return str(out or "")
    parts: list[str] = []
    for key in ("error", "note", "message"):
        parts.append(str(out.get(key) or ""))
    for key in ("missing_paths", "failures", "problems"):
        value = out.get(key)
        if isinstance(value, (list, tuple)):
            parts.append(" ".join(str(v) for v in value))
        elif value:
            parts.append(str(value))
    return " ".join(parts)


class _SetHarness:
    """A subtask whose deliverable is a SET of three files."""

    def __init__(self, tmp: str, *, declare: bool = True):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": "Build the landing page.",
            "output_path": f"jobs/{self.task.id}/index.html",
        }
        if declare:
            spec["deliverable_spec"] = {
                "required_files": list(SET_FILES),
                "entry": "index.html",
            }
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.qc_inbox = self.bus.subscribe("QC")
        self.worker_inbox = self.bus.subscribe("Programmer")
        self.written: set[str] = set()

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
            role="Programmer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_Stub(), meter=None,
            current_task_id=self.task.id, current_subtask_id=self.sub.id,
            turn_written_paths=self.written,
        )

    def folder(self) -> Path:
        return (self.root / "companies" / self.cid / "workspace" / "jobs"
                / self.task.id)

    def path_of(self, name: str) -> str:
        return f"jobs/{self.task.id}/{name}"

    def put(self, name: str, content: str) -> None:
        """Put a file on disk, the way the worker's write_file does."""
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content, encoding="utf-8")

    def hand_over(self) -> dict[str, Any]:
        """The worker's OWN hand-over: send_message(to="QC")."""
        from agentkernel.tools import _send_message
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_send_message.fn(
                {"to": "QC", "kind": "request",
                 "body": {"text": "here it is",
                          "deliverable_path": self.path_of("index.html"),
                          "subtask_id": self.sub.id},
                 "task_id": self.task.id},
                self.ctx()))
        finally:
            loop.close()

    def worker_messages(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while not self.worker_inbox.empty():
            msg = self.worker_inbox.get_nowait()
            if isinstance(msg.body, dict):
                out.append(msg.body)
        return out


class TestTheGateRefusesAnIncompleteSet(unittest.TestCase):
    """The live case: ``app.js`` is missing, and it is a DECLARED file."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_a_missing_file_is_never_an_outside_file(self) -> None:
        """The one sentence that sent the worker round in circles."""
        self.h.put("index.html", BROKEN_HTML)
        self.h.put("styles.css", BROKEN_CSS)
        out = self.h.hand_over()
        text = _result_text(out)
        self.assertNotIn("not part of the deliverable", text,
                         f"a declared file was called an outside file: {out}")
        self.assertNotIn("write the file again", text,
                         f"the worker was told to rewrite the file it had: {out}")

    def test_the_refusal_names_the_missing_path(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        self.h.put("styles.css", BROKEN_CSS)
        out = self.h.hand_over()
        self.assertIn(self.h.path_of("app.js"), _result_text(out),
                      f"the worker must be told which file it still owes: {out}")

    def test_the_refusal_names_every_missing_path(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        out = self.h.hand_over()
        text = _result_text(out)
        self.assertIn(self.h.path_of("styles.css"), text,
                      f"both missing files must be named: {out}")
        self.assertIn(self.h.path_of("app.js"), text,
                      f"both missing files must be named: {out}")

    def test_the_refusal_gives_one_action(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        out = self.h.hand_over()
        text = _result_text(out)
        self.assertIn("write these files now", text.lower(),
                      f"the worker must be told to write the missing files: {out}")
        self.assertNotIn("revise and resend", text.lower(),
                         f"a second action is a second way to go wrong: {out}")

    def test_the_refusal_says_the_set_is_not_finished(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        out = self.h.hand_over()
        self.assertIn("not finished", _result_text(out).lower())

    def test_the_refusal_is_keyed_as_an_incomplete_set(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        out = self.h.hand_over()
        self.assertEqual("incomplete_set", out.get("refused"),
                         f"the refusal must say WHAT it is: {out}")

    def test_the_reviewer_never_sees_a_half_written_set(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        self.h.put("styles.css", BROKEN_CSS)
        self.h.hand_over()
        self.assertEqual(0, self.h.qc_inbox.qsize(),
                         "a half-written set must not reach the reviewer")

    def test_the_worker_is_asked_for_the_missing_files(self) -> None:
        """The kernel says WHICH files, by path, in the worker's inbox."""
        self.h.put("index.html", BROKEN_HTML)
        self.h.hand_over()
        bodies = self.h.worker_messages()
        self.assertTrue(bodies,
                        "the kernel must ask the worker to finish the set")
        text = " ".join(str(b.get("text") or "") for b in bodies)
        self.assertIn(self.h.path_of("app.js"), text,
                      f"the missing file must be named by path: {text}")
        self.assertNotIn("not part of the deliverable", text)


class TestACompleteSetThatDisagreesKeepsTodaysMessage(unittest.TestCase):
    """The widening guard: the INCONSISTENT path is correct today."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _write_the_broken_set(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        self.h.put("styles.css", BROKEN_CSS)
        self.h.put("app.js", BROKEN_JS)

    def test_the_message_still_says_write_the_file_again(self) -> None:
        self._write_the_broken_set()
        out = self.h.hand_over()
        self.assertIn("write the file again", _result_text(out),
                      f"the inconsistent message must not change: {out}")

    def test_the_message_still_names_the_problems(self) -> None:
        self._write_the_broken_set()
        out = self.h.hand_over()
        text = _result_text(out)
        self.assertIn("container", text)
        self.assertIn("wrap", text)

    def test_the_refusal_is_keyed_as_an_inconsistent_deliverable(self) -> None:
        self._write_the_broken_set()
        out = self.h.hand_over()
        self.assertEqual("inconsistent_deliverable", out.get("refused"),
                         f"the refusal must say WHAT it is: {out}")


class TestTheConsistencyCheckIsSilentOnAnIncompleteSet(unittest.TestCase):
    """A set that is missing a file is not judged for consistency."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_there_are_no_findings(self) -> None:
        from agentkernel.tools import _deliverable_consistency
        self.h.put("index.html", BROKEN_HTML)
        self.h.put("styles.css", BROKEN_CSS)
        findings, _problems, _judged = _deliverable_consistency(
            self.h.ctx(), self.h.task.id, self.h.sub.spec)
        self.assertEqual([], [f.detail for f in findings],
                         "an unfinished set must not be judged")

    def test_there_are_no_problems(self) -> None:
        from agentkernel.tools import _deliverable_consistency
        self.h.put("index.html", BROKEN_HTML)
        self.h.put("styles.css", BROKEN_CSS)
        _findings, problems, _judged = _deliverable_consistency(
            self.h.ctx(), self.h.task.id, self.h.sub.spec)
        self.assertEqual([], problems,
                         "a missing file must not be reported as a defect")

    def test_a_complete_set_is_still_judged(self) -> None:
        """The guard is narrow: a complete set is still checked."""
        from agentkernel.tools import _deliverable_consistency
        self.h.put("index.html", BROKEN_HTML)
        self.h.put("styles.css", BROKEN_CSS)
        self.h.put("app.js", BROKEN_JS)
        _findings, problems, _judged = _deliverable_consistency(
            self.h.ctx(), self.h.task.id, self.h.sub.spec)
        self.assertTrue(problems,
                        "a complete set that disagrees must still be found")


class TestTheForceProgressPathNamesTheMissingFiles(unittest.TestCase):
    """The other place that said "write the file again"."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _force_progress(self) -> str:
        """Run the force-progress takeover and read what it told the worker."""
        client = _OnlyInspects()
        inbox = self.h.bus.subscribe("Programmer")
        cfg = AgentConfig(
            role="Programmer", company_id=self.h.cid, system_prompt="worker",
            inbox=inbox, preferred_model="mock", max_iterations=8,
            capabilities={"reasoning": ["mock-reasoning-v1"]},
        )
        agent = Agent(config=cfg, bus=self.h.bus, tasks=self.h.store,
                      meter=Meter(self.h.root / "meter.json"),
                      model_client=client)
        agent.current_task_id = self.h.task.id
        agent.current_subtask_id = self.h.sub.id
        agent._model_iters_on_task = 99
        event = Message.new(
            from_role="HARNESS", to_role="Programmer", kind=MessageKind.REQUEST,
            body={"subtask_id": self.h.sub.id, "task_id": self.h.task.id,
                  "spec": self.h.sub.spec},
            task_id=self.h.task.id, company_id=self.h.cid,
        )
        asyncio.run(agent.think_and_act(event))
        texts: list[str] = []
        for queue in (self.h.worker_inbox, inbox):
            while not queue.empty():
                msg = queue.get_nowait()
                if isinstance(msg.body, dict):
                    texts.append(str(msg.body.get("text") or ""))
        return " ".join(texts)

    def test_the_message_names_the_missing_paths(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        text = self._force_progress()
        self.assertIn(self.h.path_of("styles.css"), text,
                      f"the worker must be told which files it owes: {text}")
        self.assertIn(self.h.path_of("app.js"), text,
                      f"the worker must be told which files it owes: {text}")

    def test_the_message_does_not_say_write_the_file_again(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        text = self._force_progress()
        self.assertNotIn("write the file again", text,
                         f"the worker must not be told to rewrite what it "
                         f"has: {text}")

    def test_the_message_does_not_say_not_part_of_the_deliverable(self) -> None:
        self.h.put("index.html", BROKEN_HTML)
        text = self._force_progress()
        self.assertNotIn("not part of the deliverable", text,
                         f"a declared file must never be called an outside "
                         f"file: {text}")


class _ChangeHarness:
    """The live Tico Coffee job: a delivered job whose change FAILED.

    The change request is ALREADY marked failed -- which is what every
    path that records a failure does, and what the stall watchdog does.
    """

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid

        self.task = Task.new("job", spec={"brief": "Build the page."},
                              created_by="OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)

        self.sub = Subtask.new(parent_id=self.task.id,
                               assigned_to="Programmer",
                               title="Build the landing page", final=True,
                               spec={"output_path":
                                     f"jobs/{self.task.id}/index.html"})
        self.sub.state = SubtaskState.PASSED
        self.sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.sub)

        self.folder = job_folder(self.cid, self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.v1 = version_dir(self.cid, self.task.id, 1)
        self.v1.mkdir(parents=True, exist_ok=True)
        (self.v1 / "index.html").write_text("<html>APPROVED PAGE</html>",
                                            encoding="utf-8")
        (self.v1 / "styles.css").write_text(".wrap{color:#111}",
                                             encoding="utf-8")
        self.approved_html = (self.v1 / "index.html").read_bytes()
        # The live files are the FAILED attempt.
        (self.folder / "index.html").write_text("<html>REWRITTEN PAGE</html>",
                                                encoding="utf-8")
        (self.folder / "styles.css").write_text(".other{color:#999}",
                                                 encoding="utf-8")

        self.crs = ChangeRequestStore(store_path(self.cid))
        self.cr = ChangeRequest(id="cr1", task_id=self.task.id, kind="change",
                                text="centre the hero image",
                                requested_by="OWNER", created_at=1.0,
                                status=STATUS_FAILED, version=2)
        self.crs.add(self.cr)
        self.rev = Subtask.new(parent_id=self.task.id,
                               assigned_to="Programmer",
                               title="Build the landing page (customer change)",
                               final=True,
                               spec={"output_path":
                                     f"jobs/{self.task.id}/index.html",
                                     "revision_of": self.sub.id,
                                     "change_request": self.cr.id})
        self.rev.state = SubtaskState.FAILED
        self.rev.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.rev)
        self.cr.subtask_id = self.rev.id
        self.crs.save(self.cr)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="QC", company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.rev.id,
        )


class TestAFailedChangeRequestIsRolledBack(unittest.TestCase):
    """C6: ONE rollback, and it matches a request of ANY status.

    The old code found the request with ``fail_change_request``, which
    only matches a request that is still OPEN or WORKING. A request that
    was ALREADY marked failed was skipped ENTIRELY -- no restore, no job
    state, no owner ping -- which is exactly the live case that left the
    Tico Coffee job stranded.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _ChangeHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _roll_back(self) -> Any:
        from agentkernel.tools import _roll_back_failed_revision
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_roll_back_failed_revision(
                self.h.rev, self.h.ctx(), "the QC said the page is broken"))
        finally:
            loop.close()

    def test_the_rollback_happens_at_all(self) -> None:
        out = self._roll_back()
        self.assertIsNotNone(out,
                             "an already-failed change request must still be "
                             "rolled back")

    def test_the_delivered_file_is_restored(self) -> None:
        self._roll_back()
        self.assertEqual(self.h.approved_html,
                         (self.h.folder / "index.html").read_bytes(),
                         "the customer's delivered version must stand")

    def test_the_job_goes_back_to_delivered(self) -> None:
        """So the customer can ask for the change again."""
        self._roll_back()
        self.assertEqual(TaskState.DELIVERED,
                         self.h.store.get(self.h.task.id).state)


if __name__ == "__main__":
    unittest.main()
