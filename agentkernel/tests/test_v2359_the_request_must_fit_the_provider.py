"""v2.2.359. THE REQUEST MUST FIT THE PROVIDER, AND A JOB THAT CANNOT FIT MUST SAY SO.

The live failure this file exists for: Northwind Labs was asked to build a
stock dashboard, and the planner never planned. Not once. For hours.

THE REFUSAL

The company's only provider is the owner's own local model server. Its
refusal, verbatim, on 2026-11-30::

    Engine protocol predict request returned 400: {"error":{"code":400,
    "message":"request (4410 tokens) exceeds the available context size
    (4096 tokens), try increasing it","type":"exceed_context_size_error",
    "n_prompt_tokens":4410,"n_ctx":4096}}

The request was 4,410 tokens. The window was 4,096. The COO's prompt is
14,210 characters -- 3,446 tokens by the server's own count -- and the
COO's tool schema is another 964.

WHY THE KERNEL SENT IT ANYWAY

The kernel's budget came from the operator's setting, and the operator
had set ``CUSTOM_CONTEXT_TOKENS=16384``. That setting was not wrong: it
was about a DIFFERENT server. The server actually serving the company
had a 4,096-token window, and the kernel had no way to know -- so it
trimmed to 16,384, sent 4,410 tokens, and the server refused.

WHAT THE KERNEL DID WITH THE REFUSAL

It called it an invalid request. A 400 is "permanent" (v2.2.342: the
status decides), so the turn ended with "the provider refused the request
as invalid; retrying it would repeat the mistake". The auto-delegation
woke the COO again fifteen seconds later, the COO sent the same 4,410
tokens, and the job sat in ``coo_assigned`` -- 122 refused plans, 143
blocked plans, nothing on disk, and no reason anywhere that the customer
or the operator could read.

THE RULES THESE TESTS PIN DOWN

* the provider's OWN words about the SIZE of its window are read, and the
  numbers in them are the window and the request's size;
* that question is asked SEPARATELY from ``classify_provider_error``
  (like the rate-limit question), so the classifier's four verdicts do
  not change;
* the REAL window -- what the provider said, capped by what the operator
  configured -- is the window the budget is computed from;
* the chars-per-token the provider MEASURED is used, not the pessimistic
  guess, because a provider that counted the tokens of a real request
  knows more about it than a constant does;
* one provider's window does not shrink another provider's;
* the ROLE PROMPT is built to fit: the compact roster first (the same
  roles, one line each), and the sections that TEACH only if that was
  not enough. The rules are never dropped;
* a refusal that does not fit is REFITTED and retried -- it is not the
  end of the turn;
* a job whose request cannot fit even after every refit is PARKED with
  the reason, so it stops spinning and the customer can read what is
  wrong.

These tests fail on the OLD tree on ASSERTIONS. Nothing here imports a
module that the old tree does not have at import time: a reader the old
tree cannot find is a FAILURE in this file, not an error in it.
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

from agentkernel import context_budget, model_client, prompts  # noqa: E402
from agentkernel.agent import Agent, AgentConfig, _history_chars  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import ModelResponse  # noqa: E402
from agentkernel.task import Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

#: The refusal the owner's own server sent, verbatim, 2026-11-30.
LIVE_REFUSAL = (
    'Engine protocol predict request returned 400: {"error":{"code":400,'
    '"message":"request (4410 tokens) exceeds the available context size '
    '(4096 tokens), try increasing it","type":"exceed_context_size_error",'
    '"n_prompt_tokens":4410,"n_ctx":4096}}'
)

LOCAL_MODEL = "custom:ornith-1.5-9b"
CLOUD_MODEL = "MiniMax-M3.1-Flash"

#: What the operator set, for the server they meant to use.
CONFIGURED_WINDOW = 16384
#: What the server actually serving the company has.
REAL_WINDOW = 4096
#: The request the server refused, measured by the server itself.
REFUSED_REQUEST_TOKENS = 4410
#: ...and the characters that request was.
REFUSED_REQUEST_CHARS = 17073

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

def _overflow_facts(exc: BaseException) -> tuple[int, int]:
    reader = getattr(model_client, "context_overflow_facts", None)
    if reader is None:
        return (0, 0)
    try:
        return tuple(reader(exc))  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        return (0, 0)


def _is_overflow(exc: BaseException) -> bool:
    reader = getattr(model_client, "context_overflow", None)
    if reader is None:
        return False
    try:
        return bool(reader(exc))
    except Exception:  # noqa: BLE001
        return False


def _remember(model: str, window: int, chars: int, tokens: int) -> None:
    remember = getattr(context_budget, "remember_provider_window", None)
    if remember is None:
        return
    try:
        remember(model, window, chars, tokens)
    except Exception:  # noqa: BLE001
        pass


def _forget(model: str = "") -> None:
    forget = getattr(context_budget, "forget_provider_window", None)
    if forget is None:
        return
    try:
        forget(model)
    except Exception:  # noqa: BLE001
        pass


def _window_of(model: str) -> int:
    reader = getattr(context_budget, "provider_window_tokens", None)
    if reader is None:
        return 0
    try:
        return int(reader(model))
    except Exception:  # noqa: BLE001
        return 0


class _RefusingModel:
    """A model client that refuses the first call for SIZE, then answers."""

    def __init__(self, refusal: str = LIVE_REFUSAL) -> None:
        self.refusal = refusal
        self.calls: list[dict] = []

    async def call(self, **kwargs):  # noqa: ANN003, ANN201
        # The list is COPIED: the kernel refits the context in place, so a
        # recorded reference would show the refitted size on every call.
        self.calls.append({
            "messages": list(kwargs.get("messages") or []),
            "tools": list(kwargs.get("tools") or []),
        })
        if len(self.calls) == 1:
            raise Exception(self.refusal)
        return ModelResponse(text="The plan is ready.",
                             model=str(kwargs.get("model") or ""))


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = {name: os.environ.get(name) for name in
                     ("AGENT_CORP_DATA", "CUSTOM_CONTEXT_TOKENS",
                      "MINIMAX_CONTEXT_TOKENS")}
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        os.environ["CUSTOM_CONTEXT_TOKENS"] = str(CONFIGURED_WINDOW)
        os.environ.pop("MINIMAX_CONTEXT_TOKENS", None)
        self.addCleanup(self._restore_env)
        _forget()
        self.cid = "c-v2359"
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
                          preferred_model=model, max_iterations=2)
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


# ------------------------------------------------------- the reader

class TestTheProviderSaysItsWindow(unittest.TestCase):
    """THE REFUSAL CARRIES THE WINDOW'S SIZE."""

    def test_the_reader_exists(self) -> None:
        self.assertTrue(
            hasattr(model_client, "context_overflow"),
            "the kernel has no reader for a refusal that names the window")
        self.assertTrue(
            hasattr(model_client, "context_overflow_facts"),
            "the kernel cannot read the numbers out of the refusal")

    def test_it_reads_the_window_and_the_request(self) -> None:
        facts = _overflow_facts(Exception(LIVE_REFUSAL))
        self.assertEqual(
            facts, (REAL_WINDOW, REFUSED_REQUEST_TOKENS),
            "the refusal names a %d-token window and a %d-token request; "
            "the kernel read %r" % (REAL_WINDOW, REFUSED_REQUEST_TOKENS, facts))

    def test_it_says_yes_for_that_refusal(self) -> None:
        self.assertTrue(
            _is_overflow(Exception(LIVE_REFUSAL)),
            "a refusal that names a 4,096-token window is not an invalid "
            "request -- it is a request that can be made smaller")

    def test_a_400_that_is_not_about_the_window_is_not_an_overflow(self) -> None:
        exc = Exception('{"error":{"message":"invalid parameter: model"}}')
        self.assertFalse(
            _is_overflow(exc),
            "a malformed request is not a request that does not fit")

    def test_a_busy_slot_is_not_an_overflow(self) -> None:
        """The same server, HTTP 500, one slot busy: no size, no action."""
        exc = Exception("Error code: 500 - Context size has been exceeded. "
                        "Increase the context size or enable context shift")
        self.assertFalse(
            _is_overflow(exc),
            "a busy slot carries no size, so there is nothing to trim "
            "against")
        self.assertEqual(model_client.classify_provider_error(exc),
                         "transient",
                         "the busy-slot refusal is still a hiccup")

    def test_the_classifiers_contract_does_not_change(self) -> None:
        """The question is asked SEPARATELY, so the four verdicts stand."""
        verdict = model_client.classify_provider_error(Exception(LIVE_REFUSAL))
        self.assertIn(verdict, ("dead_key", "periodic", "transient",
                                "permanent"),
                      "the classifier grew a fifth verdict: %r" % (verdict,))


# ------------------------------------------------- the real window

class TestTheRealWindowBoundsTheBudget(unittest.TestCase):
    """THE PROVIDER IS THE AUTHORITY ON ITS OWN WINDOW."""

    def setUp(self) -> None:
        self._old = os.environ.get("CUSTOM_CONTEXT_TOKENS")
        os.environ["CUSTOM_CONTEXT_TOKENS"] = str(CONFIGURED_WINDOW)
        self.addCleanup(self._restore)
        _forget()

    def _restore(self) -> None:
        if self._old is None:
            os.environ.pop("CUSTOM_CONTEXT_TOKENS", None)
        else:
            os.environ["CUSTOM_CONTEXT_TOKENS"] = self._old
        _forget()

    def test_the_window_the_provider_named_wins(self) -> None:
        before = context_budget.prompt_char_budget(LOCAL_MODEL, 0)
        _remember(LOCAL_MODEL, REAL_WINDOW, REFUSED_REQUEST_CHARS,
                  REFUSED_REQUEST_TOKENS)
        after = context_budget.prompt_char_budget(LOCAL_MODEL, 0)
        self.assertEqual(
            _window_of(LOCAL_MODEL), REAL_WINDOW,
            "the provider said its window is %d tokens" % (REAL_WINDOW,))
        self.assertLess(
            after, before,
            "the budget did not shrink to the window the provider named "
            "(%d -> %d)" % (before, after))

    def test_the_configured_window_still_caps_it(self) -> None:
        """The operator's setting is a CEILING, and it still holds."""
        os.environ["CUSTOM_CONTEXT_TOKENS"] = str(2048)
        _remember(LOCAL_MODEL, REAL_WINDOW, REFUSED_REQUEST_CHARS,
                  REFUSED_REQUEST_TOKENS)
        self.assertEqual(_window_of(LOCAL_MODEL), 2048,
                         "the operator's ceiling was ignored")

    def test_one_providers_window_does_not_shrink_another(self) -> None:
        _remember(LOCAL_MODEL, REAL_WINDOW, REFUSED_REQUEST_CHARS,
                  REFUSED_REQUEST_TOKENS)
        cloud = context_budget.prompt_char_budget(CLOUD_MODEL, 0)
        self.assertEqual(
            cloud, 0,
            "the local server's window shrank the cloud provider's budget")

    def test_the_measured_ratio_is_used(self) -> None:
        """A provider that counted the tokens knows more than a constant."""
        _remember(LOCAL_MODEL, REAL_WINDOW, REFUSED_REQUEST_CHARS,
                  REFUSED_REQUEST_TOKENS)
        measured = context_budget.prompt_char_budget(LOCAL_MODEL, 0)
        pessimistic = int(REAL_WINDOW * 0.85 * 2.0)
        self.assertGreater(
            measured, pessimistic,
            "the budget still uses the pessimistic 2.0 chars/token: %d <= %d"
            % (measured, pessimistic))

    def test_nothing_learned_means_nothing_changed(self) -> None:
        """The old behaviour: the configured window, the pessimistic ratio."""
        budget = context_budget.prompt_char_budget(LOCAL_MODEL, 2863)
        self.assertEqual(
            budget, int(CONFIGURED_WINDOW * 0.85 * 2.0) - 2863,
            "the budget changed without the provider having said anything")


# ------------------------------------------------- the prompt fits

class TestThePromptIsBuiltToFit(unittest.TestCase):
    """THE ROLE PROMPT IS THE BIGGEST THING ON THE WIRE."""

    def _prompt(self, budget: int | None = None) -> str:
        try:
            return prompts.build_system_prompt("COO", COMPANY,
                                               roster=None,
                                               budget_chars=budget)
        except TypeError:
            return prompts.build_system_prompt("COO", COMPANY, roster=None)

    def test_the_full_prompt_is_unchanged_without_a_budget(self) -> None:
        prompt = self._prompt(None)
        self.assertIn("Good for:", prompt,
                      "the roster lost its detail without being asked to")
        self.assertIn("PLANNING RULES", prompt)

    def test_a_tight_window_gets_the_compact_roster(self) -> None:
        full = self._prompt(None)
        tight = self._prompt(len(full) - 4000)
        self.assertLess(
            len(tight), len(full),
            "the prompt did not shrink for a smaller window")
        self.assertNotIn(
            "Good for:", tight,
            "the full roster is still there, so the prompt cannot fit")
        for role in ("Programmer", "Copywriter", "Designer", "Integrator"):
            self.assertIn(f"**{role}**", tight,
                          "the compact roster dropped the %s" % (role,))

    def test_the_rules_are_never_dropped(self) -> None:
        full = self._prompt(None)
        tight = self._prompt(len(full) - 6000)
        self.assertIn("PLANNING RULES", tight,
                      "the prompt was trimmed and the rules went with it")
        self.assertIn("A PIECE OWNS ONE FILE", tight,
                      "the plan rule is not a teaching section")

    def test_a_cut_says_it_is_a_cut(self) -> None:
        full = self._prompt(None)
        tight = self._prompt(len(full) - 12000)
        self.assertIn("TRIMMED", tight,
                      "the prompt was trimmed and did not say so")


# ------------------------------------------- the request is refitted

class TestTheRequestIsRefittedAndRetried(_Harness):
    """A REFUSAL THAT DOES NOT FIT IS NOT THE END OF THE TURN."""

    def test_the_refusal_is_retried_with_a_smaller_request(self) -> None:
        client = _RefusingModel()
        agent = self._agent(LOCAL_MODEL, client)
        result = asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(client.calls), 2,
            "the refusal was not retried: the model was called %d time(s)"
            % (len(client.calls),))
        first = _history_chars(client.calls[0].get("messages") or [])
        second = _history_chars(client.calls[1].get("messages") or [])
        self.assertLess(
            second, first,
            "the retried request is not smaller (%d -> %d)" % (first, second))

    def test_the_turn_does_not_die_as_an_invalid_request(self) -> None:
        client = _RefusingModel()
        agent = self._agent(LOCAL_MODEL, client)
        result = asyncio.run(agent.think_and_act(self._event()))
        reason = str(getattr(result, "reason", "") or "")
        self.assertNotIn(
            "refused the request as invalid", reason,
            "the turn still ends as an invalid request: %r" % (reason,))

    def test_the_window_the_provider_named_is_remembered(self) -> None:
        client = _RefusingModel()
        agent = self._agent(LOCAL_MODEL, client)
        asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            _window_of(LOCAL_MODEL), REAL_WINDOW,
            "the kernel did not learn the window the provider named")


# ------------------------------------------------- the job says so

class TestAJobThatCannotFitSaysSo(_Harness):
    """A JOB THAT CANNOT PROCEED IS PARKED WITH THE REASON."""

    def test_the_park_exists(self) -> None:
        self.assertTrue(
            hasattr(Agent, "_park_task_for_a_window_too_small"),
            "the kernel has no way to park a job whose request cannot fit")

    def test_the_job_is_parked_with_the_window_in_the_reason(self) -> None:
        agent = self._agent(LOCAL_MODEL, _RefusingModel())
        park = getattr(agent, "_park_task_for_a_window_too_small", None)
        if park is None:
            self.fail("the kernel has no way to park a job whose request "
                      "cannot fit")
        park(REAL_WINDOW, REFUSED_REQUEST_TOKENS)
        task = self.store.get(self.task.id)
        self.assertEqual(task.state, TaskState.PARKED,
                         "the job was not parked: %s" % (task.state,))
        notes = " ".join(str(n.get("text") or "") for n in (task.notes or []))
        self.assertIn(str(REAL_WINDOW), notes,
                      "the park did not name the provider's window: %r"
                      % (notes,))


if __name__ == "__main__":
    unittest.main()
