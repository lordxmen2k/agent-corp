"""v2.2.361. THE ANSWER GETS THE ROOM. THE TEACHING GOES FIRST.

The live failure this file exists for: Northwind Labs was asked to build a
stock dashboard, and the planner never planned -- not because the request
was refused, but because the ANSWER never arrived.

WHAT THE MEASUREMENT SHOWED (the owner's own server, 2026-11-30)

The window is 4,096 tokens. The COO's fitted request was 3,497 prompt
tokens, so the ANSWER had 599 tokens of room. The model on that server is
a REASONING model, and it spent the room on thinking::

    usage.completion_tokens_details.reasoning_tokens = 692
    usage.completion_tokens = 700
    finish_reason = "length"
    message.content = ""
    message.tool_calls = []

So 692 of the 700 answer tokens were the reasoning, the plan never
started, and the job sat in ``coo_assigned`` with no pieces and no
files. The provider's own numbers said all of it; the kernel read none
of it.

And the room was small because the kernel's own overhead filled it:

* the COO's five tools were 2,853 characters on the wire -- 964 tokens,
  which is 28% of a 4,096-token window -- and 1,103 of those
  characters were DESCRIPTIONS. The Programmer's seven tools were 3,931
  characters, 2,241 of them descriptions;
* the COO's prompt is 14,210 characters, and the sections that TEACH
  are 1,225 of them.

THE RULES THESE TESTS PIN DOWN

* the ROOM is what is left of the provider's window after the request:
  the kernel reads it, and it is measured in the provider's own tokens;
* the REASONING is paid out of the SAME room as the answer -- it is
  output tokens -- so a cut-off answer that carried reasoning teaches the
  kernel that this provider reasons, and the next attempt asks for NO
  reasoning;
* when the answer does not fit, the TEACHING goes first, one step at a
  time: the reasoning, then the teaching in the tool schema, then the
  teaching in the prompt. The CONTRACT -- the tool names, the parameter
  names, the rules -- never goes;
* a provider that refuses a parameter is told ONCE: the parameter is
  dropped and never sent again.

These tests fail on the OLD tree on ASSERTIONS. Every helper below
returns a NEUTRAL value when the old tree does not have the reader, so
the assertion does the talking and the test FAILS on the old tree
instead of ERRORING in it.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import context_budget, model_client, prompts, tools as tools_mod  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import ModelResponse  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

LOCAL_MODEL = "custom:ornith-1.5-9b"

#: The window the server actually serving the company has.
REAL_WINDOW = 4096
#: The request the server counted, and the room that was left for the answer.
REQUEST_TOKENS = 3497
ANSWER_ROOM = REAL_WINDOW - REQUEST_TOKENS
#: What the reasoning cost, by the provider's own count.
REASONING_TOKENS = 692

COMPANY = {
    "name": "Northwind Labs",
    "tagline": "We build software and apps.",
    "type": "software_studio",
    "personas": [{"name": "Skeptical SMB owner",
                  "description": "Wants a product that works."}],
    "guardrails": ["no fabricated statistics"],
    "capabilities": {},
}


# --------------------------------------------------------------- the helpers
#
# Every helper below returns a NEUTRAL value when the old tree does not
# have the reader, so that the assertion does the talking and the test
# FAILS on the old tree instead of ERRORING in it.

def _room_of(model: str, request_tokens: int) -> int:
    reader = getattr(context_budget, "answer_room_tokens", None)
    if reader is None:
        return 0
    try:
        return int(reader(model, request_tokens))
    except Exception:  # noqa: BLE001
        return 0


def _remember_reasoning(model: str, tokens: int) -> None:
    remember = getattr(context_budget, "remember_provider_reasoning", None)
    if remember is None:
        return
    try:
        remember(model, tokens)
    except Exception:  # noqa: BLE001
        pass


def _reasoning_of(model: str) -> int:
    reader = getattr(context_budget, "provider_reasoning_tokens", None)
    if reader is None:
        return 0
    try:
        return int(reader(model))
    except Exception:  # noqa: BLE001
        return 0


def _forget(model: str = "") -> None:
    forget = getattr(context_budget, "forget_provider_window", None)
    if forget is None:
        return
    try:
        forget(model)
    except Exception:  # noqa: BLE001
        pass


def _remember_window(model: str, window: int, chars: int, tokens: int) -> None:
    remember = getattr(context_budget, "remember_provider_window", None)
    if remember is None:
        return
    try:
        remember(model, window, chars, tokens)
    except Exception:  # noqa: BLE001
        pass


def _compact_schema(tool: object) -> dict:
    """The schema the OLD tree would have produced, compacted."""
    builder = getattr(tools_mod, "to_openai_tool_schema", None)
    if builder is None:
        return {}
    try:
        return builder(tool, compact=True)  # type: ignore[call-arg]
    except TypeError:
        return builder(tool)


def _prompt_with_teaching_dropped(role: str = "COO") -> str:
    builder = getattr(prompts, "build_system_prompt", None)
    if builder is None:
        return ""
    try:
        return builder(role, COMPANY, roster=None, drop_teaching=True)  # type: ignore[call-arg]
    except TypeError:
        return builder(role, COMPANY, roster=None)


class _CutOffModel:
    """A model client whose answers are cut off, again and again.

    The cut-off carries the provider's own count of the tokens it spent
    THINKING -- that is the evidence the kernel acts on.
    """

    def __init__(self, cut_offs: int = 3) -> None:
        self.cut_offs = cut_offs
        self.calls: list[dict] = []
        #: A server that RETURNS the reasoning without COUNTING it.
        self.returns_reasoning = False

    async def call(self, **kwargs):  # noqa: ANN003, ANN201
        self.calls.append({
            "messages": list(kwargs.get("messages") or []),
            "tools": list(kwargs.get("tools") or []),
            "reasoning_effort": kwargs.get("reasoning_effort", ""),
        })
        if len(self.calls) <= self.cut_offs:
            resp = ModelResponse(text="", finish_reason="length",
                                 model=str(kwargs.get("model") or ""))
            # The old tree's ModelResponse has no such field: setting it
            # is harmless there, so the test FAILS on the assertion
            # instead of ERRORING.
            try:
                if self.returns_reasoning:
                    resp.reasoned = True  # type: ignore[attr-defined]
                else:
                    resp.reasoning_tokens = REASONING_TOKENS  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                pass
            return resp
        return ModelResponse(text="The plan is ready.",
                             model=str(kwargs.get("model") or ""))


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = {name: os.environ.get(name) for name in
                     ("AGENT_CORP_DATA", "CUSTOM_CONTEXT_TOKENS")}
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        # A window that FITS: the ladder is driven by the cut-off, not by
        # the size of the window, so this test is about the ladder alone.
        os.environ["CUSTOM_CONTEXT_TOKENS"] = "16384"
        self.addCleanup(self._restore_env)
        _forget()
        self.cid = "c-v2361"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new("Local", spec={"text": "build a dashboard"},
                             created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        _forget()
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self._tmp.cleanup()

    def _restore_env(self) -> None:
        for name, old in self._old.items():
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old

    def _agent(self, model: str, client: object) -> Agent:
        cfg = AgentConfig(role="COO", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("COO"),
                          preferred_model=model, max_iterations=8)
        meter = Meter(Path(self._tmp.name) / "meter.json")
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=meter, model_client=client)  # type: ignore[arg-type]
        agent.current_task_id = self.task.id
        return agent

    def _event(self) -> Message:
        return Message.new(
            from_role="CEO", to_role="COO", kind=MessageKind.REQUEST,
            body={"text": "Plan the dashboard job."},
            task_id=self.task.id, company_id=self.cid)


# ------------------------------------------------------------- the room

class TestTheRoomIsWhatIsLeft(unittest.TestCase):
    """THE WINDOW IS THE PROVIDER'S. THE REST IS THE ANSWER'S."""

    def test_the_reader_exists(self) -> None:
        self.assertTrue(
            hasattr(context_budget, "answer_room_tokens"),
            "the kernel cannot say how much room the answer has")

    def test_the_room_is_the_window_minus_the_request(self) -> None:
        _remember_window(LOCAL_MODEL, REAL_WINDOW, 14500, REQUEST_TOKENS)
        room = _room_of(LOCAL_MODEL, REQUEST_TOKENS)
        self.assertEqual(
            room, ANSWER_ROOM,
            "the window is %d and the request is %d, so the answer had %d "
            "tokens of room; the kernel says %d"
            % (REAL_WINDOW, REQUEST_TOKENS, ANSWER_ROOM, room))

    def test_nothing_known_means_no_room_is_claimed(self) -> None:
        os.environ.pop("CUSTOM_CONTEXT_TOKENS", None)
        _forget()
        self.assertEqual(
            _room_of(LOCAL_MODEL, REQUEST_TOKENS), 0,
            "the kernel guessed a room without knowing the window")


# ---------------------------------------------------------- the reasoning

class TestTheReasoningIsPaidOutOfTheRoom(unittest.TestCase):
    """THE REASONING IS OUTPUT TOKENS. IT IS PAID OUT OF THE SAME ROOM."""

    def test_the_reader_exists(self) -> None:
        self.assertTrue(
            hasattr(context_budget, "remember_provider_reasoning"),
            "the kernel does not record what the reasoning cost")
        self.assertTrue(
            hasattr(context_budget, "provider_reasoning_tokens"),
            "the kernel cannot read what the reasoning cost")

    def test_the_reasoning_cost_is_remembered(self) -> None:
        _remember_reasoning(LOCAL_MODEL, REASONING_TOKENS)
        self.assertEqual(
            _reasoning_of(LOCAL_MODEL), REASONING_TOKENS,
            "the provider counted %d reasoning tokens and the kernel kept "
            "none of that" % (REASONING_TOKENS,))

    def test_the_cost_is_the_worst_one_seen(self) -> None:
        _remember_reasoning(LOCAL_MODEL, 400)
        _remember_reasoning(LOCAL_MODEL, REASONING_TOKENS)
        _remember_reasoning(LOCAL_MODEL, 100)
        self.assertEqual(
            _reasoning_of(LOCAL_MODEL), REASONING_TOKENS,
            "the kernel kept the cheapest reasoning it ever saw, and the "
            "room it reserves is too small")


# ------------------------------------------------------- the teaching goes

class TestTheContractStaysAndTheTeachingGoes(unittest.TestCase):
    """THE CONTRACT IS WHAT THE MODEL MUST GET RIGHT."""

    def _submit_plan(self) -> object:
        for tool in tools_mod.BUILTIN_TOOLS:
            if tool.name == "submit_plan":
                return tool
        self.fail("there is no submit_plan tool")

    def test_the_compact_schema_keeps_the_contract(self) -> None:
        full = tools_mod.to_openai_tool_schema(self._submit_plan())
        compact = _compact_schema(self._submit_plan())
        self.assertEqual(
            compact.get("function", {}).get("name"), "submit_plan",
            "the compact schema lost the tool's name, so the model cannot "
            "call it")
        full_props = (full.get("function", {}).get("parameters", {})
                      .get("properties") or {})
        compact_props = (compact.get("function", {}).get("parameters", {})
                         .get("properties") or {})
        self.assertEqual(
            sorted(compact_props.keys()), sorted(full_props.keys()),
            "the compact schema lost a PARAMETER name, so the model cannot "
            "fill it in")
        self.assertEqual(
            compact.get("function", {}).get("parameters", {}).get("required"),
            full.get("function", {}).get("parameters", {}).get("required"),
            "the compact schema changed what is required")

    def test_the_compact_schema_drops_the_descriptions(self) -> None:
        full = tools_mod.to_openai_tool_schema(self._submit_plan())
        compact = _compact_schema(self._submit_plan())
        full_chars = len(json.dumps(full, ensure_ascii=False))
        compact_chars = len(json.dumps(compact, ensure_ascii=False))
        self.assertLess(
            compact_chars, full_chars,
            "the compact schema is not smaller than the full one "
            "(%d vs %d chars)" % (compact_chars, full_chars))

    def test_the_prompt_teaching_goes_and_the_rules_stay(self) -> None:
        full = prompts.build_system_prompt("COO", COMPANY, roster=None)
        trimmed = _prompt_with_teaching_dropped()
        self.assertLess(
            len(trimmed), len(full),
            "dropping the teaching did not make the prompt smaller")
        self.assertIn("PLANNING RULES", trimmed,
                      "the rules went with the teaching")
        self.assertIn("A PIECE OWNS ONE FILE", trimmed,
                      "the plan rule is not a teaching section")
        self.assertIn("TRIMMED", trimmed,
                      "the prompt gave up its teaching and did not say so")


# ---------------------------------------------- the room is given back

class TestTheAnswerGetsTheRoom(_Harness):
    """WHEN THE ANSWER DOES NOT FIT, THE TEACHING GOES FIRST."""

    def _run(self, cut_offs: int = 3) -> tuple[_CutOffModel, Agent]:
        client = _CutOffModel(cut_offs=cut_offs)
        agent = self._agent(LOCAL_MODEL, client)
        asyncio.run(agent.think_and_act(self._event()))
        return client, agent

    def test_the_turn_goes_on_after_a_cut_off(self) -> None:
        client, _agent = self._run()
        self.assertGreaterEqual(
            len(client.calls), 4,
            "the turn stopped after the cut-off: the model was called %d "
            "time(s)" % (len(client.calls),))

    def test_the_next_attempt_asks_for_no_reasoning(self) -> None:
        client, _agent = self._run()
        self.assertEqual(
            client.calls[1].get("reasoning_effort"), "none",
            "the answer was cut off with %d reasoning tokens in it, and the "
            "next attempt asked the provider to reason anyway"
            % (REASONING_TOKENS,))

    def test_the_reasoning_cost_was_learned(self) -> None:
        self._run()
        self.assertEqual(
            _reasoning_of(LOCAL_MODEL), REASONING_TOKENS,
            "the provider said how much the reasoning cost and the kernel "
            "did not keep it")

    def test_a_provider_that_only_returns_the_reasoning_is_read(self) -> None:
        """Some servers COUNT the reasoning; some only RETURN it."""
        client = _CutOffModel(cut_offs=1)
        client.returns_reasoning = True
        agent = self._agent(LOCAL_MODEL, client)
        asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            client.calls[1].get("reasoning_effort"), "none",
            "the provider returned its reasoning without counting it, and "
            "the kernel did not read that")

    def test_the_teaching_in_the_tool_schema_goes_next(self) -> None:
        client, _agent = self._run()
        first = len(json.dumps(client.calls[0].get("tools") or [],
                               ensure_ascii=False))
        last = len(json.dumps(client.calls[-1].get("tools") or [],
                              ensure_ascii=False))
        self.assertLess(
            last, first,
            "the teaching in the tool schema is still on the wire "
            "(%d -> %d chars)" % (first, last))

    def test_the_tool_names_survive_the_compaction(self) -> None:
        client, _agent = self._run()
        names = [t.get("function", {}).get("name")
                 for t in (client.calls[-1].get("tools") or [])]
        self.assertIn("submit_plan", names,
                      "the compacted schema lost the tool the planner must "
                      "call: %r" % (names,))

    def test_the_prompt_says_it_gave_up_its_teaching(self) -> None:
        client, _agent = self._run()
        system = ""
        for message in (client.calls[-1].get("messages") or []):
            if message.get("role") == "system":
                system = str(message.get("content") or "")
        self.assertIn("TRIMMED", system,
                      "the prompt gave up its teaching and did not say so")

    def test_the_counters_say_what_was_given_up(self) -> None:
        self._run()
        counters = getattr(self.bus, "crutch_counters", {}) or {}
        self.assertGreaterEqual(
            int(counters.get("room_given_back_for_the_reasoning") or 0), 1,
            "the kernel gave the room back and did not count it: %r"
            % (sorted(counters),))
        self.assertGreaterEqual(
            int(counters.get("room_given_back_for_the_tool_teaching") or 0), 1,
            "the kernel gave the room back and did not count it: %r"
            % (sorted(counters),))


# ------------------------------------------ a provider that refuses a parameter

class TestAProviderThatRefusesAParameter(unittest.TestCase):
    """A PARAMETER THAT IS REFUSED IS DROPPED, AND NEVER SENT AGAIN."""

    def test_the_reader_exists(self) -> None:
        self.assertTrue(
            hasattr(model_client, "_refused_this_parameter"),
            "the kernel cannot tell a refused parameter from any other "
            "refusal")

    def test_it_reads_the_parameter_name(self) -> None:
        exc = Exception("Error code: 400 - {'error': {'message': "
                        "'unrecognized request argument supplied: "
                        "reasoning_effort'}}")
        reader = getattr(model_client, "_refused_this_parameter", None)
        if reader is None:
            self.fail("the kernel cannot tell a refused parameter from any "
                      "other refusal")
        self.assertTrue(
            reader(exc, "reasoning_effort"),
            "the provider named the parameter it refused and the kernel did "
            "not read it")

    def test_another_refusal_is_not_a_refused_parameter(self) -> None:
        exc = Exception("Error code: 400 - {'error': {'message': "
                        "'invalid parameter: model'}}")
        reader = getattr(model_client, "_refused_this_parameter", None)
        if reader is None:
            self.fail("the kernel cannot tell a refused parameter from any "
                      "other refusal")
        self.assertFalse(
            reader(exc, "reasoning_effort"),
            "a refusal about something else was read as a refusal of the "
            "parameter")

    def _kwargs(self, client: object, effort: str) -> dict:
        """The request body, the way THIS tree builds it.

        The old tree's builder has no ``reasoning_effort``: the call is
        made the old way there, so the assertion below is what fails.
        """
        try:
            return client._custom_kwargs("custom:ornith-1.5-9b", [], None,  # type: ignore[attr-defined]
                                         0.0, 128, reasoning_effort=effort)
        except TypeError:
            return client._custom_kwargs("custom:ornith-1.5-9b", [], None,  # type: ignore[attr-defined]
                                         0.0, 128)

    def test_a_refused_parameter_is_not_sent_again(self) -> None:
        client = model_client.RealModelClient()
        kwargs = self._kwargs(client, "none")
        self.assertEqual(
            kwargs.get("reasoning_effort"), "none",
            "the parameter was not sent at all")
        refused = getattr(client, "_custom_refused_params", None)
        if refused is None:
            self.fail("the kernel does not remember the parameters a "
                      "provider refused")
        refused.add("reasoning_effort")
        kwargs = self._kwargs(client, "none")
        self.assertNotIn(
            "reasoning_effort", kwargs,
            "the provider refused the parameter and the kernel sent it again")


if __name__ == "__main__":
    unittest.main()
