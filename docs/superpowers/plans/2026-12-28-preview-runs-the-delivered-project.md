# A Preview That Runs The Delivered Project — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a Preview button that actually runs a delivered project in a headless browser, reports hard facts about whether it works, and sends the agents back to fix it when it does not.

**Architecture:** A new kernel module `agentkernel/agentkernel/preview.py` spawns a child process (the same shape as `endpoint.py`'s `_CHILD`) that boots the delivered app on a free port, drives Playwright against it, kills it, and prints one JSON verdict. A pure classifier turns those facts into `clean` / `broken` / `external`. A kernel-internal repair path re-opens one revision piece per failing file, capped at 2 rounds. A company route and a v2 thread route carry it to a dashboard button.

**Tech Stack:** Python 3.12, FastAPI, Playwright (sync API) + `chromium-headless-shell`, React/TypeScript dashboard, unittest.

## Global Constraints

- **Spec of record:** `docs/superpowers/specs/2026-12-06-preview-runs-the-delivered-project-design.md`. Every task's requirements include it.
- **Target version:** v2.2.395.
- **CI is a COMMAND:** `C:\Python314\python.exe scripts\ci_run.py`. **Never create `.github/workflows/`.**
- **Every fix ships with a regression test that fails on the old tree on ASSERTIONS, not imports.** New readers are reached with `getattr(module, "name", None)` so the module imports cleanly on the old tree.
- **Line endings:** `agentkernel/**` and `docs/**` are CRLF with no BOM and no lone LF. A file created with the `write` tool is LF — convert it with `C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\to_crlf2.py <path>` (one path per call). `control-plane/**` is LF; the `edit` tool preserves whatever the file already has.
- **New kernel modules MUST be added to `scripts/deploy_manifest.py` PAIRS** or CI's drift check fails.
- **On the HOST, `subprocess.run(..., text=True)` defaults to cp1252** — always pass `encoding="utf-8", errors="replace"`.
- **Commit messages** go through `write_commit_msg.py <src>` then `git commit -F .git/COMMIT_MSG`. Never `git commit -m`. No `Co-Authored-By`.
- **A refusal changes nothing:** no piece is re-opened, no version moves, and it never looks like a delivery.
- **The kernel does not guess.** No `run:` declaration means no preview — never an inferred command.
- **Deploy is NOT part of this plan.** The image grows by roughly 400–600 MB and a redeploy interrupts in-flight model work. Ask the operator first.

---

## File Structure

| File | Responsibility |
|---|---|
| `agentkernel/agentkernel/brief.py` (modify) | Parse the `run:` key out of the `Deliverable contract:` block. |
| `agentkernel/agentkernel/preview.py` (create) | The allowlist, the child program, the fact collector, the verdict classifier, the file mapper, the repair path and the round cap. One module, one purpose: "does the delivered project run". |
| `agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py` (create) | Every regression test for this version. Tasks append their own classes to it. |
| `scripts/deploy_manifest.py` (modify) | Ship `preview.py` to the container. |
| `control-plane/Dockerfile`, `company-image/Dockerfile` (modify) | Install Playwright and the headless browser. |
| `company-image/app/main.py` (modify) | `POST` and `GET /api/tasks/{task_id}/preview`. |
| `control-plane/app/v2_api.py` (modify) | `POST` and `GET /api/v2/threads/{thread_id}/preview`. |
| `dashboard/src/v2/lib/api.ts` (modify) | `previewThread` / `lastPreview` helpers. |
| `dashboard/src/v2/components/ChangesPanel.tsx` (modify) | The Preview button and the verdict panel; rename the old per-file "preview" to "open file". |
| `docs/mvp-hardening.md`, `CHANGELOG.md` (modify) | §11.68 and the v2.2.395 entry. |

---

### Task 1: The contract declares how the project starts

**Files:**
- Modify: `agentkernel/agentkernel/brief.py:566-623` (`declared_contract`)
- Test: `agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py` (create)

**Interfaces:**
- Consumes: nothing.
- Produces: `brief.declared_contract(text) -> dict` may now carry `"run": str`. `brief.contract_for(spec) -> dict` carries it through, because it does `out.update({k: v for k, v in declared.items() if v})` at `brief.py:713` and a non-empty string passes that filter. `brief.contract_checks(contract)` deliberately does NOT emit anything for `run` — the preview is operator-triggered, not a machine check at the hand-over gate.

- [ ] **Step 1: Write the failing test**

Create `agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py`:

```python
"""v2.2.395 -- A PREVIEW THAT RUNS THE DELIVERED PROJECT.

A delivered job is never executed before it ships: QC's tool allowlist is
exactly {qc_verdict, send_message, update_task} (prompts.py:530). The stock
dashboard job (345e8da2) shipped a frontend nobody ever opened in a browser,
and its /api/quote/AAPL answers 502 because Yahoo rate-limits this host -- a
project that is not broken and an internet that is.

So the preview runs the delivered project and reports facts. The project
DECLARES how it starts; the kernel does not guess.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class TestTheRunDeclaration(unittest.TestCase):
    """The contract carries how the project starts."""

    def test_a_brief_can_declare_how_the_project_runs(self) -> None:
        from agentkernel import brief
        text = (
            "Build a meeting cost calculator.\n\n"
            "Deliverable contract:\n"
            "  files: index.html, styles.css, app.js\n"
            "  entry: index.html\n"
            "  run: static\n")
        got = brief.declared_contract(text)
        self.assertEqual(
            "static", got.get("run"),
            "a brief that declares `run: static` must reach the kernel as "
            "run='static'; without it there is no preview at all: %r" % got)

    def test_a_brief_that_declares_nothing_has_no_run(self) -> None:
        from agentkernel import brief
        got = brief.declared_contract("Build a logo.\n")
        self.assertNotIn(
            "run", got,
            "a brief with no contract block must not invent a run command")

    def test_the_run_survives_the_one_reader(self) -> None:
        from agentkernel import brief
        spec = {"brief": ("Deliverable contract:\n"
                          "  files: index.html\n"
                          "  entry: index.html\n"
                          "  run: static\n")}
        self.assertEqual("static", brief.contract_for(spec).get("run"),
                         "contract_for is THE reader; a run the parser found "
                         "must not be dropped on the way through")

    def test_a_run_is_not_a_machine_check(self) -> None:
        """The preview is the operator's button, not a hand-over gate."""
        from agentkernel import brief
        checks = brief.contract_checks(
            {"entry": "index.html", "run": "static"})
        self.assertNotIn("run", checks,
                         "the run declaration leaked into the machine checks: "
                         "a job would be failed at the gate for a command "
                         "nobody pressed")
        self.assertIn("runs", checks,
                      "the existing entry-point check must still be emitted")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: 3 failed, 1 passed. The three failures are assertion failures (`got.get("run")` is `None`, `"run" not in got` passes vacuously — so `test_a_brief_that_declares_nothing_has_no_run` passes on the old tree; that is correct and expected). **0 errors.**

- [ ] **Step 3: Write the minimal implementation**

In `agentkernel/agentkernel/brief.py`, inside `declared_contract`, add one branch after the `entry` branch at line 608-609:

```python
        elif key in ("run", "how_to_run", "start"):
            # v2.2.395. HOW THE PROJECT STARTS, DECLARED.
            #
            # The preview runs the delivered project. The kernel does not
            # guess what the project is: a wrong guess produces a false
            # "broken" and sends the agents back to fix a project that
            # works. So the command is DECLARED, and the reader in
            # ``preview.py`` refuses anything outside its allowlist.
            out["run"] = value.strip().strip("`\"'")
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: 4 passed.

- [ ] **Step 5: Convert and commit**

```powershell
C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\to_crlf2.py agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py
C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\to_crlf2.py agentkernel/agentkernel/brief.py
```

Write the message to `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_2395_a.txt`, then:

```powershell
C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\write_commit_msg.py C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_2395_a.txt
git add agentkernel/agentkernel/brief.py agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py
git commit -F .git/COMMIT_MSG
```

---

### Task 2: The verdict classifier

**Files:**
- Create: `agentkernel/agentkernel/preview.py`
- Test: `agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py` (append)

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `preview.CLEAN = "clean"`, `preview.BROKEN = "broken"`, `preview.EXTERNAL = "external"`
  - `preview.the_verdict(facts: dict) -> dict` returning `{"verdict": str, "reasons": list[str], "external": list[str]}`
  - `preview.the_files_that_failed(facts: dict, job_dir: str | Path) -> list[str]` returning job-relative POSIX paths, newest-first-seen, deduplicated.

The `facts` dict the classifier reads (produced by Task 3's child, and hand-built by these tests):

```python
{
  "started": bool,           # did the app answer on its port at all
  "entry_url": str,
  "entry_status": int,       # 0 when navigation failed
  "navigation_error": str,
  "own_host": str,           # "127.0.0.1:PORT"
  "page_errors": [str],      # uncaught JS exceptions, with their stacks
  "console_errors": [str],   # console messages of type error
  "failed_requests": [       # every request that failed or answered >= 400
      {"url": str, "status": int, "failure": str, "body": str}
  ],
  "dom": {"title": str, "text_length": int, "elements": int},
}
```

- [ ] **Step 1: Write the failing test**

Append to the test file:

```python
def _facts(**over):
    """A clean run, with whatever the test needs to change."""
    facts = {
        "started": True,
        "entry_url": "http://127.0.0.1:8123/index.html",
        "entry_status": 200,
        "navigation_error": "",
        "own_host": "127.0.0.1:8123",
        "page_errors": [],
        "console_errors": [],
        "failed_requests": [],
        "dom": {"title": "Meeting cost", "text_length": 412, "elements": 37},
    }
    facts.update(over)
    return facts


class TestTheVerdict(unittest.TestCase):
    """The three classes, and the one rule that keeps a rate limit honest."""

    def test_a_clean_run_is_clean(self) -> None:
        from agentkernel import preview
        fn = getattr(preview, "the_verdict", None)
        self.assertIsNotNone(fn, "there is no verdict reader at all")
        self.assertEqual(preview.CLEAN, fn(_facts())["verdict"])

    def test_an_app_that_never_started_is_broken(self) -> None:
        from agentkernel import preview
        got = preview.the_verdict(_facts(started=False))
        self.assertEqual(preview.BROKEN, got["verdict"])
        self.assertTrue(any("start" in r for r in got["reasons"]),
                        "the reason must say the app did not start: %r" % got)

    def test_an_entry_that_does_not_answer_is_broken(self) -> None:
        from agentkernel import preview
        self.assertEqual(
            preview.BROKEN,
            preview.the_verdict(_facts(entry_status=404))["verdict"])

    def test_an_uncaught_exception_is_broken(self) -> None:
        from agentkernel import preview
        got = preview.the_verdict(
            _facts(page_errors=["TypeError: x is not a function\n"
                                "    at http://127.0.0.1:8123/app.js:12:9"]))
        self.assertEqual(preview.BROKEN, got["verdict"])

    def test_a_console_error_is_broken(self) -> None:
        from agentkernel import preview
        got = preview.the_verdict(
            _facts(console_errors=["Uncaught ReferenceError: $ is not defined"]))
        self.assertEqual(preview.BROKEN, got["verdict"])

    def test_a_resource_console_error_is_not_counted_twice(self) -> None:
        """A failed request already names itself in the console."""
        from agentkernel import preview
        got = preview.the_verdict(_facts(
            console_errors=["Failed to load resource: the server responded "
                            "with a status of 429"],
            failed_requests=[{"url": "http://127.0.0.1:8123/api/quote/AAPL",
                              "status": 502, "failure": "",
                              "body": '{"error":"HTTP 429 from '
                                      'query1.finance.yahoo.com"}'}]))
        self.assertEqual(preview.EXTERNAL, got["verdict"],
                         "the console line and the failed request are ONE "
                         "failure, and it names an upstream: %r" % got)

    def test_an_empty_dom_is_broken(self) -> None:
        from agentkernel import preview
        got = preview.the_verdict(
            _facts(dom={"title": "", "text_length": 0, "elements": 0}))
        self.assertEqual(preview.BROKEN, got["verdict"])
        self.assertTrue(any("empty" in r.lower() for r in got["reasons"]))

    def test_a_cross_origin_failure_is_external(self) -> None:
        from agentkernel import preview
        got = preview.the_verdict(_facts(failed_requests=[
            {"url": "https://cdn.example.com/app.js", "status": 0,
             "failure": "net::ERR_NAME_NOT_RESOLVED", "body": ""}]))
        self.assertEqual(preview.EXTERNAL, got["verdict"])
        self.assertTrue(any("cdn.example.com" in r for r in got["external"]),
                        "the verdict must NAME the host that failed: %r" % got)

    def test_a_same_origin_failure_naming_an_upstream_host_is_external(self) -> None:
        """The live stock-dashboard case: the app answers 502 and says why."""
        from agentkernel import preview
        got = preview.the_verdict(_facts(failed_requests=[
            {"url": "http://127.0.0.1:8123/api/quote/AAPL", "status": 502,
             "failure": "",
             "body": '{"error":"HTTP 429 from query1.finance.yahoo.com"}'}]))
        self.assertEqual(preview.EXTERNAL, got["verdict"])

    def test_a_same_origin_failure_naming_another_status_is_external(self) -> None:
        """The app answered 502 and its body names a DIFFERENT status."""
        from agentkernel import preview
        got = preview.the_verdict(_facts(failed_requests=[
            {"url": "http://127.0.0.1:8123/api/quote/AAPL", "status": 502,
             "failure": "", "body": '{"error":"HTTP 429 rate limited"}'}]))
        self.assertEqual(preview.EXTERNAL, got["verdict"])

    def test_a_same_origin_failure_with_no_cause_is_broken(self) -> None:
        """A 500 that explains nothing is the app's own fault."""
        from agentkernel import preview
        got = preview.the_verdict(_facts(failed_requests=[
            {"url": "http://127.0.0.1:8123/api/quote/AAPL", "status": 500,
             "failure": "", "body": '{"error":"internal error"}'}]))
        self.assertEqual(preview.BROKEN, got["verdict"],
                         "a 500 that names no upstream must send the agents "
                         "back: %r" % got)

    def test_an_app_repeating_its_own_status_is_broken(self) -> None:
        """A body that says 500 while the app answered 500 names nothing."""
        from agentkernel import preview
        got = preview.the_verdict(_facts(failed_requests=[
            {"url": "http://127.0.0.1:8123/api/x", "status": 500,
             "failure": "", "body": '{"error":"HTTP 500"}'}]))
        self.assertEqual(preview.BROKEN, got["verdict"])


class TestTheFilesThatFailed(unittest.TestCase):
    """The repair needs the FILES, and a URL is not a file."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.job = Path(self._tmp.name)
        (self.job / "app.js").write_text("x", encoding="utf-8")
        (self.job / "styles.css").write_text("x", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_failed_request_names_the_file_it_fetched(self) -> None:
        from agentkernel import preview
        fn = getattr(preview, "the_files_that_failed", None)
        self.assertIsNotNone(fn, "there is no file mapper, so a repair "
                                 "cannot know which piece to re-open")
        self.assertEqual(
            ["app.js"],
            fn(_facts(failed_requests=[
                {"url": "http://127.0.0.1:8123/app.js", "status": 404,
                 "failure": "", "body": ""}]), self.job))

    def test_an_exception_names_the_file_in_its_stack(self) -> None:
        from agentkernel import preview
        self.assertEqual(
            ["app.js"],
            preview.the_files_that_failed(
                _facts(page_errors=["TypeError: x\n    at "
                                    "http://127.0.0.1:8123/app.js:12:9"]),
                self.job))

    def test_a_url_that_is_not_a_file_names_nothing(self) -> None:
        from agentkernel import preview
        self.assertEqual(
            [],
            preview.the_files_that_failed(
                _facts(failed_requests=[
                    {"url": "http://127.0.0.1:8123/api/quote/AAPL",
                     "status": 500, "failure": "", "body": ""}]), self.job),
            "a server route is not a file in the job folder; inventing one "
            "would re-open a piece that owns nothing")

    def test_a_path_outside_the_job_is_not_a_file(self) -> None:
        from agentkernel import preview
        self.assertEqual(
            [],
            preview.the_files_that_failed(
                _facts(page_errors=["at http://127.0.0.1:8123/../secrets"]),
                self.job),
            "a traversal must never name a file outside the job folder")
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: the new classes fail. `getattr(preview, ...)` is `None` on the old tree, so the module-not-found errors must NOT appear — that is why `the_verdict` and `the_files_that_failed` are reached through `getattr`. If you see `ModuleNotFoundError: agentkernel.preview`, the test file is wrong, not the tree.

- [ ] **Step 3: Write the minimal implementation**

Create `agentkernel/agentkernel/preview.py`:

```python
"""DOES THE DELIVERED PROJECT ACTUALLY RUN? v2.2.395.

A delivered job is never executed before it ships: QC's tool allowlist is
exactly ``{qc_verdict, send_message, update_task}`` (``prompts.py:530``).
So a page that throws on load, or a button wired to nothing, is delivered
and nobody knows.

This module is the ONE reader of "does it run". It has three parts:

* the CHILD -- a separate process, exactly like ``endpoint.py``'s, that
  boots the declared command, drives a headless browser against it, kills
  it, and prints one JSON object of FACTS;
* ``the_verdict`` -- the pure classifier over those facts;
* the repair path -- one revision piece per failing file, capped.

THE THREE VERDICTS

* ``clean``    -- every fact passed.
* ``broken``   -- the app did not start, the entry did not answer, script
  threw, a console error, an unexplained same-origin failure, or an empty
  DOM. THIS is what sends the agents back.
* ``external`` -- the only failures are somebody else's: a cross-origin
  host, or a same-origin failure whose body NAMES the upstream. The live
  stock-dashboard job answers 502 with ``{"error":"HTTP 429 ..."}`` because
  Yahoo rate-limits this host. That project is not broken, and sending the
  agents back would burn a round on the internet.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

CLEAN = "clean"
BROKEN = "broken"
EXTERNAL = "external"

#: A host in a response body. A dot is required, so "error" is not a host.
_A_HOST = re.compile(r"\b([a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)+)\b",
                     re.IGNORECASE)

#: A status code in a response body.
_A_STATUS = re.compile(r"\b(?:HTTP[/ ]?)?([45][0-9]{2})\b", re.IGNORECASE)

#: The console line Chromium prints for a failed request. It is attributed
#: to the request it names, so one failure is not counted twice.
_A_RESOURCE_LINE = re.compile(r"failed to load resource", re.IGNORECASE)


def _is_cross_origin(url: str, own_host: str) -> bool:
    try:
        host = urlparse(str(url or "")).netloc.lower()
    except Exception:  # noqa: BLE001 -- a broken URL is not a crash
        return False
    return bool(host) and host != str(own_host or "").lower()


def _names_an_upstream(body: str, own_host: str, own_status: int) -> bool:
    """Does this failure body blame somebody other than the app itself?

    Two ways, and only two:

    * it names a HOST that is not the app's own origin, or
    * it names a STATUS that is not the status the app answered -- the
      live case is an app answering 502 with a body that says 429.

    A body that says "HTTP 500" while the app answered 500 names nothing:
    the app is repeating itself, and that is the app's own fault.
    """
    text = str(body or "")
    if not text:
        return False
    for host in _A_HOST.findall(text):
        if host.lower() != str(own_host or "").lower():
            return True
    for status in _A_STATUS.findall(text):
        if int(status) != int(own_status or 0):
            return True
    return False


def the_verdict(facts: dict[str, Any]) -> dict[str, Any]:
    """THE classifier. Pure: facts in, verdict out."""
    facts = facts if isinstance(facts, dict) else {}
    reasons: list[str] = []
    external: list[str] = []

    if not facts.get("started"):
        reasons.append("the project did not start")
    status = int(facts.get("entry_status") or 0)
    if facts.get("navigation_error"):
        reasons.append("the entry page did not load: %s"
                       % str(facts["navigation_error"])[:200])
    elif facts.get("started") and not (200 <= status < 400):
        reasons.append("the entry page answered %s" % status)

    for err in facts.get("page_errors") or []:
        reasons.append("the page threw: %s" % str(err).splitlines()[0][:200])

    failed = [f for f in (facts.get("failed_requests") or [])
              if isinstance(f, dict)]
    for line in facts.get("console_errors") or []:
        if _A_RESOURCE_LINE.search(str(line)) and failed:
            # The request it names is already in the list below.
            continue
        reasons.append("the console shows an error: %s" % str(line)[:200])

    own_host = str(facts.get("own_host") or "")
    for req in failed:
        url = str(req.get("url") or "")
        code = int(req.get("status") or 0)
        if _is_cross_origin(url, own_host):
            external.append("an outside host failed: %s (%s)"
                            % (url, str(req.get("failure") or code or "failed")))
            continue
        if _names_an_upstream(req.get("body", ""), own_host, code):
            external.append("the project could not reach an outside service, "
                            "and its own answer says so: %s" % url)
            continue
        reasons.append("a request to the project failed: %s (%s)"
                       % (url, str(req.get("failure") or code or "failed")))

    dom = facts.get("dom") or {}
    if facts.get("started") and not reasons:
        if int(dom.get("text_length") or 0) == 0 and \
                int(dom.get("elements") or 0) == 0:
            reasons.append("the page is empty: no text and no elements")

    if reasons:
        return {"verdict": BROKEN, "reasons": reasons, "external": external}
    if external:
        return {"verdict": EXTERNAL, "reasons": [], "external": external}
    return {"verdict": CLEAN, "reasons": [], "external": []}


def _the_path_of(url: str) -> str:
    try:
        return urlparse(str(url or "")).path.lstrip("/")
    except Exception:  # noqa: BLE001
        return ""


def the_files_that_failed(facts: dict[str, Any],
                          job_dir: str | Path) -> list[str]:
    """The FILES of the job the facts point at, job-relative, POSIX.

    A URL is not a file: ``/api/quote/AAPL`` is a route the project
    serves, and no piece owns it. Only a path that really exists inside
    the job folder is named, and a path that escapes the folder is never
    named.
    """
    facts = facts if isinstance(facts, dict) else {}
    try:
        root = Path(job_dir).resolve()
    except Exception:  # noqa: BLE001
        return []
    out: list[str] = []
    seen: set[str] = set()

    def _consider(url: str) -> None:
        rel = _the_path_of(url)
        if not rel:
            return
        try:
            candidate = (root / rel).resolve()
        except Exception:  # noqa: BLE001
            return
        if root not in candidate.parents and candidate != root:
            return
        if not candidate.is_file():
            return
        name = candidate.relative_to(root).as_posix()
        if name not in seen:
            seen.add(name)
            out.append(name)

    for err in facts.get("page_errors") or []:
        for url in re.findall(r"https?://[^\s)\"']+", str(err)):
            _consider(url)
    for req in facts.get("failed_requests") or []:
        if isinstance(req, dict):
            _consider(str(req.get("url") or ""))
    return out
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: all passed.

- [ ] **Step 5: Convert and commit**

```powershell
C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\to_crlf2.py agentkernel/agentkernel/preview.py
C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\to_crlf2.py agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py
```

Then `write_commit_msg.py` + `git add` both files + `git commit -F .git/COMMIT_MSG`.

---

### Task 3: The child that runs the project and collects the facts

**Files:**
- Modify: `agentkernel/agentkernel/preview.py`
- Test: `agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py` (append)

**Interfaces:**
- Consumes: `the_verdict`, `the_files_that_failed`, `CLEAN/BROKEN/EXTERNAL` from Task 2; the `run` key from Task 1.
- Produces:
  - `preview.THE_RUN_COMMANDS` — the allowlist, a `frozenset` of `{"static", "uvicorn"}`.
  - `preview.the_refusal_of_a_run(run: str, entry: str) -> str` — `""` when the declaration is acceptable, otherwise the sentence the operator is shown.
  - `preview.the_command_for(run: str, entry: str, job_dir: str, port: int) -> list[str] | None` — the argv, or `None` when refused.
  - `preview.the_child_environment(job_dir: str) -> dict[str, str]` — the scrubbed env.
  - `preview.a_free_port() -> int`
  - `preview.the_preview_runs(job_dir, run, entry, *, timeout_s=PREVIEW_TIMEOUT_S) -> dict` — returns the facts dict plus `"verdict"` and `"files"`.

- [ ] **Step 1: Write the failing test**

Append to the test file:

```python
class TestTheAllowlist(unittest.TestCase):
    """The kernel does not guess, and it does not run a shell."""

    def test_a_declared_static_run_is_accepted(self) -> None:
        from agentkernel import preview
        fn = getattr(preview, "the_refusal_of_a_run", None)
        self.assertIsNotNone(fn, "there is no allowlist reader, so anything "
                                 "a brief types would be executed")
        self.assertEqual("", fn("static", "index.html"))

    def test_a_declared_uvicorn_run_is_accepted(self) -> None:
        from agentkernel import preview
        self.assertEqual("", preview.the_refusal_of_a_run(
            "uvicorn server.main:app", "server/main.py"))

    def test_no_declaration_is_refused_by_name(self) -> None:
        from agentkernel import preview
        reason = preview.the_refusal_of_a_run("", "index.html")
        self.assertIn("run:", reason)
        self.assertIn("no preview", reason.lower())

    def test_a_command_outside_the_allowlist_is_refused_by_name(self) -> None:
        from agentkernel import preview
        for bad in ("npm start", "rm -rf /", "python main.py",
                    "static; curl http://evil"):
            reason = preview.the_refusal_of_a_run(bad, "index.html")
            self.assertTrue(reason, "this must be refused, not attempted: %r" % bad)
            self.assertIn(bad.split()[0], reason,
                          "the refusal must NAME what was asked for: %r" % bad)

    def test_a_static_run_needs_an_html_entry(self) -> None:
        from agentkernel import preview
        reason = preview.the_refusal_of_a_run("static", "report.pdf")
        self.assertTrue(reason, "static cannot serve a PDF as a page")

    def test_a_uvicorn_run_must_name_a_module_and_an_attribute(self) -> None:
        from agentkernel import preview
        self.assertTrue(preview.the_refusal_of_a_run("uvicorn server", "x.py"))
        self.assertTrue(preview.the_refusal_of_a_run(
            "uvicorn a:b:c", "x.py"))


class TestTheChildEnvironment(unittest.TestCase):
    """The customer's app must not inherit the operator's secrets."""

    def test_no_agent_corp_variable_survives(self) -> None:
        from agentkernel import preview
        fn = getattr(preview, "the_child_environment", None)
        self.assertIsNotNone(fn)
        os.environ["AGENT_CORP_API_KEY"] = "super-secret"
        os.environ["OPENAI_API_KEY"] = "also-secret"
        try:
            env = fn("/tmp/job")
        finally:
            os.environ.pop("AGENT_CORP_API_KEY", None)
            os.environ.pop("OPENAI_API_KEY", None)
        for name in env:
            self.assertFalse(
                name.startswith("AGENT_CORP"),
                "the child inherited %s -- the operator's key would be "
                "readable by the customer's page" % name)
        self.assertNotIn("OPENAI_API_KEY", env)

    def test_the_browser_path_survives(self) -> None:
        """Without it the child finds no browser and every run is broken."""
        from agentkernel import preview
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "/ms-playwright"
        try:
            env = preview.the_child_environment("/tmp/job")
        finally:
            os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
        self.assertEqual("/ms-playwright", env.get("PLAYWRIGHT_BROWSERS_PATH"))
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: the two new classes fail on assertions. **0 errors.**

- [ ] **Step 3: Write the implementation**

Append to `agentkernel/agentkernel/preview.py`:

```python
#: What a project may DECLARE. Anything else is refused by name.
THE_RUN_COMMANDS = frozenset({"static", "uvicorn"})

#: How long the whole child may take: boot, load, settle, collect.
PREVIEW_TIMEOUT_S = 90

#: How long the app gets to answer on its port before it is "did not start".
START_TIMEOUT_S = 20

#: How long the page is left to settle after load, in milliseconds.
SETTLE_MS = 1500

#: The variables the child may see. Everything else -- the operator's key,
#: every provider key, the whole control-plane environment -- is dropped.
_CHILD_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "TMPDIR", "HOME",
                   "PLAYWRIGHT_BROWSERS_PATH", "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD")

_A_UVICORN_TARGET = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$")


def the_refusal_of_a_run(run: str, entry: str) -> str:
    """The sentence that refuses a declaration, or "" when it is acceptable."""
    text = str(run or "").strip()
    if not text:
        return ("this project declares no `run:` line, so there is no "
                "preview: the kernel does not guess how a project starts. "
                "Add `run: static` or `run: uvicorn <module>:<attr>` to the "
                "brief's Deliverable contract block.")
    head = text.split()[0].lower()
    if head not in THE_RUN_COMMANDS:
        return ("this preview cannot run `%s`: it runs only %s. The kernel "
                "does not run a shell, so a command it does not know is "
                "refused rather than attempted."
                % (text, " and ".join(sorted(THE_RUN_COMMANDS))))
    if head == "static":
        if not str(entry or "").lower().endswith((".html", ".htm")):
            return ("`run: static` serves the job folder as pages, but the "
                    "entry `%s` is not an HTML file." % str(entry or "(none)"))
        return ""
    target = text[len(head):].strip()
    if not _A_UVICORN_TARGET.match(target):
        return ("`run: uvicorn` must name one module and one attribute, as "
                "`uvicorn server.main:app`; this says `%s`." % text)
    return ""


def the_command_for(run: str, entry: str, job_dir: str,
                    port: int) -> list[str] | None:
    """The argv for a declared run, or None when it is refused."""
    import sys

    if the_refusal_of_a_run(run, entry):
        return None
    head = str(run).split()[0].lower()
    if head == "static":
        return [sys.executable, "-m", "http.server", str(port),
                "--bind", "127.0.0.1"]
    target = str(run)[len(head):].strip()
    return [sys.executable, "-m", "uvicorn", target,
            "--app-dir", str(job_dir), "--host", "127.0.0.1",
            "--port", str(port)]


def the_child_environment(job_dir: str) -> dict[str, str]:
    """The WHOLE environment the child sees. Nothing is inherited by default."""
    env = {name: os.environ[name] for name in _CHILD_ENV_KEYS
           if os.environ.get(name)}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["HOME"] = str(job_dir)
    env["PYTHONUNBUFFERED"] = "1"
    return env


def a_free_port() -> int:
    """A port nothing is listening on, right now."""
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


#: The child program. It is a separate PROCESS on purpose: the deliverable
#: is the customer's code, and the kernel must not run it inside itself.
_CHILD = r'''
import json
import os
import subprocess
import sys
import time
import urllib.request

MARK = "__AGENT_CORP_PREVIEW__"


def _wait_for(port, seconds):
    deadline = time.time() + seconds
    url = "http://127.0.0.1:%d/" % port
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return True
        except Exception:
            time.sleep(0.25)
    return False


def _the_url_of(port, entry):
    path = str(entry or "index.html").lstrip("/")
    return "http://127.0.0.1:%d/%s" % (port, path)


def main():
    job_dir, command, port, entry = sys.argv[1], json.loads(sys.argv[2]), \
        int(sys.argv[3]), sys.argv[4]
    out = {"started": False, "entry_url": _the_url_of(port, entry),
           "entry_status": 0, "navigation_error": "", "own_host":
           "127.0.0.1:%d" % port, "page_errors": [], "console_errors": [],
           "failed_requests": [],
           "dom": {"title": "", "text_length": 0, "elements": 0}}
    proc = subprocess.Popen(command, cwd=job_dir, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        out["started"] = _wait_for(port, float(os.environ.get(
            "PREVIEW_START_S", "20")))
        if not out["started"]:
            print(MARK + json.dumps(out))
            return
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])
            page = browser.new_page()
            page.on("pageerror", lambda e: out["page_errors"].append(str(e)))
            page.on("console", lambda m: out["console_errors"].append(m.text)
                    if m.type == "error" else None)

            def _failed(request):
                out["failed_requests"].append(
                    {"url": request.url, "status": 0,
                     "failure": str(request.failure or ""), "body": ""})
            page.on("requestfailed", _failed)

            def _answered(response):
                if response.status < 400:
                    return
                body = ""
                try:
                    body = response.text()[:2000]
                except Exception:
                    body = ""
                out["failed_requests"].append(
                    {"url": response.url, "status": response.status,
                     "failure": "", "body": body})
            page.on("response", _answered)

            try:
                resp = page.goto(out["entry_url"], wait_until="load",
                                 timeout=30000)
                out["entry_status"] = int(resp.status) if resp else 0
            except Exception as exc:
                out["navigation_error"] = "%s: %s" % (type(exc).__name__, exc)
            page.wait_for_timeout(1500)
            try:
                out["dom"] = page.evaluate(
                    "() => ({title: document.title || '', "
                    "text_length: (document.body && document.body.innerText "
                    "|| '').length, "
                    "elements: document.body ? "
                    "document.body.querySelectorAll('*').length : 0})")
            except Exception:
                pass
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    print(MARK + json.dumps(out))


main()
'''


def _the_answer_of(stdout: str) -> dict[str, Any] | None:
    for line in (stdout or "").splitlines():
        if line.startswith("__AGENT_CORP_PREVIEW__"):
            try:
                return json.loads(line[len("__AGENT_CORP_PREVIEW__"):])
            except Exception:  # noqa: BLE001
                return None
    return None


def the_preview_runs(job_dir: str | Path, run: str, entry: str,
                     *, timeout_s: int = PREVIEW_TIMEOUT_S) -> dict[str, Any]:
    """Run the declared command and report the facts. Never raises."""
    import json as _json
    import subprocess
    import sys

    refusal = the_refusal_of_a_run(run, entry)
    if refusal:
        return {"ran": False, "refusal": refusal, "verdict": "", "files": [],
                "reasons": [], "external": [], "facts": {}}
    folder = Path(job_dir)
    if not folder.is_dir():
        return {"ran": False,
                "refusal": "the job folder is not there, so there is nothing "
                           "to run",
                "verdict": "", "files": [], "reasons": [], "external": [],
                "facts": {}}
    port = a_free_port()
    command = the_command_for(run, entry, str(folder), port)
    if command is None:
        return {"ran": False, "refusal": the_refusal_of_a_run(run, entry),
                "verdict": "", "files": [], "reasons": [], "external": [],
                "facts": {}}
    env = the_child_environment(str(folder))
    env["PREVIEW_START_S"] = str(START_TIMEOUT_S)
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-c", _CHILD, str(folder),
             _json.dumps(command), str(port), str(entry or "index.html")],
            cwd=str(folder), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return {"ran": False,
                "refusal": "the preview did not finish within %ds" % timeout_s,
                "verdict": "", "files": [], "reasons": [], "external": [],
                "facts": {}}
    except Exception:  # noqa: BLE001 -- a check must never crash
        return {"ran": False, "refusal": "the preview could not be run here",
                "verdict": "", "files": [], "reasons": [], "external": [],
                "facts": {}}
    facts = _the_answer_of(completed.stdout or "")
    if facts is None:
        tail = (completed.stderr or "").strip().splitlines()
        return {"ran": False,
                "refusal": "the preview could not be run here"
                           + (": " + tail[-1][:300] if tail else ""),
                "verdict": "", "files": [], "reasons": [], "external": [],
                "facts": {}}
    judged = the_verdict(facts)
    return {"ran": True, "refusal": "", "verdict": judged["verdict"],
            "reasons": judged["reasons"], "external": judged["external"],
            "files": the_files_that_failed(facts, folder), "facts": facts}
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: all passed. **These tests need no browser** — they exercise the allowlist and the environment builder only.

- [ ] **Step 5: Convert, add to the manifest, commit**

Add to `scripts/deploy_manifest.py` PAIRS, beside the `endpoint.py` entry at line 63:

```python
    # v2.2.395: THE PREVIEW THAT RUNS THE DELIVERED PROJECT. The one
    # reader of "does it run". A module that is not in this list does not
    # reach the container, and the Preview button would answer "the
    # preview could not be run here" for ever.
    ("agentkernel/agentkernel/preview.py", f"{KERNEL}/preview.py"),
```

Then convert `preview.py` to CRLF, and commit `preview.py`, the test and `deploy_manifest.py`.

---

### Task 4: The image carries a browser

**Files:**
- Modify: `control-plane/Dockerfile`
- Modify: `company-image/Dockerfile`

**Interfaces:**
- Consumes: `preview.the_child_environment` from Task 3, which passes `PLAYWRIGHT_BROWSERS_PATH` through and nothing else.
- Produces: an image where `python -c "from playwright.sync_api import sync_playwright"` succeeds and `chromium-headless-shell` is on disk at `PLAYWRIGHT_BROWSERS_PATH`.

- [ ] **Step 1: Add the browser to the control-plane image**

In `control-plane/Dockerfile`, after the Pillow block (line 41) and before the role_cards copy:

```dockerfile
# v2.2.395. THE PREVIEW RUNS THE DELIVERED PROJECT, AND A PREVIEW NEEDS
# A BROWSER.
#
# The kernel runs in THIS container: the companies are SUBPROCESSES of the
# control plane (USE_DOCKER is false), so the preview's child process
# imports playwright from THIS image's site-packages.
#
# chromium-headless-shell, not chromium: the preview collects FACTS, and a
# screenshot nobody can see is not a fact -- the local model reports
# modalities.vision = false.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN pip install --no-cache-dir "playwright>=1.49,<2" && \
    playwright install --with-deps chromium-headless-shell
```

- [ ] **Step 2: Add the same block to the company image**

In `company-image/Dockerfile`, after the Pillow block (line 22), the identical `ENV` + `RUN` pair with the same comment. Docker-mode companies are off on this stack, but a company image without the browser would answer "the preview could not be run here" for ever.

- [ ] **Step 3: Build the control-plane image and prove the browser is there**

Run (ask the operator first — this is a local build, not a deploy):

```powershell
docker build -f control-plane/Dockerfile -t agent-corp-control-plane:preview-test .
```

Expected: exit 0.

- [ ] **Step 4: Run a real preview inside the built image**

```powershell
docker run --rm agent-corp-control-plane:preview-test python -c "from playwright.sync_api import sync_playwright; p = sync_playwright().start(); b = p.chromium.launch(args=['--no-sandbox']); print('BROWSER OK', b.version); b.close(); p.stop()"
```

Expected: a line starting `BROWSER OK`. If this fails, **stop**: the image task is not done, and no later task can be verified.

- [ ] **Step 5: Commit**

`control-plane/Dockerfile` and `company-image/Dockerfile` are LF — do NOT run `to_crlf2.py` on them. `git add` both, then `git commit -F .git/COMMIT_MSG`.

---

### Task 5: The company route

**Files:**
- Modify: `company-image/app/main.py` (add after `create_change`, line 1563)
- Test: `agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py` (append)

**Interfaces:**
- Consumes: `preview.the_preview_runs`, `preview.the_refusal_of_a_run`, `brief.contract_for`, `agentkernel.paths.resolve_company_root`.
- Produces: `POST /api/tasks/{task_id}/preview` returning `{"task_id", "verdict", "reasons", "external", "files", "rounds_used", "rounds_allowed", "repaired", "refusal"}`, and `GET /api/tasks/{task_id}/preview` returning the last recorded verdict (or `{"verdict": ""}` when there is none). Both raise `HTTPException(409, ...)` on a refusal and `HTTPException(404, "task not found")` for an unknown job.

- [ ] **Step 1: Write the failing test**

Append to the test file:

```python
class TestTheRefusalIsNotADelivery(unittest.TestCase):
    """A refused preview must not look like a run."""

    def test_a_job_that_is_not_delivered_is_refused(self) -> None:
        from agentkernel import preview
        fn = getattr(preview, "the_refusal_of_a_job", None)
        self.assertIsNotNone(fn, "there is no job-state gate, so a preview "
                                 "could run a job that is still working")
        self.assertIn("still", fn("in_progress").lower())
        self.assertEqual("", fn("delivered"))
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: 1 failed (assertion: `fn` is `None`).

- [ ] **Step 3: Add the gate to `preview.py`**

```python
def the_refusal_of_a_job(state: str) -> str:
    """The sentence that refuses a job state, or "" when a preview may run."""
    value = str(state or "").strip().lower()
    if value == "delivered":
        return ""
    if value in ("retired", "declined"):
        return ("this job is %s, so there is nothing to preview" % value)
    return ("this job is still %s -- wait for it to ship before previewing "
            "it" % (value or "running"))
```

- [ ] **Step 4: Add the routes to `company-image/app/main.py`**

After `create_change` (ends line 1563):

```python
# ---- v2.2.395: the PREVIEW that runs the delivered project ----
#
# The decision of WHAT happens is in the kernel (``agentkernel.preview``),
# not here: this endpoint reports what the kernel saw.


@app.post("/api/tasks/{task_id}/preview")
async def preview_task(task_id: str):
    """Run the delivered project and report what happened."""
    import time as _time

    from agentkernel import preview as _preview
    from agentkernel import brief as _brief
    from agentkernel import paths as _paths
    from agentkernel.preview import open_a_preview

    s = _state()
    company_id = s.config.get("id") or os.environ.get("COMPANY_ID", "unknown")
    t = s.tasks.get(task_id)
    if not t:
        raise HTTPException(404, "task not found")

    state = str(getattr(getattr(t, "state", None), "value", "") or "")
    refusal = _preview.the_refusal_of_a_job(state)
    if refusal:
        raise HTTPException(409, refusal)

    spec = getattr(t, "spec", None) or {}
    contract = _brief.contract_for(spec)
    run = str(contract.get("run") or "")
    entry = str(contract.get("entry") or "")
    refusal = _preview.the_refusal_of_a_run(run, entry)
    if refusal:
        raise HTTPException(409, refusal)

    job_dir = (_paths.resolve_company_root(company_id) / "workspace" / "jobs"
               / task_id)
    answer = _preview.the_preview_runs(job_dir, run, entry)
    if not answer.get("ran"):
        raise HTTPException(409, str(answer.get("refusal") or
                                     "the preview could not be run"))

    result = await open_a_preview(
        company_id=company_id, task_id=task_id, answer=answer,
        tasks=s.tasks, bus=s.bus)
    result["task_id"] = task_id
    result["at"] = _time.time()
    return result


@app.get("/api/tasks/{task_id}/preview")
def last_preview(task_id: str):
    """The last verdict this job recorded, so a reload does not lose it."""
    s = _state()
    t = s.tasks.get(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    spec = getattr(t, "spec", None) or {}
    return dict(spec.get("preview") or {"verdict": ""})
```

- [ ] **Step 5: Run the test to verify it passes**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: all passed.

- [ ] **Step 6: Commit**

`company-image/app/main.py` is LF — no conversion. Commit `preview.py` (converted to CRLF), the test and `company-image/app/main.py`.

---

### Task 6: The repair path and the cap

**Files:**
- Modify: `agentkernel/agentkernel/preview.py`
- Test: `agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py` (append)

**Interfaces:**
- Consumes: `changes.reconcile_versions`, `changes.current_version`, `changes.snapshot_version`, `changes._dispatch_revision`, `changes._job_relative`, `tools.writable_role_for`, `paths.the_pieces_that_named`, `paths.the_contract_of_a_file`, `paths.job_rel_path`, `bus._start_a_new_attempt`, `task.Subtask`, `task.SubtaskState`, `task.TaskState`.
- Produces: `preview.PREVIEW_ROUNDS_ALLOWED = 2` and `preview.open_a_preview(company_id, task_id, answer, tasks, bus) -> dict` — an `async` function returning `{"verdict", "reasons", "external", "files", "rounds_used", "rounds_allowed", "repaired", "refusal"}`.

**Why this is its own path and not `open_change_request`:** `open_change_request` refuses a job that is not terminal, and the first repair moves the job to `IN_PROGRESS` — so a second repair in the same round would be refused. A broken page that implicates two files could never be fixed through it. This path reuses the helpers and creates one revision piece per failing file.

- [ ] **Step 1: Write the failing test**

Append to the test file:

```python
class _DeliveredJob(unittest.TestCase):
    """A delivered job with two files and one piece each."""

    def setUp(self) -> None:
        import asyncio  # noqa: F401
        from agentkernel.bus import MessageBus
        from agentkernel.task import Subtask, SubtaskState, Task, TaskState
        from agentkernel.task_store import TaskStore

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.task = Task.new("job", spec={"brief": "Build it.",
                                          "deliverable_spec": {
                                              "required_files": ["index.html",
                                                                 "app.js"],
                                              "entry": "index.html",
                                              "run": "static"}},
                             created_by="OWNER")
        self.store.save(self.task)
        self.pieces = {}
        for rel in ("index.html", "app.js"):
            piece = Subtask.new(
                parent_id=self.task.id, assigned_to="Programmer",
                title=rel, final=(rel == "index.html"),
                spec={"brief": "Build %s" % rel,
                      "output_path": "jobs/%s/%s" % (self.task.id, rel)})
            piece.state = SubtaskState.PASSED
            piece.deliverable_path = "jobs/%s/%s" % (self.task.id, rel)
            self.store.save_subtask(piece)
            self.pieces[rel] = piece
        folder = (self.root / "companies" / self.cid / "workspace" / "jobs"
                  / self.task.id)
        folder.mkdir(parents=True, exist_ok=True)
        for rel in ("index.html", "app.js"):
            (folder / rel).write_text("placeholder\n", encoding="utf-8")
        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.store.save(self.task)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self._tmp.cleanup()

    def _open(self, verdict, files, reasons=None):
        import asyncio
        from agentkernel import preview
        return asyncio.run(preview.open_a_preview(
            company_id=self.cid, task_id=self.task.id,
            answer={"verdict": verdict, "files": files,
                    "reasons": reasons or ["the page threw"],
                    "external": []},
            tasks=self.store, bus=self.bus))


class TestTheRepair(_DeliveredJob):
    """A broken preview re-opens exactly the pieces that own the files."""

    def test_a_clean_preview_reopens_nothing(self) -> None:
        from agentkernel import preview
        got = self._open(preview.CLEAN, [])
        self.assertFalse(got["repaired"])
        self.assertEqual(0, got["rounds_used"])

    def test_an_external_preview_reopens_nothing_and_spends_no_round(self) -> None:
        from agentkernel import preview
        got = self._open(preview.EXTERNAL, ["app.js"])
        self.assertFalse(got["repaired"],
                         "an outside service failing must not send the "
                         "agents back: %r" % got)
        self.assertEqual(0, got["rounds_used"])

    def test_a_broken_preview_reopens_the_piece_that_owns_the_file(self) -> None:
        from agentkernel import preview
        got = self._open(preview.BROKEN, ["app.js"])
        self.assertTrue(got["repaired"])
        self.assertEqual(1, got["rounds_used"])
        subs = self.store.all_subtasks(parent_id=self.task.id)
        fresh = [s for s in subs if s.id not in
                 {p.id for p in self.pieces.values()}]
        self.assertEqual(1, len(fresh),
                         "exactly one revision piece must be born: %r" % got)
        self.assertEqual(self.pieces["app.js"].id, fresh[0].supersedes,
                         "the revision must supersede the piece that "
                         "produced app.js, not some other piece")

    def test_two_broken_files_open_two_pieces(self) -> None:
        from agentkernel import preview
        got = self._open(preview.BROKEN, ["index.html", "app.js"])
        self.assertTrue(got["repaired"])
        subs = self.store.all_subtasks(parent_id=self.task.id)
        fresh = [s for s in subs if s.id not in
                 {p.id for p in self.pieces.values()}]
        self.assertEqual(2, len(fresh),
                         "a two-file failure must open two pieces, or the "
                         "second file is never fixed: %r" % got)
        self.assertEqual(1, got["rounds_used"],
                         "two files in one preview is ONE round")

    def test_the_round_cap_stops_the_loop(self) -> None:
        from agentkernel import preview
        from agentkernel.task import TaskState
        self._open(preview.BROKEN, ["app.js"])
        self.task = self.store.get(self.task.id)
        self.task.transition(
            TaskState.IN_PROGRESS, by="CEO", force=True)
        self.task.transition(
            TaskState.DELIVERED, by="CEO", force=True)
        self.store.save(self.task)
        self._open(preview.BROKEN, ["app.js"])
        self.task = self.store.get(self.task.id)
        self.task.transition(
            TaskState.IN_PROGRESS, by="CEO", force=True)
        self.task.transition(
            TaskState.DELIVERED, by="CEO", force=True)
        self.store.save(self.task)
        third = self._open(preview.BROKEN, ["app.js"])
        self.assertFalse(third["repaired"],
                         "the cap is 2 rounds; the third must not rework")
        self.assertEqual(2, third["rounds_used"])
        self.assertEqual(preview.PREVIEW_ROUNDS_ALLOWED, third["rounds_allowed"])

    def test_the_failure_is_recorded_on_the_job(self) -> None:
        from agentkernel import preview
        self._open(preview.BROKEN, ["app.js"])
        self.task = self.store.get(self.task.id)
        recorded = (getattr(self.task, "spec", None) or {}).get("preview")
        self.assertTrue(recorded, "the verdict must survive a reload")
        self.assertEqual(preview.BROKEN, recorded.get("verdict"))

    def test_no_file_named_falls_back_to_the_entry(self) -> None:
        from agentkernel import preview
        got = self._open(preview.BROKEN, [])
        self.assertTrue(got["repaired"],
                        "a broken page whose facts name no file must still "
                        "go back to the drawing board")
        subs = self.store.all_subtasks(parent_id=self.task.id)
        fresh = [s for s in subs if s.id not in
                 {p.id for p in self.pieces.values()}]
        self.assertEqual(self.pieces["index.html"].id, fresh[0].supersedes,
                         "the fallback is the piece that produced the ENTRY")
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: the `TestTheRepair` class fails on assertions (`open_a_preview` missing, reached through `getattr`-free import — if you see `ImportError`, wrap the import in the test with `getattr(preview, "open_a_preview", None)` and assert it is not None first, exactly as Task 2 does).

- [ ] **Step 3: Write the repair path**

Append to `agentkernel/agentkernel/preview.py`:

```python
#: How many times a job may be sent back before the last delivery stands.
PREVIEW_ROUNDS_ALLOWED = 2


def _the_rounds_used(task: Any) -> int:
    spec = getattr(task, "spec", None) or {}
    try:
        return int(spec.get("preview_rounds") or 0)
    except (TypeError, ValueError):
        return 0


async def open_a_preview(*, company_id: str, task_id: str, answer: dict,
                         tasks: Any, bus: Any) -> dict[str, Any]:
    """Record a verdict, and send the job back when it is BROKEN.

    A refusal changes nothing and never looks like a delivery.
    """
    import time as _time

    from . import changes as _changes
    from . import paths as _paths
    from .task import Subtask, SubtaskState, TaskState

    verdict = str(answer.get("verdict") or "")
    files = [str(f) for f in (answer.get("files") or [])]
    out = {"verdict": verdict,
           "reasons": [str(r) for r in (answer.get("reasons") or [])],
           "external": [str(r) for r in (answer.get("external") or [])],
           "files": files, "repaired": False, "refusal": "",
           "rounds_used": 0, "rounds_allowed": PREVIEW_ROUNDS_ALLOWED}

    task = tasks.get(task_id)
    if task is None:
        out["refusal"] = "job %s not found" % task_id
        return out

    spec = dict(getattr(task, "spec", None) or {})
    used = _the_rounds_used(task)
    out["rounds_used"] = used

    if verdict != BROKEN:
        spec["preview"] = {"verdict": verdict, "reasons": out["reasons"],
                           "external": out["external"], "files": files,
                           "at": _time.time()}
        task.spec = spec
        tasks.save(task)
        return out

    if used >= PREVIEW_ROUNDS_ALLOWED:
        spec["preview"] = {"verdict": verdict, "reasons": out["reasons"],
                           "external": out["external"], "files": files,
                           "at": _time.time(), "capped": True}
        task.spec = spec
        tasks.save(task)
        out["refusal"] = ("this job has already been sent back %d times; the "
                          "last delivery stands and the failure is recorded"
                          % PREVIEW_ROUNDS_ALLOWED)
        return out

    contract = {}
    try:
        from . import brief as _brief
        contract = _brief.contract_for(spec) or {}
    except Exception:  # noqa: BLE001
        contract = {}
    entry = str(contract.get("entry") or "")
    targets = files or ([entry] if entry else [])
    if not targets:
        out["refusal"] = ("the preview found the project broken but could "
                          "not name a file of the job to send back")
        return out

    _changes.reconcile_versions(company_id, task_id)
    live = _changes.current_version(company_id, task_id)
    copied = _changes.snapshot_version(company_id, task_id, live)

    try:
        from .tools import writable_role_for
        live_roles = [str(r) for r in (bus.live_roles() or [])]
    except Exception:  # noqa: BLE001
        writable_role_for = None
        live_roles = []

    evidence = ("THE PREVIEW RAN THIS DELIVERED PROJECT AND IT IS BROKEN.\n\n"
                + "\n".join("- %s" % r for r in out["reasons"])
                + "\n\nFix the cause. Do not change anything that already "
                  "works, and do not restyle the page.")

    born: list[str] = []
    for rel in targets:
        owner = None
        try:
            owners = _paths.the_pieces_that_named(tasks, task_id, rel)
            owner = owners[0] if owners else None
        except Exception:  # noqa: BLE001
            owner = None
        if owner is None:
            continue
        base_spec = dict(getattr(owner, "spec", None) or {})
        out_path = (str(base_spec.get("output_path") or "")
                    or str(getattr(owner, "deliverable_path", "") or ""))
        if out_path and _paths._is_absolute(out_path):
            out_path = _changes._job_relative(company_id, task_id, out_path) \
                or out_path
        if not out_path:
            out_path = _paths.job_rel_path(task_id, rel)
        file_contract = _paths.the_contract_of_a_file(tasks, task_id, rel)
        if file_contract:
            base_spec["requirements"] = list(file_contract)
        base_spec["output_path"] = out_path
        base_spec["qc_feedback"] = evidence
        base_spec["preview_repair"] = True
        base_spec["revision_of"] = owner.id
        base_spec["change_note"] = (
            "The preview ran the delivered project and found it broken. "
            "This is a repair of `%s`, not a customer change request. "
            "Version %d stays downloadable." % (rel, live))

        assigned = str(getattr(owner, "assigned_to", "") or "Programmer")
        if writable_role_for is not None:
            try:
                assigned = writable_role_for(live_roles, assigned)
            except Exception:  # noqa: BLE001
                pass

        new_sub = Subtask.new(
            parent_id=task_id, assigned_to=assigned,
            title="%s (preview repair)" % str(getattr(owner, "title", "") or rel),
            spec=base_spec, final=bool(getattr(owner, "final", False)),
            supersedes=owner.id)
        new_sub.state = SubtaskState.READY
        new_sub.deliverable_path = out_path
        tasks.save_subtask(new_sub)
        born.append(new_sub.id)
        try:
            await _changes._dispatch_revision(company_id, task_id, new_sub,
                                              owner, evidence, bus, tasks)
        except Exception:  # noqa: BLE001
            pass

    if not born:
        out["refusal"] = ("the preview found the project broken but no piece "
                          "of the job owns the files it named")
        return out

    spec["preview_rounds"] = used + 1
    spec["preview"] = {"verdict": verdict, "reasons": out["reasons"],
                       "external": out["external"], "files": files,
                       "at": _time.time()}
    task.spec = spec
    task.transition(TaskState.IN_PROGRESS, by="PREVIEW", force=True,
                    note="re-opened by the preview: %s" % out["reasons"][:1])
    tasks.save(task)
    try:
        from .bus import _start_a_new_attempt
        _start_a_new_attempt(bus, task_id)
    except Exception:  # noqa: BLE001
        pass

    out["repaired"] = True
    out["rounds_used"] = used + 1
    out["subtask_ids"] = born
    out["previous_version"] = live
    out["previous_version_files"] = copied
    return out
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `C:\Python314\python.exe -m pytest agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py -q`

Expected: all passed. The round-cap test drives the job back to `DELIVERED` twice through `TaskState`, which is the real enum; never construct a state from a string.

- [ ] **Step 5: Convert and commit**

`to_crlf2.py` on `preview.py` and the test, then commit both.

---

### Task 7: The v2 thread route

**Files:**
- Modify: `control-plane/app/v2_api.py` (add after `create_thread_change`, line 1134)

**Interfaces:**
- Consumes: the company routes from Task 5.
- Produces: `POST /api/v2/threads/{thread_id}/preview` and `GET /api/v2/threads/{thread_id}/preview`.

- [ ] **Step 1: Add the routes**

```python
@router.post("/threads/{thread_id}/preview")
async def preview_thread(thread_id: str, request: Request = None):
    """Run the delivered project and report what happened.

    v2.2.395. There is no POST proxy for company paths, so this resolves
    the binding itself and calls the company directly -- the same shape as
    ``create_thread_change``.

    The timeout is LONG on purpose: a preview boots the app and drives a
    browser, and 60s is not always enough.
    """
    import httpx
    from app.db import Company, make_session
    from app.thread_activity import resolve_legacy_binding

    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        recorded = (getattr(t, "legacy_job_id", "") or "").strip()

    legacy_id, task_id = resolve_legacy_binding(thread_id)
    task_id = task_id or recorded
    if not legacy_id or not task_id:
        raise HTTPException(409, "this thread has no job to preview")

    with make_session() as s:
        legacy = s.query(Company).filter_by(id=legacy_id).first()
        if not legacy:
            raise HTTPException(404, "company not found")
        base = (legacy.base_url
                or f"http://localhost:{legacy.container_port}").rstrip("/")

    try:
        async with httpx.AsyncClient(timeout=150.0) as client:
            r = await client.post(f"{base}/api/tasks/{task_id}/preview")
    except Exception as e:
        raise HTTPException(502, f"company runtime unreachable: {e}")
    if r.status_code >= 400:
        # The kernel's refusal is the answer: it says what went wrong.
        raise HTTPException(r.status_code, r.text)
    return r.json()


@router.get("/threads/{thread_id}/preview")
def last_thread_preview(thread_id: str, request: Request = None):
    """The last verdict this thread's job recorded.

    A ``def``, not an ``async def``: the sync httpx call below is what the
    other GET routes in this file use, and an ``async def`` cannot await a
    blocking client without stalling the loop.
    """
    import httpx
    from app.db import Company, make_session
    from app.thread_activity import resolve_legacy_binding

    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        recorded = (getattr(t, "legacy_job_id", "") or "").strip()

    legacy_id, task_id = resolve_legacy_binding(thread_id)
    task_id = task_id or recorded
    if not legacy_id or not task_id:
        return {"verdict": ""}

    with make_session() as s:
        legacy = s.query(Company).filter_by(id=legacy_id).first()
        if not legacy:
            return {"verdict": ""}
        base = (legacy.base_url
                or f"http://localhost:{legacy.container_port}").rstrip("/")

    try:
        r = httpx.get(f"{base}/api/tasks/{task_id}/preview", timeout=20.0)
    except Exception:  # noqa: BLE001 -- a missing verdict is not an error
        return {"verdict": ""}
    if r.status_code >= 400:
        return {"verdict": ""}
    return r.json()
```

- [ ] **Step 2: Verify the routes import**

Run: `C:\Python314\python.exe -c "import ast,sys; ast.parse(open('control-plane/app/v2_api.py', encoding='utf-8').read())"`

Expected: exit 0, no output.

- [ ] **Step 3: Commit**

`control-plane/**` is LF — no conversion. Commit `control-plane/app/v2_api.py`.

---

### Task 8: The button

**Files:**
- Modify: `dashboard/src/v2/lib/api.ts` (add to the `api` object, near `createThreadChange` at line 994-1002)
- Modify: `dashboard/src/v2/components/ChangesPanel.tsx`

**Interfaces:**
- Consumes: the two v2 routes from Task 7.
- Produces: `api.previewThread(threadId)` and `api.lastPreview(threadId)`; a `Preview` button in `ChangesPanel` and a verdict panel; the existing per-file `preview` button renamed to `open file`.

- [ ] **Step 1: Add the API helpers**

In `dashboard/src/v2/lib/api.ts`, beside `createThreadChange`:

```ts
  // v2.2.395: RUN the delivered project and report what happened. This is
  // not the file preview above -- that opens bytes, this executes them.
  previewThread: (id: string) =>
    http<{
      verdict: string;
      reasons: string[];
      external: string[];
      files: string[];
      repaired: boolean;
      refusal: string;
      rounds_used: number;
      rounds_allowed: number;
    }>(`/api/v2/threads/${id}/preview`, { method: "POST" }),

  lastPreview: (id: string) =>
    http<{
      verdict: string;
      reasons?: string[];
      external?: string[];
      files?: string[];
      repaired?: boolean;
      refusal?: string;
      rounds_used?: number;
      rounds_allowed?: number;
    }>(`/api/v2/threads/${id}/preview`),
```

- [ ] **Step 2: Rename the old per-file action**

In `ChangesPanel.tsx`, at lines 240-243, change the label and title:

```tsx
                            className="px-2 py-1 rounded text-[10px] font-mono bg-card text-text-muted hover:text-text border border-[var(--border)]"
                            title={`Open ${f.path} in a new tab`}
                          >
                            open file
                          </button>
```

The two actions must not be confused: one opens bytes, the other runs the project.

- [ ] **Step 3: Add the Preview button and the verdict panel**

`ChangesPanel` already receives `threadId`, `taskId` and `companyId` (props at lines 47-57), and `openFile` (lines 158-161) is the local error wrapper. Add state next to `fileError`:

```tsx
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewResult, setPreviewResult] = useState<{
    verdict: string;
    reasons: string[];
    external: string[];
    repaired: boolean;
    refusal: string;
    rounds_used: number;
    rounds_allowed: number;
  } | null>(null);
```

Add the loader and the action inside the component body:

```tsx
  useEffect(() => {
    if (!threadId) return;
    let live = true;
    void api
      .lastPreview(threadId)
      .then((r) => {
        if (!live || !r || !r.verdict) return;
        setPreviewResult({
          verdict: r.verdict,
          reasons: r.reasons || [],
          external: r.external || [],
          repaired: Boolean(r.repaired),
          refusal: r.refusal || "",
          rounds_used: r.rounds_used || 0,
          rounds_allowed: r.rounds_allowed || 2,
        });
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [threadId]);

  const runPreview = () => {
    if (!threadId) return;
    setPreviewBusy(true);
    setPreviewError(null);
    void api
      .previewThread(threadId)
      .then((r) => setPreviewResult(r))
      .catch((e: unknown) => setPreviewError(String(e)))
      .finally(() => setPreviewBusy(false));
  };
```

Add the JSX above the version list:

```tsx
      <div className="mb-2 flex items-center gap-2">
        <button
          type="button"
          onClick={runPreview}
          disabled={previewBusy || !taskId}
          className="px-2 py-1 rounded text-[10px] font-mono bg-accent/20 text-accent hover:bg-accent/30 border border-accent/40 disabled:opacity-50"
          title="Run the delivered project in a headless browser and report what happened"
        >
          {previewBusy ? "running the preview…" : "Preview"}
        </button>
        {previewResult?.verdict === "clean" && (
          <span className="text-[10px] font-mono text-accent">it runs</span>
        )}
        {previewResult?.verdict === "broken" && (
          <span className="text-[10px] font-mono text-red-400">
            broken — sent back ({previewResult.rounds_used}/{previewResult.rounds_allowed})
          </span>
        )}
        {previewResult?.verdict === "external" && (
          <span className="text-[10px] font-mono text-yellow-400">
            an outside service failed — not the project
          </span>
        )}
      </div>
      {previewError && (
        <div className="mb-2 text-[10px] font-mono text-red-400">{previewError}</div>
      )}
      {previewResult && previewResult.reasons.length > 0 && (
        <ul className="mb-2 text-[10px] font-mono text-text-muted list-disc pl-4">
          {previewResult.reasons.map((r, i) => (
            <li key={i}>{r}</li>
          ))}
        </ul>
      )}
      {previewResult && previewResult.external.length > 0 && (
        <ul className="mb-2 text-[10px] font-mono text-yellow-400 list-disc pl-4">
          {previewResult.external.map((r, i) => (
            <li key={i}>{r}</li>
          ))}
        </ul>
      )}
```

If `useEffect` is not already imported in `ChangesPanel.tsx`, add it to the existing `react` import.

- [ ] **Step 4: Type-check the dashboard**

Run: `npm --prefix dashboard run build`

Expected: exit 0. A TypeScript error here is a real defect — fix it, do not cast it away.

- [ ] **Step 5: Commit**

Commit `dashboard/src/v2/lib/api.ts` and `dashboard/src/v2/components/ChangesPanel.tsx`.

---

### Task 9: CI, docs, and the measurement

**Files:**
- Modify: `docs/mvp-hardening.md` (append §11.68)
- Modify: `CHANGELOG.md` (append the v2.2.395 entry)

**Interfaces:**
- Consumes: every earlier task.
- Produces: a green CI run, the spec section, the changelog entry.

- [ ] **Step 1: Run the whole CI once**

Run: `cd G:\Projects\Agent_Corporation\agent-corp; C:\Python314\python.exe scripts\ci_run.py`

Expected: green. The kernel suite must include the new file and the manifest drift check must pass — that is what proves `preview.py` reaches the container.

Do NOT touch repo source while CI is running.

- [ ] **Step 2: Append the spec section**

Append to `docs/mvp-hardening.md` a `## 11.68 v2.2.395 -- A PREVIEW THAT RUNS THE DELIVERED PROJECT -- 2026-12-28` section that states: the three verdicts and the exact `external` rule; the allowlist; the cap of 2; the reason the repair is not a customer change request; and the measured image cost.

- [ ] **Step 3: Append the changelog entry**

Append to `CHANGELOG.md`:

```markdown
## v2.2.395 -- A PREVIEW THAT RUNS THE DELIVERED PROJECT -- 2026-12-28

A delivered job was never executed before it shipped: QC's tool allowlist is
exactly {qc_verdict, send_message, update_task}. The stock dashboard
(345e8da2) shipped a frontend nobody opened in a browser, and its
/api/quote/AAPL answers 502 because Yahoo rate-limits this host.

* The project DECLARES how it starts (`run:` in the Deliverable contract
  block, allowlisted to `static` and `uvicorn <module>:<attr>`). No
  declaration, no preview. The kernel does not guess.
* The preview runs it in a child process with a headless browser and
  reports FACTS -- entry status, uncaught exceptions, console errors,
  failed requests, DOM size. No screenshots: the local model reports
  modalities.vision = false.
* Three verdicts. `broken` sends the agents back. `external` does not: a
  cross-origin failure, or a same-origin failure whose body names the
  upstream, is the internet's fault and not the project's.
* A repair is not a customer change request -- v2.2.394 refuses a request
  naming several files, and a broken page often implicates several. One
  revision piece per failing file, capped at 2 rounds; then the last
  delivery stands with the failure recorded.
* The button is the trigger. Nothing runs automatically at delivery.
```

- [ ] **Step 4: Verify the docs**

Both files must report `lone LF = 0` and no BOM:

```powershell
C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\check_doc_endings.py
```

Expected: two lines, each with `lone_lf=0` and `bom=False`.

- [ ] **Step 5: Commit**

One commit for CI-verified code plus docs. **The commit is the release.**

- [ ] **Step 6: Stop and ask before deploying**

A deploy rebuilds the control-plane image (+400–600 MB) and interrupts in-flight model work. Do not deploy. Report the CI result and ask.

---

## Self-Review

**Spec coverage.** §4 contract → Task 1. §5 where it runs → Tasks 3 and 4. §6 the verdict → Tasks 2 and 3. §7 the rework loop and the cap → Task 6. §8 the button and the routes → Tasks 5, 7 and 8. §9 what is refused → Tasks 2, 3, 5 and 6. §10 tests → every task, in `test_v2395_the_preview_runs_the_delivered_project.py`. §11 costs → Task 4 and Task 9 Step 6. §12 out of scope → nothing in this plan implements it.

**Two places where the plan is narrower than the spec, on purpose.**

1. §6 says a same-origin failure is `external` when the body names "an upstream host **or** an upstream HTTP status". Task 2 implements the status half as *a status that is not the one the app answered* — an app answering 500 with a body that says 500 is repeating itself, not blaming anyone. Without that narrowing every app that echoes its own status would be classified `external` and never repaired. The live case (app 502, body 429) is unaffected.

2. §7 says the repair "re-opens that piece only". Task 6 opens one piece per failing file, which is what §7 says — but it does NOT go through `open_change_request`, because that function refuses a non-terminal job and the first repair makes the job non-terminal. This is the largest new code in the plan and the part most likely to need revision against the live delivery path.

**Type consistency.** `the_verdict` returns `{"verdict", "reasons", "external"}`; `open_a_preview` reads exactly those keys and adds `files`, `rounds_used`, `rounds_allowed`, `repaired`, `refusal`. `the_preview_runs` returns `ran`, `refusal`, `verdict`, `reasons`, `external`, `files`, `facts`. The company route reads `answer["ran"]` and `answer["refusal"]`. The dashboard reads `verdict`, `reasons`, `external`, `repaired`, `rounds_used`, `rounds_allowed` — all present.
