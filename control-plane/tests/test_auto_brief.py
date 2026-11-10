"""THE BRIEF IS WRITTEN FROM THE CUSTOMER'S OWN FILES (v2.2.207).

The customer asked for it:

    "we need an auto-write feature, maybe as a toggle, that can write
    the brief from the actual files I send as attachments and self
    updates when more are added like if I upload information on what a
    project is and its implementation its able to guide the brief in
    that direction based on what is being asked to be built"

So the contract is:

  * the DOCUMENTS are the source of truth -- the brief is written from
    them, and the prompt says so, so the model does not answer from
    what it happens to know about similar products;
  * it SELF-UPDATES: when there is a brief already, the brief that is
    there is given to the writer together with the new documents, and
    the writer is told which one wins;
  * a PDF is READ: the files travel as bytes, and the text comes out of
    them -- with no new dependency, because the image has no PDF
    library;
  * and a failure is a SENTENCE, not a blank brief.

These tests fail on the old tree on the ASSERTION -- the module did not
exist.
"""

from __future__ import annotations

import base64
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auto_brief, connections as connections_mod, pdf_text  # noqa: E402


class _Answer:
    """A provider's answer, as a stream."""

    def __init__(self, text: str, status: int = 200):
        self._text = text
        self.status_code = status

    def json(self) -> dict:
        return {"choices": [{"message": {"content": self._text}}]}

    @property
    def text(self) -> str:
        return json.dumps({"error": self._text})


class _Stream:
    """The provider's answer, as the SSE lines it arrives in."""

    def __init__(self, answer: _Answer):
        self._answer = answer

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def status_code(self) -> int:
        return self._answer.status_code

    def iter_lines(self):
        payload = json.dumps({"choices": [{"delta": {
            "content": self._answer.json()["choices"][0]["message"]["content"]},
            "finish_reason": "stop"}]})
        yield "data: " + payload
        yield "data: [DONE]"

    def read(self) -> bytes:
        return json.dumps({"error": self._answer.text}).encode()


class _Client:
    """An httpx client that answers without a network."""

    calls: list[dict] = []
    answer: _Answer = _Answer("THE BRIEF, WRITTEN.")

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def stream(self, method, url, headers=None, json=None):  # noqa: A002
        _Client.calls.append({"url": url, "body": json})
        return _Stream(_Client.answer)


def _no_provider(monkeypatch: dict) -> None:
    """The provider, without a network."""
    import httpx

    _Client.calls = []
    _Client.answer = _Answer("THE BRIEF, WRITTEN.")

    monkeypatch["httpx.Client"] = httpx.Client
    monkeypatch["key"] = connections_mod.effective_key
    monkeypatch["conn"] = connections_mod.get_connection
    httpx.Client = _Client
    connections_mod.effective_key = lambda provider: "test-key"
    connections_mod.get_connection = lambda provider: {
        "base_url": "https://api.minimax.io/v1"}
    monkeypatch["httpx"] = httpx
    monkeypatch["calls"] = _Client.calls


class TestThePromptPutsTheDocumentsInFront(unittest.TestCase):
    """The documents are the source of truth, and they come first."""

    def test_the_documents_are_in_the_prompt(self):
        messages = auto_brief.build_prompt(
            "build the clique tier",
            [{"name": "plan.pdf", "text": "LumiGreet is a private social app."}],
            "")
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("source of truth", messages[0]["content"])
        asked = messages[1]["content"]
        self.assertIn("LumiGreet is a private social app.", asked)
        self.assertIn("build the clique tier", asked)
        self.assertIn("plan.pdf", asked)

    def test_a_brief_that_is_already_there_is_updated_not_replaced(self):
        messages = auto_brief.build_prompt(
            "add the 50-person circle",
            [{"name": "overview.pdf", "text": "Circles hold 5, 15, or 50 people."}],
            "Build a private social app with circles of 5 and 15 people.")
        asked = messages[1]["content"]
        self.assertIn("Build a private social app with circles of 5 and 15",
                      asked, "the brief that is already there was not given back")
        self.assertIn("Update it", asked)
        self.assertIn("the documents win", asked.replace("they win", "the documents win"),
                      "the writer was not told which one wins")
        self.assertIn("Circles hold 5, 15, or 50 people.", asked)

    def test_the_brief_is_never_told_to_leave_a_gap(self):
        messages = auto_brief.build_prompt("", [], "")
        self.assertIn("TODO", messages[0]["content"])
        self.assertIn("placeholder", messages[0]["content"])
        self.assertIn("never write", messages[0]["content"].lower())


class TestTheFilesAreRead(unittest.TestCase):
    """The files travel as bytes, and the text comes out of them."""

    def test_a_text_file_is_read(self):
        sources = auto_brief.read_sources([
            {"name": "notes.md", "content_base64": base64.b64encode(
                b"# Notes\nThe circle is small.").decode()}])
        self.assertEqual(len(sources), 1)
        self.assertTrue(sources[0]["readable"])
        self.assertIn("The circle is small.", sources[0]["text"])

    def test_the_prompt_is_bounded(self):
        """Two long documents are what made the model think for the whole
        answer budget and write nothing."""
        sources = auto_brief.read_sources([
            {"name": "a.txt", "content_base64": base64.b64encode(
                b"a" * 40000).decode()},
            {"name": "b.txt", "content_base64": base64.b64encode(
                b"b" * 40000).decode()},
        ])
        total = sum(len(s["text"]) for s in sources)
        self.assertLessEqual(
            total, auto_brief.MAX_TOTAL_SOURCE_CHARS + 400,
            "the prompt is not bounded: %d characters" % total)
        self.assertIn("only the first", sources[0]["text"],
                      "the cut does not say so")

    def test_a_pdf_is_read(self):
        pdf = Path.home() / ".minimax" / "v2" / "assets" / "2026" / "10" / "27"
        candidates = sorted(pdf.glob("13-38-33-3*pdf")) if pdf.is_dir() else []
        if not candidates:
            self.skipTest("the customer's documents are not on this machine")
        data = candidates[0].read_bytes()
        sources = auto_brief.read_sources([
            {"name": candidates[0].name,
             "content_base64": base64.b64encode(data).decode()}])
        self.assertTrue(sources[0]["readable"],
                        "the PDF was not read: %s" % sources[0])
        self.assertIn("LumiGreet", sources[0]["text"],
                      "the document's own words did not come out")


class TestTheBriefIsWritten(unittest.TestCase):
    """The provider is asked, and its answer is the brief."""

    def setUp(self) -> None:
        self.saved: dict = {}
        _no_provider(self.saved)

    def tearDown(self) -> None:
        import httpx
        httpx.Client = self.saved.get("httpx.Client", httpx.Client)
        connections_mod.effective_key = self.saved.get(
            "key", connections_mod.effective_key)
        connections_mod.get_connection = self.saved.get(
            "conn", connections_mod.get_connection)

    def test_the_answer_budget_leaves_room_for_the_answer(self):
        """v2.2.205. THE BUDGET.

        Measured on the live provider with the customer's own two
        LumiGreet documents:

            max_tokens=8192   finish_reason "length"  reasoning 8191
                              content 0 characters -- NO ANSWER
            max_tokens=32768  finish_reason "stop"    reasoning 6014
                              content 6087 characters -- THE BRIEF

        The model thinks for about six thousand tokens on a prompt that
        size, so a budget under eight thousand can be entirely thinking
        and no answer at all.
        """
        out = auto_brief.write_brief(
            "build it",
            [{"name": "plan.pdf", "content_base64": base64.b64encode(
                b"%PDF-1.4 not really").decode()}])
        self.assertEqual(len(self.saved["calls"]), 1, "the provider was not called")
        budget = int(self.saved["calls"][0]["body"]["max_tokens"])
        self.assertGreaterEqual(
            budget, 32768,
            "the answer budget is too small for the thinking the model does")

    def test_the_stream_is_actually_read(self):
        """v2.2.205. THE STREAM.

        The module once parsed every frame with ``json.loads`` and never
        imported ``json``, so every frame raised a NameError that a
        broad ``except Exception: continue`` swallowed, and the brief
        came back empty while the provider had written it. The answer
        below comes out of the stream, so if the frames stop being read
        this fails.
        """
        out = auto_brief.write_brief(
            "build it",
            [{"name": "plan.pdf", "content_base64": base64.b64encode(
                b"%PDF-1.4 not really").decode()}])
        self.assertEqual(out["error"], "")
        self.assertEqual(out["brief"], "THE BRIEF, WRITTEN.")
        self.assertTrue(self.saved["calls"][0]["body"].get("stream"),
                        "the call is not streamed")

    def test_the_provider_is_asked_and_the_answer_is_the_brief(self):
        out = auto_brief.write_brief(
            "build it",
            [{"name": "plan.pdf", "content_base64": base64.b64encode(
                b"%PDF-1.4 not really").decode()}])
        self.assertEqual(out["error"], "")
        self.assertEqual(out["brief"], "THE BRIEF, WRITTEN.")
        calls = self.saved["calls"]
        self.assertEqual(len(calls), 1, "the provider was not called")
        sent = calls[0]["body"]
        self.assertTrue(sent["messages"], "the provider was asked nothing")
        self.assertIn("plan.pdf", json.dumps(sent))
        self.assertTrue(sent.get("stream"),
                        "the call is not streamed: the provider's gateway "
                        "drops a request that has not answered in a minute")

    def test_a_refusal_is_a_sentence(self):
        import httpx
        _Client.answer = _Answer("the model is out of quota", status=429)
        out = auto_brief.write_brief("build it", [])
        self.assertEqual(out["brief"], "")
        self.assertIn("refused", out["error"])

    def test_no_key_is_a_sentence(self):
        connections_mod.effective_key = lambda provider: ""
        out = auto_brief.write_brief("build it", [])
        self.assertEqual(out["brief"], "")
        self.assertIn("no key", out["error"])


class TestThePdfReader(unittest.TestCase):
    """The reader, on its own."""

    def test_a_pdf_that_is_not_a_pdf_is_nothing(self):
        self.assertEqual(pdf_text.extract_text(b"hello"), "")

    def test_a_plain_text_file_is_read_as_text(self):
        self.assertEqual(pdf_text.text_of("a.md", b"hello"), "hello")


if __name__ == "__main__":
    unittest.main()
