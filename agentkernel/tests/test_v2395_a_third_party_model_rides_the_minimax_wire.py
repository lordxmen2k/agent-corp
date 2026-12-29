"""A THIRD-PARTY MODEL RIDES THE MINIMAX WIRE.

v2.2.395. Found on the deployed product, 2026-12-29, while switching the
crew's default model.

THE DEFECT -- AN ID THE PROVIDER SERVES AND THE KERNEL CANNOT ROUTE

The kernel decides which wire serves a model id by PREFIX, and a model
that matches no prefix is OpenAI's (``provider_for_model``). The MiniMax
wire serves eleven ids and exactly ONE of them carries no ``minimax-``
prefix: the third-party ``DeepSeek-Flash`` (DeepSeek V4.1 Flash, 1214),
verified against the provider's own ``GET /v1/models``.

So naming ``DeepSeek-Flash`` in a Bot's chain did not reach the MiniMax
wire. It was classified ``openai``; in a deployment with no OpenAI key
the link was DROPPED by ``effective_chain``, nothing wired was left, and
the LOCAL wire was added as the replacement -- so the crew kept talking
to the model on the operator's own machine while the chain said
DeepSeek. A switch that looks done and measures as unchanged.

THE RULE

An id the MiniMax wire serves belongs to the MiniMax wire, whatever its
prefix. The match is EXACT: a ``deepseek-`` prefix would also route
DeepSeek's own ids (``deepseek-chat``, ``deepseek-reasoner``) to a wire
that does not serve them, and a model the provider does not serve is not
a model the customer can pick.

These tests fail on the old tree. The module exists there, so the
failure is an ASSERTION that says what is missing -- never an import
error at collection time.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from agentkernel import provider_chain
except ImportError:  # pragma: no cover - a tree without the module
    provider_chain = None

#: The id the MiniMax wire serves for DeepSeek V4.1 Flash (1214).
THIRD_PARTY = "DeepSeek-Flash"

#: DeepSeek's own ids. The MiniMax wire does not serve these, so they
#: must not be routed to it.
NOT_SERVED_HERE = "deepseek-chat"

LOCAL_MODEL = "Local-9B-Q6_K.gguf"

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


def _cloud_and_local() -> dict[str, str]:
    """MiniMax AND the local wire, both wired."""
    return {
        "MINIMAX_API_KEY": "cloud-key",
        "CUSTOM_API_KEY": "local-key",
        "CUSTOM_BASE_URL": "http://local.test/v1",
        "CUSTOM_PROBE_MODEL": LOCAL_MODEL,
    }


def _local_only() -> dict[str, str]:
    """Only the operator's own machine is wired."""
    return {
        "CUSTOM_API_KEY": "local-key",
        "CUSTOM_BASE_URL": "http://local.test/v1",
        "CUSTOM_PROBE_MODEL": LOCAL_MODEL,
    }


class _RuleCase(unittest.TestCase):
    def _rule(self):
        self.assertIsNotNone(
            provider_chain,
            "agentkernel.provider_chain does not exist: this tree has no "
            "rule for which provider serves a model id")
        return provider_chain


class TestTheProviderReader(_RuleCase):
    """Which wire an id belongs to."""

    def test_the_third_party_id_belongs_to_minimax(self) -> None:
        rule = self._rule()
        self.assertEqual(
            rule.provider_for_model(THIRD_PARTY), "minimax",
            "the MiniMax wire serves %s (GET /v1/models), so the kernel "
            "must route it to the minimax wire; an id that matches no "
            "prefix falls through to openai and the link is dropped"
            % THIRD_PARTY)

    def test_the_id_is_matched_whatever_its_case(self) -> None:
        rule = self._rule()
        self.assertEqual(rule.provider_for_model("deepseek-flash"), "minimax")
        self.assertEqual(rule.provider_for_model("DEEPSEEK-FLASH"), "minimax")

    def test_an_id_this_wire_does_not_serve_is_not_routed_to_it(self) -> None:
        """The match is EXACT, so DeepSeek's own ids stay where they were."""
        rule = self._rule()
        self.assertNotEqual(
            rule.provider_for_model(NOT_SERVED_HERE), "minimax",
            "the MiniMax wire does not serve %s; routing it there would "
            "ask a provider for a model it does not have" % NOT_SERVED_HERE)

    def test_the_checkpoint_name_is_not_an_id(self) -> None:
        """``DeepSeek-Flash-1214`` is a checkpoint name, not a served id."""
        rule = self._rule()
        self.assertNotEqual(
            rule.provider_for_model("DeepSeek-Flash-1214"), "minimax",
            "the wire serves %s, not the checkpoint name; a prefix rule "
            "would send a model nobody serves to a provider that would "
            "answer unknown model" % THIRD_PARTY)

    def test_the_minimax_prefixes_still_win(self) -> None:
        rule = self._rule()
        self.assertEqual(rule.provider_for_model("MiniMax-M3.1-Flash"), "minimax")
        self.assertEqual(rule.provider_for_model("gpt-4o"), "openai")


class TestTheChainFollowsTheWiring(_RuleCase):
    """What a role may actually talk to."""

    def test_a_wired_minimax_keeps_the_third_party_link(self) -> None:
        rule = self._rule()
        with _Wiring(**_cloud_and_local()):
            chain = rule.effective_chain(
                [{"model_id": THIRD_PARTY, "prefer": "auto"}], primary="")
        self.assertEqual(
            [str(e.get("model_id")) for e in chain], [THIRD_PARTY],
            "with MINIMAX_API_KEY in the company's environment the "
            "DeepSeek link must survive; today it is classified openai, "
            "dropped, and replaced by the local model")

    def test_the_local_wire_does_not_answer_a_wired_third_party_link(self) -> None:
        """The local wire is a REPLACEMENT, not a backstop."""
        rule = self._rule()
        with _Wiring(**_cloud_and_local()):
            chain = rule.effective_chain([{"model_id": THIRD_PARTY}], primary="")
        self.assertEqual(
            [str(e.get("model_id")) for e in chain if
             str(e.get("model_id") or "").startswith("custom:")], [],
            "the operator's own machine must not answer a job whose chain "
            "names a wired cloud model")

    def test_an_unwired_minimax_still_drops_the_link(self) -> None:
        """A disabled connection delivers no key, so the link is dropped."""
        rule = self._rule()
        with _Wiring(**_local_only()):
            chain = rule.effective_chain([{"model_id": THIRD_PARTY}], primary="")
        self.assertEqual(
            [str(e.get("model_id")) for e in chain], ["custom:" + LOCAL_MODEL],
            "with the minimax connection DISABLED the link is dropped and "
            "the local wire replaces it -- that rule is unchanged")


if __name__ == "__main__":
    unittest.main()
