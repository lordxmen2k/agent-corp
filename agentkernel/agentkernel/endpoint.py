"""THE ENDPOINT THE CUSTOMER NAMED IS CALLED BEFORE THE PACKAGE IS DELIVERED
(v2.2.384).

Found LIVE, measured on the operator's own two rounds of the same job,
2026-12-01. Both packages the customer received were WRONG in a way no
check in the product could see:

    round 3 (48f3ba8f)  GET /api/quote/AAPL answered **422** --
        ``{"detail": {"error": "no valid quote", "symbol": "AAPL"}}``.
        The data layer read ``payload["quoteResponse"]`` while Yahoo's
        chart endpoint answers ``{"chart": {"result": [{"meta": {...}}]}}``.
    round 4 (0e411279)  the server had NO ``/api/quote/{symbol}`` at all
        (it served ``/health``, ``/api/quotes``, ``/favicon.ico``), and
        its handler called ``await fetch_quotes()`` with no arguments
        while the data layer declares ``symbols`` -- so the call raised
        ``TypeError: fetch_quotes() missing 1 required positional
        argument: 'symbols'`` and the route answered **502**.

WHY NOTHING CAUGHT IT
---------------------

The kernel had readers for a file: is it WHOLE (``complete.py``), can it
be IMPORTED (``importable.py``), does it have the banned phrases
(``drafts.py``). Every one of them looks at BYTES. None of them ever
RAN the deliverable and asked it the question the customer asked.

The customer asked, in the brief:

    "a FastAPI server (server/main.py) that serves them"

and the customer named, in the change request:

    "GET /api/quote/AAPL"

Nothing called it. The model reviewer reads the bytes and judges them
against the brief; it cannot run a server, and a file full of
``await`` and a route decorator looks like a good file. Round 3's
shipped test suite (``tests/test_fetcher.py``) would have FAILED
against the shipped ``data/fetcher.py`` -- it asserts the ``chart``
shape and the fetcher reads ``quoteResponse`` -- and the harness never
ran the customer's own tests either.

THE RULE
--------

**The endpoint the customer named is CALLED, against the delivered
files, before the package is delivered.** The answer is a FACT about
the deliverable, in the same way "the file imports" is a fact: the
kernel runs it and reports what happened.

A deliverable that answers the customer's endpoint with a real value
is what the customer pays for. One that answers with an error, or does
not have the endpoint at all, is not a deliverable -- it is a draft.

THE SCOPE IS NARROW ON PURPOSE
-------------------------------

* Only an endpoint the CUSTOMER named counts. The kernel never invents
  an endpoint: a job whose brief says nothing about a URL is not
  checked, because the kernel cannot know what the customer meant to
  ask.
* The call is made against the DELIVERED FILES, in a child process,
  the way ``importable.py`` runs a file -- the deliverable is the
  customer's code and must not run inside the kernel.
* **No opinion is not an answer.** A job with no application object, a
  deliverable that cannot be loaded, a machine with no network: the
  reader says "I could not tell", and the kernel must not fail a good
  deliverable on the strength of a check that never ran.
* The answer is about ONE endpoint and ONE call. It does not judge
  whether the price is the right price -- that is the customer's
  runtime, and the crew's own recorded fixtures. It answers whether the
  endpoint ANSWERS.

THE READERS
-----------

``the_endpoints_the_customer_named`` is the ONE reader of "which
endpoint did the customer name?", and ``the_endpoint_answers`` is the
ONE reader of "does the delivered app answer it?".
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("agent-corp.kernel.endpoint")

#: The methods a customer can name.
METHODS: tuple[str, ...] = (
    "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")

#: The words that introduce an endpoint. A path that is not introduced
#: by one of them is a path in PROSE, not an endpoint the customer
#: asked for.
_LEAD_WORDS: tuple[str, ...] = (
    "endpoint", "endpoints", "route", "routes", "url", "path",
)

#: A path the customer named: two or more segments, no spaces.
#:
#: The look-behind keeps a URL out: the path in "https://example.com/api/x"
#: follows a "/" and a colon, and a path in a URL is a link, not an
#: endpoint the customer asked for.
_PATH_TOKEN = re.compile(r"(?<![\w.:/])((?:/[A-Za-z0-9_\-{}.]+){2,})")

#: A file extension. A token that ends with one is a FILE, and a file
#: is not an endpoint.
_SUFFIXES: frozenset[str] = frozenset({
    ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".scss",
    ".json", ".md", ".txt", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".xml",
    ".csv", ".tsv", ".sql", ".sh", ".env", ".png", ".jpg", ".jpeg", ".gif",
    ".svg", ".webp", ".pdf", ".zip", ".tar", ".gz",
})

#: A path parameter, and the value the harness calls it with when the
#: customer named the TEMPLATE and not an example.
_PARAM = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

#: The defaults. A symbol the vendor knows is the only way to get a
#: real answer out of a finance endpoint, and AAPL is the one symbol
#: every finance vendor answers.
_PARAM_DEFAULTS: dict[str, str] = {
    "symbol": "AAPL",
    "ticker": "AAPL",
    "code": "AAPL",
    "id": "1",
    "name": "test",
}
_PARAM_FALLBACK = "test"

#: How long the call gets. A deliverable that talks to a vendor has to
#: have that vendor's timeout inside it.
CALL_TIMEOUT_S: float = 60.0

#: The marker the child prints its answer with. The deliverable prints
#: things of its own, so the answer is picked out by its marker.
_MARK = "__AGENT_CORP_ENDPOINT__"

#: The answers this reader has already given, keyed by the files and
#: the endpoint. The answer changes when the deliverable changes, and
#: the QC asks on every hand-over.
_CACHE: dict[tuple[str, str, str, tuple], dict[str, Any]] = {}
_CACHE_MAX = 64


@dataclass(frozen=True)
class Endpoint:
    """One endpoint the customer named.

    ``path`` is what the harness CALLS and ``template`` is what the
    customer wrote. They are the same string when the customer gave
    an example (``/api/quote/AAPL``); when the customer gave a
    template (``/api/quote/{symbol}``) the path carries a value the
    harness chose and the template says what the customer wrote.
    """

    method: str
    path: str
    template: str
    file: str = ""      # the file the customer named WITH the endpoint
    #: v2.2.386. What the ANSWER must carry, in the customer's own words.
    values: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"method": self.method, "path": self.path,
                "template": self.template, "file": self.file,
                "values": list(self.values)}


def _is_a_file(token: str) -> bool:
    """True when the token is a file path, not an endpoint."""
    last = token.rsplit("/", 1)[-1]
    if "." not in last:
        return False
    suffix = last[last.rfind("."):].lower()
    return suffix in _SUFFIXES


def _the_lead_words_before(text: str, end: int) -> tuple[str, str]:
    """The method and the lead word in front of a token, or ("", "").

    ADJACENCY. The word that introduces a path has to be RIGHT in
    front of it: "GET /api/quote/AAPL", "the endpoint
    /api/quote/{symbol}". A path that is merely in the same sentence
    as the word is PROSE -- "it serves /health, /api/quotes and
    /favicon.ico" -- and calling it would fail a good deliverable for
    a path the customer never asked about.
    """
    before = text[:end]
    cut = max(before.rfind("\n"), before.rfind("."), before.rfind(";"))
    before = before[cut + 1:]
    before = before.rstrip()
    before = before.rstrip(":;,.-")
    before = before.rstrip()
    words = before.split()
    last = words[-1] if words else ""
    for word in METHODS:
        if last == word:
            return word, ""
    if last.lower() in _LEAD_WORDS:
        return "GET", last.lower()
    return "", ""


def _the_value_for(param: str) -> str:
    """The value the harness calls a path parameter with."""
    return _PARAM_DEFAULTS.get(param.lower(), _PARAM_FALLBACK)


#: v2.2.386. WHAT THE ANSWER MUST CARRY.
#:
#: v2.2.384 made the kernel CALL the endpoint the customer named, and the
#: answer it looked for was "does the body carry a NUMBER?". That is the
#: wrong question. A body can carry a number and still not carry the thing
#: the customer asked for::
#:
#:     {"symbol": "AAPL", "price": null, "previousClose": 351.1}
#:
#: That answers 200. It carries a number. And the price -- the thing the
#: customer wrote down -- is null. The harness accepted it.
#:
#: The customer's own words were precise: "GET /api/quote/AAPL must answer
#: 200 with a real price". The harness read "200" and "a number" and threw
#: away "a real price".
#:
#: So the customer names the value, and the answer has to carry it.
#:
#: A QUOTED LITERAL: "like this". It is masked before the reader runs,
#: because a customer quoting an ERROR is not naming something the answer
#: must carry ("it answers 422 with "no valid quote"").
_QUOTED_LITERAL = re.compile(r"[\"`]([^\"`'\n]{1,120})[\"`]")

#: "must answer 200 WITH A REAL PRICE" -- the value the answer must carry.
#:
#: The shape is deliberately narrow: an article, an optional adjective and
#: ONE noun. "with a JSON body" names the FORMAT, not a value, and the
#: word list below says so.
_VALUE_PHRASE = re.compile(
    r"\bwith\s+(?:a|an|the)\s+(?:real\s+|actual\s+|correct\s+|valid\s+|live\s+"
    r"|current\s+|latest\s+|proper\s+|usable\s+|working\s+|genuine\s+)?"
    r"([A-Za-z][A-Za-z_-]{2,24})\b")

#: Words that are NOT something the answer must carry.
#:
#: "a JSON body" is a FORMAT. "an error" is a FAILURE. A word that names
#: the shape of the answer is not the content of it.
_NOT_A_VALUE = frozenset({
    "error", "errors", "json", "body", "response", "responses", "http",
    "https", "html", "text", "plain", "status", "code", "content", "data",
    "payload", "empty", "null", "none", "string", "number", "numbers", "list",
    "array", "object", "message", "detail", "details", "reason", "the", "and",
    "real", "actual", "correct", "valid", "live", "current", "latest", "proper",
    "usable", "working", "genuine", "of", "in", "on", "it", "them", "this",
    "that", "there", "here", "what", "which", "any", "some", "one", "two",
    "true", "false", "ok", "okay", "yes", "full", "whole", "single",
})


def the_values_the_customer_named(text: str) -> list[str]:
    """What the answer must carry, in the customer's own words. THE reader.

    Live proof -- the operator's own Northwind Labs job (``48f3ba8f``),
    round 3, 2026-12-01, measured on the deployed v2.2.384 build: the
    deliverable answered **200** with ``"price": null`` and the harness
    took it, because the body carried ``previousClose``.

    The reader is narrow on purpose, because the two mistakes are not
    equal:

    * a MISS (the customer named a value and the reader did not see it)
      costs a check that does not run -- the answer stands on the number
      it does carry;
    * a FALSE POSITIVE (the reader demands a value the customer never
      asked for) fails a piece for a reason that has nothing to do with
      the work.
    """
    raw = str(text or "")
    if not raw.strip():
        return []
    # A quoted literal is MASKED first: the customer quoting an error is
    # not naming something the answer must carry.
    masked = _QUOTED_LITERAL.sub(lambda m: " " * len(m.group(0)), raw)
    out: list[str] = []
    for match in _VALUE_PHRASE.finditer(masked):
        term = match.group(1).strip().lower()
        if not term or term in _NOT_A_VALUE:
            continue
        if term not in out:
            out.append(term)
    return out


def the_endpoints_the_customer_named(text: str,
                                     file: str = "") -> list[Endpoint]:
    """The endpoints the customer named in their own words. THE reader.

    A path is an endpoint when the customer INTRODUCED it -- with a
    method ("GET /api/quote/AAPL") or with the word that names one
    ("the endpoint /api/quote/{symbol}"). A path in prose that is not
    introduced is not an endpoint the customer asked for, and the
    narrow is the point: a check that calls a path the customer never
    asked about fails a good deliverable for a reason that has nothing
    to do with the work.

    The reader is deliberately CONSERVATIVE, because the two mistakes
    are not equal:

    * a MISS (the customer named an endpoint and the reader did not
      see it) costs a check that does not run -- the crew still reads
      the same sentence and does the work;
    * a FALSE POSITIVE (the reader calls an endpoint the customer
      never named) fails a piece for a path that means nothing, and
      that burns a revision.

    So: the token must have two or more segments, must not be a file,
    must not be the kernel's own addressing, and must be introduced.
    """
    out: list[Endpoint] = []
    # v2.2.386. The endpoint carries what the ANSWER must carry, so the
    # check knows the difference between "a number" and "the price".
    values = tuple(the_values_the_customer_named(text))
    for match in _PATH_TOKEN.finditer(text or ""):
        raw = match.group(1).rstrip(".,;:!?)")
        if not raw or _is_a_file(raw):
            continue
        if raw.split("/", 1)[0].lower() in ("jobs", "work"):
            continue
        if "." in raw.split("/", 1)[0]:
            # A domain, not an endpoint: "example.com/api/x".
            continue
        method, lead = _the_lead_words_before(text or "", match.start(1))
        if not method and not lead:
            continue
        if not method:
            method = "GET"
        template = raw
        path = raw
        params = _PARAM.findall(raw)
        if params:
            path = _PARAM.sub(lambda m: _the_value_for(m.group(1)), raw)
        endpoint = Endpoint(method=method, path=path, template=template,
                            file=file, values=values)
        if any(e.method == endpoint.method and e.path == endpoint.path
               for e in out):
            continue
        out.append(endpoint)
    return out


def the_named_endpoints_of_a_job(company_id: str, task_id: str,
                                  spec: Any = None) -> list[Endpoint]:
    """The endpoints the customer named for this job, from every place
    the customer's own words are recorded.

    Two places, and both are the customer:

    * the BRIEF -- the job's own ``spec.text``;
    * the CHANGE REQUESTS -- what the customer said about the job
      afterwards. A change request that names an endpoint names it
      WITH a file, and that file is the piece the check belongs to.
    """
    out: list[Endpoint] = []
    try:
        from . import brief as brief_contract
        text = brief_contract.brief_text(spec) if spec else ""
        out.extend(the_endpoints_the_customer_named(text))
    except Exception:  # noqa: BLE001 -- a reader must not crash
        log.exception("could not read the endpoints out of the brief")
    try:
        from . import changes as change_contract
        for cr in change_contract.store_for(company_id).all(task_id):
            for endpoint in the_endpoints_the_customer_named(
                    cr.text or "", file=str(cr.target or "")):
                out.append(endpoint)
    except Exception:  # noqa: BLE001
        log.exception("could not read the endpoints out of the change requests")
    # v2.2.387. ONE ENDPOINT, ONE LIST OF VALUES.
    #
    # The customer names the SAME endpoint more than once -- in the brief
    # and in a change request, or in two change requests -- and everything
    # they said about it ACCUMULATES. The customer asked for "a symbol" in
    # one change request and for "a real price" in a later one, and the
    # answer has to carry both.
    #
    # Live proof -- the operator's own Northwind Labs job (``48f3ba8f``),
    # round 3, 2026-12-01, measured on the deployed v2.2.386 build: the
    # crew wrote a CORRECT data layer, the endpoint answered **200 with a
    # real price**, and the harness REFUSED it --
    #
    #     the customer named GET /api/quote/AAPL and the deliverable did
    #     not answer it: the endpoint answered 200 but carried no symbol:
    #     {"symbol": "AAPL", "price": 354.0, "previousClose": 358.54}
    #
    # because an EARLIER change request had asked for "a symbol", and the
    # harness insisted that a symbol be a NUMBER. Two rules were wrong at
    # once: the values of one endpoint were not carried across the
    # customer's words, and the harness insisted on the wrong TYPE.
    return _the_values_accumulated(out)


def _the_values_accumulated(endpoints: list[Endpoint]) -> list[Endpoint]:
    """One endpoint, one list of values -- everything the customer said.

    The customer names the same endpoint more than once, and every word
    they used about it counts. The FILE stays where the customer put it:
    the endpoint a change request named belongs to the piece that owns the
    file that change request named.
    """
    values_by_endpoint: dict[tuple[str, str], list[str]] = {}
    for endpoint in endpoints:
        bucket = values_by_endpoint.setdefault(
            (endpoint.method, endpoint.path), [])
        for value in endpoint.values:
            if value not in bucket:
                bucket.append(value)
    return [
        Endpoint(method=endpoint.method, path=endpoint.path,
                 template=endpoint.template, file=endpoint.file,
                 values=tuple(values_by_endpoint[(endpoint.method,
                                                 endpoint.path)]))
        for endpoint in endpoints
    ]


# ---- the call --------------------------------------------------------------

#: The child program. It is a separate PROCESS on purpose: the
#: deliverable is the customer's code, and the kernel must not run it
#: inside itself.
_CHILD = r'''
import asyncio
import importlib
import json
import os
import sys

MARK = "__AGENT_CORP_ENDPOINT__"

SKIP_DIRS = {"__pycache__", ".versions", ".revisions", ".git", "node_modules",
              "tests", "packaging", ".probe", "dist", "build"}


def _candidates(job_dir):
    found = []
    for root, dirs, files in os.walk(job_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if name.endswith(".py"):
                found.append(os.path.join(root, name))

    def rank(path):
        rel = os.path.relpath(path, job_dir).replace("\\", "/")
        score = 0
        if rel.startswith("server/"):
            score -= 20
        elif rel.startswith("app/") or rel.startswith("src/"):
            score -= 15
        base = rel.rsplit("/", 1)[-1]
        if base in ("main.py", "app.py", "api.py", "server.py",
                    "application.py", "wsgi.py", "asgi.py"):
            score -= 10
        if rel.count("/") > 2:
            score += 20
        return (score, rel)

    found.sort(key=rank)
    return found


def _is_a_file_in_the_job(name, job_dir):
    """True when the missing module is a FILE IN THE JOB.

    A third-party package the customer has to install is not the job's
    business -- the customer's environment is not the kernel's. A
    module of the job's own that cannot be imported IS the job's
    business, and the deliverable is broken.
    """
    if not name:
        return False
    parts = [p for p in str(name).split(".") if p]
    if not parts:
        return False
    try:
        if os.path.isfile(os.path.join(job_dir, *parts) + ".py"):
            return True
        if os.path.isfile(os.path.join(job_dir, *parts, "__init__.py")):
            return True
        folder = os.path.join(job_dir, *parts)
        if os.path.isdir(folder):
            for entry in os.listdir(folder):
                if entry.endswith(".py"):
                    return True
    except OSError:
        return False
    return False


def _load_app(job_dir):
    if job_dir not in sys.path:
        sys.path.insert(0, job_dir)
    problems = []
    for path in _candidates(job_dir):
        rel = os.path.relpath(path, job_dir).replace("\\", "/")
        if rel.endswith("/__init__.py"):
            modname = rel[: -len("/__init__.py")].replace("/", ".")
        else:
            modname = rel[:-3].replace("/", ".")
        if not modname or modname.startswith("."):
            continue
        try:
            mod = importlib.import_module(modname)
        except ImportError as exc:
            missing = getattr(exc, "name", "") or ""
            if missing and not _is_a_file_in_the_job(missing, job_dir):
                # A third-party package the customer has to install.
                continue
            problems.append("%s: %s: %s" % (rel, type(exc).__name__, exc))
            continue
        except Exception as exc:
            problems.append("%s: %s: %s" % (rel, type(exc).__name__, exc))
            continue
        for attr in ("app", "application", "api"):
            obj = getattr(mod, attr, None)
            if obj is not None and hasattr(obj, "routes"):
                return obj, rel, problems
        for name in dir(mod):
            obj = getattr(mod, name, None)
            if hasattr(obj, "routes") and callable(obj):
                return obj, rel, problems
    return None, "", problems


def _routes_of(app):
    out = []
    try:
        for route in getattr(app, "routes", []):
            path = getattr(route, "path", "")
            if path:
                out.append(path)
    except Exception:
        pass
    return sorted(set(out))


async def _lifespan(app, incoming, outgoing):
    """The app's own lifespan, on ONE queue.

    A deliverable that keeps its state in the lifespan would answer
    wrongly without it, and a deliverable whose lifespan needs
    something the customer has not installed must not stop the CALL
    from happening. So a lifespan that fails is ignored.
    """
    scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}}

    async def receive():
        return await incoming.get()

    async def send(message):
        await outgoing.put(message)

    await app(scope, receive, send)


async def _run(app, method, path):
    incoming = asyncio.Queue()
    outgoing = asyncio.Queue()
    task = asyncio.ensure_future(_lifespan(app, incoming, outgoing))
    await incoming.put({"type": "lifespan.startup"})
    getter = asyncio.ensure_future(outgoing.get())
    try:
        await asyncio.wait_for(
            asyncio.wait({getter, task}, timeout=10,
                         return_when=asyncio.FIRST_COMPLETED))
    except Exception:  # noqa: BLE001 -- a slow lifespan is not a failure
        pass
    getter.cancel()
    try:
        return await _call(app, method, path)
    finally:
        await incoming.put({"type": "lifespan.shutdown"})
        try:
            await asyncio.wait_for(task, timeout=5)
        except Exception:  # noqa: BLE001
            task.cancel()


async def _call(app, method, path):
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"localhost"), (b"accept", b"*/*"),
                    (b"user-agent", b"agent-corp-endpoint-check")],
        "client": ("127.0.0.1", 51234),
        "server": ("localhost", 80),
    }
    started = {"status": 0}
    chunks = []
    inbox = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive():
        if inbox:
            return inbox.pop(0)
        return {"type": "http.disconnect"}

    async def send(message):
        if message.get("type") == "http.response.start":
            started["status"] = int(message.get("status") or 0)
        elif message.get("type") == "http.response.body":
            chunks.append(message.get("body") or b"")

    await app(scope, receive, send)
    return started["status"], b"".join(chunks).decode("utf-8", "replace")


def main():
    job_dir = sys.argv[1]
    method = sys.argv[2].upper()
    path = sys.argv[3]
    out = {"ran": True, "ok": None, "reason": "", "status": 0,
           "body": "", "routes": [], "module": "", "problems": []}
    try:
        app, rel, problems = _load_app(job_dir)
    except Exception as exc:
        out["ran"] = False
        out["reason"] = "the deliverable could not be loaded: %s: %s" % (
            type(exc).__name__, exc)
        print(MARK + json.dumps(out))
        return
    out["problems"] = problems[:8]
    if app is None:
        out["ran"] = False
        out["reason"] = "no application object was found in the deliverable"
        if problems:
            out["reason"] += " (" + problems[0] + ")"
        print(MARK + json.dumps(out))
        return
    out["module"] = rel
    out["routes"] = _routes_of(app)
    try:
        status, body = asyncio.run(_run(app, method, path))
    except Exception as exc:
        out["ok"] = False
        out["reason"] = "the endpoint raised %s: %s" % (
            type(exc).__name__, exc)
        print(MARK + json.dumps(out))
        return
    out["status"] = int(status)
    out["body"] = (body or "")[:2000]
    print(MARK + json.dumps(out))


main()
'''


def _the_answer_of(stdout: str) -> dict[str, Any] | None:
    """The child's answer, picked out by its marker."""
    for line in (stdout or "").splitlines():
        if line.startswith(_MARK):
            try:
                return json.loads(line[len(_MARK):])
            except Exception:  # noqa: BLE001
                return None
    return None


def _carries_a_value(body: str) -> bool:
    """True when the body carries a number.

    A price, a count, a size: SOMETHING the customer can read. A body
    with no number in it is an answer with nothing in it.
    """
    text = (body or "").strip()
    if not text:
        return False
    try:
        payload = json.loads(text)
    except Exception:  # noqa: BLE001
        return bool(re.search(r"\d", text))
    return _a_number_is_in(payload)


def _a_number_is_in(node: Any) -> bool:
    if isinstance(node, bool):
        return False
    if isinstance(node, (int, float)):
        return True
    if isinstance(node, dict):
        return any(_a_number_is_in(v) for v in node.values())
    if isinstance(node, (list, tuple)):
        return any(_a_number_is_in(v) for v in node)
    if isinstance(node, str):
        try:
            float(node)
        except Exception:  # noqa: BLE001
            return False
        return True
    return False


def _the_values_named(node: Any, needle: str) -> list[Any]:
    """Every value in the answer whose KEY carries the named value.

    "price" is carried by "price", by "regularMarketPrice" and by
    "current_price" -- the answer may name the thing however it likes, as
    long as it names it.
    """
    out: list[Any] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if needle in str(key).lower():
                out.append(value)
            out.extend(_the_values_named(value, needle))
    elif isinstance(node, (list, tuple)):
        for value in node:
            out.extend(_the_values_named(value, needle))
    return out


def _a_value_is_there(node: Any) -> bool:
    """True when the answer carries SOMETHING at all.

    A number, a string, a list, a dict: something the customer can read.
    Null is nothing, and a blank string is nothing.

    v2.2.387. The TYPE is not the harness's business. The customer asked
    for "a real price" in one change request and for "a symbol" in
    another, and a symbol is a STRING. The harness used to insist that
    every value the customer named be a number, and it refused a 200
    that carried a real price because the answer's symbol was the string
    "AAPL".
    """
    if node is None:
        return False
    if isinstance(node, str):
        return bool(node.strip())
    return True


def _the_named_value_is_missing(body: str, values: Any) -> str:
    """The name of a value the customer asked for that the answer does not
    carry, or "".

    A key whose name carries the named value must be THERE and must not
    be null. It does not have to be a NUMBER -- see ``_a_value_is_there``.

    A key that is NOT there means the deliverable calls the value
    something else, and the answer then stands on the number it does
    carry: the customer asked for a price, not for a key called "price".
    """
    if not values:
        return ""
    text = (body or "").strip()
    if not text:
        return ""
    try:
        payload = json.loads(text)
    except Exception:  # noqa: BLE001 -- not JSON: the number rule spoke
        return ""
    for value in values:
        needle = str(value or "").strip().lower()
        if not needle:
            continue
        matches = _the_values_named(payload, needle)
        if not matches:
            continue
        for item in matches:
            if _a_value_is_there(item):
                break
        else:
            return needle
    return ""


def _fingerprint(job_dir: Path) -> tuple:
    """The bytes of the deliverable, as far as the answer depends on it."""
    out = []
    try:
        for root, dirs, files in os.walk(job_dir):
            dirs[:] = sorted(d for d in dirs if d not in (
                "__pycache__", ".versions", ".revisions", ".git",
                "node_modules"))
            for name in sorted(files):
                if not name.endswith(".py"):
                    continue
                path = Path(root) / name
                try:
                    stat = path.stat()
                except OSError:
                    continue
                out.append((str(path.relative_to(job_dir)), stat.st_mtime_ns,
                            stat.st_size))
    except OSError:
        return ()
    return tuple(out)


def the_endpoint_answers(job_dir: str | Path, method: str = "GET",
                          path: str = "/",
                          values: Any = ()) -> dict[str, Any]:
    """Does the DELIVERED app answer the endpoint the customer named?

    THE ONE reader of that question. The answer has THREE states, and
    the third one matters:

    * ``{"ran": True, "ok": True, ...}`` -- the kernel called the
      endpoint on the delivered files and it answered with a value.
    * ``{"ran": True, "ok": False, ...}`` -- the kernel called it and
      it did not answer: the endpoint is not there, it raised, or it
      answered with an error.
    * ``{"ran": False, "ok": None, ...}`` -- the reader has NO
      OPINION: there is no application in the deliverable, or the
      deliverable could not be loaded, or the call timed out. **An
      answer with no opinion is not an answer**, and the kernel must
      not fail a deliverable on the strength of a check that never
      ran.
    """
    out: dict[str, Any] = {"ran": False, "ok": None, "reason": "",
                           "status": 0, "body": "", "routes": [],
                           "module": "", "problems": []}
    try:
        folder = Path(job_dir)
    except Exception:  # noqa: BLE001 -- a broken path is not a crash
        return out
    if not folder.is_dir():
        out["reason"] = "the deliverable folder is not there"
        return out

    key = (str(folder), str(method).upper(), str(path), _fingerprint(folder),
           tuple(str(v).lower() for v in (values or ())))
    cached = _CACHE.get(key)
    if cached is not None:
        return dict(cached)

    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-c", _CHILD, str(folder),
             str(method).upper(), str(path)],
            cwd=str(folder), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=CALL_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        out["reason"] = ("the endpoint did not answer within %ds -- the "
                         "reader has no opinion" % int(CALL_TIMEOUT_S))
        return dict(out)
    except Exception:  # noqa: BLE001 -- a check must never crash
        out["reason"] = "the endpoint could not be called"
        return dict(out)

    answer = _the_answer_of(completed.stdout or "")
    if answer is None:
        out["reason"] = ("the deliverable could not be run here (the "
                         "reader has no opinion)")
        tail = (completed.stderr or "").strip().splitlines()
        if tail:
            out["reason"] += ": " + tail[-1][:300]
        return dict(out)

    out["ran"] = bool(answer.get("ran"))
    out["status"] = int(answer.get("status") or 0)
    out["body"] = str(answer.get("body") or "")
    out["routes"] = list(answer.get("routes") or [])
    out["module"] = str(answer.get("module") or "")
    out["problems"] = list(answer.get("problems") or [])
    if not out["ran"]:
        # THE DELIVERABLE COULD NOT BE LOADED. That is not "no opinion":
        # a file of the job's own that cannot be imported is a BROKEN
        # deliverable, and the worker has to be told. (A third-party
        # package the customer has to install is not the job's business,
        # and the reader does not count it as a problem -- see the
        # child.)
        if out["problems"]:
            out["ok"] = False
            out["reason"] = ("the deliverable could not be loaded: %s"
                             % "; ".join(out["problems"][:3]))
        else:
            out["ok"] = None
            out["reason"] = str(answer.get("reason") or "")
        _remember(key, out)
        return dict(out)
    if answer.get("ok") is False:
        out["ok"] = False
        out["reason"] = str(answer.get("reason") or "")
        _remember(key, out)
        return dict(out)

    status = out["status"]
    if status == 404:
        out["ok"] = False
        out["reason"] = ("the deliverable has no endpoint at %s (it serves: %s)"
                         % (path, ", ".join(out["routes"]) or "nothing"))
        _remember(key, out)
        return dict(out)
    if not (200 <= status < 300):
        out["ok"] = False
        out["reason"] = ("the endpoint answered %s: %s"
                         % (status, (out["body"] or "")[:400]))
        _remember(key, out)
        return dict(out)
    if not _carries_a_value(out["body"]):
        out["ok"] = False
        out["reason"] = ("the endpoint answered %s but carried no value: %s"
                         % (status, (out["body"] or "")[:400]))
        _remember(key, out)
        return dict(out)
    # v2.2.386. THE ANSWER MUST CARRY THE VALUE THE CUSTOMER NAMED.
    #
    # The number rule above is the floor. The customer wrote down WHAT the
    # answer must carry -- "with a real price" -- and a body that carries
    # a number somewhere else is not that.
    missing = _the_named_value_is_missing(out["body"], values)
    if missing:
        out["ok"] = False
        out["reason"] = ("the endpoint answered %s but carried no %s: %s"
                         % (status, missing, (out["body"] or "")[:400]))
        _remember(key, out)
        return dict(out)
    out["ok"] = True
    out["reason"] = ""
    _remember(key, out)
    return dict(out)


def _remember(key: tuple, answer: dict[str, Any]) -> None:
    if len(_CACHE) >= _CACHE_MAX:
        for old in list(_CACHE)[:len(_CACHE) - _CACHE_MAX + 1]:
            _CACHE.pop(old, None)
    _CACHE[key] = dict(answer)


def the_failure_sentence(endpoint: Endpoint, answer: dict[str, Any]) -> str:
    """The sentence the worker is told when the endpoint did not answer.

    It has to be specific: the worker cannot see the customer's HTTP
    call, so this sentence IS what the worker knows about it.
    """
    call = "%s %s" % (endpoint.method, endpoint.path)
    reason = str(answer.get("reason") or "").strip()
    if not reason:
        reason = "the endpoint did not answer"
    return ("the customer named %s and the deliverable did not answer it: %s"
            % (call, reason))


def clear_the_cache() -> None:
    """Forget every answer. (For the tests.)"""
    _CACHE.clear()
