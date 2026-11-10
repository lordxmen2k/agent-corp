"""THE BRIEF, WRITTEN FROM THE CUSTOMER'S OWN FILES.

WHY (the customer's words):

    "we need an auto-write feature, maybe as a toggle, that can write
    the brief from the actual files I send as attachments and self
    updates when more are added like if I upload information on what a
    project is and its implementation its able to guide the brief in
    that direction based on what is being asked to be built"

WHAT THIS IS

A brief is what the customer would otherwise have to type: what is
being built, what it must contain, what it must not do. The customer
has already written all of that -- in the documents they attached. So
this reads those documents and writes the brief from them.

Two rules the customer asked for, and both are in the prompt:

  * **THE FILES ARE THE SOURCE OF TRUTH.** The purpose, the name, the
    scope and the constraints come from what they attached, not from
    what the model knows.
  * **IT SELF-UPDATES.** When more files are added to the same job, the
    brief is written AGAIN from the files and the brief that is there
    now, so the new information steers it ("guide the brief in that
    direction"). What is still true is kept; what the new files
    contradict is dropped.

The text of a PDF is read by ``app.pdf_text`` -- the standard library
alone, because this image has no PDF library and this project adds no
dependencies.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from . import connections as connections_mod
from . import pdf_text

# v2.2.219. THE PRODUCTION BAR IS ONE RULE and it lives in the kernel
# (``agentkernel.production``), so the brief writer cannot keep its own
# copy of it and drift away from the plan template, the worker cards and
# the reviewer.
#
# In the image the kernel is pip-installed, so the import below resolves.
# In a checkout it sits NEXT to this package, so the path is set up here
# when it is missing. One rule, one place, both callers.
_KERNEL_ROOT = Path(__file__).resolve().parents[2] / "agentkernel"
if (_KERNEL_ROOT / "agentkernel" / "production.py").exists():
    if str(_KERNEL_ROOT) not in sys.path:
        sys.path.insert(0, str(_KERNEL_ROOT))

from agentkernel.production import PRODUCTION_RULE  # noqa: E402

log = logging.getLogger("agent-corp.auto_brief")

#: How much of a file is read into the prompt. A brief is a page, not a
#: library: the documents that matter most are at the front.
MAX_CHARS_PER_SOURCE = 12000

#: How much of ALL the files is read into the prompt. This is the
#: number that matters: a fifty-thousand character prompt makes the
#: model think for the whole budget and answer nothing.
MAX_TOTAL_SOURCE_CHARS = 24000

#: How many sources are read at once.
MAX_SOURCES = 20

#: How long the brief is asked to be.
MAX_BRIEF_WORDS = 700

#: The model that writes the brief when nothing else is said.
DEFAULT_MODEL = os.environ.get("AGENT_CORP_AUTO_BRIEF_MODEL",
                                "MiniMax-M3.1-Flash")

#: The provider that writes the brief when nothing else is said.
DEFAULT_PROVIDER = os.environ.get("AGENT_CORP_AUTO_BRIEF_PROVIDER",
                                  "minimax")

SYSTEM = """You write the brief for a software build job.

The brief tells a small team of agents what to build. It is read by
people and by machines, so it is plain markdown, and it is specific.

Write ONLY the brief. No preamble, no commentary, no "here is the
brief", no closing remarks.

A good brief has these parts:
* WHAT TO BUILD -- the product, in the customer's own terms, and the
  files that make it.
* THE REQUIREMENTS -- what it must do, stated so that two people would
  build the same thing.
* THE CONSTRAINTS -- the stack, the limits, the things it must not do,
  the privacy rules, the deadlines.
* THE ACCEPTANCE CRITERIA -- how a reviewer knows it is finished.

Rules:
* The attached documents are the source of truth. Take the product's
  purpose, its name, its scope and its constraints from them. Do not
  import facts from your own knowledge of similar products.
* If the customer wrote something in their own message, that is what
  they want; the documents tell you what they mean.
* Do not invent a requirement that neither the message nor the
  documents support. If something is genuinely open, write it as an
  open question rather than deciding it.
* Be concrete. "A circle of 5, 15 or 50 people" is a requirement;
  "the app should be social" is not.
* The brief is at most %d words. A brief that says everything is a
  document nobody reads, and the crew needs a page.
* No banned filler: never write TODO, FIXME, placeholder, TBD or lorem
  ipsum, and never tell the team to fill something in later.
""" % MAX_BRIEF_WORDS

# v2.2.219. THE BRIEF IS THE CUSTOMER'S ARCHITECTURE, NOT A SUMMARY OF IT.
#
# The live incident: the LumiGreet customer sent an implementation plan
# and a product overview. The plan names an API server, PostgreSQL, a
# scheduler, Web Push, hosted environments, CI and end-to-end tests. The
# brief that came out named six client-side files and said "any runtime
# code is bundled into app.js" -- so the crew built a page that calls an
# API that does not exist, and the customer got a "crappy JS page" for a
# product they asked to run on servers.
#
# So: the brief keeps the components. A component the documents name is a
# requirement, and it belongs in THE REQUIREMENTS and in THE CONSTRAINTS.
_BRIEF_RULES = """

KEEP THE ARCHITECTURE. The documents say what the product IS MADE OF: an
API server, a database, a background worker or scheduler, push, hosting,
CI, the environments, the tests. Every one of those is a REQUIREMENT, and
every one of them belongs in THE REQUIREMENTS and in THE CONSTRAINTS. Do
not drop a component because it is "infrastructure" rather than "product",
and do not fold one component into a sentence about another -- "the app
runs against a PostgreSQL database" is not "a database".

Do not collapse the product into a smaller one. If the documents describe
a product with a server, a brief that says "ship these six files" with no
server among them is WRONG, even when every file it names is real. A
brief that reduces a full-stack product to a set of client-side files
describes a DIFFERENT product than the customer asked for, and the crew
will build that one, faithfully.

DECLARE THE DELIVERABLE CONTRACT. The brief ends with the block the
kernel reads, so the crew builds exactly this set of files and the
customer gets exactly this set:

Deliverable contract:
  files: <file>, <file>, <file>
  entry: <the file that starts the product>
  package: zip

The file list is the WHOLE APPLICATION: the server, the persistence, the
worker, the container build, the orchestration, the tests, the CI and the
client. Every layer the documents name is IN it -- a contract with no
server in it describes a different product.

The list is what ONE job delivers, so it is a set a small team can write:
if the documents describe phases or milestones, the contract is the
FIRST milestone -- the set that has to exist for the product to run
behind HTTPS -- and the later phases belong in the requirements and the
acceptance criteria. A contract of every file the product will ever
have is a wish list, not a deliverable.

WHEN THE DOCUMENTS SAY THE PRODUCT IS A STATIC PAGE, SAY SO PLAINLY. If
the customer's own documents say the product is a page -- no server, no
build step, open the HTML and it works -- then the brief says that, and
the crew builds a static deliverable. The rule below does not apply to
that job, and inventing a server for it would be wrong too.
"""

SYSTEM = SYSTEM + _BRIEF_RULES + "\n" + PRODUCTION_RULE


def _read_source(source: dict[str, Any]) -> dict[str, Any]:
    """The text of one attached file."""
    name = str(source.get("name") or "attachment")
    text = str(source.get("text") or "")
    if not text and source.get("content_base64"):
        try:
            raw = base64.b64decode(str(source["content_base64"]))
        except Exception:  # noqa: BLE001
            raw = b""
        text = pdf_text.text_of(name, raw)
    return {"name": name, "text": text}


def read_sources(sources: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Every attached file, with the text that could be read out of it.

    The budget is over ALL the files, not over each one: two long
    documents are what made the model think for the whole answer budget
    and write nothing.
    """
    out: list[dict[str, Any]] = []
    left = MAX_TOTAL_SOURCE_CHARS
    for source in (sources or [])[:MAX_SOURCES]:
        read = _read_source(source)
        text = read["text"]
        kept = text[:min(MAX_CHARS_PER_SOURCE, max(0, left))]
        if len(kept) < len(text):
            kept += ("\n\n[... only the first %d characters of this file "
                     "were read. ...]" % len(kept))
        left -= len(kept)
        out.append({
            "name": read["name"],
            "chars": len(text),
            "readable": bool(text.strip()),
            "text": kept,
        })
    return out


def build_prompt(instruction: str, sources: list[dict[str, Any]],
                 current_brief: str = "") -> list[dict[str, str]]:
    """The messages that ask for the brief."""
    parts: list[str] = []
    if current_brief.strip():
        parts.append(
            "THIS BRIEF IS ALREADY WRITTEN. Update it: keep everything "
            "that is still true, add what the new documents say, and drop "
            "what they contradict. The documents are newer than the "
            "brief, so where they disagree, they win.\n\n"
            "--- THE BRIEF SO FAR ---\n" + current_brief.strip())
    if instruction.strip():
        parts.append(
            "WHAT THE CUSTOMER ASKED FOR:\n" + instruction.strip())
    if sources:
        blocks = []
        for source in sources:
            if not source.get("text"):
                blocks.append("--- %s ---\n(this file could not be read as "
                              "text; use its name and the customer's own "
                              "words)" % source.get("name"))
                continue
            blocks.append("--- %s ---\n%s" % (source.get("name"),
                                              source["text"]))
        parts.append("THE DOCUMENTS THEY ATTACHED:\n\n" + "\n\n".join(blocks))
    if not parts:
        parts.append("The customer has not said anything yet.")
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "\n\n".join(parts)}]


def _summary(read: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What each file gave, for the answer."""
    return [{"name": s["name"], "chars": s["chars"], "readable": s["readable"]}
            for s in read]


def write_brief(instruction: str = "", sources: list[dict[str, Any]] | None = None,
                current_brief: str = "", provider: str = DEFAULT_PROVIDER,
                model: str = DEFAULT_MODEL) -> dict[str, Any]:
    """Write the brief from the customer's own files.

    Returns the brief, and what it was written from -- so the customer
    can see which file said what, and so a failure is a sentence and
    not a blank box.
    """
    read = read_sources(sources)
    messages = build_prompt(instruction, read, current_brief)
    try:
        name = connections_mod.validate_provider(provider)
    except Exception:  # noqa: BLE001
        name = DEFAULT_PROVIDER
    key = connections_mod.effective_key(name)
    if not key:
        return {"brief": "", "error": "there is no key for %s" % name,
                "sources": [{"name": s["name"], "chars": s["chars"],
                             "readable": s["readable"]} for s in read]}
    try:
        connection = connections_mod.get_connection(name)
    except Exception:  # noqa: BLE001
        connection = {}
    base_url = str(connection.get("base_url") or "").rstrip("/")
    if not base_url:
        return {"brief": "",
                "error": "the %s connection has no address" % name,
                "sources": [{"name": s["name"], "chars": s["chars"],
                             "readable": s["readable"]} for s in read]}

    import httpx

    url = "%s/chat/completions" % base_url
    body = {
        "model": model,
        "messages": messages,
        # The model reasons before it answers, and the reasoning comes
        # out of the SAME budget. With 4096 tokens the thinking ate the
        # room and the brief came back empty: "the provider's answer
        # could not be read: 'content'".
        #
        # v2.2.205. 8192 WAS STILL TOO TIGHT.
        #
        # Measured on the live provider with the customer's own two
        # LumiGreet documents (a 25,775 character prompt):
        #
        #   max_tokens=8192   finish_reason "length"  reasoning 8191
        #                     content 0 characters -- NO ANSWER
        #   max_tokens=32768  finish_reason "stop"    reasoning 6014
        #                     content 6087 characters -- THE BRIEF
        #
        # The model thinks for about six thousand tokens on a prompt
        # this size. At 8192 it used nearly all of it thinking and the
        # answer was cut off before it began. "adaptive" thinking
        # cannot be turned off on this model -- the provider refuses
        # it -- so the budget is the only lever, and it now leaves room
        # for the thinking AND the answer.
        "max_tokens": 32768,
        "temperature": 0.3,
        # This model REQUIRES adaptive thinking ("disabled" is refused),
        # so the only lever is how much of it there is: writing a brief
        # is not a reasoning task.
        #
        # The field goes at the TOP LEVEL of the body: this call goes
        # out through httpx, not through the SDK that would have merged
        # an ``extra_body`` into it.
        "thinking": {"type": "adaptive", "effort": "low"},
        # THE CALL IS STREAMED.
        #
        # The provider's gateway drops a request that has not produced
        # its whole answer within about a minute: "Server disconnected
        # without sending a response". A brief from two documents takes
        # longer than that to think out and write. A STREAM keeps the
        # connection alive with tokens as they come, which is what the
        # kernel's own model client does for the same reason.
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    try:
        with httpx.Client(timeout=httpx.Timeout(300.0)) as client:
            with client.stream("POST", url,
                               headers={
                                   "Authorization": "Bearer %s" % key,
                                   "Content-Type": "application/json",
                               },
                               json=body) as response:
                if response.status_code >= 400:
                    text = response.read().decode("utf-8", "replace")[:300]
                    return {"brief": "",
                            "error": "the provider refused the request "
                                     "(%d): %s" % (response.status_code, text),
                            "sources": _summary(read)}
                pieces: list[str] = []
                finish = ""
                for line in response.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        # ONE failure is allowed to survive here: a frame
                        # that is not JSON (the provider's keep-alives,
                        # an event line). Anything else -- a missing
                        # import, a typo -- must NOT be swallowed here:
                        # v2.2.205 lost a whole brief to a NameError
                        # that this broad catch ate.
                        continue
                    for choice in chunk.get("choices") or []:
                        finish = str(choice.get("finish_reason") or finish)
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            pieces.append(str(delta["content"]))
                brief = "".join(pieces)
    except Exception as exc:  # noqa: BLE001
        return {"brief": "",
                "error": "the provider was not reachable: %s" % exc,
                "sources": _summary(read)}
    brief = brief.strip()
    if not brief:
        # The model spent the budget thinking and the answer was cut
        # off. Say THAT, because "the brief is empty" is not something
        # the customer can act on.
        return {"brief": "",
                "error": "the model used the whole answer budget thinking "
                         "and wrote nothing (finish reason: %s). It was "
                         "given more room; if it happens again the brief "
                         "is shorter or the files are fewer."
                         % (finish or "unknown"),
                "sources": _summary(read)}
    log.info("auto-brief: wrote %d characters from %d file(s) with %s",
             len(brief), len(read), model)
    # v2.2.231. THE CONTRACT THE KERNEL READS COMES BACK WITH THE BRIEF.
    #
    # The brief NAMES the files; the kernel BUILDS them. The caller -- the
    # dashboard, the dispatch bridge -- needs the contract to carry into
    # the job, and the ONE reader of it is ``brief.declared_contract``:
    # the same reader the kernel uses, so the two cannot disagree.
    try:
        from agentkernel import brief as brief_contract
        contract = brief_contract.declared_contract(brief)
    except Exception:  # noqa: BLE001
        log.exception("could not read the contract out of the brief")
        contract = {}
    return {
        "brief": brief,
        "model": model,
        "provider": name,
        "sources": _summary(read),
        "contract": contract,
        "error": "",
    }
