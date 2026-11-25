"""THE PROVIDER SERVES, AND THE JOB DOES NOT CHURN (v2.2.199 - v2.2.202).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) had six correct files on disk and could not ship.

WHAT HAPPENED

* **412 pieces in one afternoon.** Six new pieces every thirty seconds.
  Each new plan superseded the piece the worker was running, so no
  worker ever finished and not one file changed.
* **Every model call came back 400.** The thinking shape the kernel sent
  ("enabled") is not a shape the provider serves -- the provider's
  allowed set is "adaptive" | "disabled" -- and when the request WAS
  refused the chain walked three more links with the same conversation:
  three more billed requests to be told the same thing.
* **The stall watchdog's give-up path had no backoff.** Every other
  recovery is spaced by AGENT_STALL_REASK_SECONDS; that one was not, and
  since v2.2.180 it RESUMES the job in place -- so it resumed every
  thirty seconds, for ever.
* **A piece that had been running for eleven seconds was called a
  stall**, because the rule measured the age of the JOB's phase and not
  the age of the piece.
* **A file a running piece owned was planned again**, so the job had two
  owners for one file and the plan lock ended the live worker's turn.

THE CUSTOMER'S WORDS

    "This system cant be wasting computational resources the whole
    point is to save tokens not waste more"
    "instead of restarting the whole job we need a more efficient way
    shouldn't it be able to resume in place"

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

from agentkernel import bus, paths, stall  # noqa: E402
from agentkernel.model_client import RealModelClient  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402

CID = "cid000000009"
TASK = "task0000000009"


# ---------------------------------------------------------------- helpers
def _task(state: str, changed_at: float) -> dict:
    return {
        "id": TASK,
        "state": state,
        "updated_at": changed_at,
        "history": [{"at": changed_at, "from": "in_progress", "to": state}],
    }


def _sub(state: str, updated_at: float, output_path: str = "") -> dict:
    return {
        "id": "sub0000000009",
        "parent_id": TASK,
        "state": state,
        "assigned_to": "Engineer",
        "updated_at": updated_at,
        "created_at": updated_at,
        "deliverable_path": "",
        "spec": {"output_path": output_path} if output_path else {},
    }


# ------------------------------------------------------- v2.2.199 the shape
class TestTheThinkingShapeTheProviderServes(unittest.TestCase):
    """v2.2.199. THE THINKING SHAPE THE PROVIDER SERVES.

    The provider's allowed set is "adaptive" | "disabled". The kernel
    sent "enabled", and every call on the link came back 400:

        invalid params, invalid thinking.type: "enabled"
        (allowed: adaptive, disabled) (2013)
    """

    def _kwargs(self, model: str, thinking_mode: str = "auto") -> dict:
        client = RealModelClient()
        return client._minimax_kwargs(
            model, [{"role": "user", "content": "hi"}], None, 1.0, 16000,
            thinking_mode=thinking_mode, role="Engineer")

    def test_m31_flash_asks_for_adaptive(self):
        thinking = self._kwargs("MiniMax-M3.1-Flash")["extra_body"]["thinking"]
        self.assertEqual(thinking["type"], "adaptive")
        self.assertIn(thinking["effort"], {"low", "medium", "high", "xhigh", "max"})

    def test_always_maps_to_adaptive_too(self):
        """The other link must not be sent a shape the provider refuses."""
        thinking = self._kwargs("MiniMax-M3", "always")["extra_body"]["thinking"]
        self.assertEqual(thinking["type"], "adaptive")

    def test_a_model_without_reasoning_gets_no_thinking_at_all(self):
        kwargs = self._kwargs("MiniMax-M2.7")
        self.assertNotIn("thinking", kwargs.get("extra_body") or {})


# --------------------------------------------------- v2.2.199 the chain stops
class TestARefusedRequestStopsTheChain(unittest.TestCase):
    """v2.2.199. A 400 IS A BAD REQUEST, NOT A BAD LINK.

    The chain used to walk every link on a 400: the same conversation
    went to MiniMax-M3, then MiniMax-M2.7, then a model the provider
    does not serve -- three more billed requests to be told the same
    thing.
    """

    def test_the_chain_is_not_walked_after_a_refusal(self):
        seen: list[str] = []

        class _Refusing(RealModelClient):
            async def _call_minimax(self, model, messages, tools, temperature,
                                    max_tokens, **kw):
                seen.append(model)
                raise RuntimeError(
                    "Error code: 400 - invalid params, tool call result does "
                    "not follow tool call (2013)")

        client = _Refusing()
        with self.assertRaises(Exception):
            asyncio.run(client.call(
                "MiniMax-M3.1-Flash", [{"role": "user", "content": "hi"}],
                model_chain=[{"model_id": "MiniMax-M3"},
                             {"model_id": "MiniMax-M2.7"}],
                company_id=""))
        self.assertEqual(len(seen), 1,
                         "the refused request was sent to %d models" % len(seen))

    def test_the_refused_request_is_kept(self):
        """A refusal nobody can read is a refusal nobody can fix."""
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get("AGENT_CORP_DATA")
            os.environ["AGENT_CORP_DATA"] = td
            try:
                from agentkernel import tracing
                where = tracing.save_refused_request(
                    CID, TASK,
                    {"model": "MiniMax-M3.1-Flash", "error": "400",
                     "messages": [{"role": "assistant",
                                   "tool_calls": [{"id": "call_0_0"}]}]})
                self.assertTrue(where, "the refused request was not kept")
                data = json.loads(Path(where).read_text(encoding="utf-8"))
                self.assertEqual(data["model"], "MiniMax-M3.1-Flash")
                self.assertEqual(data["messages"][0]["tool_calls"][0]["id"],
                                 "call_0_0")
            finally:
                if old is None:
                    os.environ.pop("AGENT_CORP_DATA", None)
                else:
                    os.environ["AGENT_CORP_DATA"] = old


# ------------------------------------------------------ v2.2.201 the stall rule
class TestAPieceThatJustStartedIsNotAStall(unittest.TestCase):
    """v2.2.201. THE WORKER IS MEASURED BY ITS OWN AGE.

    The rule used to measure the age of the JOB's phase, so a worker
    that had been running for eleven seconds was measured against a
    phase that was hours old -- and the watchdog called it "the worker
    never handed the file to the QC" and superseded it.
    """

    def test_a_fresh_piece_is_not_a_stall(self):
        now = time.time()
        tasks = [_task("qc_review", now - 4000.0)]
        subs = [_sub("running", now, "jobs/%s/app.js" % TASK)]
        out = stall.stalled_tasks(tasks, subs, now=now, stall_seconds=600.0)
        self.assertEqual([i for i in out if i["reason"] ==
                          "the worker never handed the file to the QC"], [],
                         "a piece that started now was called a stall")

    def test_a_piece_that_has_been_running_too_long_is_a_stall(self):
        now = time.time()
        tasks = [_task("qc_review", now - 4000.0)]
        subs = [_sub("running", now - 4000.0, "jobs/%s/app.js" % TASK)]
        out = stall.stalled_tasks(tasks, subs, now=now, stall_seconds=600.0)
        self.assertTrue([i for i in out if i["reason"] ==
                         "the worker never handed the file to the QC"],
                        "a piece that has been running for an hour is a stall")


# ------------------------------------------------------- v2.2.202 the live file
class _Store:
    def __init__(self, subs, parent_spec=None):
        self._subs = list(subs)
        self._parent_spec = parent_spec or {}

    def all_subtasks(self, parent_id=None):
        return list(self._subs)

    def get(self, task_id):
        class _T:
            id = task_id
            spec = self._parent_spec
        return _T()

    def get_subtask(self, sub_id):
        for s in self._subs:
            if s.id == sub_id:
                return s
        return None

    def save_subtask(self, sub):
        self._subs = [s for s in self._subs if s.id != sub.id] + [sub]


class TestAFileARunningPieceOwnsIsNotOwedWork(unittest.TestCase):
    """v2.2.202. THE WORK IS IN FLIGHT.

    The rescue replaces the pieces that FAILED. A file a RUNNING piece
    owns is not owed again -- and planning it again gave the job two
    owners for one file, which ended the live worker's turn with "your
    subtask is superseded; ending turn".
    """

    def _subtask(self, sid: str, state: SubtaskState, path: str) -> Subtask:
        now = time.time()
        return Subtask(id=sid, parent_id=TASK, title="app.js",
                       assigned_to="Engineer", state=state,
                       created_at=now, updated_at=now,
                       spec={"output_path": path})

    def test_the_reader_names_the_running_piece(self):
        running = self._subtask("subrun", SubtaskState.RUNNING,
                                 "jobs/%s/app.js" % TASK)
        failed = self._subtask("subfail", SubtaskState.FAILED,
                               "jobs/%s/app.js" % TASK)
        live = paths.live_piece_files(_Store([running, failed]), TASK)
        self.assertEqual(live, {"app.js": "subrun"})
        self.assertEqual(paths.live_piece_files(_Store([failed]), TASK), {})

    def test_the_rescue_plan_drops_the_file_that_is_being_worked_on(self):
        from agentkernel import agent as agent_mod
        running = self._subtask("subrun", SubtaskState.RUNNING,
                                 "jobs/%s/app.js" % TASK)
        failed = self._subtask("subfail", SubtaskState.FAILED,
                               "jobs/%s/app.js" % TASK)
        store = _Store([running, failed], {
            "deliverable_spec": {"required_files": ["app.js"]}})
        plan = agent_mod._replacement_rescue_plan(store, TASK)
        self.assertEqual(plan, [],
                         "the rescue planned a file a running piece owns")

    def test_the_rescue_plan_still_replaces_a_file_nobody_is_working_on(self):
        from agentkernel import agent as agent_mod
        failed = self._subtask("subfail", SubtaskState.FAILED,
                               "jobs/%s/app.js" % TASK)
        store = _Store([failed], {
            "deliverable_spec": {"required_files": ["app.js"]}})
        plan = agent_mod._replacement_rescue_plan(store, TASK)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["output_path"], "jobs/%s/app.js" % TASK)


# ------------------------------------------------- v2.2.200 the give-up backoff
class _WatchBus:
    """The watchdog, with only what the give-up path touches."""

    _stall_watchdog = bus.MessageBus._stall_watchdog

    def __init__(self, company_id: str):
        self._company_id = company_id
        self._stall_reasked: dict[str, float] = {}
        self._stall_reask_count: dict[str, int] = {TASK: 99}
        self.gave_up: list[str] = []
        self.published: list[str] = []

    def _unchanged_revision_items(self, *a, **kw):
        return []

    async def _publish_stall_recovery(self, task_id, role, reason, **kw):
        self.published.append(task_id)
        return True

    async def _fail_stalled_task(self, task_id, role, tries):
        self.gave_up.append(task_id)
        return True

    def count_crutch(self, *a, **kw):
        return None

    def _save_state(self):
        return None


class TestTheGiveUpPathHasABackoff(unittest.TestCase):
    """v2.2.200. THE GIVE-UP PATH HAD NO BACKOFF.

    Every other recovery is spaced by AGENT_STALL_REASK_SECONDS. The
    give-up path was not -- and since v2.2.180 it resumes the job in
    place, so it resumed every thirty seconds, for ever: 412 pieces on
    the Neuragreet job, six new ones every thirty seconds, and not one
    file changed.
    """

    def test_the_give_up_path_does_not_run_on_every_tick(self):
        with tempfile.TemporaryDirectory() as td:
            old_data = os.environ.get("AGENT_CORP_DATA")
            old_tick = os.environ.get("AGENT_STALL_TICK")
            old_stall = os.environ.get("AGENT_STALL_SECONDS")
            old_again = os.environ.get("AGENT_STALL_REASK_SECONDS")
            now = time.time()
            base = Path(td) / "companies" / CID
            base.mkdir(parents=True, exist_ok=True)
            (base / "tasks.json").write_text(
                json.dumps({"tasks": [_task("qc_review", now - 4000.0)]}),
                encoding="utf-8")
            (base / "subtasks.json").write_text(
                json.dumps({"subtasks": [
                    _sub("running", now - 4000.0, "jobs/%s/app.js" % TASK)]}),
                encoding="utf-8")
            os.environ["AGENT_CORP_DATA"] = td
            os.environ["AGENT_STALL_TICK"] = "0.01"
            os.environ["AGENT_STALL_SECONDS"] = "600"
            os.environ["AGENT_STALL_REASK_SECONDS"] = "900"
            watcher = _WatchBus(CID)
            try:
                async def go():
                    task = asyncio.ensure_future(watcher._stall_watchdog())
                    await asyncio.sleep(0.4)
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                asyncio.run(go())
            finally:
                for key, value in (("AGENT_CORP_DATA", old_data),
                                    ("AGENT_STALL_TICK", old_tick),
                                    ("AGENT_STALL_SECONDS", old_stall),
                                    ("AGENT_STALL_REASK_SECONDS", old_again)):
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            self.assertTrue(watcher.gave_up,
                            "the stalled job was never given up on")
            self.assertEqual(len(watcher.gave_up), 1,
                             "the job was given up on %d times in 0.4 s"
                             % len(watcher.gave_up))


# ------------------------------------------------ v2.2.346 the priority tier
class TestThePriorityTierIsAParameterAndNotAModel(unittest.TestCase):
    """v2.2.346. "PRIORITY" IS A SERVICE TIER, NOT A MODEL.

    The chain's convention -- an id that says "priority" means the
    priority tier -- is right, and the kernel already forwards
    ``service_tier: priority`` for it. But the DECORATED id was also what
    went on the wire, and MiniMax does not serve a model by that name.

    Live, on the deployed build, 2026-11-25, the eval company's log:

        provider does not serve model MiniMax-M3-priority:
        Error code: 400 - invalid params, unknown model
        'minimax-m3-priority' (2013)

    MiniMax's own pricing page says it plainly: the priority tier is a
    REQUEST PARAMETER for ``MiniMax-M3`` (``service_tier: priority``, 1.5x
    the standard rate). There is no model called ``MiniMax-M3-priority``.

    The chain has that link as its THIRD fallback in every bot, so every
    chain that reaches its third link spends a request to be told the
    model does not exist -- and the link that was supposed to buy faster
    admission when the standard tier is slow buys nothing.
    """

    def _kwargs(self, model: str, thinking_mode: str = "auto") -> dict:
        client = RealModelClient()
        return client._minimax_kwargs(
            model, [{"role": "user", "content": "hi"}], None, 1.0, 16000,
            thinking_mode=thinking_mode, role="Engineer")

    def test_the_priority_link_asks_for_the_model_the_provider_serves(self):
        self.assertEqual(self._kwargs("MiniMax-M3-priority")["model"],
                         "MiniMax-M3")

    def test_the_priority_link_still_asks_for_the_priority_tier(self):
        extra = self._kwargs("MiniMax-M3-priority").get("extra_body") or {}
        self.assertEqual(extra.get("service_tier"), "priority")

    def test_a_plain_model_is_untouched(self):
        kwargs = self._kwargs("MiniMax-M3")
        self.assertEqual(kwargs["model"], "MiniMax-M3")
        self.assertNotIn("service_tier", kwargs.get("extra_body") or {})

    def test_no_model_on_the_wire_is_named_after_a_tier(self):
        for model in ("MiniMax-M3-priority", "MiniMax-M3.1-Flash-priority",
                      "MiniMax-M3", "MiniMax-M3.1-Flash"):
            self.assertFalse(
                self._kwargs(model)["model"].lower().endswith("-priority"),
                "%s was put on the wire as a model the provider does not "
                "serve" % model)

    def test_the_priority_link_still_thinks(self):
        """The tier must not cost the link its reasoning."""
        extra = self._kwargs("MiniMax-M3-priority").get("extra_body") or {}
        self.assertEqual((extra.get("thinking") or {}).get("type"), "adaptive")


if __name__ == "__main__":
    unittest.main()
