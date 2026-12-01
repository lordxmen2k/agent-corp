"""THE ENDPOINT THE CUSTOMER NAMED IS CALLED BEFORE THE PACKAGE IS DELIVERED
(v2.2.384).

Found LIVE, 2026-12-01, on the operator's own two rounds of the same job
(``48f3ba8f`` round 3 and ``0e411279`` round 4). Both packages the
customer received were wrong in a way NO check in the product could see.

THE DEFECT
----------

Every reader the kernel had looked at BYTES:

    complete.py    is the file a WHOLE file?
    importable.py  can the file be IMPORTED?
    drafts.py      does the file carry a banned phrase?

None of them ever RAN the deliverable. So:

    round 3   GET /api/quote/AAPL answered **422** --
              ``{"detail": {"error": "no valid quote", "symbol": "AAPL"}}``.
              The data layer read ``payload["quoteResponse"]`` while
              Yahoo's chart endpoint answers
              ``{"chart": {"result": [{"meta": {...}}]}}``.
    round 4   the deliverable had NO ``/api/quote/{symbol}`` at all (it
              served ``/health``, ``/api/quotes``, ``/favicon.ico``), and
              its handler called ``await fetch_quotes()`` with no
              arguments while the data layer declares ``symbols`` -- so
              the call raised ``TypeError: fetch_quotes() missing 1
              required positional argument: 'symbols'`` and the route
              answered **502**.

Round 3's shipped test suite would have FAILED against the shipped
``data/fetcher.py`` -- it asserts the ``chart`` shape and the fetcher
reads ``quoteResponse`` -- and the harness never ran the customer's own
tests either.

THE RULE
--------

**The endpoint the customer named is CALLED, against the delivered files,
before the package is delivered.** The answer is a FACT about the
deliverable, in the same way "the file imports" is a fact: the kernel
runs it and reports what happened.

Two readers, and only two:

* ``endpoint.the_endpoints_the_customer_named`` -- which endpoint did the
  customer name? (the customer's own words: the brief and the change
  requests)
* ``endpoint.the_endpoint_answers`` -- does the delivered app answer it?
  (three states: it answered, it did not, the reader has NO OPINION)

These tests fail on the old tree on the ASSERTION: the module does not
exist there, and every check says so in words.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

#: The customer's brief, verbatim from the live job. It names SIX files
#: and NOT ONE endpoint -- which is why the kernel had nothing to call.
STOCK_BRIEF = (
    "Build a stock dashboard web app. It must have: a Python data layer "
    "(data/fetcher.py) that pulls quotes from the Yahoo Finance API; a "
    "FastAPI server (server/main.py) that serves them; a browser front end "
    "(frontend/index.html) that draws a price chart; a static stylesheet "
    "(frontend/styles.css); a test suite (tests/test_fetcher.py) that checks "
    "the fetcher against recorded fixtures; and a packaging script "
    "(packaging/build.py) that produces the release archive."
)

#: The customer's change request, in the words the customer would use.
CUSTOMER_TEXT = (
    "data/fetcher.py is still wrong. GET /api/quote/AAPL must answer 200 "
    "with a real price, and right now it answers 422 with no valid quote. "
    "Do not look for \"quoteResponse\" anywhere -- Yahoo puts the price at "
    "chart.result[0].meta.regularMarketPrice."
)

#: A minimal ASGI application. The kernel's reader must not depend on
#: FastAPI or starlette being installed: it speaks raw ASGI.
APP_ANSWERS = '''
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
        body = json.dumps({"symbol": "AAPL", "price": 354.0,
                           "previousClose": 358.54}).encode()
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": body})


app = App()
'''

#: The shape of ROUND 3's answer: 422, with no price in it.
APP_ANSWERS_422 = '''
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
        body = json.dumps({"detail": {"error": "no valid quote",
                                      "symbol": "AAPL"}}).encode()
        await send({"type": "http.response.start", "status": 422,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": body})


app = App()
'''

#: The shape of ROUND 4's server: the endpoint is NOT there.
APP_NO_SUCH_ENDPOINT = '''
class _Route:
    def __init__(self, path):
        self.path = path


class App:
    def __init__(self):
        self.routes = [_Route("/health"), _Route("/api/quotes"),
                       _Route("/favicon.ico")]

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        await send({"type": "http.response.start", "status": 404,
                    "headers": []})
        await send({"type": "http.response.body", "body": b"not found"})


app = App()
'''

#: The shape of ROUND 4's server, second defect: the call raises.
APP_RAISES = '''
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
        raise TypeError("fetch_quotes() missing 1 required positional "
                        "argument: 'symbols'")


app = App()
'''

#: The shape of the file the worker wrote in round 3: every quote in it
#: is backslash-escaped, so the bytes do not parse and the server that
#: imports it cannot be loaded at all.
BROKEN_SERVER = '''
from data.fetcher import fetch_quotes


async def handler(symbol: str):
    rows = fetch_quotes([symbol])
    return {"symbol": symbol, "price": rows[0][\\"price\\"]}
'''

#: A deliverable that needs a package the CUSTOMER has to install.
NEEDS_A_PACKAGE = '''
import a_package_the_customer_has_to_install

from fastapi import FastAPI

app = FastAPI()
'''


def _deliverable(source: str, name: str = "server/main.py") -> Path:
    """A deliverable folder with ONE file in it."""
    root = Path(tempfile.mkdtemp(prefix="v2384-deliverable-"))
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return root


class TestTheReaderOfTheCustomersWords(unittest.TestCase):
    """WHICH ENDPOINT DID THE CUSTOMER NAME?"""

    def setUp(self) -> None:
        try:
            from agentkernel import endpoint as contract
        except Exception:  # noqa: BLE001 -- the module does not exist yet
            contract = None
        self.contract = contract

    def _require(self):
        self.assertIsNotNone(
            self.contract,
            "the kernel needs ONE reader of the endpoints the customer "
            "named: without it the harness has nothing to call and a "
            "deliverable that answers 422 is a deliverable")
        return self.contract

    def test_the_reader_finds_the_endpoint_the_customer_named(self) -> None:
        contract = self._require()
        found = contract.the_endpoints_the_customer_named(CUSTOMER_TEXT)
        self.assertTrue(found, "the customer named GET /api/quote/AAPL in "
                                "plain words: %r" % CUSTOMER_TEXT)
        self.assertEqual("GET", found[0].method)
        self.assertEqual("/api/quote/AAPL", found[0].path)

    def test_the_reader_finds_a_template_and_keeps_it(self) -> None:
        contract = self._require()
        found = contract.the_endpoints_the_customer_named(
            "the endpoint /api/quote/{symbol} must return a price.")
        self.assertTrue(found)
        self.assertEqual("/api/quote/{symbol}", found[0].template,
                         "the customer's own words are kept: the template "
                         "is what the customer wrote")
        self.assertEqual("/api/quote/AAPL", found[0].path,
                         "a template has to be CALLED with a value")

    def test_the_reader_ignores_a_path_the_customer_did_not_introduce(self) -> None:
        """THE NARROW. A path in prose is not an endpoint to call."""
        contract = self._require()
        found = contract.the_endpoints_the_customer_named(
            "The server serves /api/quotes/{symbols} and the front end is "
            "frontend/index.html.")
        self.assertEqual([], found,
                         "a path nobody introduced is not an endpoint the "
                         "customer asked for, and calling it would fail a "
                         "good deliverable for a reason that has nothing "
                         "to do with the work")

    def test_the_reader_ignores_a_url(self) -> None:
        contract = self._require()
        found = contract.the_endpoints_the_customer_named(
            "the url https://example.com/api/x is the docs.")
        self.assertEqual([], found, "a link is not an endpoint")

    def test_the_reader_ignores_the_routes_a_deliverable_already_serves(self) -> None:
        """THE OTHER FALSE POSITIVE. A customer who lists what the
        server HAS is not asking for it to be called."""
        contract = self._require()
        found = contract.the_endpoints_the_customer_named(
            "the endpoint is not on the server at all. What is on the "
            "server is /health, /api/quotes and /favicon.ico.")
        self.assertEqual(
            [], found,
            "the paths the deliverable already has are not the paths the "
            "customer asked to be called: %r" % found)

    def test_the_brief_of_the_live_job_names_no_endpoint(self) -> None:
        """WHY THIS RULE EXISTS. The live brief named files, not URLs --
        so the harness had nothing to call until the customer asked."""
        contract = self._require()
        self.assertEqual(
            [], contract.the_endpoints_the_customer_named(STOCK_BRIEF),
            "the live job's brief names six files and no endpoint: the "
            "harness could not call anything, which is how a package "
            "that answers 422 was delivered")


class TestTheCall(unittest.TestCase):
    """DOES THE DELIVERED APP ANSWER THE ENDPOINT?"""

    def setUp(self) -> None:
        try:
            from agentkernel import endpoint as contract
        except Exception:  # noqa: BLE001 -- the module does not exist yet
            contract = None
        self.contract = contract
        self.folders: list[Path] = []

    def tearDown(self) -> None:
        import shutil
        for folder in self.folders:
            shutil.rmtree(folder, ignore_errors=True)

    def _require(self):
        self.assertIsNotNone(
            self.contract,
            "the kernel needs ONE reader that CALLS the deliverable: "
            "every other check looks at bytes, and bytes are not a "
            "running server")
        return self.contract

    def _deliverable(self, source: str, name: str = "server/main.py") -> Path:
        root = _deliverable(source, name)
        self.folders.append(root)
        return root

    def test_the_delivered_endpoint_answers(self) -> None:
        """THE GOOD CASE. It answers with a value."""
        contract = self._require()
        answer = contract.the_endpoint_answers(
            self._deliverable(APP_ANSWERS), "GET", "/api/quote/AAPL")
        self.assertTrue(answer.get("ran"),
                        "the kernel must RUN the deliverable: %r" % answer)
        self.assertTrue(answer.get("ok"),
                        "the endpoint answered with a price: %r" % answer)

    def test_the_endpoint_that_answers_an_error_is_not_a_deliverable(self) -> None:
        """THE LIVE CASE. Round 3 answered 422 and the customer paid for
        it."""
        contract = self._require()
        answer = contract.the_endpoint_answers(
            self._deliverable(APP_ANSWERS_422), "GET", "/api/quote/AAPL")
        self.assertTrue(answer.get("ran"), "%r" % answer)
        self.assertFalse(
            answer.get("ok"),
            "an endpoint that answers 422 is not a deliverable: the "
            "customer asked for a price: %r" % answer)
        self.assertIn("422", str(answer.get("reason") or ""),
                      "the worker is told what happened: %r"
                      % answer.get("reason"))

    def test_the_endpoint_the_deliverable_does_not_have_is_not_a_deliverable(self) -> None:
        """THE LIVE CASE. Round 4 had no /api/quote/{symbol} at all."""
        contract = self._require()
        answer = contract.the_endpoint_answers(
            self._deliverable(APP_NO_SUCH_ENDPOINT), "GET", "/api/quote/AAPL")
        self.assertTrue(answer.get("ran"), "%r" % answer)
        self.assertFalse(
            answer.get("ok"),
            "a deliverable that does not HAVE the endpoint the customer "
            "named is not a deliverable: %r" % answer)
        self.assertIn("has no endpoint at", str(answer.get("reason") or ""),
                      "the worker is told what the deliverable serves "
                      "instead: %r" % answer.get("reason"))

    def test_the_endpoint_that_raises_is_not_a_deliverable(self) -> None:
        """THE LIVE CASE. Round 4 called the data layer wrong and the
        route raised."""
        contract = self._require()
        answer = contract.the_endpoint_answers(
            self._deliverable(APP_RAISES), "GET", "/api/quote/AAPL")
        self.assertTrue(answer.get("ran"), "%r" % answer)
        self.assertFalse(
            answer.get("ok"),
            "an endpoint that raises is not a deliverable: %r" % answer)
        self.assertIn("TypeError", str(answer.get("reason") or ""),
                      "the worker is told the exception: %r"
                      % answer.get("reason"))

    def test_a_deliverable_with_no_application_has_no_opinion(self) -> None:
        """NO OPINION IS NOT AN ANSWER. A job that ships no server is
        not failed by a check that never ran."""
        contract = self._require()
        answer = contract.the_endpoint_answers(
            self._deliverable("x = 1\n", name="notes.py"),
            "GET", "/api/quote/AAPL")
        self.assertFalse(answer.get("ran"), "%r" % answer)
        self.assertIsNone(
            answer.get("ok"),
            "no opinion is not an answer: the kernel must not fail a good "
            "deliverable on the strength of a check that never ran: %r"
            % answer)

    def test_the_deliverable_that_cannot_be_loaded_is_not_a_deliverable(self) -> None:
        """THE LIVE CASE. The worker wrote a fetcher whose quotes were
        all backslash-escaped, so the file does not parse and the server
        that imports it cannot be loaded. The customer got that."""
        contract = self._require()
        answer = contract.the_endpoint_answers(
            self._deliverable(BROKEN_SERVER), "GET", "/api/quote/AAPL")
        self.assertFalse(
            answer.get("ok"),
            "a deliverable that cannot even be LOADED cannot answer the "
            "customer's endpoint: %r" % answer)
        self.assertIn(
            "could not be loaded", str(answer.get("reason") or ""),
            "the worker is told that the deliverable does not load: %r"
            % answer.get("reason"))

    def test_a_third_party_package_is_not_the_jobs_business(self) -> None:
        """THE NARROW, the other way. A module the CUSTOMER has to
        install is not a broken deliverable."""
        contract = self._require()
        answer = contract.the_endpoint_answers(
            self._deliverable(NEEDS_A_PACKAGE), "GET", "/api/quote/AAPL")
        self.assertIsNone(
            answer.get("ok"),
            "the customer's environment is not the kernel's environment: %r"
            % answer)

    def test_the_failure_sentence_names_the_call(self) -> None:
        """THE WORKER IS TOLD. It cannot see the customer's HTTP call,
        so this sentence is what it knows."""
        contract = self._require()
        endpoints = contract.the_endpoints_the_customer_named(CUSTOMER_TEXT)
        sentence = contract.the_failure_sentence(
            endpoints[0], {"reason": "the endpoint answered 422"})
        self.assertIn("GET /api/quote/AAPL", sentence,
                      "the worker is told which call failed: %r" % sentence)
        self.assertIn("422", sentence,
                      "the worker is told what happened: %r" % sentence)


class TestTheCheckIsWired(unittest.TestCase):
    """THE CHECK IS IN THE HAND-OVER, AND IT BELONGS TO THE PIECE THAT
    OWNS THE FILE THE CUSTOMER NAMED."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "co-v2384"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task.new(
            "Create a stock dashboard using yahoo finance data",
            spec={"brief": STOCK_BRIEF}, created_by="OWNER")
        self.store.save(self.task)
        self.folder = self.base / "workspace" / "jobs" / self.task.id
        (self.folder / "server").mkdir(parents=True, exist_ok=True)
        (self.folder / "server" / "main.py").write_text(
            APP_ANSWERS_422, encoding="utf-8")
        (self.folder / "data").mkdir(parents=True, exist_ok=True)
        (self.folder / "data" / "fetcher.py").write_text(
            "def fetch_quotes(symbols):\n    return []\n", encoding="utf-8")
        # The customer's change request, recorded where the product keeps
        # them: the company folder.
        (self.base / "change_requests.json").write_text(
            json.dumps({"change_requests": [{
                "id": "cr-v2384",
                "task_id": self.task.id,
                "kind": "change",
                "text": CUSTOMER_TEXT,
                "requested_by": "OWNER",
                "created_at": 1.0,
                "status": "working",
                "version": 0,
                "target": "data/fetcher.py",
            }]}), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, name: str) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % name,
            spec={"brief": STOCK_BRIEF,
                  "output_path": "jobs/%s/%s" % (self.task.id, name)})
        sub.deliverable_path = "jobs/%s/%s" % (self.task.id, name)
        sub.state = SubtaskState.IN_QC
        self.store.save_subtask(sub)
        return sub

    def _ctx(self):
        class _Ctx:
            company_id = "co-v2384"

            def __init__(self, store):
                self.tasks = store

        return _Ctx(self.store)

    def _the_wired_check(self):
        from agentkernel import tools
        check = getattr(tools, "_the_customer_endpoint_failures", None)
        self.assertIsNotNone(
            check,
            "the check has to be IN the hand-over: a reader nobody calls "
            "is a rule the product does not keep")
        return check

    def test_the_check_fails_the_piece_that_owns_the_named_file(self) -> None:
        check = self._the_wired_check()
        failures = check(
            self._ctx(), self.task.id, self._piece("data/fetcher.py"),
            "jobs/%s/data/fetcher.py" % self.task.id)
        self.assertTrue(
            failures,
            "the deliverable answers 422 and the piece that owns the file "
            "the customer named must be told")
        self.assertIn("GET /api/quote/AAPL", failures[0],
                      "the worker is told which call failed: %r" % failures)
        self.assertIn("422", failures[0],
                      "the worker is told what happened: %r" % failures)

    def test_the_check_leaves_another_piece_alone(self) -> None:
        """THE CHECK BELONGS TO THE PIECE THAT CAN FIX IT."""
        check = self._the_wired_check()
        failures = check(
            self._ctx(), self.task.id, self._piece("frontend/index.html"),
            "jobs/%s/frontend/index.html" % self.task.id)
        self.assertEqual(
            [], failures,
            "the endpoint is not the front end's fault: the piece that "
            "owns the file the customer named with the endpoint is the "
            "one that carries the check")


if __name__ == "__main__":
    unittest.main()
