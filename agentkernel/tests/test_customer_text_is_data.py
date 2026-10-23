"""The customer's words are DATA, never a format string.

v2.2.99.

THE LIVE DEFECT
---------------
The customer opened the Changes area on the Tico Coffee job and asked for
something entirely ordinary::

    make the hero banner full width: width: 100% on .hero

and the whole Changes area answered **500**.

The cause was one line in ``agentkernel/changes.py``. The change note was
built like this::

    old_spec["change_note"] = (
        "The customer asked for a change to the delivered work:\\n\\n"
        f"{body}\\n\\n"
        "Make the change and keep everything else that was approved. "
        "This is version %d of the deliverable; version %d stays "
        "downloadable." % (live + 1, live))

Python concatenates adjacent literals -- including an f-string -- at
COMPILE time. So the ``%`` did not apply to the last literal; it applied
to the WHOLE assembled string, which contains the CUSTOMER'S TEXT. A
``%`` in customer text is then read as a format specifier::

    ValueError: unsupported format character ''' (0x27) at index 188

So the request never reached the worker, the revision was never created,
and the customer's job could not be changed at all -- because their
sentence happened to contain a percent sign.

THE RULE
--------
The customer's text is DATA. It is never a format string, and it is never
concatenated into one. A ``%`` in a customer's sentence must reach the
worker exactly as they typed it.

THE GUARD
---------
The first test is the regression: it fails on the old code with the
ValueError above.

The second is the standing guard. It parses every module the product
SHIPS -- the kernel, the control plane and the company image -- and fails
if any of them applies ``%`` to a format string that is not a
compile-time constant. A dynamic format string is a crash waiting for a
percent sign, and customer text, model text and file names all contain
percent signs.

The one legitimate dynamic ``%`` is ARITHMETIC modulo
(``salt[i % len(salt)]``), and that is distinguished structurally: the
result is used as a SUBSCRIPT INDEX.
"""
from __future__ import annotations

import ast
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


#: The repo root: agentkernel/tests/<this file> -> repo root.
REPO_ROOT = Path(__file__).resolve().parents[2]

#: The packages the product SHIPS. A guard that only looks at one of them
#: is a guard that misses the other two.
SHIPPED_PACKAGES = ("agentkernel/agentkernel", "control-plane/app",
                     "company-image/app")

DELIVERED_BRIEF = """Build a landing page for a specialty coffee roaster.

Deliverable contract:
  files: index.html, styles.css
  entry: index.html
  package: zip

The page must have a pricing section.
"""

#: A customer's sentence that contains every shape a format string would
#: eat: a bare percent, a percent followed by a letter, and a named
#: conversion. Under %-formatting the first one raises
#: "unsupported format character", the second consumes the next
#: argument, and the third raises "unsupported format character 'n'".
CUSTOMER_CHANGE = (
    "the hero banner must span the full width: set width: 100% on .hero, "
    "keep the %s label and the %(name)s template in the CTA"
)


def _is_constant_string(node: ast.AST) -> bool:
    """True when the node is a compile-time constant string."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return (_is_constant_string(node.left)
                and _is_constant_string(node.right))
    return False


def _dynamic_format_sites(tree: ast.AST) -> list[tuple[int, str]]:
    """Every ``%`` in the tree whose FORMAT STRING is not constant.

    ``x % y`` where ``x`` is a runtime value is a format operation with a
    runtime template. That is the v2.2.99 defect.

    ``salt[i % len(salt)]`` is arithmetic. It is excluded because the
    modulo result is used as a SUBSCRIPT INDEX.
    """
    parent: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[child] = node

    sites: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod)):
            continue
        if _is_constant_string(node.left):
            continue
        owner = parent.get(node)
        if isinstance(owner, ast.Subscript) and owner.slice is node:
            continue  # arithmetic modulo
        sites.append((node.lineno, type(node.left).__name__))
    return sites


class TestTheCustomersTextIsData(unittest.TestCase):
    """A change request whose text contains a percent sign."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        # ONE subscription for the whole test class.
        #
        # The bus dispatches a role's message to its FIRST IDLE subscriber
        # (pool dispatch), so a second subscribe() would leave the first
        # inbox as the idle one and the new message would land there
        # instead of in the new inbox. One inbox, drained per call.
        self.inbox = self.bus.subscribe("Programmer")
        self._make_job()

    def _make_job(self) -> None:
        """A DELIVERED job with a delivered piece.

        A change request RE-OPENS the job, so the job can only be changed
        once per delivered version. A test that tries several payloads
        needs a fresh job for each one.
        """
        self.task = Task.new("Tico Coffee Roasters landing page",
                             spec={"brief": DELIVERED_BRIEF},
                             created_by="OWNER")
        self.store.save(self.task)
        self.page = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="the landing page", final=True,
            spec={"brief": DELIVERED_BRIEF,
                  "output_path": f"jobs/{self.task.id}/index.html"},
        )
        self.page.state = SubtaskState.PASSED
        self.page.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.page)
        self._deliver()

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

    # -- helpers ---------------------------------------------------------

    def _folder(self) -> Path:
        return (Path(self.root) / "companies" / self.cid / "workspace"
                / "jobs" / self.task.id)

    def _deliver(self) -> None:
        folder = self._folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(
            "<html><body><h1>Fourteen farms, one roast</h1></body></html>",
            encoding="utf-8")
        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.store.save(self.task)

    def _open(self, text: str = CUSTOMER_CHANGE) -> dict:
        from agentkernel.changes import open_change_request
        result = asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            tasks=self.store, bus=self.bus))
        msgs = []
        while True:
            try:
                msgs.append(self.inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(msgs, "the worker was never dispatched")
        self.result = result
        self.body = msgs[-1].body or {}
        self.spec = self.body.get("spec") or {}
        self.brief = str(self.spec.get("brief") or "")
        return result

    # -- the regression --------------------------------------------------

    def test_a_percent_in_the_change_does_not_crash_the_request(self):
        """The change request works.

        On the old code this raised::

            ValueError: unsupported format character ''' (0x27) at index 188

        because the customer's text was concatenated into the format
        string. The request never reached the worker, so the customer
        could not change their job at all.
        """
        result = self._open()
        self.assertNotIn("error", result, result)
        self.assertEqual(2, result["version"])
        self.assertEqual(1, result["previous_version"])

    def test_the_customers_words_reach_the_worker_verbatim(self):
        """Nothing is eaten, reordered or rewritten.

        The whole point: ``width: 100%`` has to arrive as ``width: 100%``.
        """
        self._open()
        # In the assignment, in the customer's own words.
        self.assertIn("THE CUSTOMER'S CHANGE (in their words", self.brief)
        self.assertIn(CUSTOMER_CHANGE, self.brief,
                      "the customer's text must survive verbatim")
        # As the feedback the QC will read.
        self.assertIn(CUSTOMER_CHANGE,
                      str(self.spec.get("qc_feedback") or ""))
        # In the note the worker is told to act on.
        note = str(self.spec.get("change_note") or "")
        self.assertIn(CUSTOMER_CHANGE, note,
                      "the change note must carry the text verbatim")
        # And the note still says which version is which.
        self.assertIn("This is version 2 of the deliverable", note)
        self.assertIn("version 1 stays downloadable", note)

    def test_a_change_request_with_only_a_percent_also_works(self):
        """The smallest possible payload that used to crash."""
        result = self._open(text="make it 100% wider")
        self.assertNotIn("error", result, result)
        self.assertIn("make it 100% wider", str(self.spec.get("brief") or ""))

    def test_a_change_request_with_a_named_conversion_also_works(self):
        """``%(name)s`` is the other shape that used to crash."""
        result = self._open(text="keep the %(name)s placeholder in the CTA")
        self.assertNotIn("error", result, result)
        self.assertIn("keep the %(name)s placeholder in the CTA",
                      str(self.spec.get("brief") or ""))

    def test_the_version_is_still_counted_correctly(self):
        """The fix did not cost the version numbering."""
        result = self._open()
        self.assertEqual(2, result["version"])
        self.assertEqual(1, result["previous_version"])
        subs = self.store.all_subtasks(parent_id=self.task.id)
        revisions = [s for s in subs if s.id != self.page.id]
        self.assertEqual(1, len(revisions))
        self.assertEqual(self.page.id, revisions[0].spec.get("revision_of"))

    def test_the_new_code_does_not_crash_on_any_of_the_old_shapes(self):
        """And the shipped code survives every one of them."""
        for body in ("make it 100% wider",
                     "set width: 100% on .hero",
                     "keep the %s label and the %(name)s template in the CTA",
                     "make the hero 50%'s width"):
            with self.subTest(body=body):
                self._make_job()
                result = self._open(body)
                self.assertNotIn("error", result, result)
                self.assertIn(body, str(self.spec.get("brief") or ""),
                              "the text must arrive exactly as typed")


class TestNoModuleFormatsARuntimeString(unittest.TestCase):
    """The standing guard: no shipped module formats a runtime string."""

    def _packages(self) -> list[Path]:
        found = []
        for rel in SHIPPED_PACKAGES:
            path = REPO_ROOT / rel
            if path.is_dir():
                found.append(path)
        return found

    def test_the_guard_actually_scans_the_shipped_packages(self):
        """A guard that silently scans nothing is not a guard."""
        packages = self._packages()
        self.assertTrue(packages, "no shipped package was found to scan")
        names = {p.name for p in packages}
        self.assertIn("agentkernel", names)

    def test_no_shipped_module_applies_percent_to_a_runtime_string(self):
        """The format string must be a compile-time constant.

        This is the rule the v2.2.99 fix obeyed, expressed as a test, so
        the next person who reaches for ``%`` on a sentence gets a red
        build instead of a 500 in production.
        """
        offenders: list[str] = []
        for package in self._packages():
            for path in sorted(package.rglob("*.py")):
                if "__pycache__" in str(path):
                    continue
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8"))
                except SyntaxError as exc:  # pragma: no cover
                    offenders.append("%s: PARSE ERROR %s" % (path, exc))
                    continue
                for lineno, kind in _dynamic_format_sites(tree):
                    offenders.append(
                        "%s:%d  %% applied to a %s (a runtime format string)"
                        % (path, lineno, kind))
        self.assertEqual([], offenders,
                         "a runtime format string crashes on any %% in "
                         "customer text:\n  " + "\n  ".join(offenders))

    def test_the_old_shape_would_fail_this_guard(self):
        """The guard is not vacuous: the OLD code violates it.

        This is the check that proves the guard can fail. Without it, a
        guard that silently stopped working would look exactly like a
        guard that never had anything to catch.
        """
        old_code = (
            'note = (\n'
            '    "The customer asked for a change:\\n\\n"\n'
            '    f"{body}\\n\\n"\n'
            '    "Make the change and keep everything else. "\n'
            '    "This is version %d; version %d stays downloadable."\n'
            '    % (live + 1, live))\n'
        )
        sites = _dynamic_format_sites(ast.parse(old_code))
        self.assertTrue(sites,
                        "the guard must reject the old %-formatting shape")

    def test_the_old_code_really_crashes_on_a_percent(self):
        """And the failures it prevents are real crashes.

        Two shapes, both of which the live 500 showed:

        * ``%`` followed by a letter the format language does not know
          -> ``ValueError: unsupported format character 'w'``;
        * ``%`` followed by an apostrophe -> the LIVE error,
          ``ValueError: unsupported format character ''' (0x27)``;
        * ``%`` followed by a valid conversion -> the ``%`` eats an
          argument -> ``TypeError: not enough arguments for format
          string``.

        Any of them is a 500 for the customer.
        """
        def old_note(body: str, live: int = 1) -> str:
            return (
                "The customer asked for a change to the delivered work:\n\n"
                f"{body}\n\n"
                "Make the change and keep everything else that was approved. "
                "This is version %d of the deliverable; version %d stays "
                "downloadable." % (live + 1, live))

        # The LIVE payload shape, and the exact live error.
        with self.assertRaises(ValueError) as caught:
            old_note("make the hero 50%'s width")
        self.assertIn("unsupported format character", str(caught.exception))

        # The shapes this test's own payload produces.
        for body in ("make it 100% wider",
                     "set width: 100% on .hero",
                     "keep the %s label and the %(name)s template in the CTA"):
            with self.assertRaises((ValueError, TypeError), msg=body):
                old_note(body)


if __name__ == "__main__":
    unittest.main()
