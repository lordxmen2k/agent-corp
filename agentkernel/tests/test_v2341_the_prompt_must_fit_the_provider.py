"""v2.2.341: THE PROMPT MUST FIT THE PROVIDER, AND THE ROLE PROMPT IS NOT CONTEXT.

Live proof -- the owner's own local LM Studio server, 2026-11-24.

The server is llama.cpp with a 16,384-token window. The kernel's context
ceiling was 60,000 CHARACTERS, which the kernel itself estimates at ~24k
tokens (2.5 chars per token) -- half again the whole window. The COO's
turn carried the brief, three advisor answers and the bus replay, and the
request came back HTTP 500 "Context size has been exceeded" four times
in a row. The job stalled at ``coo_assigned`` with nothing on disk and
no reason anybody could see.

Two rules live here.

1. THE PROMPT MUST FIT THE PROVIDER. The kernel knows which provider it
   is talking to, and a provider's window is a fact about that provider.
   So the window is read from the environment (``<PROVIDER>_CONTEXT_TOKENS``)
   and the prompt is trimmed to fit it BEFORE the request goes on the wire.

2. THE ROLE PROMPT IS NOT CONTEXT. The compaction drops from the FRONT,
   and the system message IS the front. A context over the ceiling lost
   the role prompt and kept a "context compacted" note instead -- so the
   model was left with no role at all. That was survivable on a 512k
   cloud window and is not survivable on a small local one, where the
   ceiling is reached on the very first long turn.

And one diagnosis, corrected in v2.2.342: a request that does not fit is
not a hiccup, but only the server's own STATUS says whether it does not
fit. See ``test_v2342_the_status_decides_first.py``.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import (  # noqa: E402
    Agent, AgentConfig, _compact_history, _history_chars,
)
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.model_client import classify_provider_error  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

LOCAL_MODEL = "custom:Ternary-Bonsai-2-27B-Q2_0.gguf"
CLOUD_MODEL = "MiniMax-M3.1-Flash"
WINDOW = 16384

#: The pessimistic chars-per-token the kernel budgets with. The test
#: states the PROPERTY -- the prompt the provider receives fits the
#: window the provider said it has -- and does not re-implement the
#: function that has to deliver it.
CHARS_PER_TOKEN = 2.0
PROMPT_SHARE = 0.85


class _NeverModel:
    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        self._old_ctx = os.environ.get("CUSTOM_CONTEXT_TOKENS")
        self._old_cloud = os.environ.get("MINIMAX_CONTEXT_TOKENS")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        os.environ.pop("CUSTOM_CONTEXT_TOKENS", None)
        os.environ.pop("MINIMAX_CONTEXT_TOKENS", None)
        self.addCleanup(self._restore_env)
        self.cid = "c-v2341"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new("Local", spec={"deliverable_spec": {
            "required_files": ["index.html"], "entry": "index.html"}},
            created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _restore_env(self) -> None:
        for name, old in (("AGENT_CORP_DATA", self._old_data),
                          ("CUSTOM_CONTEXT_TOKENS", self._old_ctx),
                          ("MINIMAX_CONTEXT_TOKENS", self._old_cloud)):
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old

    def _agent(self, model: str) -> Agent:
        cfg = AgentConfig(role="Writer", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("Writer"),
                          preferred_model=model, max_iterations=2)
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=None, model_client=_NeverModel())
        agent.current_task_id = self.task.id
        return agent

    def _compact(self, agent: Agent, ctx: list[dict],
                 tools: list[dict] | None = None) -> None:
        """Compact, on a tree that may not take the tools yet.

        The old signature takes one argument. Calling the new one on the
        old tree raises a TypeError, which is not the failure this test
        is allowed to report -- so the old call is made instead, and the
        assertion does the talking.
        """
        try:
            agent._compact_context(ctx, tools)
        except TypeError:
            agent._compact_context(ctx)

    def _big_ctx(self, chars: int = 60000) -> list[dict]:
        ctx: list[dict] = [{"role": "system", "content": "you are a worker"}]
        i = 0
        while _history_chars(ctx) < chars:
            ctx.append({"role": "user", "content": "filler %d " % i * 300})
            i += 1
        return ctx


class TestThePromptMustFitTheProvider(_Harness):
    def test_the_role_prompt_survives_the_compaction(self) -> None:
        """RULE 2. The role prompt is not context, so it is not dropped.

        On the old tree the compaction dropped the system message and
        kept a "context compacted" note instead -- the model was left
        with no role at all.
        """
        ctx: list[dict] = [
            {"role": "system", "content": "YOU ARE THE COO. WRITE THE FILE."},
            {"role": "user", "content": "the event"},
        ]
        for i in range(60):
            ctx.append({"role": "assistant", "content": "thinking %d" % i})
            ctx.append({"role": "user", "content": "x" * 20000})
        out = _compact_history(ctx, 6000)
        roles = [str(m.get("role") or "") for m in out]
        self.assertIn("system", roles,
                      "the compaction dropped the role prompt")
        self.assertEqual(roles[0], "system",
                         "the role prompt must come FIRST: %r" % (roles[:4],))

    def test_the_prompt_is_trimmed_to_the_window_the_provider_said(self) -> None:
        """RULE 1. The prompt fits the window, or it is not sent."""
        os.environ["CUSTOM_CONTEXT_TOKENS"] = str(WINDOW)
        agent = self._agent(LOCAL_MODEL)
        tools = [{"type": "function", "function": {
            "name": "write_file", "description": "x" * 2000,
            "parameters": {"type": "object", "properties": {}}}}]
        ctx = self._big_ctx(60000)
        self._compact(agent, ctx, tools)
        sent = _history_chars(ctx) + len(json.dumps(tools))
        self.assertLessEqual(
            sent, int(WINDOW * PROMPT_SHARE) * CHARS_PER_TOKEN,
            "the prompt (%d chars) does not fit the %d-token window the "
            "provider said it has" % (sent, WINDOW))

    def test_the_budget_for_one_provider_cannot_shrink_another(self) -> None:
        """RULE 1. The budget is per-PROVIDER.

        The local server's small window must not shrink the cloud
        provider's: a MiniMax call never asks for the custom provider's
        budget.
        """
        os.environ["CUSTOM_CONTEXT_TOKENS"] = str(WINDOW)
        cloud = self._agent(CLOUD_MODEL)
        ctx = self._big_ctx(40000)
        self._compact(cloud, ctx, None)
        self.assertGreaterEqual(
            _history_chars(ctx), int(WINDOW * PROMPT_SHARE) * CHARS_PER_TOKEN,
            "the local server's budget shrank the cloud provider's prompt")

    def test_a_provider_that_did_not_say_keeps_the_kernels_ceiling(self) -> None:
        """THE OLD CASE STILL WORKS. No budget, no change.

        The cloud provider's window is 512k and the kernel's own ceiling
        is 60,000 characters. With nothing said about a provider's
        window, that ceiling is what applies -- exactly as before.
        """
        agent = self._agent(LOCAL_MODEL)
        ctx = self._big_ctx(40000)
        self._compact(agent, ctx, None)
        self.assertGreaterEqual(
            _history_chars(ctx), 40000,
            "a context under the kernel's own ceiling was trimmed anyway")

    def test_a_context_overflow_is_permanent_and_not_transient(self) -> None:
        """THE DIAGNOSIS. A request that does not fit is not a hiccup.

        v2.2.341 read llama.cpp's "Context size has been exceeded" as
        permanent whatever the status was, and that was WRONG: the same
        server sends that body with HTTP 500 when its one context slot is
        busy, and the very same prompt then comes back 200. A busy slot
        is the server's state and it is worth retrying.

        v2.2.342 splits the rule where the CONSEQUENCES split -- the
        STATUS decides, and the phrase only fills the gap when there is
        no status at all. The real refusal, llama.cpp's own 400 body, is
        still permanent; see
        ``test_v2342_the_status_decides_first.py``.
        """
        exc = Exception("Context size has been exceeded.")
        self.assertEqual(classify_provider_error(exc), "permanent")

    def test_a_plain_500_is_still_transient(self) -> None:
        """THE OLD CASE STILL WORKS. A 500 with no other reason is a hiccup."""
        exc = Exception("Error code: 500 - internal server error")
        self.assertEqual(classify_provider_error(exc), "transient")


if __name__ == "__main__":
    unittest.main()
