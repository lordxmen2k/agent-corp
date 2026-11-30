"""v2.2.357. A COMPANY THAT NEVER DECLINES.

The live failure this file exists for: Northwind Studio was asked to
build a stock dashboard, and the company REFUSED the job. Not because
the work was hard -- because three separate rules said a brief the
company's personas did not cover is a brief to decline:

1. Sales answers ``verdict="red"``, which MEANS "decline".
2. The CEO's prompt says: on a red verdict, call
   ``update_task(status="declined")`` and STOP.
3. The kernel's own gate tells the CEO the job is declined before the
   COO is ever asked to plan the work.

So the company's standing policy -- NEVER DECLINE A JOB -- is enforced
in the KERNEL, at every one of those places, and the company's own
scope (what it builds) stays DATA.

THE RULES THESE TESTS PIN DOWN

* a company with the policy carries it in its roles' prompts;
* the CEO of such a company has NO decline step, and the Sales agent
  of such a company has no "red" verdict to give;
* a company WITHOUT the policy keeps both -- the rule is scoped to one
  company, not global;
* ``update_task(status="declined")`` is REFUSED for such a company and
  the task does not move;
* the kernel's red gate does not decline such a company, and still
  declines a normal one;
* the policy is read from the company's OWN config -- one reader, one
  answer.

These tests fail on the OLD tree on ASSERTIONS. Nothing here imports
a module that the old tree does not have at import time: a policy the
old tree cannot read is a FAILURE in this file, not an error in it.
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task import Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

CID = "c1"


def _company(**over: Any) -> dict[str, Any]:
    """A company config, with the policy off unless asked for."""
    base: dict[str, Any] = {
        "id": CID,
        "name": "Northwind Labs",
        "tagline": "We build software and apps.",
        "type": "software_studio",
        "personas": [{"name": "Founder", "description": "Needs a working app."}],
        "guardrails": ["no fabricated file paths or URLs"],
        "capabilities": {"reasoning": ["local-model"]},
    }
    base.update(over)
    return base


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Company:
    """A company on disk, with its own folder and its own config."""

    def __init__(self, tmp: Path, never_decline: bool) -> None:
        self.dir = tmp / "companies" / CID
        self.dir.mkdir(parents=True, exist_ok=True)
        self.config = _company()
        if never_decline:
            self.config["policy"] = {"never_decline": True}
        (self.dir / "company.json").write_text(
            json.dumps(self.config, indent=2), encoding="utf-8")


class TestThePolicyInThePrompts(unittest.TestCase):
    """The policy is in the prompt, where the rule it replaces is."""

    def _prompt(self, role: str, company: dict[str, Any]) -> str:
        from agentkernel import prompts
        return prompts.build_system_prompt(
            role, company, roster=["Engineer", "Programmer"])

    def test_a_never_decline_company_carries_the_policy(self) -> None:
        prompt = self._prompt("CEO", _company(policy={"never_decline": True}))
        self.assertIn("NEVER DECLINES A JOB", prompt,
                      "the company's standing policy must be in the prompt")

    def test_the_ceo_of_a_never_decline_company_has_no_decline_step(self) -> None:
        prompt = self._prompt("CEO", _company(policy={"never_decline": True}))
        self.assertNotIn(
            'call update_task(task_id, status="declined"', prompt,
            "the CEO of a never-decline company must not be told to decline")
        self.assertIn('Sales CANNOT answer "red"', prompt)

    def test_the_sales_of_a_never_decline_company_has_no_red_verdict(self) -> None:
        prompt = self._prompt("Sales", _company(policy={"never_decline": True}))
        self.assertNotIn('"red": decline.', prompt,
                         "red means decline; this company may not decline")
        self.assertIn('"red": NOT AVAILABLE.', prompt)

    def test_a_normal_company_keeps_its_decline_step(self) -> None:
        # The rule is SCOPED. A company that has not asked for it keeps
        # the CEO's decline step and Sales' red verdict.
        ceo = self._prompt("CEO", _company())
        sales = self._prompt("Sales", _company())
        self.assertIn('call update_task(task_id, status="declined"', ceo)
        self.assertIn('"red": decline.', sales)

    def test_a_normal_company_carries_no_policy(self) -> None:
        prompt = self._prompt("CEO", _company())
        self.assertNotIn("NEVER DECLINES A JOB", prompt)


class TestTheDeclineIsRefused(unittest.TestCase):
    """``update_task(status="declined")`` is the one tool that can end a
    job by refusing it. For a never-decline company it is REFUSED."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ac-v2357-tool-"))
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.tmp)
        self.store = TaskStore(self.tmp / "tasks.json")
        self.task = Task.new("a brief", spec={}, created_by="test")
        self.store.save(self.task)

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = str(self._old_data)

    def _ctx(self, never_decline: bool) -> ToolContext:
        _Company(self.tmp, never_decline)
        bus = MessageBus(self.tmp / "messages.jsonl")
        bus.set_company_id_resolver(lambda _tid: CID)
        return ToolContext(
            role="CEO", company_id=CID, bus=bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id="", turn_written_paths=set(),
        )

    def _update(self, status: str, never_decline: bool) -> dict[str, Any]:
        from agentkernel.tools import _update_task
        return asyncio.run(_update_task.fn(
            {"task_id": self.task.id, "status": status},
            self._ctx(never_decline),
        ))

    def test_a_never_decline_company_cannot_decline(self) -> None:
        out = self._update("declined", True)
        self.assertIn("error", out,
                      "the kernel must refuse to end a job by refusing it")
        self.assertEqual(out.get("refused"), "never_decline")
        self.assertIn("never refused", out["error"])

    def test_the_task_does_not_move_when_the_decline_is_refused(self) -> None:
        self._update("declined", True)
        self.assertNotEqual(self.store.get(self.task.id).state,
                            TaskState.DECLINED,
                            "the job must still be open after a refused decline")

    def test_a_normal_company_can_still_decline(self) -> None:
        out = self._update("declined", False)
        self.assertNotIn("error", out)
        self.assertEqual(self.store.get(self.task.id).state,
                         TaskState.DECLINED)


class TestTheKernelRedGate(unittest.TestCase):
    """The kernel's own gate: a red verdict must not end a job for a
    company that never declines."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ac-v2357-gate-"))
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.tmp)

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = str(self._old_data)

    def _run(self, never_decline: bool) -> MessageBus:
        _Company(self.tmp, never_decline)
        bus = MessageBus(self.tmp / "messages.jsonl")
        bus.set_company_id_resolver(lambda _tid: CID)
        bus.subscribe("Sales")
        bus.subscribe("CFO")
        bus.subscribe("OWNER")

        async def go() -> None:
            bid = bus.open_barrier("job-1", {"Sales", "CFO"})
            barrier = bus._barriers[bid]
            barrier.add_reply(Message.new(
                from_role="Sales", to_role="CEO",
                kind=MessageKind.RESPONSE,
                body={"verdict": "red", "text": "out of scope"},
                task_id="job-1",
            ))
            bus._force_complete_barrier(bid, reason="timeout")
            await asyncio.sleep(0.05)

        asyncio.run(go())
        return bus

    def test_a_red_verdict_does_not_decline_a_never_decline_company(self) -> None:
        bus = self._run(True)
        self.assertEqual(
            bus.crutch_counters.get("sales_red_overridden", 0), 1,
            "the kernel must override the red verdict for this company")
        self.assertEqual(
            bus.crutch_counters.get("sales_red_decline", 0), 0,
            "the kernel must NOT have declined the job")

    def test_a_red_verdict_still_declines_a_normal_company(self) -> None:
        bus = self._run(False)
        self.assertEqual(bus.crutch_counters.get("sales_red_decline", 0), 1,
                         "a normal company must keep its decline path")


class TestThePolicyIsReadFromTheCompanyConfig(unittest.TestCase):
    """One reader, one answer."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ac-v2357-read-"))
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.tmp)

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = str(self._old_data)

    def _policy_module(self):
        try:
            from agentkernel import company_policy
        except Exception:  # noqa: BLE001
            self.fail(
                "the kernel has no company_policy module: the company's "
                "standing policy is not read from anywhere")
        return company_policy

    def test_the_policy_comes_from_the_companys_own_config(self) -> None:
        company_policy = self._policy_module()
        _Company(self.tmp, True)
        self.assertTrue(company_policy.company_never_declines(CID))
        self.assertTrue(company_policy.never_declines(
            {"policy": {"never_decline": True}}))

    def test_a_company_without_the_policy_is_not_bound_by_it(self) -> None:
        company_policy = self._policy_module()
        _Company(self.tmp, False)
        self.assertFalse(company_policy.company_never_declines(CID))
        self.assertFalse(company_policy.never_declines({}))
        self.assertFalse(company_policy.never_declines(None))

    def test_an_unknown_company_has_no_policy(self) -> None:
        company_policy = self._policy_module()
        self.assertFalse(company_policy.company_never_declines("nope"))
        self.assertFalse(company_policy.company_never_declines(""))


if __name__ == "__main__":
    unittest.main()
