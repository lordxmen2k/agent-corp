"""A revision starts from the DELIVERED version (v2.2.108).

Live symptom: the Tico Coffee job (``fd52ea79``). The assignment a
revision worker reads says, in as many words:

    The deliverable is a SET of files, and the others are already on
    disk. Do NOT rewrite them.

So the folder must hold the DELIVERED version -- or that sentence is a
lie. Three change requests failed on this job, and each of them
rewrote ``index.html`` (the wrong file). The rollbacks restored the
delivered version for the first two, but the request being worked on
now (``8fba91ed``) has a revision piece that rewrote ``index.html``
four times: while that piece is running, the folder holds the rewrite
(9496 bytes) instead of the delivered page (5924 bytes).

A revision that "leaves index.html exactly as it is" would then ship
the broken rewrite as the customer's version 2.

The baseline is restored before the revision is worked on -- except the
file the change is ABOUT, which is the worker's job.

These tests fail on the old code.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.changes import job_folder, version_dir  # noqa: E402

try:
    from agentkernel.changes import restore_revision_baseline
except ImportError:  # pragma: no cover - the old code has no such function
    restore_revision_baseline = None  # type: ignore[assignment]

DELIVERED = {
    "index.html": "<html><body>the delivered page</body></html>",
    "styles.css": ".hero-media { display: block; }",
    "app.js": "console.log('delivered');",
}

SPEC = {
    "output_path": "jobs/<tid>/index.html",
    "revision_of": "the-original-piece",
    "change_request": "cr-1",
    "qc_feedback": ("In styles.css the .hero-media rule has no width rule. "
                    "Add 'width: 100%' to that one rule and change nothing "
                    "else."),
    "base_version": 1,
    "deliverable_spec": {
        "required_files": ["index.html", "styles.css", "app.js"],
        "entry": "index.html",
    },
}


class TestARevisionStartsFromTheDeliveredVersion(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cid = "c1"
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.folder = job_folder(self.cid, "job-1")
        self.folder.mkdir(parents=True, exist_ok=True)

        # The DELIVERED version 1, as the customer received it.
        snap = version_dir(self.cid, "job-1", 1)
        snap.mkdir(parents=True, exist_ok=True)
        for name, text in DELIVERED.items():
            (snap / name).write_text(text, encoding="utf-8")
            (self.folder / name).write_text(text, encoding="utf-8")

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _spec(self, **over) -> dict:
        spec = dict(SPEC)
        spec["output_path"] = "jobs/job-1/index.html"
        spec.update(over)
        return spec

    def _restore(self, spec: dict) -> list:
        self.assertIsNotNone(
            restore_revision_baseline,
            "the kernel cannot restore the delivered version: a revision "
            "works on whatever was left in the folder")
        return restore_revision_baseline(self.cid, "job-1", spec)

    def test_a_failed_attempts_rewrite_is_restored(self):
        """THE DEFECT: the folder held the failed attempt's rewrite."""
        (self.folder / "index.html").write_text(
            "<html><body>the broken rewrite</body></html>", encoding="utf-8")
        self._restore(self._spec())
        self.assertEqual(
            (self.folder / "index.html").read_text(encoding="utf-8"),
            DELIVERED["index.html"],
            "the delivered page must be back: a revision changes the "
            "DELIVERED version")

    def test_every_other_file_is_restored(self):
        (self.folder / "index.html").write_text("<html>rewrite</html>",
                                                encoding="utf-8")
        (self.folder / "app.js").write_text("console.log('rewrite');",
                                            encoding="utf-8")
        self._restore(self._spec())
        self.assertEqual((self.folder / "app.js").read_text(encoding="utf-8"),
                         DELIVERED["app.js"])

    def test_the_file_the_change_is_about_is_NOT_restored(self):
        """The worker's work must not be thrown away."""
        changed = ".hero-media { display: block; width: 100%; }"
        (self.folder / "styles.css").write_text(changed, encoding="utf-8")
        self._restore(self._spec())
        self.assertEqual(
            (self.folder / "styles.css").read_text(encoding="utf-8"),
            changed,
            "the file the customer asked about is the worker's job: a "
            "restore there would throw the change away")

    def test_an_explicit_target_is_honoured(self):
        changed = "<html><body>the new page</body></html>"
        (self.folder / "index.html").write_text(changed, encoding="utf-8")
        self._restore(self._spec(target_file="index.html"))
        self.assertEqual((self.folder / "index.html").read_text(encoding="utf-8"),
                         changed)

    def test_without_a_base_version_nothing_is_restored(self):
        """Without the delivered version there is nothing to restore."""
        (self.folder / "index.html").write_text("<html>rewrite</html>",
                                                encoding="utf-8")
        spec = self._spec()
        spec.pop("base_version")
        self.assertEqual(self._restore(spec),
                         [])
        self.assertEqual((self.folder / "index.html").read_text(encoding="utf-8"),
                         "<html>rewrite</html>")

    def test_the_folder_that_holds_the_delivered_version_is_untouched(self):
        """THE OLD CASE: nothing to restore, nothing changes."""
        self._restore(self._spec())
        for name, text in DELIVERED.items():
            self.assertEqual((self.folder / name).read_text(encoding="utf-8"),
                             text)


if __name__ == "__main__":
    unittest.main()
