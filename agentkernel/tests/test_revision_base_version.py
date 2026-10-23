"""The base version of a revision is read from the CHANGE REQUEST when
the piece does not carry it (v2.2.109).

Live symptom: the Tico Coffee job (``fd52ea79``). The revision piece
``0c62cfaa`` was created before v2.2.101, so its spec carries no
``base_version``. That base version is what "the change was not made"
is measured against, and what the delivered files are restored from --
so without it the revision could neither be judged nor revived, and the
job sat in ``in_progress`` for hours.

The CHANGE REQUEST still knows: it is the version the customer asked to
change, and the request's own version is the one it would produce. So
the base is the request's version minus one.

These tests fail on the old code.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.changes import (  # noqa: E402
    STATUS_WORKING,
    ChangeRequest,
    ChangeRequestStore,
    base_version_of,
    job_folder,
    restore_revision_baseline,
    version_dir,
)

CID = "c1"
TASK = "job-1"


class TestTheBaseVersionComesFromTheRequest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        company = self.root / "companies" / CID
        company.mkdir(parents=True, exist_ok=True)
        self.crs = ChangeRequestStore(company / "change_requests.json")

        # The delivered version 1.
        self.folder = job_folder(CID, TASK)
        self.folder.mkdir(parents=True, exist_ok=True)
        snap = version_dir(CID, TASK, 1)
        snap.mkdir(parents=True, exist_ok=True)
        (snap / "index.html").write_text("<html>delivered</html>",
                                         encoding="utf-8")
        (snap / "styles.css").write_text(".hero-cta { margin: 0; }",
                                         encoding="utf-8")
        (self.folder / "index.html").write_text("<html>delivered</html>",
                                                encoding="utf-8")
        (self.folder / "styles.css").write_text(".hero-cta { margin: 0; }",
                                                encoding="utf-8")

        # The change request: it would produce version 2.
        self.cr = ChangeRequest(
            id="cr-1", task_id=TASK, kind="change",
            text="In styles.css the .hero-cta rule has no width rule.",
            status=STATUS_WORKING, version=2, subtask_id="sub-1")
        self.crs.add(self.cr)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _spec(self, **over) -> dict:
        spec = {
            "output_path": "jobs/%s/index.html" % TASK,
            "revision_of": "the-original-piece",
            "change_request": "cr-1",
            "qc_feedback": ("In styles.css the .hero-cta rule has no width "
                            "rule. Add 'width: 100%' and change nothing else."),
            "deliverable_spec": {
                "required_files": ["index.html", "styles.css"],
                "entry": "index.html",
            },
        }
        spec.update(over)
        return spec

    def test_the_pieces_own_record_wins(self):
        """THE OLD CASE: the piece says which version it changes."""
        spec = self._spec(base_version=1)
        self.assertEqual(base_version_of(CID, TASK, spec), 1)

    def test_the_request_answers_when_the_piece_does_not(self):
        """THE DEFECT: the piece had no base version at all."""
        spec = self._spec()
        self.assertNotIn("base_version", spec)
        self.assertEqual(
            base_version_of(CID, TASK, spec), 1,
            "the request would produce version 2, so the version the "
            "customer had is 1")

    def test_a_piece_with_no_request_has_no_base_version(self):
        spec = self._spec()
        spec.pop("change_request")
        self.assertEqual(base_version_of(CID, TASK, spec), 0)

    def test_an_unknown_request_has_no_base_version(self):
        spec = self._spec(change_request="cr-does-not-exist")
        self.assertEqual(base_version_of(CID, TASK, spec), 0)

    def test_the_baseline_is_restored_from_the_request(self):
        """THE DEFECT: the broken rewrite stayed in the folder."""
        (self.folder / "index.html").write_text("<html>the rewrite</html>",
                                                encoding="utf-8")
        restored = restore_revision_baseline(CID, TASK, self._spec())
        self.assertIn("index.html", restored)
        self.assertEqual(
            (self.folder / "index.html").read_text(encoding="utf-8"),
            "<html>delivered</html>",
            "the delivered page must be back: a revision changes the "
            "DELIVERED version")

    def test_the_file_the_change_is_about_is_not_restored(self):
        changed = ".hero-cta { margin: 0; width: 100%; }"
        (self.folder / "styles.css").write_text(changed, encoding="utf-8")
        restore_revision_baseline(CID, TASK, self._spec())
        self.assertEqual((self.folder / "styles.css").read_text(encoding="utf-8"),
                         changed)


if __name__ == "__main__":
    unittest.main()
