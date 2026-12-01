"""THE ANSWER MUST CARRY THE VALUE THE CUSTOMER NAMED (v2.2.386).

Found LIVE, 2026-12-01, on the operator's own Northwind Labs job
(``48f3ba8f``), round 3, measured on the deployed v2.2.384 build.

THE DEFECT
----------

v2.2.384 made the kernel CALL the endpoint the customer named, and the
answer it looked for was "does the body carry a NUMBER?". That is the
wrong question. A body can carry a number and still not carry the
thing the customer asked for:

    {"symbol": "AAPL", "price": null, "previousClose": 351.1}

This answers **200**. It carries a number. And the price -- the thing
the customer wrote down -- is **null**. The harness accepted it.

The customer's own words were precise: *"GET /api/quote/AAPL must
answer 200 with a real price"*. The harness read "200" and "a number"
and threw away "a real price".

THE RULE
--------

**The answer must carry the value the customer named, and it must not
be null.**

* ``endpoint.the_values_the_customer_named(text)`` -- WHAT must the
  answer carry? The customer's own words. The reader is narrow: only
  "with a/an/the <value>" counts, a quoted literal is masked first (so
  "answers 422 with \"no valid quote\"" does not name a value), and a
  word that is not a value ("json", "body", "error") never counts.
* ``endpoint.the_endpoint_answers(..., values=...)`` -- IS it there?
  A key whose name carries the named value ("price",
  "regularMarketPrice") must hold a number. A key that is NOT there
  means the deliverable calls the value something else, and the
  answer still stands on the number it does carry.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import endpoint as endpoint_contract  # noqa: E402

#: The customer's own words, from the live change request.
CUSTOMER_TEXT = (
    "data/fetcher.py is still wrong. GET /api/quote/AAPL must answer 200 "
    "with a real price, and right now it answers 422 with \"no valid "
    "quote\".\n\n"
    "Yahoo puts the price where the chart endpoint puts it: the response "
    "is {\"chart\": {\"result\": [{\"meta\": {\"regularMarketPrice\": ...}}]}}. "
    "The price is at chart.result[0].meta.regularMarketPrice. Do not look "
    "for \"quoteResponse\" anywhere in the data layer, and do not look for "
    "\"quoteSummary\" either."
)

#: A raw-ASGI application. The kernel's reader must not depend on FastAPI
#: or starlette being installed: it speaks raw ASGI.
_APP = '''\
import json


class _Route:
    def __init__(self, path):
        self.path = path


class App:
    def __init__(self):
        self.routes = [_Route("/api/quote/{symbol}")]

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        body = json.dumps(%s).encode()
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": body})


app = App()
'''

#: THE LIVE SHAPE. The price is null and the previous close is a number:
#: a body that carries a number and does NOT carry the value.
#:
#: These are PYTHON literals: they are written into the deliverable's own
#: source, and the app turns them back into JSON.
BODY_WITH_A_NULL_PRICE = (
    '{"symbol": "AAPL", "price": None, "previousClose": 351.1}')

#: The good shape.
BODY_WITH_A_PRICE = (
    '{"symbol": "AAPL", "price": 354.0, "previousClose": 358.54}')

#: The value under another name: the customer asked for a price and got
#: one. The deliverable calls it "last", and that is the deliverable's
#: right.
BODY_WITH_ANOTHER_NAME = '{"symbol": "AAPL", "last": 354.0}'


def _a_deliverable(folder: Path, body: str) -> str:
    """Write a job folder with one server and return its path."""
    server = folder / "server"
    server.mkdir(parents=True, exist_ok=True)
    (server / "main.py").write_text(_APP % body, encoding="utf-8")
    return str(folder)


class TestTheReaderOfWhatTheAnswerMustCarry(unittest.TestCase):
    """WHAT DID THE CUSTOMER SAY THE ANSWER MUST CARRY?"""

    def setUp(self) -> None:
        self.endpoint = endpoint_contract

    def _require(self):
        self.assertTrue(
            hasattr(self.endpoint, "the_values_the_customer_named"),
            "the kernel needs ONE reader of what the answer must carry: "
            "without it a 200 whose price is null is accepted as an answer")
        return self.endpoint

    def test_the_reader_finds_the_value(self) -> None:
        """THE LIVE CASE."""
        endpoint = self._require()
        values = endpoint.the_values_the_customer_named(CUSTOMER_TEXT)
        self.assertIn("price", values,
                      "the customer said the answer must carry a price: %r"
                      % values)

    def test_a_quoted_error_is_not_a_value(self) -> None:
        """THE NARROW. 'answers 422 with "no valid quote"' names an error,
        not something the answer must carry."""
        endpoint = self._require()
        values = endpoint.the_values_the_customer_named(CUSTOMER_TEXT)
        self.assertNotIn("no", values,
                         "a quoted literal is not a value: %r" % values)
        self.assertNotIn("quote", values,
                         "the quoted error text is not a value: %r" % values)

    def test_a_word_that_is_not_a_value_is_not_a_value(self) -> None:
        """THE NARROW. 'a JSON body' is not something to carry."""
        endpoint = self._require()
        values = endpoint.the_values_the_customer_named(
            "GET /api/quote/AAPL must answer 200 with a JSON body.")
        self.assertEqual([], values,
                         "the body is not a value: %r" % values)

    def test_the_endpoint_carries_the_value(self) -> None:
        """THE LINK. The endpoint knows what the answer must carry."""
        endpoint = self._require()
        named = endpoint.the_endpoints_the_customer_named(CUSTOMER_TEXT)
        self.assertTrue(named, "the customer named an endpoint")
        self.assertTrue(
            hasattr(named[0], "values"),
            "the endpoint must carry the value the customer named, or the "
            "check has no way to ask for it")
        self.assertIn("price", list(named[0].values),
                      "the endpoint carries the value the customer named: %r"
                      % (named[0].values,))


class TestTheAnswerMustCarryTheValue(unittest.TestCase):
    """A 200 WITH A NULL WHERE A VALUE WAS ASKED FOR IS NOT AN ANSWER."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.folder = Path(self.tmp.name)
        self.endpoint = endpoint_contract

    def tearDown(self) -> None:
        self.endpoint.clear_the_cache()
        self.tmp.cleanup()

    def _answers(self, body: str) -> dict:
        folder = _a_deliverable(self.folder, body)
        try:
            return self.endpoint.the_endpoint_answers(
                folder, "GET", "/api/quote/AAPL", values=("price",))
        except TypeError as exc:  # noqa: BLE001
            self.fail("the endpoint check must be able to ask for the value "
                      "the customer named: %s" % exc)

    def test_a_null_price_is_not_an_answer(self) -> None:
        """THE LIVE CASE. 200, a number in the body, and no price."""
        answer = self._answers(BODY_WITH_A_NULL_PRICE)
        self.assertTrue(answer.get("ran"),
                        "the endpoint was called: %r" % answer)
        self.assertEqual(200, answer.get("status"), answer)
        self.assertIs(
            False, answer.get("ok"),
            "a 200 whose price is null is NOT an answer, whatever else the "
            "body carries: %r" % answer)
        self.assertIn("price", str(answer.get("reason") or "").lower(),
                      "the worker is told WHICH value was missing: %r"
                      % answer)

    def test_a_real_price_is_an_answer(self) -> None:
        """THE KEPT INVARIANT."""
        answer = self._answers(BODY_WITH_A_PRICE)
        self.assertIs(True, answer.get("ok"),
                      "the good deliverable still answers: %r" % answer)

    def test_the_value_under_another_name_is_still_an_answer(self) -> None:
        """THE NARROW. The deliverable may call the price whatever it
        likes, as long as it carries one."""
        answer = self._answers(BODY_WITH_ANOTHER_NAME)
        self.assertIs(True, answer.get("ok"),
                      "the customer asked for a price and got one: %r"
                      % answer)

    def test_no_values_named_means_no_demand(self) -> None:
        """THE KEPT INVARIANT. A customer who named no value gets the
        answer they asked for."""
        folder = _a_deliverable(self.folder, BODY_WITH_A_NULL_PRICE)
        answer = self.endpoint.the_endpoint_answers(
            folder, "GET", "/api/quote/AAPL")
        self.assertIs(True, answer.get("ok"),
                      "without a named value the old rule stands: %r" % answer)


class TestTheCheckIsWired(unittest.TestCase):
    """THE VALUES REACH THE CHECK."""

    def test_the_check_is_called_with_the_values(self) -> None:
        """THE LINK. The kernel passes what the customer named."""
        from agentkernel import tools
        source = Path(tools.__file__).read_text(encoding="utf-8")
        self.assertIn(
            "endpoint.values", source,
            "the endpoint check must be called with the values the customer "
            "named, or the rule is dead code")


if __name__ == "__main__":
    unittest.main()
