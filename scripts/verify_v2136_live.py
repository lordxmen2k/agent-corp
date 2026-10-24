"""Prove the v2.2.136 fix is LIVE in the deployed product.

The spread is the instrument, but before the spread runs there is a
cheaper question: does the deployed kernel STILL take over a settled
piece? The old build did, 1516 times, on a live job.

This drives the REAL kernel, in the REAL container, against a job whose
piece is PASSED, and asks the two questions that matter:

  1. did the force-progress gate fire?
  2. did the job get charged for the takeover?

and then the control case: a piece that is still RUNNING must still be
taken over.
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/app")

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.model_client import ModelResponse
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


class _Usage:
    input_tokens = 1
    output_tokens = 1
    total_tokens = 2


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""

    def is_over_budget(self):
        return False

    def summary(self):
        return {}


class _ProseModel:
    """A model that answers with prose and never writes the file."""

    def __init__(self):
        self.calls = 0

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls += 1
        return ModelResponse(
            text='{"action": "respond", "message": "I looked at it."}',
            model="m", usage=_Usage())


async def drive(root: Path, cid: str, piece_state: str, iters: int = 8):
    base = root / "companies" / cid
    job_dir = base / "workspace" / "jobs" / "job-1"
    job_dir.mkdir(parents=True, exist_ok=True)
    store = TaskStore(base / "tasks.json")
    task = Task(
        id="job-1", title="live probe",
        spec={"output_path": "jobs/job-1/out.md", "brief": "write the thing"},
        state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
        created_by="OWNER")
    store.save(task)
    sub = Subtask.new(parent_id="job-1", assigned_to="Programmer", title="t",
                      spec={"output_path": "jobs/job-1/out.md"}, final=True)
    sub.state = piece_state
    store.save_subtask(sub)

    bus = MessageBus(root / "messages.jsonl")
    bus._company_id = cid
    bus.set_task_store(store)
    bus.set_task_lookup(store.get)
    cfg = AgentConfig(role="Programmer", company_id=cid, system_prompt="",
                      inbox=asyncio.Queue(), preferred_model="m")
    ag = Agent(config=cfg, bus=bus, tasks=store, meter=_Meter(),
               model_client=_ProseModel())
    ag.current_task_id = "job-1"
    ag.current_subtask_id = sub.id
    ag._model_iters_on_task = iters
    event = Message.new(
        from_role="HARNESS", to_role="Programmer", kind=MessageKind.REQUEST,
        body={"text": "do the work", "task_id": "job-1", "subtask_id": sub.id},
        task_id="job-1", company_id=cid)
    result = await ag.think_and_act(event)
    redispatch = [m for m in (result.new_messages or [])
                  if isinstance(getattr(m, "body", None), dict)
                  and m.body.get("redispatch")]
    return {
        "takeovers": int(bus.crutch_counters.get("force_progress_takeover", 0)),
        "cap_reached": int(bus.crutch_counters.get("force_progress_cap_reached", 0)),
        "redispatch": len(redispatch),
        "job_takeover_count": int(getattr(store.get("job-1"), "takeover_count", 0)),
    }


async def main():
    old = os.environ.get("AGENT_CORP_DATA")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        os.environ["AGENT_CORP_DATA"] = str(root)
        try:
            settled = await drive(root, "co-live", SubtaskState.PASSED)
            live = await drive(root, "co-live2", SubtaskState.RUNNING)
        finally:
            if old is None:
                os.environ.pop("AGENT_CORP_DATA", None)
            else:
                os.environ["AGENT_CORP_DATA"] = old

    print("SETTLED piece (the live bug):", settled)
    print("RUNNING  piece (the control):", live)

    ok = True
    if settled["takeovers"] != 0:
        print("FAIL: the gate fired on a SETTLED piece:", settled)
        ok = False
    if settled["redispatch"] != 0:
        print("FAIL: the kernel re-asked a worker whose piece was ruled on")
        ok = False
    if settled["job_takeover_count"] != 0:
        print("FAIL: the job was charged for a takeover it never got")
        ok = False
    if live["takeovers"] != 1:
        print("FAIL: the rescue no longer works on a RUNNING piece:", live)
        ok = False
    if live["job_takeover_count"] != 1:
        print("FAIL: the takeover was not charged to the JOB:", live)
        ok = False
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
