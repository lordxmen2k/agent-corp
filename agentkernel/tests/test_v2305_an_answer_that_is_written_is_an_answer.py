"""v2.2.305: AN ANSWER THAT IS WRITTEN INSTEAD OF SENT IS AN ANSWER.

Found LIVE on the deployed v2.2.304 build, on the customer's own job.

THE LIVE JOB. LumiGreet (thread ``027ce8afc2bc``, job
``ab67168c-fad3-455c-9b35-9bea6540d59e``), fresh run on v2.2.304. The CEO
fanned out to Sales and the CFO. The CFO quoted and SENT its answer::

    CFO -> CEO [response] {"breakdown": "SCOPE: 28 deliverable files; ..."}

The Sales role answered too -- in PROSE::

    Sales -> DASHBOARD [status] {"action": "talking", "note": "action: respond"}

and then the turn ended. There is NO ``Sales -> CEO [response]`` message
anywhere in that job's conversation. The answer the model had written was
THROWN AWAY, because ``action.get("message")`` was read NOWHERE in the
kernel: "respond" meant "the turn is over", and the text was never carried
anywhere.

WHAT THE JOB SAW INSTEAD. The barrier waited for Sales, the barrier timed
out, and the timeout wrote a FORGED reply into the barrier::

    HARNESS -> COO [request] "Kernel auto-delegation (barrier ... timeout).
    Replies from ['CFO', 'HARNESS'].
    **HARNESS** (fail): (Sales did not answer within the window -- auto-
    failing the barrier)"

So the company's own planner was told, in plain words, that nobody had
assessed the brief -- while the assessment sat on the floor, written in
full, 48 seconds earlier. The job sat in ``quoting`` with ZERO pieces.

WHY THE CFO ANSWERED AND SALES DID NOT. The CFO's card says, in capitals,
"IMMEDIATELY call send_message(to=\"CEO\", kind=\"response\", ...)". The
Sales card said only "reply in ONE turn" and never said HOW. The model
wrote prose. The kernel threw it away. Both halves were wrong: the card
did not say how to reply, and the kernel did not honour an answer that was
written instead of sent.

THE RULES.

1. AN ANSWER THAT IS WRITTEN INSTEAD OF SENT IS AN ANSWER. The kernel
   delivers it to the requester.
2. ONLY FOR A REQUEST. A role woken by a wake-up event is not answering
   anybody, so there is nobody to answer.
3. NOT TWICE. The ``send_message`` path already published a RESPONSE, and
   the CEO already holds this role's reply (v2.2.5) -- a second answer is
   the conflicting-verdict bug.
4. NOT FROM A WORKER THAT OWES A FILE. A worker that has not written its
   piece has not answered; it has FAILED (v2.2.133). That rule is
   untouched by this one.
5. THE KERNEL DOES NOT GUESS A VERDICT. It reads an EXPLICIT verdict
   statement out of the prose and nothing else.

THE OLD CASES MUST KEEP WORKING.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.agent import Agent, AgentConfig
from agentkernel.message import Message, MessageKind
from agentkernel.model_client import ModelResponse, ToolCall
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


class _ProseModel:
    """A model that answers with PROSE and never calls a tool.

    This is the live failure: the role thinks about the brief and writes
    its answer down instead of calling send_message.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[list[dict]] = []

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        return ModelResponse(text=self.text, model="m", usage=_Usage())


class _ToolModel:
    """A model that calls ONE tool, then answers."""

    def __init__(self, call: ToolCall) -> None:
        self.tool_call = call
        self.calls: list[list[dict]] = []

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        if len(self.calls) == 1:
            return ModelResponse(text="", tool_calls=[self.tool_call], model="m",
                                 usage=_Usage())
        return ModelResponse(text="done", model="m", usage=_Usage())


def _responses(result) -> list[Message]:
    return [m for m in (getattr(result, "new_messages", None) or [])
            if getattr(m, "kind", None) == MessageKind.RESPONSE]


class _World:
    """One company volume, one job, one bus, one agent."""

    def __init__(self, tmp: tempfile.TemporaryDirectory, cid: str = "co-test"):
        self.root = Path(tmp.name)
        self.cid = cid
        self.base = self.root / "companies" / cid
        self.job_dir = self.base / "workspace" / "jobs" / "job-1"
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id="job-1", title="t", spec={"brief": "assess this"},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)

    def agent(self, role: str, model, subtask: Subtask | None = None,
              from_role: str = "CEO",
              kind: MessageKind = MessageKind.REQUEST):
        from agentkernel.bus import MessageBus

        bus = MessageBus(self.root / ("messages-%s.jsonl" % role))
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        # The requester's inbox: what the requester actually RECEIVES.
        inbox = bus.subscribe(from_role)
        cfg = AgentConfig(
            role=role, company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="m")
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=_Meter(), model_client=model)
        ag.current_task_id = self.task.id
        if subtask is not None:
            ag.current_subtask_id = subtask.id
        event = Message.new(
            from_role=from_role, to_role=role, kind=kind,
            body={"text": "assess this", "task_id": self.task.id},
            task_id=self.task.id, company_id=self.cid)
        return bus, ag, event, inbox


class TestTheAnswerIsDelivered(unittest.TestCase):
    """THE FIX."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(Path(self.tmp.name))
        self.world = _World(self.tmp)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def test_the_prose_answer_reaches_the_requester(self) -> None:
        """THE FIX. The answer the model wrote down is DELIVERED.

        On the old code the turn ended and the text was discarded:
        ``result.new_messages`` was EMPTY. The answer existed, and the
        kernel threw it away.
        """
        prose = ("Verdict: GREEN. The brief is doable, the scope is "
                 "realistic, and no persona is off-angle.")
        model = _ProseModel(prose)
        bus, ag, event, inbox = self.world.agent("Sales", model)

        async def go():
            return await ag.think_and_act(event)

        result = asyncio.run(go())
        responses = _responses(result)
        self.assertEqual(
            1, len(responses),
            "the answer the model wrote was DISCARDED: the turn ended and "
            "nothing was published to the CEO, so the barrier could only "
            "time out and forge a 'Sales did not answer' verdict")
        msg = responses[0]
        self.assertEqual("Sales", msg.from_role)
        self.assertEqual("CEO", msg.to_role)
        self.assertIn("GREEN", msg.body.get("text", ""))
        self.assertEqual(self.world.task.id, msg.task_id)
        bus.close()

    def test_the_barrier_completes_on_a_prose_answer(self) -> None:
        """THE FIX. THE JOB MOVES.

        The barrier is the thing that was hanging. It completes when its
        expected sender answers -- whoever typed the answer, and however
        it was typed.
        """
        model = _ProseModel("Verdict: YELLOW. Doable, with one risk.")
        bus, ag, event, inbox = self.world.agent("Sales", model)

        async def go():
            bid = bus.open_barrier(self.world.task.id, {"Sales"},
                                   timeout_s=90.0)
            result = await ag.think_and_act(event)
            for m in (result.new_messages or []):
                await bus.publish(m)
            return bid, result

        bid, result = asyncio.run(go())
        summary = bus.barrier_summary(bid) or {}
        self.assertTrue(
            summary.get("completed"),
            "the barrier did NOT complete: the answer was written and "
            "dropped, so the only way out was the timeout, and the timeout "
            "forges a 'Sales did not answer' verdict for the planner")
        self.assertIn("Sales", summary.get("received_from") or [])
        bus.close()

    def test_the_delivered_answer_carries_the_verdict(self) -> None:
        """THE FIX. The barrier's red-check and the phase ladder read
        ``body["verdict"]``. The verdict was in the prose."""
        model = _ProseModel("**Verdict: green** -- the persona wants this.")
        bus, ag, event, inbox = self.world.agent("Sales", model)

        async def go():
            return await ag.think_and_act(event)

        result = asyncio.run(go())
        responses = _responses(result)
        self.assertEqual(1, len(responses))
        self.assertEqual("green", responses[0].body.get("verdict"),
                         "the verdict was written down and not carried "
                         "across: the planner never saw it")
        self.assertEqual("prose", responses[0].body.get("verdict_source"))
        bus.close()

    def test_the_ceo_answer_reaches_the_customer(self) -> None:
        """THE FIX, one level up. The CUSTOMER hears from the company.

        The CEO woken by the OWNER wrote its answer in prose. The owner
        got nothing, and the customer saw a job that never said a word.
        """
        model = _ProseModel("I have the brief. The team is assessing it now.")
        bus, ag, event, inbox = self.world.agent("CEO", model, from_role="OWNER")

        async def go():
            return await ag.think_and_act(event)

        result = asyncio.run(go())
        to_owner = [m for m in _responses(result) if m.to_role == "OWNER"]
        self.assertEqual(
            1, len(to_owner),
            "the CEO wrote its answer to the customer and the kernel threw "
            "it away: the customer heard nothing at all")
        self.assertIn("assessing", to_owner[0].body.get("text", ""))
        bus.close()

    def test_a_role_that_was_not_asked_answers_nobody(self) -> None:
        """THE FIX, bounded. A role woken by a WAKE-UP is not answering
        anyone, so there is nobody to deliver to."""
        model = _ProseModel("The plan is running.")
        bus, ag, event, inbox = self.world.agent("Sales", model,
                                          kind=MessageKind.TASK_EVENT)

        async def go():
            return await ag.think_and_act(event)

        result = asyncio.run(go())
        self.assertEqual(
            0, len(_responses(result)),
            "a role that was not asked published an answer to somebody: "
            "the wake-up event's sender is not the role's requester")
        bus.close()

    def test_the_answer_is_not_sent_twice(self) -> None:
        """THE FIX, bounded. The CEO already holds this role's reply.

        v2.2.5 exists because a second verdict for the same task made
        the planner race two answers. A prose answer must not become
        that second answer.
        """
        model = _ProseModel("Verdict: RED. This is outside what we do.")
        bus, ag, event, inbox = self.world.agent("Sales", model)
        bus._task_responders[self.world.task.id] = {
            "Sales": "Verdict: GREEN (the earlier answer)"}

        async def go():
            return await ag.think_and_act(event)

        result = asyncio.run(go())
        self.assertEqual(
            0, len(_responses(result)),
            "a SECOND answer was published for a role that had already "
            "answered: that is the conflicting-verdict bug v2.2.5 was "
            "built to kill")
        bus.close()

    def test_a_worker_that_owes_a_file_does_not_answer(self) -> None:
        """THE FIX, bounded. v2.2.133 still holds.

        A worker that has not written its piece has not answered -- it
        has failed. Its prose is not its contribution, so it must not be
        delivered as one.
        """
        sub = Subtask.new(
            parent_id="job-1", assigned_to="Copywriter", title="t",
            spec={"output_path": "jobs/job-1/out.md"}, final=True)
        sub.state = SubtaskState.RUNNING
        self.world.store.save_subtask(sub)
        model = _ProseModel("Here is the proposal you asked for.")
        bus, ag, event, inbox = self.world.agent("Copywriter", model, subtask=sub)

        async def go():
            return await ag.think_and_act(event)

        result = asyncio.run(go())
        self.assertEqual(
            0, len(_responses(result)),
            "a worker that owes a file delivered its prose as an answer: "
            "it has not done its piece, so it has not answered")
        self.assertGreaterEqual(
            len(model.calls), 2,
            "the v2.2.133 correction did not fire: the worker answered with "
            "prose and the kernel let it")
        blob = json.dumps(model.calls[1])
        self.assertIn("write_file", blob)
        bus.close()

    def test_the_model_that_sent_does_not_also_get_a_prose_answer(self) -> None:
        """THE OLD CASE, still working. One answer, not two.

        The send_message tool publishes its own message, so the answer
        arrives in the CEO's INBOX -- not in ``new_messages``. Either way
        there must be exactly ONE answer.
        """
        call = ToolCall(name="send_message", arguments={
            "to": "CEO", "kind": "response",
            "body": {"verdict": "green", "text": "It is doable."}})
        model = _ToolModel(call)
        bus, ag, event, inbox = self.world.agent("Sales", model)

        async def go():
            return await ag.think_and_act(event)

        result = asyncio.run(go())
        in_result = [m for m in _responses(result) if m.to_role == "CEO"]
        delivered = []
        while not inbox.empty():
            m = inbox.get_nowait()
            if getattr(m, "kind", None) == MessageKind.RESPONSE:
                delivered.append(m)
        self.assertEqual(
            1, len(in_result) + len(delivered),
            "the role that SENT its answer also got a prose answer "
            "published for it: two answers for one request")
        self.assertEqual(
            1, len(delivered),
            "the answer the role SENT never reached the CEO")
        self.assertEqual("It is doable.", delivered[0].body.get("text"))
        bus.close()


class TestTheVerdictReader(unittest.TestCase):
    """THE FIX. The kernel reads an EXPLICIT verdict, and nothing else."""

    def _reader(self):
        import agentkernel.agent as agent_mod
        fn = getattr(agent_mod, "_verdict_from_prose", None)
        self.assertTrue(
            callable(fn),
            "the kernel cannot read a verdict out of a prose answer, so a "
            "prose verdict never reaches the barrier's red-check or the "
            "phase ladder")
        return fn

    def test_an_explicit_verdict_is_read(self) -> None:
        read = self._reader()
        self.assertEqual("green", read("Verdict: GREEN. The persona wants this."))
        self.assertEqual("yellow", read("**Verdict: yellow**"))
        self.assertEqual("red", read("My rating is red."))
        self.assertEqual("green", read('Verdict: "green"'))

    def test_a_colour_word_is_not_a_verdict(self) -> None:
        """The kernel does NOT guess."""
        read = self._reader()
        self.assertEqual("", read("This is not a red-flag deal."))
        self.assertEqual("", read("The scope is greenfield."))
        self.assertEqual("", read("No verdict yet."))
        self.assertEqual("", read(""))

    def test_the_first_explicit_verdict_wins(self) -> None:
        read = self._reader()
        self.assertEqual(
            "green", read("Verdict: green.\n\nOn reflection: verdict: red."),
            "a later restatement overturned the answer the role gave first")


class TestTheSalesCard(unittest.TestCase):
    """THE FIX, in the prompt. The card has to say HOW to reply."""

    def test_the_card_says_how_to_reply(self) -> None:
        from agentkernel.prompts import ROLE_PROMPTS

        card = ROLE_PROMPTS.get("Sales") or ""
        self.assertIn(
            "send_message", card,
            "the Sales card never says HOW to reply, so the model wrote "
            "prose -- and the answer was lost")
        self.assertIn("verdict", card)
        self.assertIn("CEO", card)


if __name__ == "__main__":
    unittest.main()
