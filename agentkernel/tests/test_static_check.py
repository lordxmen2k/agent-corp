"""A deliverable is a SET of files, and the SET must hang together.

v2.2.68. Live symptom: the Tico Coffee Roasters landing page (job
``fd52ea79``) was written by one Programmer in one turn --
``index.html`` + ``styles.css`` + ``app.js`` -- and the three files did
not agree with each other:

* the page used ``class="container"``; the stylesheet styled ``.wrap``
* the page used ``class="site-nav"`` / ``.site-nav-list``; the
  stylesheet styled ``.primary-nav``
* the page used ``class="farm"``; the stylesheet styled ``.farm-card``

The page the customer would have published had no max-width column, no
navigation styling and no farm cards. The QC found all three -- and was
right to fail it -- but the cost was a whole revision cycle, and the
revision turn burned 16 model iterations and most of its tool cap
re-deriving the mismatch BY HAND, because the worker had no cheap way
to know that its own deliverable did not hang together.

The kernel knows now, in milliseconds. A deliverable whose files
disagree is not handed to the reviewer: the reviewer would only
re-discover what the kernel already knows, at the price of a full
review cycle.

Two things this test set is careful about:

* **A class with no rule of its own is not a defect.** The live "good"
  landing page has ``<span class="nav-toggle__label">Menu</span>`` with
  no rule for it, and it looks right -- the button around it carries
  the styling. Blocking that would be a false positive on a page that
  works. The ERROR is the MISMATCH: the page uses a class nothing
  styles AND the stylesheet styles a class nothing uses.
* **A set that is not a web set is not checked.** The check never
  invents a contract the brief did not ask for.

These tests fail on the old code: the module does not exist, and the
kernel hands an inconsistent set straight to the reviewer.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.static_check import (  # noqa: E402
    check_web_set, errors_of, format_findings,
)
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


# The live page, as the company wrote it: two vocabularies.
BROKEN_HTML = """<!doctype html>
<html><head>
<link rel="stylesheet" href="styles.css">
<script src="app.js" defer></script>
</head><body>
<nav class="site-nav"><ul class="site-nav-list"><li>Farms</li></ul></nav>
<div class="container"><h1 class="hero-title">Coffee</h1>
<section class="section-farms"><div class="farm"><h3 class="farm-name">F</h3></div></section>
</div>
</body></html>
"""

BROKEN_CSS = """.wrap { max-width: 1100px; margin: 0 auto; }
.primary-nav { display: flex; }
.primary-nav-list { list-style: none; }
.farm-card { padding: 1rem; }
"""

BROKEN_JS = """document.querySelector('.site-nav-list').classList.add('open');
"""

# The same page, with ONE vocabulary: the stylesheet adopts the names
# the page already uses.
FIXED_CSS = (BROKEN_CSS
             .replace(".wrap", ".container")
             .replace(".primary-nav", ".site-nav")
             .replace(".farm-card", ".farm"))
FIXED_HTML = BROKEN_HTML
FIXED_JS = BROKEN_JS


class TestTheCheckerFindsTheLiveDefect(unittest.TestCase):
    def test_two_vocabularies_are_an_error(self):
        findings = check_web_set({
            "index.html": BROKEN_HTML,
            "styles.css": BROKEN_CSS,
            "app.js": BROKEN_JS,
        })
        errors = errors_of(findings)
        self.assertTrue(errors, "the live defect must be an error")
        kinds = {f.kind for f in errors}
        self.assertIn("class_mismatch", kinds)

    def test_the_error_names_both_sides(self):
        findings = check_web_set({
            "index.html": BROKEN_HTML,
            "styles.css": BROKEN_CSS,
            "app.js": BROKEN_JS,
        })
        text = format_findings(findings)
        self.assertIn("container", text)
        self.assertIn("wrap", text)

    def test_one_vocabulary_is_clean(self):
        findings = check_web_set({
            "index.html": FIXED_HTML,
            "styles.css": FIXED_CSS,
            "app.js": FIXED_JS,
        })
        self.assertEqual([], errors_of(findings),
                         "a consistent page must have no errors")

    def test_a_class_styled_by_inheritance_is_only_a_warning(self):
        """The live good page: the label inherits from the button."""
        html = ("<button class=\"nav-toggle\">"
                "<span class=\"nav-toggle__icon\"></span>"
                "<span class=\"nav-toggle__label\">Menu</span>"
                "</button>")
        css = (".nav-toggle { display: none; }"
               ".nav-toggle__icon { width: 18px; }"
               "@media (max-width: 700px) { .nav-toggle { display: inline-flex; } }")
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], errors_of(findings),
                         "an inherited class is not a broken page")

    def test_a_class_named_like_a_styled_one_is_not_even_a_warning(self):
        """``nav-toggle__label`` is explained by ``.nav-toggle``.

        A warning that says "this class has no rule of its own" sends
        the worker off adding a rule it does not need. When the name is
        related to a class the stylesheet DOES style -- which is the
        usual explanation -- the checker says nothing at all.
        """
        html = ("<button class=\"nav-toggle\">"
                "<span class=\"nav-toggle__label\">Menu</span>"
                "</button>")
        css = ".nav-toggle { display: none; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], findings)

    def test_an_unrelated_unstyled_class_is_a_warning(self):
        html = ("<html><body><p class=\"mystery\">x</p>"
                "<p class=\"stranger\">y</p></body></html>")
        css = ".mystery { color: red; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], errors_of(findings))
        self.assertIn("unstyled_class", {f.kind for f in findings})

    def test_a_dead_rule_is_an_error(self):
        """A rule for a class nothing has applies to nothing."""
        html = "<html><body><p class=\"real\">x</p></body></html>"
        css = ".real { color: red; } .ghost { color: blue; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        errors = errors_of(findings)
        self.assertTrue(errors, "a dead rule is a defect")
        self.assertIn("dead_selector", {f.kind for f in errors})

    def test_a_class_in_a_css_comment_is_not_a_rule(self):
        """``/* see index.html */`` is not a class selector."""
        html = "<html><body><p class=\"real\">x</p></body></html>"
        css = "/* see index.html for the markup */ .real { color: red; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], errors_of(findings))

    def test_a_class_in_a_url_is_not_a_rule(self):
        html = "<html><body><p class=\"real\">x</p></body></html>"
        css = ".real { background: url(\"cover.html\"); }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], errors_of(findings))

    def test_a_selector_that_finds_nothing_is_an_error(self):
        findings = check_web_set({
            "index.html": "<html><body><p class='hi'>x</p></body></html>",
            "styles.css": ".hi { color: red; }",
            "app.js": "document.querySelector('.missing').style.color = 'red';",
        })
        errors = errors_of(findings)
        self.assertTrue(errors)
        self.assertIn("broken_selector", {f.kind for f in errors})

    def test_an_id_the_script_creates_is_not_broken(self):
        """The reference page does get-or-create ``form-status``."""
        js = ("var s = document.getElementById('form-status');\n"
              "if (!s) { s = document.createElement('p'); s.id = 'form-status'; }")
        findings = check_web_set({
            "index.html": "<html><body><form class='f'></form></body></html>",
            "styles.css": ".f { color: red; }",
            "app.js": js,
        })
        self.assertEqual([], errors_of(findings))

    def test_a_file_the_page_loads_and_does_not_have_is_an_error(self):
        findings = check_web_set({
            "index.html": ("<html><head><link rel='stylesheet' href='theme.css'>"
                           "</head><body>x</body></html>"),
            "styles.css": "body { color: red; }",
        })
        errors = errors_of(findings)
        self.assertTrue(errors)
        self.assertIn("missing_asset", {f.kind for f in errors})

    def test_a_set_that_is_not_a_web_page_is_not_checked(self):
        findings = check_web_set({
            "README.md": "# Title\n\nSome prose about the API.",
        })
        self.assertEqual([], findings)

    def test_a_web_page_with_no_stylesheet_is_not_checked(self):
        findings = check_web_set({
            "index.html": "<html><body><p class='x'>hi</p></body></html>",
        })
        self.assertEqual([], findings)


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A subtask whose deliverable is a web SET of three files."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": "Build the landing page.",
            "output_path": f"jobs/{self.task.id}/index.html",
            "deliverable_spec": {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
                "contains": ["Coffee"],
                "package_format": "zip",
            },
        }
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = "c1"
        self.qc_inbox = self.bus.subscribe("QC")
        self.worker_inbox = self.bus.subscribe("Programmer")
        self.written: set[str] = set()
        self._ctx: ToolContext | None = None

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def ctx(self) -> ToolContext:
        """The context for this turn.

        ONE context per turn, like the real agent: the Agent owns the
        turn's keep-the-best state (``_turn_draft_rejected``) and hands
        the SAME set to every tool call in the turn. A harness that
        built a fresh context per call would not model that, and the
        rewrite-after-a-refusal would look impossible when it is not.
        """
        if self._ctx is None:
            self._ctx = ToolContext(
                role="Programmer", company_id="c1", bus=self.bus,
                tasks=self.store, state=_Stub(), meter=None,
                current_task_id=self.task.id,
                current_subtask_id=self.sub.id,
                turn_written_paths=self.written,
            )
        return self._ctx

    def write(self, name: str, content: str) -> dict[str, Any]:
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_write_file.fn(
                {"path": f"jobs/{self.task.id}/{name}", "content": content},
                self.ctx()))
        finally:
            loop.close()

    def qc_messages(self) -> list[dict]:
        out = []
        while not self.qc_inbox.empty():
            msg = self.qc_inbox.get_nowait()
            if isinstance(msg.body, dict):
                out.append(msg.body)
        return out

    def worker_messages(self) -> list[dict]:
        out = []
        while not self.worker_inbox.empty():
            msg = self.worker_inbox.get_nowait()
            if isinstance(msg.body, dict):
                out.append(msg.body)
        return out


class TestTheKernelRefusesToHandOverABrokenPage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _write_the_broken_set(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        out["index"] = self.h.write("index.html", BROKEN_HTML)
        out["css"] = self.h.write("styles.css", BROKEN_CSS)
        out["js"] = self.h.write("app.js", BROKEN_JS)
        return out

    def test_the_reviewer_never_sees_an_inconsistent_set(self):
        self._write_the_broken_set()
        self.assertEqual([], self.h.qc_messages(),
                         "an inconsistent set must not reach the reviewer")

    def test_the_worker_is_told_what_disagrees(self):
        self._write_the_broken_set()
        messages = self.h.worker_messages()
        self.assertTrue(messages,
                        "the worker must be told what to fix")
        text = " ".join(str(m.get("text", "")) for m in messages)
        self.assertIn("container", text)
        self.assertIn("wrap", text)

    def test_the_write_result_carries_the_problems(self):
        out = self._write_the_broken_set()
        last = out["js"]
        self.assertTrue(last.get("deliverable_inconsistent"),
                        "the write result must say the deliverable is not ready")
        self.assertTrue(last.get("problems"))

    def test_a_consistent_set_is_handed_over(self):
        self.h.write("index.html", FIXED_HTML)
        self.h.write("styles.css", FIXED_CSS)
        self.h.write("app.js", FIXED_JS)
        messages = self.h.qc_messages()
        self.assertTrue(messages,
                        "a consistent set must reach the reviewer")

    def test_the_worker_may_rewrite_the_file_it_was_told_to_fix(self):
        """The write-once-per-turn rule must not trap the worker.

        The kernel rejected the set and said exactly what was wrong, so
        rewriting one of its files is a fix-with-feedback loop -- the
        ONE exception that rule has. Without this the worker would be
        told "you already wrote that file" and would hand over a
        deliverable the kernel had just called broken.
        """
        self._write_the_broken_set()
        out = self.h.write("styles.css", FIXED_CSS)
        self.assertFalse(out.get("refused"),
                         "the fix must be allowed through")
        self.assertFalse(out.get("error"))
        # and the corrected set now reaches the reviewer
        self.assertTrue(self.h.qc_messages())


class TestTheWorkerCanCheckItsOwnWork(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _check(self) -> dict[str, Any]:
        from agentkernel.tools import _check_deliverable
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_check_deliverable.fn({}, self.h.ctx()))
        finally:
            loop.close()

    def test_the_tool_reports_the_mismatch(self):
        self.h.write("index.html", BROKEN_HTML)
        self.h.write("styles.css", BROKEN_CSS)
        self.h.write("app.js", BROKEN_JS)
        out = self._check()
        self.assertFalse(out.get("ok"))
        self.assertTrue(out.get("problems"))

    def test_the_tool_says_it_looked_at_the_files(self):
        self.h.write("index.html", FIXED_HTML)
        self.h.write("styles.css", FIXED_CSS)
        self.h.write("app.js", FIXED_JS)
        out = self._check()
        self.assertTrue(out.get("ok"))
        self.assertEqual(["app.js", "index.html", "styles.css"],
                         out.get("checked"))


class TestThePromptTellsTheWorkerWhatToDoWhenTheKernelRefuses(unittest.TestCase):
    """The prompt must not forbid the fix the kernel asks for.

    v2.2.68, live evidence. The Programmer DID call ``check_deliverable``
    and got exactly the right answer -- the mismatched class names on
    both sides -- and then carried on re-deriving the same thing with
    ``run_python`` for six more iterations without writing a byte.

    The reason is the prompt. It said:

        "THIS IS YOUR ONLY write_file CALL. The first version is
         final." ... "Do not retry, do not rewrite, do not iterate."

    while the kernel said "fix these and write the file again". The
    kernel ALLOWED the rewrite (the refusal marks the set's paths as
    rejected); the prompt FORBADE it. A rule the model can only
    remember is not a rule -- and a prompt that contradicts the kernel
    is worse than no prompt.
    """

    def _prompt(self) -> str:
        from agentkernel.role_cards import load_catalog, render_worker_prompt
        return render_worker_prompt(load_catalog()["Programmer"])

    def test_the_prompt_allows_the_rewrite_the_kernel_asks_for(self):
        prompt = self._prompt()
        self.assertIn("write the file again", prompt)

    def test_the_prompt_names_the_one_exception_to_the_one_call_rule(self):
        prompt = self._prompt()
        self.assertIn("ONE EXCEPTION", prompt)

    def test_the_prompt_points_at_the_checker(self):
        prompt = self._prompt()
        self.assertIn("check_deliverable", prompt)

    def test_the_prompt_still_forbids_a_blind_redraft(self):
        prompt = self._prompt()
        self.assertIn("Do not retry", prompt)
        self.assertIn("do not iterate", prompt)


if __name__ == "__main__":
    unittest.main()
