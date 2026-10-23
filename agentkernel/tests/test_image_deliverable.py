"""The kernel must know what an image deliverable ACTUALLY is.

Why these tests exist
---------------------
The kernel reads deliverable TEXT. An image deliverable was therefore
unverifiable: a zero-byte ``poster.png``, or a markdown fallback written
to a ``.png`` path, zipped fine and satisfied ``file_exists``. The QC
read it as text and passed the job. The customer got a broken file.

``agentkernel.imagecheck`` is the kernel-side half of the fix: it reads
the file's real bytes and refuses the ones that are not the image they
claim to be. These tests pin that behaviour on REAL bytes -- a real
1x1 PNG, a real GIF, a real JPEG frame header, a real SVG -- all built
here, with no binary fixtures committed and no network access.

The behaviours pinned here (one per test):

* ``read_image`` reports the format and the pixel size of a valid PNG,
  GIF, JPEG and SVG;
* ``read_image`` returns None for a truncated PNG, for a text file, for
  an empty file and for a missing file -- it never guesses;
* ``check_image`` passes a valid PNG with no failures at all;
* ``check_image`` refuses an empty file, a missing file, a text file
  named ``.png``, a truncated PNG and a size-less SVG, each with a
  message naming the problem and the file;
* ``describe_image`` and ``image_summary`` produce the documented shapes
  and never raise, whatever they are handed.

These tests fail on the old code: ``agentkernel.imagecheck`` does not
exist there, so the import fails and every test in this file errors --
which is the point. The behaviours each one pins are listed above.
"""
from __future__ import annotations

import struct
import sys
import tempfile
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.imagecheck import (  # noqa: E402
    check_image,
    describe_image,
    image_summary,
    read_image,
)

# ---- real byte fixtures --------------------------------------------------

# The canonical 67-byte 1x1 transparent PNG: signature, IHDR (1x1, 8-bit
# RGBA), one IDAT, IEND.
PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a"      # signature
    "0000000d"              # IHDR length
    "49484452"              # "IHDR"
    "00000001"              # width  = 1
    "00000001"              # height = 1
    "0806000000"            # bit depth 8, colour type 6, compression, filter, interlace
    "1f15c489"              # IHDR CRC
    "0000000a"              # IDAT length
    "49444154"              # "IDAT"
    "789c6300010000050001"  # zlib stream
    "0d0a2db4"              # IDAT CRC
    "00000000"              # IEND length
    "49454e44"              # "IEND"
    "ae426082"              # IEND CRC
)

# The classic 35-byte 1x1 GIF89a.
GIF_1X1 = bytes.fromhex(
    "474946383961"      # "GIF89a"
    "01000100"          # logical screen: width 1, height 1 (LE u16 each)
    "800000"            # packed (global colour table, 2 entries), background, aspect
    "000000"            # colour table entry 0
    "ffffff"            # colour table entry 1
    "2c"                # image separator
    "00000000"          # image left, top
    "01000100"          # image width 1, height 1
    "00"                # packed
    "02"                # LZW minimum code size
    "02"                # sub-block length
    "4401"              # sub-block data
    "00"                # block terminator
    "3b"                # trailer
)

# A JPEG header with a SOF0 frame: SOI, SOF0 (400x48), EOI.
JPEG_SOF0 = bytes.fromhex(
    "ffd8"              # SOI
    "ffc0"              # SOF0 marker
    "0011"              # segment length 17
    "08"                # sample precision
    "0030"              # height 48
    "0190"              # width 400
    "03"                # 3 components
    "011100"            # component 1: id, sampling, quantisation table
    "021101"            # component 2
    "031101"            # component 3
    "ffd9"              # EOI
)

SVG_WITH_SIZE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60" '
    'viewBox="0 0 120 60"><rect width="120" height="60" fill="#123456"/></svg>'
)

SVG_WITHOUT_SIZE = (
    '<svg xmlns="http://www.w3.org/2000/svg">'
    '<rect width="10" height="10" fill="#123456"/></svg>'
)


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    """A PNG chunk: length, type, payload, CRC32 of type+payload."""
    return (
        struct.pack(">I", len(payload))
        + chunk_type
        + payload
        + struct.pack(">I", zlib.crc32(chunk_type + payload) & 0xFFFFFFFF)
    )


def _padded_png() -> bytes:
    """A valid 1x1 PNG that is comfortably over the 1 KB size minimum.

    A tEXt chunk is ANCILLARY, so it may sit between IHDR and IEND and
    the file is still a sound PNG -- which lets the "this file is an
    acceptable image deliverable" test use the DEFAULT minimum size
    instead of a lowered one.
    """
    padding = b"Comment\x00" + b"x" * 2000
    return PNG_1X1[:55] + _png_chunk(b"tEXt", padding) + PNG_1X1[55:]


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


@pytest.fixture
def tmp_path() -> Path:
    """A scratch directory for this test's fixtures.

    Deliberately NOT pytest's built-in ``tmp_path``: its base directory
    is ``<tempdir>/pytest-of-<user>``, which is ACL-locked in some
    Windows environments (WinError 5). pytest then fails every test in
    the file during fixture setup -- before a single assertion runs --
    and the failure looks like a broken test file rather than a broken
    temp root. ``tempfile.mkdtemp`` lands in the same temp root and is
    always writable.
    """
    return Path(tempfile.mkdtemp(prefix="ac-image-deliverable-"))


def _messages_containing(failures: list[str], needle: str) -> list[str]:
    return [f for f in failures if needle in f]


# ---- read_image ----------------------------------------------------------

def test_read_image_reports_png_format_and_size(tmp_path):
    """A valid PNG is reported as a PNG, at its real pixel size."""
    path = _write(tmp_path, "poster.png", _padded_png())
    info = read_image(path)
    assert info is not None
    assert info.fmt == "png"
    assert (info.width, info.height) == (1, 1)
    assert info.bytes == path.stat().st_size


def test_read_image_reports_gif_format_and_size(tmp_path):
    """A valid GIF is reported as a GIF, from its logical screen descriptor."""
    path = _write(tmp_path, "badge.gif", GIF_1X1)
    info = read_image(path)
    assert info is not None
    assert info.fmt == "gif"
    assert (info.width, info.height) == (1, 1)


def test_read_image_reports_jpeg_format_and_size(tmp_path):
    """A valid JPEG is reported as a JPEG, from its SOF0 frame header."""
    path = _write(tmp_path, "photo.jpg", JPEG_SOF0)
    info = read_image(path)
    assert info is not None
    assert info.fmt == "jpeg"
    assert (info.width, info.height) == (400, 48)


def test_read_image_reports_svg_format_and_size(tmp_path):
    """A valid SVG is reported as an SVG, from width/height or the viewBox."""
    path = _write(tmp_path, "logo.svg", SVG_WITH_SIZE.encode("utf-8"))
    info = read_image(path)
    assert info is not None
    assert info.fmt == "svg"
    assert (info.width, info.height) == (120, 60)


def test_read_image_returns_none_for_truncated_png(tmp_path):
    """A PNG cut off mid-header is NOT an image: read_image refuses it."""
    path = _write(tmp_path, "cut.png", PNG_1X1[:30])
    assert read_image(path) is None


def test_read_image_returns_none_for_text_file(tmp_path):
    """Bytes that are not an image are not guessed into one."""
    path = _write(tmp_path, "notes.png", b"not an image\n")
    assert read_image(path) is None


def test_read_image_returns_none_for_empty_file(tmp_path):
    """An empty file is not an image."""
    path = _write(tmp_path, "empty.png", b"")
    assert read_image(path) is None


def test_read_image_returns_none_for_missing_file(tmp_path):
    """A missing file is not an image, and does not raise."""
    assert read_image(tmp_path / "nope.png") is None


# ---- check_image ---------------------------------------------------------

def test_check_image_accepts_a_valid_png(tmp_path):
    """A sound PNG over the size minimum has NO failures."""
    path = _write(tmp_path, "poster.png", _padded_png())
    assert check_image(path) == []


def test_check_image_accepts_valid_gif_jpeg_and_svg(tmp_path):
    """The other supported formats are sound files too."""
    gif = _write(tmp_path, "badge.gif", GIF_1X1)
    jpg = _write(tmp_path, "photo.jpg", JPEG_SOF0)
    svg = _write(tmp_path, "logo.svg", SVG_WITH_SIZE.encode("utf-8"))
    assert check_image(gif, min_bytes=0) == []
    assert check_image(jpg, min_bytes=0) == []
    assert check_image(svg, min_bytes=0) == []


def test_check_image_reports_an_empty_file(tmp_path):
    """A 0-byte .png is a broken download, and the message says so."""
    path = _write(tmp_path, "empty.png", b"")
    failures = check_image(path)
    assert failures
    assert _messages_containing(failures, "empty")


def test_check_image_reports_a_missing_file(tmp_path):
    """A missing deliverable is reported, not ignored."""
    failures = check_image(tmp_path / "missing.png")
    assert failures
    assert _messages_containing(failures, "missing")


def test_check_image_reports_a_text_file_named_png(tmp_path):
    """The extension is a claim; the bytes are the truth.

    A text file named ``.png`` is the live failure this module exists
    for, so the message must say the bytes are not a PNG and that the
    extension and the content disagree.
    """
    path = _write(tmp_path, "poster.png", b"not an image\n")
    failures = check_image(path)
    assert failures
    assert _messages_containing(failures, "not a PNG")
    assert _messages_containing(failures, "disagree")


def test_check_image_reports_an_extension_that_disagrees_with_the_bytes(tmp_path):
    """Real GIF bytes in a file named .png is also a disagreement."""
    path = _write(tmp_path, "poster.png", GIF_1X1)
    failures = check_image(path)
    assert failures
    assert _messages_containing(failures, "GIF")
    assert _messages_containing(failures, "disagree")


def test_check_image_reports_a_truncated_png(tmp_path):
    """A PNG with a cut-off header is reported as truncated or corrupt."""
    path = _write(tmp_path, "cut.png", PNG_1X1[:30])
    failures = check_image(path)
    assert failures
    assert _messages_containing(failures, "truncated")


def test_check_image_reports_a_jpeg_without_a_frame_header(tmp_path):
    """A JPEG whose markers never reach an SOFn has no size to judge."""
    path = _write(tmp_path, "broken.jpg", bytes.fromhex("ffd8ffd9"))
    failures = check_image(path)
    assert failures
    assert _messages_containing(failures, "frame header")


def test_check_image_reports_a_file_below_the_size_minimum(tmp_path):
    """A sound but tiny PNG is still under the deliverable minimum."""
    path = _write(tmp_path, "tiny.png", PNG_1X1)
    failures = check_image(path)
    assert failures
    assert _messages_containing(failures, "smaller than")


def test_check_image_reports_an_svg_with_no_size(tmp_path):
    """An SVG with neither width/height nor a viewBox has no size at all."""
    path = _write(tmp_path, "logo.svg", SVG_WITHOUT_SIZE.encode("utf-8"))
    failures = check_image(path, min_bytes=0)
    assert failures
    assert _messages_containing(failures, "viewBox")


def test_check_image_never_raises_on_junk(tmp_path):
    """Garbage bytes produce messages, not an exception."""
    path = _write(tmp_path, "junk.png", bytes(range(256)))
    failures = check_image(path)
    assert failures
    assert all(isinstance(f, str) and f for f in failures)


def test_check_image_never_raises_on_a_directory(tmp_path):
    """A directory in place of a deliverable is reported, not raised."""
    failures = check_image(tmp_path)
    assert failures
    assert all(isinstance(f, str) and f for f in failures)


# ---- describe_image / image_summary --------------------------------------

def test_describe_image_of_a_valid_png(tmp_path):
    """The documented shape: ``name -- PNG, 1x1, 2.0 KB``."""
    path = _write(tmp_path, "poster.png", _padded_png())
    line = describe_image(path)
    assert line.startswith("poster.png -- PNG, 1x1, ")
    assert line.endswith(" KB")


def test_describe_image_of_an_unreadable_file(tmp_path):
    """An unreadable file says so plainly instead of guessing."""
    path = _write(tmp_path, "poster.png", b"not an image\n")
    assert describe_image(path) == "poster.png -- not a readable image"


def test_image_summary_is_one_line_per_path(tmp_path):
    """One line per path, separated by newlines."""
    good = _write(tmp_path, "poster.png", _padded_png())
    bad = _write(tmp_path, "notes.png", b"not an image\n")
    summary = image_summary([good, bad])
    lines = summary.split("\n")
    assert len(lines) == 2
    assert lines[0].startswith("poster.png -- PNG, 1x1")
    assert lines[1] == "notes.png -- not a readable image"


def test_image_summary_never_raises(tmp_path):
    """Junk input still yields a string, and never an exception."""
    assert image_summary([]) == ""
    assert image_summary([tmp_path / "missing.png"]) != ""
    assert image_summary([tmp_path]) != ""
    assert image_summary(["not a path at all"]) != ""
