"""THE VALUE THE CUSTOMER NAMED MUST BE THERE, NOT A NUMBER (v2.2.387).

Found LIVE, 2026-12-01, on the operator's own Northwind Labs job
(``48f3ba8f``), round 3, measured on the deployed v2.2.386 build.

THE DEFECT
----------

v2.2.386 made the kernel ask the delivered app for the value the
customer named, and it demanded that value be a NUMBER. The crew wrote a
CORRECT data layer, the endpoint answered **200 with a real price**:

    {"symbol": "AAPL", "price": 354.0, "previousClose": 358.54}

and the harness REFUSED it:

    the customer named GET /api/quote/AAPL and the deliverable did not
    answer it: the endpoint answered 200 but carried no symbol:
    {"symbol": "AAPL", "price": 354.0, "previousClose": 358.54}

Two rules were wrong at once.

1. **THE TYPE.** The customer had asked for "a symbol" in an EARLIER
   change request, and a symbol is the string "AAPL". The harness
   insisted that every value the customer named be a number, so a
   perfectly good answer was refused for carrying a symbol where the
   harness wanted a price.

2. **THE ACCUMULATION.** The customer names the same endpoint more than
   once -- in the brief, and in every change request after it -- and
   everything they said about it counts. The harness kept each
   change request's values with that request and threw the others away,
   so an old word ("symbol") was applied to a new answer ("price").

THE RULE
--------

**The value the customer named must be THERE, and it must not be
null.** Its TYPE is the customer's business, not the harness's.

And **one endpoint carries one list of values**: everything the customer
said the answer must carry for it, across every place they said it.

The hole v2.2.386 closed stays closed: a null price is still refused.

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

#: THE LIVE SHAPE. The price is real, the previous close is real, and the
#: symbol is the string "AAPL".
BODY_THE_LIVE_ANSWER = (
    '{"symbol": "AAPL", "price": 354.0, "previousClose": 358.54}')

#: A null price with a number somewhere else.
BODY_WITH_A_NULL_PRICE = (
    '{"symbol": "AAPL", "price": None, "previousClose": 351.1}')

#: A price that is there but blank.
BODY_WITH_A_BLANK_PRICE = (
    '{"symbol": "AAPL", "price": "   ", "previousClose": 351.1}')

#: A body with NO number in it at all.
BODY_WITH_NO_NUMBER = '{"symbol": "AAPL", "price": None}'


def _a_deliverable(folder: Path, body: str) -> str:
    """Write a job folder with one server and return its path."""
    server = folder / "server"
    server.mkdir(parents=True, exist_ok=True)
    (server / "main.py").write_text(_APP % body, encoding="utf-8")
    return str(folder)


class TestTheTypeIsNotTheHarnesssBusiness(unittest.TestCase):
    """A SYMBOL IS A STRING. A PRICE IS A NUMBER. THE HARNESS DOES NOT CARE."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.folder = Path(self.tmp.name)
        self.endpoint = endpoint_contract

    def tearDown(self) -> None:
        self.endpoint.clear_the_cache()
        self.tmp.cleanup()

    def _answers(self, body: str, values) -> dict:
        folder = _a_deliverable(self.folder, body)
        try:
            return self.endpoint.the_endpoint_answers(
                folder, "GET", "/api/quote/AAPL", values=values)
        except TypeError as exc:  # noqa: BLE001
            self.fail("the endpoint check must be able to ask for the value "
                      "the customer named: %s" % exc)

    def test_a_named_symbol_that_is_there_is_an_answer(self) -> None:
        """THE LIVE CASE. The customer asked for a symbol; the answer has
        one; the answer is GOOD."""
        answer = self._answers(BODY_THE_LIVE_ANSWER, ("symbol",))
        self.assertTrue(answer.get("ran"),
                        "the endpoint was called: %r" % answer)
        self.assertEqual(200, answer.get("status"), answer)
        self.assertIs(
            True, answer.get("ok"),
            "a 200 that carries the symbol the customer asked for IS an "
            "answer, whatever else the customer asked for: %r" % answer)

    def test_a_named_price_that_is_null_is_still_missing(self) -> None:
        """THE HOLE STAYS CLOSED."""
        answer = self._answers(BODY_WITH_A_NULL_PRICE, ("price",))
        self.assertIs(
            False, answer.get("ok"),
            "a null price is not a price, and the harness must still say so: "
            "%r" % answer)
        self.assertIn("price", str(answer.get("reason") or "").lower(),
                      "the worker is told WHICH value was missing: %r"
                      % answer)

    def test_a_named_value_that_is_blank_is_missing(self) -> None:
        """BLANK IS NOTHING."""
        answer = self._answers(BODY_WITH_A_BLANK_PRICE, ("price",))
        self.assertIs(
            False, answer.get("ok"),
            "a blank price is not a price: %r" % answer)

    def test_the_number_floor_still_stands(self) -> None:
        """THE KEPT INVARIANT. A body with no number in it is not an
        answer, whoever named what."""
        answer = self._answers(BODY_WITH_NO_NUMBER, ())
        self.assertIs(
            False, answer.get("ok"),
            "the body carries no number at all: %r" % answer)


class TestOneEndpointOneListOfValues(unittest.TestCase):
    """EVERYTHING THE CUSTOMER SAID ABOUT THE ENDPOINT COUNTS."""

    def setUp(self) -> None:
        self.endpoint = endpoint_contract

    def _require(self):
        self.assertTrue(
            hasattr(self.endpoint, "_the_values_accumulated"),
            "the kernel needs ONE reader of what the customer said about an "
            "endpoint: without it an earlier change request's word is "
            "applied to a later answer")
        return self.endpoint

    def _two_endpoints(self):
        endpoint = self._require()
        first = endpoint.Endpoint(method="GET", path="/api/quote/AAPL",
                                  template="/api/quote/AAPL",
                                  file="server/main.py", values=("symbol",))
        second = endpoint.Endpoint(method="GET", path="/api/quote/AAPL",
                                   template="/api/quote/AAPL",
                                   file="data/fetcher.py", values=("price",))
        return endpoint, first, second

    def test_the_values_accumulate(self) -> None:
        """THE LIVE CASE. The customer asked for a symbol and then for a
        price. The answer has to carry both."""
        endpoint, first, second = self._two_endpoints()
        merged = endpoint._the_values_accumulated([first, second])
        self.assertEqual(2, len(merged))
        for item in merged:
            self.assertEqual(("symbol", "price"), item.values,
                             "everything the customer said about the "
                             "endpoint counts: %r" % (item.values,))

    def test_the_file_stays_where_the_customer_put_it(self) -> None:
        """THE NARROW. The merge is about the VALUES, not about which
        piece the check belongs to."""
        endpoint, first, second = self._two_endpoints()
        merged = endpoint._the_values_accumulated([first, second])
        files = sorted(item.file for item in merged)
        self.assertEqual(["data/fetcher.py", "server/main.py"], files,
                         "each endpoint keeps the file its change request "
                         "named: %r" % files)


if __name__ == "__main__":
    unittest.main()
