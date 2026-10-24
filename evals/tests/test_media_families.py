"""The image family and the video package have to be REALLY scored.

v2.2.132. The families agent-corp actually sells include vector artwork
and a cut video package. The question this file answers is whether the
rubric can tell a good one from a bad one, and the answer has to be
yes -- for the same reason it is yes for a document: the rubric checks
the thing the brief promised.

An SVG is TEXT. So the rubric can check the canvas the artwork declares,
the two inks as attributes on real shapes, the wordmark as live text, and
the loop in a motion banner. An SRT is TEXT, so the rubric can check the
cue count and the timecodes.

What the rubric CANNOT do is judge a raster image's pixels. There is no
brief in the set that asks for one, and if there were, the rubric would
say so rather than guess -- see test_binary_deliverable.py.

These tests fail if the image and video checks stop being gates.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evals"))

import rubric  # noqa: E402

IMAGE_BRIEFS = ("harborlight-wordmark", "fennwick-motion-banner",
                "sablewood-logo-suite")
VIDEO_BRIEFS = ("saltcreek-teaser-package",)


def _score(brief: dict, files: dict[str, str]) -> dict:
    entry = Path(str(brief.get("output_path") or "")).name
    return rubric.score(brief, "\n".join(files.values()), path=entry,
                        files=files)


def _reference(brief_id: str) -> tuple[dict, dict[str, str]]:
    brief = rubric.brief_by_id(brief_id)
    return brief, rubric.reference_deliverable(brief)


class TestTheImageFamilyIsReallyScored(unittest.TestCase):
    """The SVG is text, so the artwork is checkable."""

    def test_the_reference_is_full_marks(self) -> None:
        for brief_id in IMAGE_BRIEFS:
            brief, files = _reference(brief_id)
            result = _score(brief, files)
            self.assertTrue(result["passed"], f"{brief_id}: {result['issues']}")

    def test_a_wrong_canvas_size_fails(self) -> None:
        brief, files = _reference("sablewood-logo-suite")
        files["sablewood-mark.svg"] = files["sablewood-mark.svg"].replace(
            'viewBox="0 0 512 512"', 'viewBox="0 0 600 600"')
        result = _score(brief, files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_an_outlined_wordmark_fails(self) -> None:
        """The wordmark has to stay live text: the workshop re-kerns it."""
        brief, files = _reference("harborlight-wordmark")
        files["harborlight-wordmark.svg"] = files[
            "harborlight-wordmark.svg"].replace("<text", "<converted-to-outlines")
        result = _score(brief, files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_a_third_colour_fails(self) -> None:
        """Two inks, and no others: a print run cannot take a third."""
        brief, files = _reference("sablewood-logo-suite")
        files["sablewood-mark.svg"] = files["sablewood-mark.svg"].replace(
            'fill="#C8A165"', 'fill="#B33A3A"')
        result = _score(brief, files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_a_banner_that_plays_once_fails(self) -> None:
        """The motion banner has to loop."""
        brief, files = _reference("fennwick-motion-banner")
        files["fennwick-motion-banner.svg"] = files[
            "fennwick-motion-banner.svg"].replace(
                'repeatCount="indefinite"', 'repeatCount="1"')
        result = _score(brief, files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_a_missing_file_fails(self) -> None:
        """A logo suite that ships three of its four files is not a suite."""
        brief, files = _reference("sablewood-logo-suite")
        del files["sablewood-favicon.svg"]
        result = _score(brief, files)
        self.assertIn("contract", result["failed_gates"])
        self.assertFalse(result["passed"])


class TestTheVideoPackageIsReallyScored(unittest.TestCase):
    """The cut sheet and the subtitle file are both text."""

    def test_the_reference_is_full_marks(self) -> None:
        for brief_id in VIDEO_BRIEFS:
            brief, files = _reference(brief_id)
            result = _score(brief, files)
            self.assertTrue(result["passed"], f"{brief_id}: {result['issues']}")

    def test_a_lost_cue_fails(self) -> None:
        """Twelve cues, and the sound-off viewer needs all of them."""
        brief, files = _reference("saltcreek-teaser-package")
        files["saltcreek-teaser.srt"] = files["saltcreek-teaser.srt"].replace(
            "\n11\n00:00:17,000 --> 00:00:18,500", "")
        result = _score(brief, files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_a_cut_sheet_without_its_shot_fails(self) -> None:
        brief, files = _reference("saltcreek-teaser-package")
        files["saltcreek-teaser-cut-sheet.md"] = files[
            "saltcreek-teaser-cut-sheet.md"].replace("## Shot 6", "## Shot 7")
        result = _score(brief, files)
        self.assertFalse(result["passed"])


class TestTheFamiliesAreNamed(unittest.TestCase):
    """The benchmark has to say which briefs are image and video briefs."""

    def test_the_families_are_in_the_set(self) -> None:
        ids = {b["id"] for b in rubric.load_briefs()}
        for brief_id in IMAGE_BRIEFS + VIDEO_BRIEFS:
            self.assertIn(brief_id, ids)


if __name__ == "__main__":
    unittest.main()
