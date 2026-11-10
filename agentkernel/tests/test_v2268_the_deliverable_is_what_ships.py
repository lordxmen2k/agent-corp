"""v2.2.268: THE DELIVERABLE IS WHAT SHIPS.

    "All this is your garbage, nothing works:"
    (the customer's screen, full of)
    "This is a REVISION ... the version the QC REJECTED ... There are no
    reviewer notes for this file"

WHAT THE JOB LOOKED LIKE. The LumiGreet web app (8d350c8a) had all 30
of the customer's contract files on disk, and it never reached
delivered. It churned instead: 735 pieces, 705 of them superseded, and
the manifest rewritten over and over.

WHY. The brief named 30 files. The archive the customer downloads
carries 63 -- it is built from the job folder, which is the
deliverable. The PWA icons (icon.svg, icon-192.png, icon-512.png,
icon-maskable-512.png) are in the folder, in the archive, and the
manifest and the page LINK to them.

And the consistency check said:

    "the page loads '/icon.svg' with <link> but that file is not part
     of the deliverable, so the browser gets a 404"

A 404 that CANNOT HAPPEN: the file ships. The check only knew the
brief's 30 files, so it called a shipped file a missing one, and the
worker was told to write the file again. Again. Again.

THE RULE. The question the check asks is "will the browser get a
404?", so it must be answered from the DELIVERABLE -- the job folder
the archive is built from -- and not from the brief's list of files,
which is a SUBSET of it.

ONE reader: ``package.list_files`` -- the same reader the packaging
uses -- so the check and the archive can never disagree.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import static_check, tools  # noqa: E402

PAGE = ('<html><head>'
        '<link rel="icon" href="/icon.svg">'
        '</head><body>hello</body></html>')


def _missing_asset_findings(findings):
    return [f for f in findings
            if "not part of the deliverable" in str(getattr(f, "detail", f))]


class TestTheCheckKnowsWhatShips(unittest.TestCase):
    def test_a_link_to_a_shipped_file_is_not_a_404(self) -> None:
        """THE FIX. The customer's PWA icons."""
        findings = static_check.check_web_set(
            {"index.html": PAGE},
            extra_names={"frontend/public/icon.svg",
                         "frontend/public/icon-192.png"})
        self.assertEqual([], _missing_asset_findings(findings),
                         "a shipped file was called a 404: %r"
                         % ([f.detail for f in findings],))

    def test_a_link_to_a_file_that_is_not_shipped_is_still_an_error(self) -> None:
        """THE FIX. The check must not go blind."""
        findings = static_check.check_web_set({"index.html": PAGE})
        self.assertTrue(_missing_asset_findings(findings),
                        "a real 404 was not reported: %r"
                        % ([f.detail for f in findings],))

    def test_the_baseline_is_read_with_the_same_names(self) -> None:
        """THE FIX. A revision is judged against the same deliverable."""
        findings = static_check.new_findings(
            {"index.html": PAGE},
            {"index.html": PAGE},
            extra_names={"frontend/public/icon.svg"})
        self.assertEqual([], _missing_asset_findings(findings))

    def test_the_extra_names_only_ever_remove_a_finding(self) -> None:
        """THE FIX. The extra names cannot invent a new complaint."""
        plain = static_check.new_findings({"index.html": PAGE})
        shipped = static_check.new_findings(
            {"index.html": PAGE},
            extra_names={"frontend/public/icon.svg"})
        plain_details = [f.detail for f in plain]
        shipped_details = [f.detail for f in shipped]
        self.assertTrue(set(shipped_details).issubset(set(plain_details)))
        self.assertLess(len(shipped_details), len(plain_details))


class TestTheOneReader(unittest.TestCase):
    def test_the_reader_lists_what_the_package_carries(self) -> None:
        """THE FIX. The reader is the packaging's own reader."""
        class _Ctx:
            company_id = "co-v2268"

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            job = root / "jobs" / "task-1"
            (job / "frontend" / "public").mkdir(parents=True)
            (job / "frontend" / "public" / "icon.svg").write_text(
                "<svg/>", encoding="utf-8")
            (job / "frontend" / "index.html").write_text(PAGE,
                                                        encoding="utf-8")
            original = tools._workspace_root
            tools._workspace_root = lambda company_id: root
            try:
                names = tools._shipped_file_names(_Ctx(), "task-1")
            finally:
                tools._workspace_root = original
        self.assertIn("frontend/public/icon.svg", names)
        self.assertIn("frontend/index.html", names)

    def test_the_reader_never_raises(self) -> None:
        """THE FIX. A reader that raises closes the door."""
        class _Ctx:
            company_id = "co-v2268"

        original = tools._workspace_root
        tools._workspace_root = lambda company_id: Path("/nonexistent-root")
        try:
            names = tools._shipped_file_names(_Ctx(), "task-1")
        finally:
            tools._workspace_root = original
        self.assertEqual(set(), names)


if __name__ == "__main__":
    unittest.main()
