"""v2.2.369 -- THE REVIEWER RULES ON WHAT IT WAS SHOWN.

Measured on the operator's own live job (48f3ba8f), 2026-11-30, on the
deployed v2.2.368 build.

THE MEASUREMENT

The job's ``packaging/build.py`` piece was FAILED by the QC with::

    FAIL: the required deliverable could not be judged because its content
    was not in my request body. ... I received only partial recon reads of
    the sibling files and broadcasts -- no text or manifest for
    packaging/build.py. FIX: paste the full contents of
    .../packaging/build.py so QC can check it against the requirements

The file WAS on disk (18,704 bytes) and the piece was never handed over
for review at all: no review request for it was ever published to the
reviewer. The reviewer ruled from the bus replay -- the workers' recon
reads and broadcasts -- and the kernel ACCEPTED the verdict, failed the
piece, and told the WORKER to paste 18 KB of its own file into a message.
That is a job the worker cannot do: the reviewer is the one that cannot
read the disk.

The same message log showed the second defect. Every review request the
company sent -- in this job and in the two before it -- carried the file
UNDER REVIEW twice::

    --- msg 9830  primary=data/fetcher.py
          total=61318  content=13456
          others=frontend/styles.css=11952, data/fetcher.py=13456,
                 tests/test_fetcher.py=17169

The "others" list is built by skipping the primary, and the skip compared
the manifest's job-relative path ("data/fetcher.py") with the primary's
BASE NAME ("fetcher.py") -- so it never matched. The bodies ran 50,083 to
79,796 characters against a provider whose whole prompt budget is 32,768
(16,384 tokens at 2.0 chars per token), and the duplicate was up to 18,704
characters of it.

And the plan gave a worker a piece it could never finish: the Integrator
owned "packaging/stock_dashboard_release.zip". ``write_file`` refuses an
archive (it writes text), and ``run_python`` is refused while the piece's
own file is missing ("a script cannot produce it"). The worker made no
write call at all, and ended by broadcasting a claim that the archive had
been written. No archive was written.

THE RULES

* THE FILE UNDER REVIEW IS ATTACHED ONCE. It is skipped among the other
  files of the set by the ONE key for "the same file".
* A REVIEW THAT SAYS THE FILE WAS NOT SHOWN IS REFUSED. The review did not
  happen, so the piece is not failed and the worker is not sent back: the
  reviewer is asked again, WITH the file attached. This is the shipped
  v2.2.312/v2.2.328 refusal -- the wording was missing from its marker
  list.
* THE PACKAGE IS NOT A PIECE'S FILE. The kernel builds the package; a plan
  may not own an archive the customer did not declare.

These tests fail on the old tree on the ASSERTION and not on an import.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agentkernel.task import Task, TaskState
from agentkernel.task_store import TaskStore
from agentkernel.tools import _attach_deliverable_content
from agentkernel.tools import _drop_items_that_claim_an_undeclared_file
from agentkernel.verdicts import fail_names_no_defect

THE_BRIEF = (
    "Build a stock dashboard web app. It must have: a Python data layer "
    "(data/fetcher.py) that pulls quotes from the Yahoo Finance API; a "
    "FastAPI server (server/main.py) that serves them; a browser front end "
    "(frontend/index.html) that draws a price chart; a static stylesheet "
    "(frontend/styles.css); a test suite (tests/test_fetcher.py) that "
    "checks the fetcher against recorded fixtures; and a packaging script "
    "(packaging/build.py) that produces the release archive."
)

THE_SIX = [
    "data/fetcher.py",
    "server/main.py",
    "frontend/index.html",
    "frontend/styles.css",
    "tests/test_fetcher.py",
    "packaging/build.py",
]

#: The QC's own words on the live job (48f3ba8f), 2026-11-30.
THE_BLIND_VERDICT = (
    "FAIL: the required deliverable could not be judged because its "
    "content was not in my request body. subtask e7d75fba-1373-4289-b87f-"
    "b321ec22d9c2 must produce jobs/48f3ba8f-e02f-4f17-9d46-4a391bb33de7/"
    "packaging/build.py (a runnable zip/tar.gz assembler for all six "
    "deliverables plus README run instructions), but I received only "
    "partial recon reads of the sibling files and broadcasts -- no text "
    "or manifest for packaging/build.py. FIX: paste the full contents of "
    "jobs/48f3ba8f-e02f-4f17-9d46-4a391bb33de7/packaging/build.py (and "
    "any README it generates) so QC can check it against the requirements"
)

#: A real finding, on the same job: the QC was RIGHT about this one.
THE_REAL_FINDING = (
    "FAIL data/fetcher.py against brief requirements. (1) Live-quote "
    "extraction is dead: `_extract_quote` reads flat keys "
    "`payload[\"price\"]`, but the documented endpoint "
    "`/v8/finance/chart/{symbol}` nests them under "
    "`quoteResponse.result[0].meta`. So every real Yahoo response yields "
    "None. Fix `_extract_quote` to read "
    "`.get(\"quoteResponse\", {}).get(\"result\")[0][\"meta\"]`."
)


class _Case(unittest.TestCase):
    """A set job of six files, and the store it lives in."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.job = "job-1"
        self.base = self.root / "companies" / self.cid
        self.jobdir = self.base / "workspace" / "jobs" / self.job
        self.jobdir.mkdir(parents=True, exist_ok=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id=self.job,
            title="Create a stock dashboard using yahoo finance data",
            spec={"text": THE_BRIEF, "quality_bar": 0.9,
                  "deliverable_spec": {"required_files": list(THE_SIX)}},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # ---- helpers --------------------------------------------------------

    def _write(self, rel: str, text: str) -> None:
        path = self.jobdir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def _bus(self):
        from agentkernel.bus import MessageBus
        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        return bus

    def _ctx(self, bus=None):
        bus = bus if bus is not None else self._bus()
        return SimpleNamespace(tasks=self.store, company_id=self.cid, bus=bus,
                               current_task_id=self.job,
                               current_subtask_id="")

    def _item(self, title, path, role="Programmer", final=False):
        return {"title": title, "assigned_to": role, "final": final,
                "spec": {"assignment": "Build %s" % path,
                         "output_path": path}}


class TestTheFileUnderReviewIsAttachedOnce(_Case):
    """F1. THE FILE UNDER REVIEW IS ATTACHED ONCE."""

    def test_the_file_under_review_is_not_attached_twice(self) -> None:
        """THE DEFECT. The reviewer got the same file twice."""
        self._write("data/fetcher.py", "def fetch_quotes():\n    return []\n")
        self._write("server/main.py", "app = 1\n")
        self._write("frontend/styles.css", ".hint { color: red; }\n")
        body = {
            "deliverable_path": "jobs/%s/data/fetcher.py" % self.job,
            "deliverable_manifest": {"files": [
                {"path": "data/fetcher.py"},
                {"path": "server/main.py"},
                {"path": "frontend/styles.css"},
            ]},
        }
        out = _attach_deliverable_content(body, self._ctx())
        self.assertIn("deliverable_content", out,
                      "the file under review must be attached")
        others = out.get("deliverable_files_content") or {}
        self.assertNotIn(
            "data/fetcher.py", others,
            "the file under review is attached a SECOND time among the "
            "other files of the set: the request carries it twice, and the "
            "duplicate is up to 18 KB of a 32 KB budget")
        self.assertIn("server/main.py", others,
                      "the other files of the set still come along")

    def test_the_file_under_review_is_attached_whole(self) -> None:
        """THE KEPT INVARIANT. The reviewer still gets the file."""
        self._write("data/fetcher.py", "def fetch_quotes():\n    return []\n")
        self._write("server/main.py", "app = 1\n")
        body = {
            "deliverable_path": "jobs/%s/data/fetcher.py" % self.job,
            "deliverable_manifest": {"files": [
                {"path": "data/fetcher.py"},
                {"path": "server/main.py"},
            ]},
        }
        out = _attach_deliverable_content(body, self._ctx())
        self.assertIn("def fetch_quotes", out.get("deliverable_content") or "",
                      "the reviewer must still be shown the file")


class TestAReviewThatSaysTheFileWasNotShownIsRefused(unittest.TestCase):
    """F2. A REVIEW THAT SAYS THE FILE WAS NOT SHOWN IS REFUSED."""

    def test_the_live_blind_verdict_is_refused(self) -> None:
        """THE DEFECT. The kernel accepted this verdict and failed a
        correct file, and told the WORKER to paste it."""
        self.assertTrue(
            fail_names_no_defect(THE_BLIND_VERDICT),
            "the reviewer said it was shown no text and no manifest for "
            "the file: the review did not happen, so the verdict is not a "
            "verdict and the piece must not be failed for it")

    def test_a_real_finding_is_not_refused(self) -> None:
        """THE KEPT INVARIANT. A real defect still stands."""
        self.assertFalse(
            fail_names_no_defect(THE_REAL_FINDING),
            "the reviewer named the defect, the file and the fix: that is a "
            "finding, and the worker can act on it")

    def test_a_file_that_really_has_no_text_is_still_a_finding(self) -> None:
        """THE KEPT INVARIANT. An empty file is the kernel's own fact."""
        self.assertFalse(
            fail_names_no_defect("FAIL data/fetcher.py: the file is empty"),
            "an empty file is a defect the worker can fix")


class TestThePackageIsNotAPiecesFile(_Case):
    """F3. THE PACKAGE IS NOT A PIECE'S FILE."""

    def test_a_plan_may_not_own_an_archive(self) -> None:
        """THE DEFECT. The Integrator owned a .zip it could never write."""
        items = [
            self._item("Data layer - fetcher.py",
                       "jobs/%s/data/fetcher.py" % self.job),
            self._item("Integration - assemble stock_dashboard_release.zip",
                       "jobs/%s/packaging/stock_dashboard_release.zip" % self.job,
                       role="Integrator"),
            self._item("Ship it", "jobs/%s/README.md" % self.job,
                       role="Integrator", final=True),
        ]
        kept, dropped, _declared = _drop_items_that_claim_an_undeclared_file(
            self._ctx(), self.job, items)
        owned = [str(i.get("spec", {}).get("output_path") or "")
                 for i in kept]
        self.assertNotIn(
            "jobs/%s/packaging/stock_dashboard_release.zip" % self.job, owned,
            "the kernel builds the package: a piece may not own the "
            "archive, because write_file refuses one and run_python is "
            "refused while the piece's file is missing -- so the piece can "
            "never finish and the job waits for it for ever")
        reasons = " | ".join(str(d.get("reason") or "") for d in dropped)
        self.assertIn("kernel builds the package", reasons,
                      "the drop must say WHY: %r" % (reasons,))

    def test_a_declared_archive_is_the_customers_and_survives(self) -> None:
        """THE KEPT INVARIANT. A brief may name a .zip of its own."""
        self.store.save(Task(
            id="job-2", title="a job that ships a zip",
            spec={"text": "Deliver the design pack as design-pack.zip.",
                  "deliverable_spec": {"required_files": ["design-pack.zip"]}},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER"))
        items = [
            self._item("The design pack", "jobs/job-2/design-pack.zip"),
        ]
        kept, dropped, _declared = _drop_items_that_claim_an_undeclared_file(
            self._ctx(), "job-2", items)
        self.assertEqual(len(kept), 1,
                         "a DECLARED archive is the customer's own file: %r"
                         % (dropped,))
        self.assertEqual(dropped, [])

    def test_an_archive_is_not_a_source_file(self) -> None:
        """THE ONE READER, asked through the kernel's own doors."""
        try:
            from agentkernel.paths import is_an_archive_file
        except ImportError as exc:  # noqa: BLE001
            self.fail("the kernel has no reader for what an archive is: %r"
                      % (exc,))
        self.assertTrue(is_an_archive_file("deliverable.zip"))
        self.assertTrue(is_an_archive_file("packaging/release.tar.gz"))
        self.assertFalse(is_an_archive_file("packaging/build.py"))
        self.assertFalse(is_an_archive_file("data/fixtures.json"))


if __name__ == "__main__":
    unittest.main()
