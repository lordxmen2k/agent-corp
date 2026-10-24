"""A raster image is not text, and the rubric must not pretend it is.

v2.2.132. The rubric reads a deliverable as text. A PNG read as UTF-8 with
``errors="replace"`` comes back as a run of replacement characters, and a
rubric that scored that as prose would let a bitmap satisfy a requirement
it never met -- which is the one thing a benchmark may not do.

So a binary file contributes NOTHING to the content checks. The rubric
cannot judge an image's pixels and it says so by finding nothing in the
file: it never guesses, and it never scores a mangled byte string as if
it were a sentence.

The vector families are unaffected: SVG, SRT, CSV and markdown are text,
and the rubric judges them properly.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evals"))

import rubric  # noqa: E402

PNG_BYTES = (b"\x89PNG\r\n\x1a\n" b"SABLEWOOD" b"\xff\xfe\x00\x80")


def _brief() -> dict:
    return {
        "id": "binary-probe",
        "title": "binary probe",
        "role": "Designer",
        "output_path": "notes.md",
        "brief": "A brief.",
        "requirements": ["The word SABLEWOOD appears."],
        "rubric": {
            "required_files": ["notes.md", "logo.png"],
            "required_elements": ["SABLEWOOD"],
            "min_bytes": 100,
            "no_banned_phrases": ["TODO"],
        },
    }


class TestIsBinary(unittest.TestCase):
    def test_a_png_is_binary(self) -> None:
        body = PNG_BYTES.decode("utf-8", errors="replace")
        self.assertTrue(rubric.is_binary(body))

    def test_text_is_not_binary(self) -> None:
        self.assertFalse(rubric.is_binary("SABLEWOOD furniture"))
        self.assertFalse(rubric.is_binary(""))

    def test_one_stray_byte_does_not_make_text_binary(self) -> None:
        body = "SABLEWOOD furniture, with one odd byte: \xff and more text."
        self.assertFalse(rubric.is_binary(body))

    def test_a_nul_byte_is_binary(self) -> None:
        self.assertTrue(rubric.is_binary("SABLE\x00WOOD"))


class TestABinaryFileIsNotScoredAsText(unittest.TestCase):
    """The regression: the old rubric joined the mangled bytes into the
    package, so a bitmap could satisfy a text requirement."""

    def test_a_binary_file_contributes_no_content(self) -> None:
        brief = _brief()
        files = {
            "notes.md": "",
            "logo.png": PNG_BYTES.decode("utf-8", errors="replace"),
        }
        result = rubric.score(brief, "", path="notes.md", files=files)
        self.assertIn("structure", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_the_same_brief_passes_with_real_text(self) -> None:
        brief = _brief()
        files = {
            "notes.md": "SABLEWOOD is the name of the workshop, and this "
                        "sentence is here so the brief has some substance to "
                        "it, because a rubric that measures substance "
                        "should see substance.",
            "logo.png": PNG_BYTES.decode("utf-8", errors="replace"),
        }
        result = rubric.score(brief, files["notes.md"], path="notes.md",
                              files=files)
        self.assertNotIn("structure", result["failed_gates"])
        self.assertTrue(result["passed"], result["issues"])


class TestTheVectorFamiliesAreStillText(unittest.TestCase):
    """The fix must not take the image family down with it."""

    def test_an_svg_is_text(self) -> None:
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
               "<text>SABLEWOOD</text></svg>")
        self.assertFalse(rubric.is_binary(svg))

    def test_a_subtitle_file_is_text(self) -> None:
        srt = ("1\n00:00:00,000 --> 00:00:02,500\nKettle River Pale Ale\n\n")
        self.assertFalse(rubric.is_binary(srt))

    def test_the_wordmark_reference_is_not_binary(self) -> None:
        brief = rubric.brief_by_id("harborlight-wordmark")
        for name, body in rubric.reference_deliverable(brief).items():
            self.assertFalse(rubric.is_binary(body), name)


if __name__ == "__main__":
    unittest.main()
