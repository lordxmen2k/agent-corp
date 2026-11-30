"""THE LOCAL WIRE IS A REPLACEMENT, NOT A FALLBACK.

v2.2.356. The owner read the v2.2.355 rule -- "the local wire is the
LAST link" -- and changed one thing about it, on purpose.

THE DEFECT

v2.2.355 made the local wire the LAST link of EVERY chain, so it was
always the thing that answered when the cloud did not. The operator
runs a 9B model on their own machine, and a 9B model was answering the
company's work: silently, under a job that was billed as a cloud job,
at a quality nobody asked for and nobody was told about. The owner's
words: *"the local will be only if MiniMax is explicitly disabled"*.

THE RULE

**THE LOCAL WIRE IS A REPLACEMENT, NOT A FALLBACK.** It is added to a
chain only when that chain has NO wired provider left -- no wired link
in it, and no wired primary. So:

* while the cloud is enabled, the cloud is the ONLY provider, and a
  cloud failure is LOUD: the verdict travels to the agent, which parks
  the job on a limit that resets, ends it on a refused key, and
  retries and then fails on a transient error;
* with the cloud switched OFF, the local wire is what the role talks
  to, exactly as before;
* a chain the OPERATOR wrote that names the local model keeps it, so a
  Bot the operator put the local model on keeps running on it even
  while the cloud is on.

These tests fail on the old tree. The rule module was already there,
so the failure has to be an ASSERTION -- a test that says what is
missing -- and not an error at collection time.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from agentkernel import provider_chain
except ImportError:  # pragma: no cover - a tree without the rule
    provider_chain = None

from agentkernel.model_client import (  # noqa: E402
    DEAD_MODELS,
    DEAD_PROVIDERS,
    ModelResponse,
    ProviderKeyDead,
    RealModelClient,
)

CLOUD = "MiniMax-M3.1-Flash"
CLOUD_TWO = "MiniMax-M3"
LOCAL_MODEL = "Ornith-1.5-9B-Q6_K.gguf"
LOCAL = "custom:" + LOCAL_MODEL

# Every env var the rule reads, so one test cannot leak into the next.
_WIRE_ENV = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "MINIMAX_PROBE_MODEL",
    "CUSTOM_API_KEY",
    "CUSTOM_BASE_URL",
    "CUSTOM_PROBE_MODEL",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
)


class _Wiring:
    """The environment a company runs under, for the length of a block."""

    def __init__(self, **overrides: str | None):
        self.overrides = overrides
        self._old: dict[str, str | None] = {}

    def __enter__(self) -> "_Wiring":
        for name in _WIRE_ENV:
            self._old[name] = os.environ.get(name)
            os.environ.pop(name, None)
        for name, value in self.overrides.items():
            if value is not None:
                os.environ[name] = value
        return self

    def __exit__(self, *exc) -> None:
        for name in _WIRE_ENV:
            value = self._old.get(name)
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _both_wired() -> dict[str, str]:
    """The cloud AND the local wire, both wired."""
    return {
        "MINIMAX_API_KEY": "cloud-key",
        "CUSTOM_API_KEY": "local-key",
        "CUSTOM_BASE_URL": "http://local.test/v1",
        "CUSTOM_PROBE_MODEL": LOCAL_MODEL,
    }


def _ids(chain) -> list[str]:
    return [str(entry.get("model_id") or "") for entry in chain]


class _RuleCase(unittest.TestCase):
    def setUp(self) -> None:
        # The dead-provider registries are PROCESS-WIDE, so an episode
        # left behind by one test would be a wall the next test walks
        # into. A test must not inherit another test's outage.
        DEAD_PROVIDERS.clear()
        DEAD_MODELS.clear()
        self.addCleanup(DEAD_PROVIDERS.clear)
        self.addCleanup(DEAD_MODELS.clear)

    def _rule(self):
        """The rule module.

        On a tree without it the failure has to be an ASSERTION, not an
        import error at collection time -- otherwise the test does not
        say what is missing.
        """
        self.assertIsNotNone(
            provider_chain,
            "agentkernel.provider_chain does not exist: this tree has no "
            "rule for which links a chain may carry")
        return provider_chain

    def _chain(self, entries, env, primary: str = ""):
        """The chain, composed the way this tree composes it.

        The ``primary`` argument is the v2.2.356 rule. A tree without it
        composes the chain the old way, and the test then fails on the
        ASSERTION that follows -- which is what a regression test is
        for. It must not fail with a TypeError: that says the argument
        is missing, not that the rule is wrong.
        """
        rule = self._rule()
        try:
            return rule.effective_chain(entries, env, primary=primary)
        except TypeError:
            return rule.effective_chain(entries, env)


class TestTheLocalWireIsAReplacement(_RuleCase):
    """THE CHAIN, UNDER THE NEW RULE."""

    def test_both_enabled_the_chain_has_no_local_link(self) -> None:
        """While the cloud is enabled it is the only provider, so the
        local wire is not in the chain at all."""
        chain = self._chain([{"model_id": CLOUD}, {"model_id": CLOUD_TWO}],
                             _both_wired())
        self.assertEqual([CLOUD, CLOUD_TWO], _ids(chain))

    def test_the_primary_counts_as_the_roles_provider(self) -> None:
        """A role whose chain is empty but whose primary is a wired
        cloud model HAS a provider -- and must not be handed the local
        wire as a backstop."""
        chain = self._chain([], _both_wired(), primary=CLOUD)
        self.assertEqual([], _ids(chain))

    def test_only_the_local_the_local_is_the_whole_chain(self) -> None:
        """The operator switched the cloud OFF. The cloud links are
        gone, and the local wire is what the role talks to."""
        env = _both_wired()
        env.pop("MINIMAX_API_KEY")
        chain = self._chain([{"model_id": CLOUD}, {"model_id": CLOUD_TWO}], env)
        self.assertEqual([LOCAL], _ids(chain))

    def test_only_the_cloud_there_is_no_local_link(self) -> None:
        """The operator switched the local wire OFF: the chain is the
        cloud's, and there is nothing else in it."""
        env = _both_wired()
        env.pop("CUSTOM_API_KEY")
        env.pop("CUSTOM_BASE_URL")
        chain = self._chain([{"model_id": CLOUD}], env)
        self.assertEqual([CLOUD], _ids(chain))

    def test_the_operators_own_local_link_survives(self) -> None:
        """A Bot the operator put the local model on keeps it, even
        while the cloud is on. That is the operator's own link, and it
        is not the automatic fallback."""
        chain = self._chain([{"model_id": LOCAL}], _both_wired())
        self.assertEqual([LOCAL], _ids(chain))

    def test_the_local_is_not_added_twice(self) -> None:
        """A chain that already names the local wire keeps the
        operator's own link for it -- one link, not two."""
        chain = self._chain([{"model_id": CLOUD}, {"model_id": LOCAL}],
                            _both_wired())
        self.assertEqual([CLOUD, LOCAL], _ids(chain))


class TestTheCloudFailureIsLoud(_RuleCase):
    """WHAT HAPPENS WHEN THE CLOUD DOES NOT ANSWER."""

    def _client(self) -> RealModelClient:
        return RealModelClient()

    def _asked(self, cloud, local):
        asked: list[str] = []

        async def _cloud(*args, **kwargs):
            asked.append("cloud")
            await cloud()

        async def _local(*args, **kwargs):
            asked.append("local")
            return await local()

        return asked, _cloud, _local

    def test_the_cloud_failing_does_not_reach_the_local_wire(self) -> None:
        """THE ASK, IN ONE TEST: both enabled, the cloud fails, and the
        local wire is NOT asked -- the failure reaches the caller."""
        asked: list[str] = []

        async def cloud(*args, **kwargs):
            asked.append("cloud")
            raise RuntimeError("the cloud is down")

        async def local(*args, **kwargs):
            asked.append("local")
            return ModelResponse(text="the local answer",
                                 finish_reason="stop", model=LOCAL)

        client = self._client()
        with _Wiring(**_both_wired()), \
                mock.patch.object(client, "_call_minimax", cloud), \
                mock.patch.object(client, "_call_custom", local):
            with self.assertRaises(Exception):
                asyncio.run(client.call(
                    model=CLOUD,
                    messages=[{"role": "user", "content": "hello"}],
                    model_chain=[{"model_id": CLOUD_TWO}],
                ))
        self.assertNotIn("local", asked)

    def test_a_refused_key_is_refused_loudly(self) -> None:
        """The credential was refused: the verdict that ends the job
        travels to the agent (v2.2.144), and the local wire is not
        asked on the way out."""
        asked: list[str] = []

        class _Refused(Exception):
            status_code = 401

        async def cloud(*args, **kwargs):
            asked.append("cloud")
            raise _Refused("invalid api key")

        async def local(*args, **kwargs):
            asked.append("local")
            return ModelResponse(text="the local answer",
                                 finish_reason="stop", model=LOCAL)

        client = self._client()
        with _Wiring(**_both_wired()), \
                mock.patch.object(client, "_call_minimax", cloud), \
                mock.patch.object(client, "_call_custom", local):
            with self.assertRaises(ProviderKeyDead) as caught:
                asyncio.run(client.call(
                    model=CLOUD,
                    messages=[{"role": "user", "content": "hello"}],
                    model_chain=[{"model_id": CLOUD_TWO}],
                ))
        self.assertEqual("dead_key", getattr(caught.exception, "verdict", ""))
        self.assertNotIn("local", asked)

    def test_an_exhausted_window_is_parked_loudly(self) -> None:
        """The account is out of quota FOR NOW: the verdict that parks
        the job travels to the agent (v2.2.145), and the local wire is
        not asked on the way out."""
        asked: list[str] = []

        class _OutOfQuota(Exception):
            status_code = 402

        async def cloud(*args, **kwargs):
            asked.append("cloud")
            raise _OutOfQuota("insufficient_balance_error: the Token Plan "
                              "usage limit has been reached")

        async def local(*args, **kwargs):
            asked.append("local")
            return ModelResponse(text="the local answer",
                                 finish_reason="stop", model=LOCAL)

        client = self._client()
        with _Wiring(**_both_wired()), \
                mock.patch.object(client, "_call_minimax", cloud), \
                mock.patch.object(client, "_call_custom", local):
            with self.assertRaises(ProviderKeyDead) as caught:
                asyncio.run(client.call(
                    model=CLOUD,
                    messages=[{"role": "user", "content": "hello"}],
                    model_chain=[{"model_id": CLOUD_TWO}],
                ))
        self.assertEqual("periodic", getattr(caught.exception, "verdict", ""))
        self.assertNotIn("local", asked)

    def test_the_operator_own_local_link_still_answers(self) -> None:
        """The exception to the rule, and the owner's own words: a Bot
        whose chain NAMES the local model keeps running locally even
        while the cloud is on."""
        asked: list[str] = []

        async def cloud(*args, **kwargs):
            asked.append("cloud")
            raise RuntimeError("the cloud is down")

        async def local(*args, **kwargs):
            asked.append("local")
            return ModelResponse(text="the local answer",
                                 finish_reason="stop", model=LOCAL)

        client = self._client()
        with _Wiring(**_both_wired()), \
                mock.patch.object(client, "_call_minimax", cloud), \
                mock.patch.object(client, "_call_custom", local):
            resp = asyncio.run(client.call(
                model=CLOUD,
                messages=[{"role": "user", "content": "hello"}],
                model_chain=[{"model_id": LOCAL}],
            ))
        self.assertEqual("the local answer", resp.text)
        self.assertEqual(["cloud", "local"], asked)

    def test_the_local_is_the_whole_chain_when_the_cloud_is_off(self) -> None:
        """The operator switched the cloud OFF: the local model answers,
        and it is asked ONCE."""
        asked: list[str] = []

        async def cloud(*args, **kwargs):
            asked.append("cloud")
            return ModelResponse(text="the cloud answer",
                                 finish_reason="stop", model=CLOUD)

        async def local(*args, **kwargs):
            asked.append("local")
            return ModelResponse(text="the local answer",
                                 finish_reason="stop", model=LOCAL)

        env = _both_wired()
        env.pop("MINIMAX_API_KEY")
        client = self._client()
        with _Wiring(**env), \
                mock.patch.object(client, "_call_minimax", cloud), \
                mock.patch.object(client, "_call_custom", local):
            resp = asyncio.run(client.call(
                model=LOCAL,
                messages=[{"role": "user", "content": "hello"}],
                model_chain=[{"model_id": CLOUD}],
            ))
        self.assertEqual("the local answer", resp.text)
        self.assertEqual(["local"], asked)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
