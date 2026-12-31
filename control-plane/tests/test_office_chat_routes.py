"""THE TWO ROUTES THE OFFICE TALKS THROUGH (v2.2.396).

The module ``app.office_chat`` is tested on its own
(``test_office_chat.py``). This file pins what the ROUTES do with it:

  * ``POST /api/v2/bots/{bot_id}/chat`` answers with the Bot's OWN
    record -- its prompt, its guardrails, its chain -- and refuses an
    empty message and an unknown Bot rather than calling a provider;
  * ``POST /api/v2/asr`` takes the audio as the RAW BODY with an
    ``X-Filename`` header, because this image has no
    ``python-multipart``, and runs the transcription off the event
    loop.

Both reach their module through ``_mod()``, so on a tree without the
routes they fail on an ASSERTION rather than on an import.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agentkernel"))

from app import v2_api  # noqa: E402
from app import office_chat  # noqa: E402
from app.bot_models import Bot, get_bot_engine, get_bot_session  # noqa: E402
from fastapi import HTTPException  # noqa: E402


BOT_ID = "bot-office-chat-1"


def _mod():
    assert hasattr(v2_api, "chat_with_bot"), (
        "POST /api/v2/bots/{bot_id}/chat does not exist: there is no way to "
        "say anything to a Bot")
    assert hasattr(v2_api, "transcribe_audio"), (
        "POST /api/v2/asr does not exist: a voice message cannot be turned "
        "into text")
    return v2_api


class _FakeRequest:
    def __init__(self, body: bytes, headers: dict):
        self._body = body
        self.headers = headers

    async def body(self) -> bytes:
        return self._body


class TestTheRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        import app.bot_models as bm
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        get_bot_engine()
        with get_bot_session() as s:
            s.add(Bot(
                id=BOT_ID, owner_user_id="local", kind="worker",
                name="Writer", tagline="Long-form text, brand voice, copy.",
                sector="writing", status="starting", enabled=True,
                system_prompt="You are the Writer - a specialist in long-form.",
                model_chain=[{"model_id": "MiniMax-M3", "prefer": "auto"}],
                capabilities=["reasoning"],
                guardrails=["cite sources"],
                persona="Editorial",
            ))
            s.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        os.environ.pop("AGENT_CORP_DATA", None)
        os.environ.pop("AGENT_CORP_BOT_DB", None)
        import app.bot_models as bm
        engine = getattr(bm, "_bot_engine", None)
        if engine is not None:
            try:
                engine.dispose()
            except Exception:  # noqa: BLE001
                pass
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        cls.tmp.cleanup()

    def setUp(self) -> None:
        self.saved_chat = office_chat.chat
        self.saved_transcribe = office_chat.transcribe
        self.calls: list[dict] = []

    def tearDown(self) -> None:
        office_chat.chat = self.saved_chat
        office_chat.transcribe = self.saved_transcribe

    # ---- the conversation route ----------------------------------------

    def test_the_route_hands_the_bots_own_record_to_the_conversation(self):
        def _fake(bot, message, history=None):
            self.calls.append({"bot": bot, "message": message,
                               "history": history})
            return {"reply": "THE ANSWER", "error": "", "model": "MiniMax-M3",
                    "provider": "minimax", "attempts": []}

        office_chat.chat = _fake
        out = _mod().chat_with_bot(BOT_ID, {
            "message": "what are you good at?",
            "history": [{"role": "user", "content": "earlier"}],
        })
        self.assertEqual(out["reply"], "THE ANSWER")
        self.assertEqual(len(self.calls), 1)
        bot = self.calls[0]["bot"]
        self.assertEqual(bot["name"], "Writer")
        self.assertIn("specialist in long-form", bot["system_prompt"])
        self.assertEqual(bot["model_chain"], [{"model_id": "MiniMax-M3",
                                               "prefer": "auto"}])
        self.assertEqual(bot["guardrails"], ["cite sources"])
        self.assertEqual(self.calls[0]["message"], "what are you good at?")
        self.assertEqual(self.calls[0]["history"],
                         [{"role": "user", "content": "earlier"}])

    def test_an_empty_message_is_refused_before_any_provider_is_called(self):
        def _fake(*a, **kw):
            self.calls.append({"called": True})
            return {}

        office_chat.chat = _fake
        with self.assertRaises(HTTPException) as caught:
            _mod().chat_with_bot(BOT_ID, {"message": "   "})
        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(self.calls, [])

    def test_an_unknown_bot_is_a_404(self):
        with self.assertRaises(HTTPException) as caught:
            _mod().chat_with_bot("no-such-bot", {"message": "hello"})
        self.assertEqual(caught.exception.status_code, 404)

    def test_a_refusal_is_returned_as_a_sentence_not_raised(self):
        office_chat.chat = lambda *a, **kw: {
            "reply": "", "error": "the provider answered 429: out of quota",
            "model": "", "provider": "", "attempts": []}
        out = _mod().chat_with_bot(BOT_ID, {"message": "hello"})
        self.assertEqual(out["reply"], "")
        self.assertIn("out of quota", out["error"])

    # ---- the voice route -----------------------------------------------

    def test_the_audio_arrives_as_the_raw_body_with_its_filename(self):
        def _fake(audio, filename, content_type):
            self.calls.append({"audio": audio, "filename": filename,
                               "content_type": content_type})
            return {"text": "hello there", "error": "", "duration": 1.5}

        office_chat.transcribe = _fake
        out = asyncio.run(_mod().transcribe_audio(_FakeRequest(
            b"the audio bytes",
            {"x-filename": "voice%20message.webm",
             "content-type": "audio/webm"})))
        self.assertEqual(out["text"], "hello there")
        self.assertEqual(self.calls[0]["audio"], b"the audio bytes")
        self.assertEqual(self.calls[0]["filename"], "voice message.webm",
                         "the filename header was not decoded")
        self.assertEqual(self.calls[0]["content_type"], "audio/webm")

    def test_a_voice_message_with_no_filename_still_works(self):
        office_chat.transcribe = lambda audio, filename, content_type: {
            "text": "hi", "error": "", "duration": 0.5,
            "seen": {"filename": filename}}
        out = asyncio.run(_mod().transcribe_audio(
            _FakeRequest(b"audio", {})))
        self.assertEqual(out["seen"]["filename"], "voice.webm")


if __name__ == "__main__":
    unittest.main()
