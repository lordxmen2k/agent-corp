"""THE OFFICE CAN TALK, AND IT CAN LISTEN.

The operator asked for it in their own words (2026-12-30):

    "once one shows up I can type a message or send him a voice message
    (which is converted to text) for them to understand what I am trying
    to accomplish or bounce ideas for a project."

These tests pin the contract that makes that work:

  * the Bot answers as ITSELF -- its own system prompt, its own chain;
  * a link the provider does not serve is walked past, not given up on;
  * a refusal is a SENTENCE that carries the provider's own words and
    never the key;
  * the streamed answer is assembled, and the model's reasoning never
    leaks into it;
  * speech-to-text asks for ``asr-1.0`` -- the model the provider
    serves -- and not the ``speech-2.8-asr`` the catalog used to name.

Every test reaches the module through ``_mod()``, so on a tree without
``app.office_chat`` they fail on an ASSERTION rather than on an import.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# The kernel is installed in the image; on a host checkout it is a
# directory next to the control plane.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agentkernel"))

try:
    from app import office_chat
except Exception:  # noqa: BLE001 - the old tree has no such module
    office_chat = None

from app import connections as connections_mod  # noqa: E402


def _mod():
    assert office_chat is not None, (
        "app.office_chat does not exist: the office cannot talk to a Bot "
        "and cannot transcribe the operator's voice")
    return office_chat


BOT = {
    "id": "02b58e3f167e",
    "name": "Writer",
    "tagline": "Long-form text, brand voice, copy.",
    "persona": "Editorial - drafts, edits, ships",
    "sector": "writing",
    "kind": "worker",
    "enabled": True,
    "system_prompt": "You are the Writer - a specialist in long-form content.",
    "guardrails": ["no hallucinated statistics or quotes - cite sources"],
    "model_chain": [
        {"model_id": "DeepSeek-Flash", "prefer": "auto"},
        {"model_id": "MiniMax-M3", "prefer": "auto"},
        {"model_id": "MiniMax-M3-priority", "prefer": "auto"},
        {"model_id": "MiniMax-M2.7", "prefer": "auto"},
    ],
}


# ---- a provider, without a network -------------------------------------

class _Stream:
    def __init__(self, status: int = 200, frames: list[str] | None = None,
                 refusal: str = ""):
        self.status_code = status
        self._frames = frames or []
        self._refusal = refusal

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_lines(self):
        for frame in self._frames:
            yield frame

    def read(self) -> bytes:
        return json.dumps({"error": self._refusal}).encode()


class _Response:
    def __init__(self, status: int = 200, payload: dict | None = None,
                 refusal: str = ""):
        self.status_code = status
        self._payload = payload or {}
        self._refusal = refusal

    def json(self) -> dict:
        return self._payload

    def read(self) -> bytes:
        return json.dumps({"error": self._refusal}).encode()

    @property
    def text(self) -> str:
        return json.dumps({"error": self._refusal})


def _frame(delta: dict, finish: str = "") -> str:
    choice = {"delta": delta}
    if finish:
        choice["finish_reason"] = finish
    return "data: " + json.dumps({"choices": [choice]})


class _Client:
    """An httpx client that answers without a network."""

    calls: list[dict] = []
    streams: dict[str, _Stream] = {}
    default_stream: _Stream = _Stream(frames=[_frame({"content": "THE ANSWER"},
                                                      "stop")])
    post_response: _Response = _Response(200, {"text": "hello there",
                                               "duration": 1.5})

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def stream(self, method, url, headers=None, json=None):  # noqa: A002
        _Client.calls.append({"kind": "stream", "url": url, "headers": headers,
                              "body": json})
        model = (json or {}).get("model", "")
        return _Client.streams.get(model, _Client.default_stream)

    def post(self, url, headers=None, data=None, files=None):
        _Client.calls.append({"kind": "post", "url": url, "headers": headers,
                              "data": data, "files": files})
        return _Client.post_response


class _Wiring:
    """The connections, without a database."""

    def __init__(self, test: unittest.TestCase, key: str = "test-key",
                 base: str = "https://api.minimax.io/v1",
                 env: dict | None = None):
        self.test = test
        self.key = key
        self.base = base
        self.env = env if env is not None else {
            "MINIMAX_API_KEY": key, "MINIMAX_BASE_URL": base}

    def __enter__(self):
        self.saved = {
            "spawn": connections_mod.spawn_env,
            "conn": connections_mod.get_connection,
            "key": connections_mod.effective_key,
            "validate": connections_mod.validate_provider,
        }
        connections_mod.spawn_env = lambda: dict(self.env)
        connections_mod.get_connection = lambda name: {"base_url": self.base}
        connections_mod.effective_key = lambda name: self.key
        connections_mod.validate_provider = lambda name: str(name)
        _Client.calls = []
        _Client.streams = {}
        _Client.default_stream = _Stream(
            frames=[_frame({"content": "THE ANSWER"}, "stop")])
        _Client.post_response = _Response(200, {"text": "hello there",
                                                "duration": 1.5})
        import httpx
        self.httpx = httpx
        self.saved_client = httpx.Client
        httpx.Client = _Client
        return self

    def __exit__(self, *exc):
        connections_mod.spawn_env = self.saved["spawn"]
        connections_mod.get_connection = self.saved["conn"]
        connections_mod.effective_key = self.saved["key"]
        connections_mod.validate_provider = self.saved["validate"]
        self.httpx.Client = self.saved_client
        return False


# ---- the prompt --------------------------------------------------------

class TestTheBotAnswersAsItself(unittest.TestCase):

    def test_the_bots_own_prompt_comes_first_and_is_not_rewritten(self):
        prompt = _mod().build_system_prompt(BOT)
        self.assertTrue(
            prompt.startswith(BOT["system_prompt"]),
            "the Bot's own prompt is not the head of the system prompt")

    def test_the_guardrails_are_carried(self):
        prompt = _mod().build_system_prompt(BOT)
        self.assertIn("cite sources", prompt)

    def test_a_guardrail_sent_as_a_string_is_one_guardrail_not_a_row_of_letters(self):
        # The live payload sends ``guardrails`` as a STRING on one of the
        # twelve Bots ("Never fabricate a claim."). Iterating a string
        # yields its characters, so this Bot would have been told to obey
        # "N", "e", "v", "e", "r" -- and the real guardrail would have
        # been dropped.
        bot = {**BOT, "guardrails": "Never fabricate a claim."}
        prompt = _mod().build_system_prompt(bot)
        self.assertIn("- Never fabricate a claim.", prompt,
                      "a guardrail sent as a string was not carried as one")
        self.assertNotIn("- N\n", prompt,
                         "the guardrail was split into its letters")

    def test_a_multi_line_guardrail_string_is_one_guardrail_per_line(self):
        bot = {**BOT, "guardrails": "Never fabricate a claim.\nCite every source."}
        prompt = _mod().build_system_prompt(bot)
        self.assertIn("- Never fabricate a claim.", prompt)
        self.assertIn("- Cite every source.", prompt)

    def test_a_guardrail_that_is_neither_a_list_nor_a_string_is_not_invented(self):
        # Anything else is not a guardrail. Reading a mapping's keys as
        # guardrails would be inventing rules nobody wrote.
        prompt = _mod().build_system_prompt({**BOT, "guardrails": {"a": 1}})
        self.assertNotIn("Always:", prompt,
                         "a guardrail block was built out of something that is not one")

    def test_the_framing_says_this_is_a_conversation_not_a_job(self):
        prompt = _mod().build_system_prompt(BOT)
        self.assertIn("CONVERSATION", prompt)
        self.assertIn("run nothing", prompt)

    def test_a_bot_with_no_prompt_is_not_given_an_invented_persona(self):
        bare = {"name": "Local Model Studio (local 27B)",
                "tagline": "Runs on the operator's own machine.",
                "sector": "local", "system_prompt": "", "guardrails": []}
        prompt = _mod().build_system_prompt(bare)
        self.assertIn("Local Model Studio", prompt)
        self.assertIn("Runs on the operator's own machine.", prompt)
        self.assertNotIn("You produce:", prompt,
                         "an identity was invented for a Bot that has none")

    def test_the_messages_are_system_history_then_the_message(self):
        messages = _mod().build_messages(
            BOT,
            [{"role": "user", "content": "first"},
             {"role": "assistant", "content": "second"}],
            "third")
        self.assertEqual([m["role"] for m in messages],
                         ["system", "user", "assistant", "user"])
        self.assertEqual(messages[-1]["content"], "third")


class TestTheHistoryIsBounded(unittest.TestCase):

    def test_only_real_turns_survive(self):
        turns = _mod().clean_history([
            {"role": "system", "content": "a second system prompt"},
            {"role": "user", "content": "hello"},
            {"role": "tool", "content": "a tool result"},
            {"role": "assistant", "content": "hi"},
            {"role": "user", "content": "   "},
            "not a turn",
        ])
        self.assertEqual(turns, [{"role": "user", "content": "hello"},
                                 {"role": "assistant", "content": "hi"}])

    def test_the_newest_turns_are_kept(self):
        history = [{"role": "user", "content": f"turn {i}"} for i in range(60)]
        turns = _mod().clean_history(history)
        self.assertEqual(len(turns), _mod().MAX_HISTORY_TURNS)
        self.assertEqual(turns[-1]["content"], "turn 59")

    def test_garbage_history_is_empty_not_an_error(self):
        self.assertEqual(_mod().clean_history(None), [])
        self.assertEqual(_mod().clean_history("a string"), [])
        self.assertEqual(_mod().clean_history({"role": "user"}), [])

    def test_a_message_is_capped(self):
        messages = _mod().build_messages(BOT, [], "x" * 100000)
        self.assertLessEqual(len(messages[-1]["content"]),
                             _mod().MAX_MESSAGE_CHARS)


# ---- the wire ----------------------------------------------------------

class TestTheWire(unittest.TestCase):

    def test_the_priority_decoration_is_not_sent_as_a_model(self):
        wire, priority = _mod().wire_model("MiniMax-M3-priority")
        self.assertEqual(wire, "MiniMax-M3")
        self.assertTrue(priority)

    def test_a_plain_model_is_untouched(self):
        self.assertEqual(_mod().wire_model("MiniMax-M3"), ("MiniMax-M3", False))

    def test_the_body_carries_the_model_the_provider_serves(self):
        body = _mod().request_body("MiniMax-M3-priority", [])
        self.assertEqual(body["model"], "MiniMax-M3")
        self.assertEqual(body["service_tier"], "priority")

    def test_the_answer_budget_is_the_measured_one(self):
        body = _mod().request_body("MiniMax-M3", [])
        self.assertGreaterEqual(
            body["max_tokens"], 32768,
            "the budget is too small: the thinking comes out of the same "
            "budget as the answer, and at 8192 the answer was empty")

    def test_the_call_is_streamed(self):
        body = _mod().request_body("MiniMax-M3", [])
        self.assertTrue(body.get("stream"),
                        "the gateway drops a request that has produced "
                        "nothing for about a minute")

    def test_thinking_is_sent_only_to_the_models_that_take_it(self):
        self.assertIn("thinking", _mod().request_body("MiniMax-M3.1-Flash", []))
        self.assertNotIn("thinking", _mod().request_body("MiniMax-M2.7", []),
                         "a model that does not reason is refused with a 400 "
                         "when it is sent a thinking block")


class TestTheStreamIsAssembled(unittest.TestCase):

    def test_the_deltas_are_joined(self):
        got = _mod().read_stream([
            _frame({"content": "Hello "}),
            _frame({"content": "there"}),
            _frame({}, "stop"),
            "data: [DONE]",
        ])
        self.assertEqual(got["text"], "Hello there")
        self.assertEqual(got["finish_reason"], "stop")

    def test_the_reasoning_never_leaks_into_the_answer(self):
        got = _mod().read_stream([
            _frame({"reasoning_content": "I should think about this"}),
            _frame({"content": "the answer"}),
        ])
        self.assertEqual(got["text"], "the answer")
        self.assertNotIn("think", got["text"])

    def test_an_unreadable_frame_is_counted_not_swallowed(self):
        got = _mod().read_stream([
            "data: {not json",
            _frame({"content": "still here"}),
        ])
        self.assertEqual(got["text"], "still here")
        self.assertEqual(got["unreadable_frames"], 1)

    def test_the_stream_stops_at_done(self):
        got = _mod().read_stream([
            _frame({"content": "a"}),
            "data: [DONE]",
            _frame({"content": "never read"}),
        ])
        self.assertEqual(got["text"], "a")

    def test_a_non_streamed_answer_is_read_too(self):
        self.assertEqual(
            _mod().read_answer({"choices": [{"message": {"content": "hi"}}]}),
            "hi")


# ---- the conversation --------------------------------------------------

class TestTheConversation(unittest.TestCase):

    def test_the_bot_answers(self):
        with _Wiring(self):
            out = _mod().chat(BOT, "what are you good at?")
        self.assertEqual(out["error"], "")
        self.assertEqual(out["reply"], "THE ANSWER")
        self.assertEqual(out["provider"], "minimax")

    def test_the_bots_own_prompt_and_chain_are_what_is_sent(self):
        with _Wiring(self):
            _mod().chat(BOT, "hello")
            sent = _Client.calls[0]
        self.assertIn("specialist in long-form content",
                      sent["body"]["messages"][0]["content"])
        self.assertEqual(sent["url"], "https://api.minimax.io/v1/chat/completions")

    def test_the_key_goes_in_the_header_and_nowhere_else(self):
        with _Wiring(self, key="sk-secret-value"):
            _mod().chat(BOT, "hello")
            sent = _Client.calls[0]
        self.assertEqual(sent["headers"]["Authorization"], "Bearer sk-secret-value")
        self.assertNotIn("sk-secret-value", json.dumps(sent["body"]))

    def test_a_link_the_provider_refuses_is_walked_past(self):
        with _Wiring(self) as wiring:
            _Client.streams["DeepSeek-Flash"] = _Stream(
                400, refusal="unknown model 'deepseek-flash' (2013)")
            out = _mod().chat(BOT, "hello")
        self.assertEqual(out["reply"], "THE ANSWER",
                         "the conversation gave up on the first refusal")
        self.assertEqual(out["model"], "MiniMax-M3")
        self.assertEqual(len(out["attempts"]), 1)
        self.assertIn("unknown model", out["attempts"][0]["error"])

    def test_a_refusal_on_every_link_is_a_sentence_with_the_providers_words(self):
        with _Wiring(self, key="sk-secret-value"):
            _Client.default_stream = _Stream(429, refusal="out of quota")
            out = _mod().chat(BOT, "hello")
        self.assertEqual(out["reply"], "")
        self.assertIn("out of quota", out["error"])
        self.assertNotIn("sk-secret-value", out["error"],
                         "the key leaked into the error the operator sees")

    def test_a_model_that_thinks_out_its_whole_budget_is_named_as_such(self):
        with _Wiring(self):
            _Client.default_stream = _Stream(frames=[_frame({}, "length")])
            out = _mod().chat(BOT, "hello")
        self.assertEqual(out["reply"], "")
        self.assertIn("budget", out["error"])

    def test_no_wired_link_is_a_sentence(self):
        with _Wiring(self, env={}):
            out = _mod().chat(BOT, "hello")
        self.assertEqual(out["reply"], "")
        self.assertIn("no model in this agent's chain is wired here", out["error"])
        self.assertEqual(_Client.calls, [], "a provider was called anyway")

    def test_a_switched_off_bot_is_not_called(self):
        with _Wiring(self):
            out = _mod().chat({**BOT, "enabled": False}, "hello")
        self.assertIn("switched off", out["error"])
        self.assertEqual(_Client.calls, [])

    def test_an_empty_message_is_not_a_call(self):
        with _Wiring(self):
            out = _mod().chat(BOT, "   ")
        self.assertIn("nothing to say", out["error"])
        self.assertEqual(_Client.calls, [])


# ---- the voice ---------------------------------------------------------

class TestTheVoice(unittest.TestCase):

    def test_the_model_asked_for_is_the_one_the_provider_serves(self):
        with _Wiring(self):
            out = _mod().transcribe(b"audio bytes", "voice.webm")
            sent = _Client.calls[0]
        self.assertEqual(sent["data"]["model"], "asr-1.0")
        self.assertNotEqual(sent["data"]["model"], "speech-2.8-asr",
                            "the catalog's id is not a model the provider "
                            "serves; the speech-2.8 family is text-to-speech")
        self.assertEqual(out["text"], "hello there")
        self.assertEqual(out["error"], "")

    def test_the_audio_goes_to_the_speech_to_text_endpoint(self):
        with _Wiring(self):
            _mod().transcribe(b"audio bytes", "voice.webm")
            sent = _Client.calls[0]
        self.assertEqual(sent["url"], "https://api.minimax.io/v1/speech_to_text")
        self.assertEqual(sent["files"]["file"][1], b"audio bytes")

    def test_the_key_is_a_header_and_not_in_the_body(self):
        with _Wiring(self, key="sk-secret-value"):
            _mod().transcribe(b"audio", "voice.webm")
            sent = _Client.calls[0]
        self.assertEqual(sent["headers"]["Authorization"], "Bearer sk-secret-value")
        self.assertNotIn("sk-secret-value", json.dumps(sent["data"]))

    def test_no_audio_is_a_sentence(self):
        with _Wiring(self):
            out = _mod().transcribe(b"", "voice.webm")
        self.assertIn("no audio", out["error"])
        self.assertEqual(_Client.calls, [])

    def test_an_oversized_recording_is_refused_before_the_upload(self):
        with _Wiring(self):
            out = _mod().transcribe(b"x" * (_mod().ASR_MAX_BYTES + 1), "big.wav")
        self.assertIn("at most", out["error"])
        self.assertEqual(_Client.calls, [], "the oversized audio was uploaded")

    def test_a_provider_refusal_is_a_sentence(self):
        with _Wiring(self, key="sk-secret-value"):
            _Client.post_response = _Response(401, refusal="invalid api key")
            out = _mod().transcribe(b"audio", "voice.webm")
        self.assertIn("401", out["error"])
        self.assertNotIn("sk-secret-value", out["error"])

    def test_no_key_is_a_sentence(self):
        with _Wiring(self, key=""):
            out = _mod().transcribe(b"audio", "voice.webm")
        self.assertIn("no key", out["error"])
        self.assertEqual(_Client.calls, [])

    def test_a_recording_with_no_speech_is_a_sentence(self):
        with _Wiring(self):
            _Client.post_response = _Response(200, {"text": "", "duration": 2.0})
            out = _mod().transcribe(b"audio", "voice.webm")
        self.assertEqual(out["text"], "")
        self.assertIn("nothing", out["error"])


# ---- the catalog's wrong id --------------------------------------------

class TestTheCatalogNamesAModelTheProviderServes(unittest.TestCase):

    def test_the_asr_entry_is_not_a_text_to_speech_id(self):
        from app import catalog
        asr = [m for m in catalog.CATALOG
               if str(m.get("capability")) == "asr"]
        self.assertTrue(asr, "the catalog lists no speech-to-text model at all")
        for entry in asr:
            self.assertNotIn(
                "speech-2.8", str(entry.get("model_id")),
                "speech-2.8 is the text-to-speech family; it is not an ASR "
                "model id")
            self.assertEqual(entry.get("model_id"), "asr-1.0")


if __name__ == "__main__":
    unittest.main()
