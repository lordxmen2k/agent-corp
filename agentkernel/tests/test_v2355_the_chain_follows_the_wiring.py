"""THE CHAIN FOLLOWS THE WIRING.

v2.2.355. Found while studying the key path on the deployed v2.2.354
build, 2026-11-29: the operator's local model was wired, enabled, and
unreachable.

THE DEFECT -- THREE FACTS, ONE MISSING LINK

1. The product has a SWITCH. A connection is enabled or disabled, and
   the control plane delivers the key and the endpoint of an ENABLED
   connection to the company -- and nothing at all for a DISABLED one.

2. The kernel has a CHAIN. A model client call walks the preferred
   model first and then the chain, and a link that fails moves the
   chain on.

3. Between them there was NOTHING. The chain was whatever the operator
   had typed into a Bot's chain, and it never heard which connections
   were enabled. So:

   * a DISABLED provider stayed in the chain and was asked anyway, and
   * the LOCAL wire was in no chain at all -- so "the cloud failed, so
     use the local model" was not a property of the product. It was a
     thing an operator could get by hand-editing every Bot's chain.

THE RULE

THE ENVIRONMENT IS THE WIRING. A provider is wired in a company
exactly when its key is in that company's environment, because that is
what the control plane delivers for an enabled connection and withholds
for a disabled one.

So the chain a role may use is decided by the environment:

  * a link whose provider is not wired is DROPPED;
  * the links that survive keep the operator's order, so the cloud
    stays FIRST;
  * the local wire is a REPLACEMENT, not a fallback (v2.2.356): it is
    added only when the chain has no wired provider left.

Those are the three settings an operator can make, and they are three
answers of one rule.

v2.2.356 CHANGED THE THIRD CLAUSE. The local wire used to be the LAST
link of every chain, so it was always the thing that answered when the
cloud did not -- a 9B model on the operator's own machine answering the
company's work, silently, under a job that was billed as a cloud job.
The owner's rule: *"the local will be only if MiniMax is explicitly
disabled"*. So the two checks that said "the local answers" now say
"the OPERATOR'S OWN local link answers", because that is the one case
where the local wire is still in the chain: a Bot the operator put
the local model on.

These tests fail on the old tree. The module the rule lives in did
not exist there, so the failure has to be an ASSERTION -- a test that
says what is missing -- and not an import error at collection time.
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

from agentkernel.model_client import ModelResponse, RealModelClient  # noqa: E402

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


class _RuleCase(unittest.TestCase):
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


class TestTheProviderReader(_RuleCase):
    """ONE reader of which provider serves a model id."""

    def test_a_custom_model_belongs_to_the_local_wire(self) -> None:
        rule = self._rule()
        self.assertEqual("custom", rule.provider_for_model(LOCAL))
        self.assertEqual("custom", rule.provider_for_model("custom:anything"))

    def test_a_minimax_model_belongs_to_the_cloud(self) -> None:
        rule = self._rule()
        self.assertEqual("minimax", rule.provider_for_model(CLOUD))
        self.assertEqual("minimax", rule.provider_for_model(CLOUD_TWO))

    def test_the_model_client_reads_the_same_table(self) -> None:
        """The client and the composer must not disagree about which
        provider serves a model."""
        self._rule()
        client = RealModelClient()
        self.assertEqual("custom", client._classify(LOCAL))
        self.assertEqual("minimax", client._classify(CLOUD))
        self.assertEqual("openai", client._classify("gpt-4o"))


class TestTheChainFollowsTheWiring(_RuleCase):
    """The three settings an operator can make."""

    def test_both_enabled_the_cloud_links_are_the_whole_chain(self) -> None:
        """v2.2.356. The local wire is a REPLACEMENT, not a fallback:
        while the cloud is wired it is not added to the chain at all,
        so a cloud failure is the operator's to hear about."""
        rule = self._rule()
        chain = rule.effective_chain(
            [{"model_id": CLOUD}, {"model_id": CLOUD_TWO}], _both_wired())
        ids = [entry["model_id"] for entry in chain]
        self.assertEqual([CLOUD, CLOUD_TWO], ids)

    def test_only_local_the_cloud_links_are_gone(self) -> None:
        """The operator switched the cloud off. The local model is the
        only link left, and it is what the role talks to."""
        rule = self._rule()
        env = _both_wired()
        env.pop("MINIMAX_API_KEY")
        chain = rule.effective_chain(
            [{"model_id": CLOUD}, {"model_id": CLOUD_TWO}], env)
        ids = [entry["model_id"] for entry in chain]
        self.assertEqual([LOCAL], ids)

    def test_only_cloud_there_is_no_local_link(self) -> None:
        """The operator switched the local wire off. There is nothing to
        fall back to, so the chain is the cloud's."""
        rule = self._rule()
        env = _both_wired()
        env.pop("CUSTOM_API_KEY")
        env.pop("CUSTOM_BASE_URL")
        chain = rule.effective_chain(
            [{"model_id": CLOUD}, {"model_id": CLOUD_TWO}], env)
        ids = [entry["model_id"] for entry in chain]
        self.assertEqual([CLOUD, CLOUD_TWO], ids)

    def test_a_link_with_no_key_is_dropped(self) -> None:
        """There is no key for it, so the call could only come back
        'missing key' -- and the company would spend a turn learning
        what the operator already said."""
        rule = self._rule()
        env = _both_wired()
        env.pop("MINIMAX_API_KEY")
        chain = rule.effective_chain([{"model_id": CLOUD}], env)
        self.assertEqual([], [e for e in chain
                              if e["model_id"] == CLOUD])

    def test_the_local_link_is_not_added_twice(self) -> None:
        """A chain that already names the local wire keeps the
        operator's own link for it."""
        rule = self._rule()
        chain = rule.effective_chain(
            [{"model_id": CLOUD}, {"model_id": LOCAL}], _both_wired())
        ids = [entry["model_id"] for entry in chain]
        self.assertEqual([CLOUD, LOCAL], ids)

    def test_a_local_key_without_an_endpoint_is_not_a_wire(self) -> None:
        """An OpenAI-compatible server has no default address. A key
        without one is half a wire."""
        rule = self._rule()
        env = _both_wired()
        env.pop("CUSTOM_BASE_URL")
        chain = rule.effective_chain([{"model_id": CLOUD}], env)
        ids = [entry["model_id"] for entry in chain]
        self.assertEqual([CLOUD], ids)

    def test_an_unnamed_local_model_is_not_asked_for(self) -> None:
        """The kernel never guesses the model the operator's own server
        has loaded."""
        rule = self._rule()
        env = _both_wired()
        env.pop("CUSTOM_PROBE_MODEL")
        chain = rule.effective_chain([{"model_id": CLOUD}], env)
        ids = [entry["model_id"] for entry in chain]
        self.assertEqual([CLOUD], ids)


class TestTheChainIsWalked(_RuleCase):
    """The end of the rule: the cloud does not answer, the local does."""

    def _client(self) -> RealModelClient:
        return RealModelClient()

    def test_an_explicit_local_link_answers_when_the_cloud_does_not(self) -> None:
        """THE OPERATOR'S OWN LINK.

        v2.2.356. The local wire is no longer the automatic fallback,
        but a chain that NAMES it keeps it: a Bot the operator put the
        local model on keeps running on it, even while the cloud is on.
        """
        self._rule()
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

    def test_the_cloud_is_asked_first(self) -> None:
        """The local wire is the LAST resort, not the first."""
        self._rule()
        asked: list[str] = []

        async def cloud(*args, **kwargs):
            asked.append("cloud")
            return ModelResponse(text="the cloud answer",
                                 finish_reason="stop", model=CLOUD)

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
        self.assertEqual("the cloud answer", resp.text)
        self.assertEqual(["cloud"], asked)

    def test_only_the_local_wire_is_called_when_the_cloud_is_off(self) -> None:
        """The operator switched the cloud off: the cloud is not asked
        at all, and the local model answers.

        The company names the local model as the PREFERRED one when the
        cloud is off (that is the company test), so the link that is
        dropped here is the cloud's place in the chain.
        """
        self._rule()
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
                model_chain=[{"model_id": CLOUD}, {"model_id": LOCAL}],
            ))
        self.assertEqual("the local answer", resp.text)
        self.assertEqual(["local"], asked)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
