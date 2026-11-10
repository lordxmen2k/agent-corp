"""THE KERNEL DOES NOT PACK ITS OWN TRANSCRIPT (v2.2.175).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) packed its own internal conversation into the
deliverable the customer receives.

WHAT HAPPENED

The job folder holds the six files the customer asked for AND
``conversation.jsonl``: the kernel's own transcript of its own agents
talking to each other. It was 43 MB.

The reviewer's verdict named it, and named it correctly::

    The final deliverable is a zip that the customer receives. The job
    folder currently also contains conversation.jsonl, a 14,046,112-byte
    internal transcript of our own agent conversation, and the zip has
    been built from the whole folder. That internal log must not ship.

No worker could fix it. The ARCHIVE is built by the KERNEL, from the
whole folder, and the model cannot change what the kernel packs: it was
handed a zip it did not make and told to fix the zip.

THE FIX

The kernel's own working files are never packed. The same rule the
archive and its manifest already follow: the kernel's files are not the
deliverable, and a deliverable that carries them is not the customer's
work.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.package import (EXCLUDED_NAMES,  # noqa: E402
                                  build_manifest, package_directory)


class TestTheKernelDoesNotPackItsOwnTranscript(unittest.TestCase):
    """The internal transcript must never reach the customer."""

    def setUp(self) -> None:
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "job"
        self.root.mkdir(parents=True)
        (self.root / "index.html").write_text("<!doctype html>", encoding="utf-8")
        (self.root / "app.js").write_text("// app\n", encoding="utf-8")
        (self.root / "conversation.jsonl").write_text(
            '{"from_role": "CEO", "body": "our own private talk"}\n' * 50,
            encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_the_transcript_is_on_the_never_packed_list(self) -> None:
        self.assertIn(
            "conversation.jsonl", EXCLUDED_NAMES,
            "the kernel's own transcript is not the customer's deliverable",
        )

    def test_the_archive_does_not_carry_the_transcript(self) -> None:
        out = self.root / "deliverable.zip"
        package_directory(self.root, out)
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
        self.assertNotIn(
            "conversation.jsonl", names,
            "the customer receives 43 MB of the kernel's own agents talking "
            "to each other",
        )
        self.assertIn("index.html", names)
        self.assertIn("app.js", names)

    def test_the_manifest_does_not_list_the_transcript(self) -> None:
        manifest = build_manifest(self.root)
        listed = [f.path for f in manifest.files]
        self.assertNotIn("conversation.jsonl", listed)
        self.assertIn("index.html", listed)
        self.assertEqual(manifest.file_count, 2)


if __name__ == "__main__":
    unittest.main()
