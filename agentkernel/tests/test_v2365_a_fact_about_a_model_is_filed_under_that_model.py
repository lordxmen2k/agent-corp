"""v2.2.365 -- A FACT ABOUT A MODEL IS FILED UNDER THAT MODEL.

The operator runs TWO local servers, and both of them are the same
provider (``custom``):

  * llama.cpp on :8080 -- Qwen3-32B-IQ3_XS, an 8,192-token window
  * LM Studio on :1234 -- ornith-1.5-9b, a 4,096-token window

The kernel LEARNS the window a provider names for itself: the server
counts the tokens of a request that did not fit and says so. That fact
was filed under the PROVIDER -- so the 9B's 4,096-token window was
applied to the 32B the moment the operator plugged the 32B in.

Measured on the operator's own servers (2026-11-30), the SAME request,
the same provider, two models:

  custom:ornith-1.5-9b        3,797 prompt tokens, room 299,
                               286 of them reasoning, NO plan
  custom:Qwen_Qwen3-32B-IQ3_XS 4,401 prompt tokens, room 3,791,
                               a COMPLETE six-piece plan

A window is a fact about the MODEL that was running when the server
said it. The same goes for the reasoning cost: how much a model thinks
belongs to that model, not to the provider it is served by.

These tests fail on the old tree on the ASSERTION and not on an import.
"""

import unittest

from agentkernel import context_budget

#: The two models the operator runs, on the SAME provider.
LOCAL_9B = "custom:ornith-1.5-9b"
LOCAL_32B = "custom:Qwen_Qwen3-32B-IQ3_XS"

#: The windows each of them was measured behind.
WINDOW_9B = 4096
WINDOW_32B = 8192


def _remember_window(model: str, window: int, chars: int = 17073,
                     tokens: int = 4410) -> None:
    remember = getattr(context_budget, "remember_provider_window", None)
    if remember is None:
        return
    try:
        remember(model, window, chars, tokens)
    except Exception:  # noqa: BLE001
        pass


def _forget_window(model: str = "") -> None:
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


def _remember_reasoning(model: str, tokens: int) -> None:
    remember = getattr(context_budget, "remember_provider_reasoning", None)
    if remember is None:
        return
    try:
        remember(model, tokens)
    except Exception:  # noqa: BLE001
        pass


def _forget_reasoning(model: str = "") -> None:
    forget = getattr(context_budget, "forget_provider_reasoning", None)
    if forget is None:
        return
    try:
        forget(model)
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


class TestAFactAboutAModelIsFiledUnderThatModel(unittest.TestCase):
    """The window and the reasoning cost belong to the MODEL."""

    def setUp(self) -> None:
        _forget_window()
        _forget_reasoning()

    def tearDown(self) -> None:
        _forget_window()
        _forget_reasoning()

    # -- the window ------------------------------------------------------

    def test_the_window_one_model_learned_is_not_another_models(self):
        """THE FIX: the 9B's 4,096 does not become the 32B's window."""
        _remember_window(LOCAL_9B, WINDOW_9B)
        _remember_window(LOCAL_32B, WINDOW_32B)
        self.assertEqual(
            _window_of(LOCAL_9B), WINDOW_9B,
            "the 9B's own window was not kept: %d" % _window_of(LOCAL_9B))
        self.assertEqual(
            _window_of(LOCAL_32B), WINDOW_32B,
            "the 32B was given the 9B's %d-token window: the provider's "
            "window is a fact about the MODEL that was running when it "
            "said so, and the two models here share one provider"
            % _window_of(LOCAL_32B))

    def test_a_model_that_never_spoke_keeps_the_operator_setting(self):
        """A model the provider has NOT refused has no learned window."""
        import os

        old = os.environ.get("CUSTOM_CONTEXT_TOKENS")
        os.environ["CUSTOM_CONTEXT_TOKENS"] = str(WINDOW_32B)
        try:
            _remember_window(LOCAL_9B, WINDOW_9B)
            self.assertEqual(
                _window_of(LOCAL_32B), WINDOW_32B,
                "the operator's setting was not honoured for a model the "
                "provider has not spoken about: %d" % _window_of(LOCAL_32B))
        finally:
            if old is None:
                os.environ.pop("CUSTOM_CONTEXT_TOKENS", None)
            else:
                os.environ["CUSTOM_CONTEXT_TOKENS"] = old

    def test_forgetting_one_model_leaves_the_other(self):
        """The forgetter forgets the MODEL it was given."""
        _remember_window(LOCAL_9B, WINDOW_9B)
        _remember_window(LOCAL_32B, WINDOW_32B)
        _forget_window(LOCAL_9B)
        self.assertEqual(
            _window_of(LOCAL_32B), WINDOW_32B,
            "forgetting the 9B took the 32B's window with it: %d"
            % _window_of(LOCAL_32B))

    # -- the reasoning cost ---------------------------------------------

    def test_the_reasoning_cost_is_the_models_own(self):
        """THE FIX: how much a model thinks is that model's own fact."""
        _remember_reasoning(LOCAL_9B, 286)
        self.assertEqual(
            _reasoning_of(LOCAL_9B), 286,
            "the 9B's reasoning cost was not kept: %d"
            % _reasoning_of(LOCAL_9B))
        self.assertEqual(
            _reasoning_of(LOCAL_32B), 0,
            "the 32B was told the 9B thinks for 286 tokens: the reasoning "
            "belongs to the model, and both of these run on one provider")

    def test_forgetting_one_models_reasoning_leaves_the_other(self):
        _remember_reasoning(LOCAL_9B, 286)
        _remember_reasoning(LOCAL_32B, 512)
        _forget_reasoning(LOCAL_9B)
        self.assertEqual(
            _reasoning_of(LOCAL_32B), 512,
            "forgetting the 9B's reasoning took the 32B's with it: %d"
            % _reasoning_of(LOCAL_32B))

    # -- the fact is still a fact ---------------------------------------

    def test_the_smaller_window_still_wins_for_that_model(self):
        """The v2.2.359 rule is unchanged: the SMALLER of the two wins."""
        _remember_window(LOCAL_9B, WINDOW_9B)
        _remember_window(LOCAL_9B, 2048)
        self.assertEqual(
            _window_of(LOCAL_9B), 2048,
            "the kernel kept the larger window for the same model: %d"
            % _window_of(LOCAL_9B))


if __name__ == "__main__":
    unittest.main()
