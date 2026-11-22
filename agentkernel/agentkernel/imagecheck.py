"""Read an image deliverable's REAL bytes, and refuse the ones that lie.

Why this module exists
----------------------
``agent-corp`` sells real work: images, landing pages, videos, apps. But the
kernel only ever read deliverable TEXT. A ``poster.png`` that was a zero-byte
file -- or a markdown fallback written to a ``.png`` path -- was
indistinguishable from a real 1200x630 PNG: it zipped fine, it satisfied the
contract's ``file_exists`` check, and the QC read it as text and called the
job done. The customer got a broken file and the review had nothing to judge.

That fallback is not hypothetical. ``agent.py``'s force-progress gate writes
``# Image deliverable -- pending`` to the ``.png`` output path when a worker
stalls (see ``_build_fallback_deliverable``), and ``tools.py``'s
``image_generate`` names a downloaded file ``image-0.png`` on the strength of
the URL's extension alone. The kernel was trusting the NAME of a file to
mean something about its CONTENTS.

So the kernel needs to know what an image file actually IS, from its bytes,
and to say so out loud when the file is not the image it claims to be.

Design rules
------------
1. **Standard library only.** No Pillow, no Pillow-like. The deploy target
   has no image dependency and adding one is not on the table; the header
   parsing here is a dozen lines per format.
2. **No exception ever leaves this module.** A malformed deliverable is a
   FAILURE MESSAGE, not a crashed QC run: the reviewer has to be able to say
   "this file is broken", which requires the kernel to survive reading it.
3. **The bytes are the truth; the extension is a claim.** A text file named
   ``.png`` is a failure even though its name says otherwise.
4. **One reader, one answer.** :func:`read_image` is the only place that
   knows what a format's header means, so the deterministic check and the
   human-readable description can never disagree about a file.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

# ---- format constants ----------------------------------------------------

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SOI = b"\xff\xd8"
GIF_SIGNATURES = (b"GIF87a", b"GIF89a")
RIFF = b"RIFF"
WEBP = b"WEBP"

# The extension is a CLAIM about the contents. This maps that claim to the
# format the bytes are supposed to be.
EXTENSION_FORMATS = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".jpe": "jpeg",
    ".jfif": "jpeg",
    ".gif": "gif",
    ".webp": "webp",
    ".svg": "svg",
}

# Human labels for the failure messages.
FORMAT_LABELS = {
    "png": "PNG",
    "jpeg": "JPEG",
    "gif": "GIF",
    "webp": "WebP",
    "svg": "SVG",
}


@dataclass(frozen=True)
class ImageInfo:
    """What an image file ACTUALLY is, as read from its bytes.

    ``fmt`` is ``"png"``, ``"jpeg"``, ``"gif"``, ``"webp"``, ``"svg"``, or
    ``""`` when the format could not be recognised.

    ``width`` and ``height`` are the pixel dimensions the format declares.
    They are 0 when the format declares no size at all (an SVG with
    neither ``width``/``height`` nor a ``viewBox``).

    ``bytes`` is the size of the file on disk.
    """

    path: str
    fmt: str
    width: int
    height: int
    bytes: int


@dataclass(frozen=True)
class _Parsed:
    """The internal result of sniffing a byte string.

    ``problem`` is empty when the bytes are a sound image. When it is set,
    ``corrupt`` says whether the bytes LOOK like the format but are broken
    (a truncated PNG) or are simply not an image at all (a text file named
    ``.png``). The two are different failures and the caller reports them
    differently.
    """

    fmt: str = ""
    width: int = 0
    height: int = 0
    problem: str = ""
    corrupt: bool = False


# ---- PNG -----------------------------------------------------------------

# A PNG is: 8-byte signature, then a chain of chunks. The FIRST chunk is
# always IHDR, whose payload is 13 bytes (width, height, bit depth, colour
# type, compression, filter, interlace) followed by a 4-byte CRC.
# 8 + 4 + 4 + 13 + 4 = 33 bytes minimum before anything else can be read.
_PNG_IHDR_END = 33


def _png_has_iend(data: bytes) -> bool:
    """Does this PNG end with a well-formed IEND chunk?

    IEND is mandatory and is always the LAST chunk of a PNG. Its absence
    means the file was cut short -- a half-finished download, a write that
    was interrupted, or a file that was never an image at all.
    """
    pos = 8
    n = len(data)
    while pos + 8 <= n:
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        chunk_type = data[pos + 4:pos + 8]
        pos += 8 + length + 4
        if pos > n:
            # The chunk claims more data than the file holds: truncated.
            return False
        if chunk_type == b"IEND":
            return True
    return False


def _parse_png(data: bytes) -> _Parsed:
    """Read width/height from the IHDR chunk of a PNG."""
    if len(data) < _PNG_IHDR_END:
        return _Parsed(
            fmt="png",
            problem=("the PNG file is truncated or corrupt: the header is "
                     f"incomplete ({len(data)} bytes)"),
            corrupt=True,
        )
    chunk_len = struct.unpack(">I", data[8:12])[0]
    chunk_type = data[12:16]
    if chunk_type != b"IHDR" or chunk_len != 13:
        return _Parsed(
            fmt="png",
            problem=("the PNG file is truncated or corrupt: the IHDR chunk "
                     "is missing or malformed"),
            corrupt=True,
        )
    width, height = struct.unpack(">II", data[16:24])
    if not _png_has_iend(data):
        return _Parsed(
            fmt="png",
            width=width,
            height=height,
            problem=("the PNG file is truncated or corrupt: it has no IEND "
                     "chunk"),
            corrupt=True,
        )
    return _Parsed(fmt="png", width=width, height=height)


# ---- JPEG ----------------------------------------------------------------

# Start Of Frame markers: C0-CF, minus the three that are not frame
# headers (C4 = Huffman table, C8 = reserved, CC = arithmetic coding).
def _is_sof(marker: int) -> bool:
    """Is this JPEG marker a Start Of Frame (i.e. does it carry the size)?"""
    return 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC)


def _parse_jpeg(data: bytes) -> _Parsed:
    """Walk the JPEG marker chain to the SOFn frame header."""
    n = len(data)
    pos = 2  # past the SOI marker
    while pos < n:
        if data[pos] != 0xFF:
            return _Parsed(
                fmt="jpeg",
                problem=("the JPEG file is truncated or corrupt: no frame "
                         "header was found"),
                corrupt=True,
            )
        # 0xFF fill bytes may repeat before the marker byte.
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            return _Parsed(
                fmt="jpeg",
                problem="the JPEG file is truncated or corrupt: it ends mid-marker",
                corrupt=True,
            )
        marker = data[pos]
        pos += 1
        if marker == 0xDA:
            # Start of scan: the image data begins. No SOFn came before it.
            return _Parsed(
                fmt="jpeg",
                problem=("the JPEG file is truncated or corrupt: it has no "
                         "frame header (SOFn)"),
                corrupt=True,
            )
        if marker == 0x01 or 0xD0 <= marker <= 0xD9:
            # Standalone markers (TEM, RSTn, EOI) carry no payload.
            if marker == 0xD9:
                return _Parsed(
                    fmt="jpeg",
                    problem=("the JPEG file is truncated or corrupt: it has "
                             "no frame header (SOFn)"),
                    corrupt=True,
                )
            continue
        if pos + 2 > n:
            return _Parsed(
                fmt="jpeg",
                problem="the JPEG file is truncated or corrupt: a segment header is cut short",
                corrupt=True,
            )
        seg_len = struct.unpack(">H", data[pos:pos + 2])[0]
        if seg_len < 2:
            return _Parsed(
                fmt="jpeg",
                problem="the JPEG file is truncated or corrupt: a segment declares a bad length",
                corrupt=True,
            )
        payload = data[pos + 2:pos + seg_len]
        if len(payload) < seg_len - 2:
            return _Parsed(
                fmt="jpeg",
                problem="the JPEG file is truncated or corrupt: a segment is cut short",
                corrupt=True,
            )
        if _is_sof(marker):
            if len(payload) < 5:
                return _Parsed(
                    fmt="jpeg",
                    problem="the JPEG file is truncated or corrupt: the frame header is cut short",
                    corrupt=True,
                )
            # payload: precision(1), height(2), width(2), ...
            height, width = struct.unpack(">HH", payload[1:5])
            return _Parsed(fmt="jpeg", width=width, height=height)
        pos += seg_len
    return _Parsed(
        fmt="jpeg",
        problem=("the JPEG file is truncated or corrupt: no frame header "
                 "was found"),
        corrupt=True,
    )


# ---- GIF -----------------------------------------------------------------

def _parse_gif(data: bytes) -> _Parsed:
    """Read the logical screen descriptor of a GIF."""
    # 6-byte header ("GIF87a" / "GIF89a") + width(2, LE) + height(2, LE).
    if len(data) < 10:
        return _Parsed(
            fmt="gif",
            problem=("the GIF file is truncated or corrupt: the header is "
                     f"incomplete ({len(data)} bytes)"),
            corrupt=True,
        )
    width, height = struct.unpack("<HH", data[6:10])
    return _Parsed(fmt="gif", width=width, height=height)


# ---- WebP ----------------------------------------------------------------

def _parse_webp(data: bytes) -> _Parsed:
    """Read the canvas size out of the RIFF container of a WebP."""
    n = len(data)
    if n < 12:
        return _Parsed(
            fmt="webp",
            problem="the WebP file is truncated or corrupt: the RIFF header is incomplete",
            corrupt=True,
        )
    pos = 12
    while pos + 8 <= n:
        fourcc = data[pos:pos + 4]
        size = struct.unpack("<I", data[pos + 4:pos + 8])[0]
        payload = data[pos + 8:pos + 8 + size]
        if len(payload) < size:
            return _Parsed(
                fmt="webp",
                problem="the WebP file is truncated or corrupt: a chunk is cut short",
                corrupt=True,
            )
        if fourcc == b"VP8X":
            # Extended: flags(1) + reserved(3) + width-1(3, LE) + height-1(3, LE).
            if size < 10:
                return _Parsed(
                    fmt="webp",
                    problem="the WebP file is truncated or corrupt: the VP8X chunk is too short",
                    corrupt=True,
                )
            width = int.from_bytes(payload[4:7], "little") + 1
            height = int.from_bytes(payload[7:10], "little") + 1
            return _Parsed(fmt="webp", width=width, height=height)
        if fourcc == b"VP8 ":
            # Lossy: frame tag(3) + sync code 9D 01 2A + width(2) + height(2),
            # each 14 bits of real size.
            if size < 10 or payload[3:6] != b"\x9d\x01\x2a":
                return _Parsed(
                    fmt="webp",
                    problem="the WebP file is truncated or corrupt: the VP8 frame header is malformed",
                    corrupt=True,
                )
            width = struct.unpack("<H", payload[6:8])[0] & 0x3FFF
            height = struct.unpack("<H", payload[8:10])[0] & 0x3FFF
            return _Parsed(fmt="webp", width=width, height=height)
        if fourcc == b"VP8L":
            # Lossless: signature(1) + 4 bytes LE bit-packed, width-1 in
            # bits 0-13 and height-1 in bits 14-27.
            if size < 5 or payload[0] != 0x2F:
                return _Parsed(
                    fmt="webp",
                    problem="the WebP file is truncated or corrupt: the VP8L header is malformed",
                    corrupt=True,
                )
            bits = int.from_bytes(payload[1:5], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            return _Parsed(fmt="webp", width=width, height=height)
        pos += 8 + size + (size & 1)  # chunks are padded to an even length
    return _Parsed(
        fmt="webp",
        problem="the WebP file is truncated or corrupt: it has no image chunk",
        corrupt=True,
    )


# ---- SVG -----------------------------------------------------------------

_SVG_ROOT = re.compile(r"<svg\b", re.IGNORECASE)
_SVG_VIEWBOX = re.compile(r"\bviewBox\s*=\s*[\"']([^\"']*)[\"']", re.IGNORECASE)
# A length in CSS units: "120", "120px". Percentages and font-relative
# units are not a pixel size, so they parse as 0.
_SVG_LENGTH = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*(?:px)?\s*$", re.IGNORECASE)


def _skip_doctype(text: str, start: int) -> int:
    """The offset just past a ``<!DOCTYPE ...>``, or -1 when it is broken.

    A DOCTYPE may carry an internal subset in square brackets, and the
    subset may itself contain a ``>``, so the bracket depth is counted.
    """
    i = start
    depth = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        elif ch == ">" and depth <= 0:
            return i + 1
        i += 1
    return -1


def _svg_document_start(text: str) -> int:
    """The offset of the ROOT element of an SVG document, or -1.

    v2.2.315. **A FILE THAT CONTAINS AN ``<svg>`` IS NOT AN SVG.**

    The old rule was a search: if the bytes contained ``<svg`` anywhere,
    they were an SVG. That is true of an SVG document and false of
    almost everything else that can hold an ``<svg`` tag -- a React
    component that renders a logo, a template, a document with an
    illustration in it.

    Live proof -- the customer's LumiGreet job, company ``b0882d0f5ac3``,
    job ``44c4247c``, on the deployed v2.2.314 build, 2026-11-22: the
    declared file ``frontend/src/main.tsx`` is 21,019 bytes of TypeScript
    whose 7,442nd byte opens a JSX template literal::

        <style>{MARK_CSS}</style>
        <svg
          className="lg-mark__svg"

    The sniffer called the whole file an SVG, so the kernel's
    declared-file check said the file was OWED -- the worker was told to
    write a file it had already written, and the piece could never
    pass. The job could not ship.

    An SVG is an XML DOCUMENT. Its root element is ``<svg``, and the
    only things that may come before it are an XML declaration, a
    comment, a DOCTYPE and whitespace. Anything else -- a JavaScript
    comment, an ``import``, a brace -- means these bytes are not an SVG
    document at all.
    """
    i = 0
    n = len(text)
    if text.startswith("\ufeff"):
        i = 1
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch != "<":
            return -1
        if text.startswith("<?", i):
            end = text.find("?>", i)
            if end < 0:
                return -1
            i = end + 2
            continue
        if text.startswith("<!--", i):
            end = text.find("-->", i)
            if end < 0:
                return -1
            i = end + 3
            continue
        if text[i:i + 9].upper() == "<!DOCTYPE":
            end = _skip_doctype(text, i)
            if end < 0:
                return -1
            i = end
            continue
        if _SVG_ROOT.match(text, i):
            return i
        return -1
    return -1


def _svg_root_tag(text: str) -> str:
    """Return the ``<svg ...>`` start tag, or "" when there is none.

    Only the START TAG is returned: an SVG's ``width`` attribute on some
    inner ``<rect>`` is not the canvas size, and the canvas size is what
    a deliverable is judged on.

    v2.2.315: the tag has to be the document's ROOT element. A file that
    merely contains an ``<svg`` tag is not an SVG document.
    """
    start = _svg_document_start(text)
    if start < 0:
        return ""
    match = _SVG_ROOT.match(text, start)
    if not match:
        return ""
    quote = ""
    i = match.end()
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == ">":
            return text[match.start():i + 1]
        i += 1
    return text[match.start():]


def _svg_attr(tag: str, name: str) -> str:
    """The value of an attribute on the SVG start tag ("" when absent)."""
    match = re.search(
        r"\b" + re.escape(name) + r"\s*=\s*[\"']([^\"']*)[\"']",
        tag,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else ""


def _svg_length(value: str) -> int:
    """Parse an SVG length into pixels; 0 when it is not a pixel length."""
    match = _SVG_LENGTH.match(value or "")
    if not match:
        return 0
    try:
        return int(round(float(match.group(1))))
    except (TypeError, ValueError):
        return 0


def _svg_viewbox(value: str) -> tuple[int, int]:
    """Parse ``viewBox="min-x min-y width height"`` into (width, height)."""
    parts = [p for p in re.split(r"[\s,]+", (value or "").strip()) if p]
    if len(parts) < 4:
        return (0, 0)
    try:
        return (int(round(float(parts[2]))), int(round(float(parts[3]))))
    except (TypeError, ValueError):
        return (0, 0)


def _parse_svg(text: str) -> _Parsed:
    """Read the declared size of an SVG document."""
    tag = _svg_root_tag(text)
    if not tag:
        return _Parsed(problem="the bytes are not a recognised image")
    width = _svg_length(_svg_attr(tag, "width"))
    height = _svg_length(_svg_attr(tag, "height"))
    if width <= 0 or height <= 0:
        # No (or only partial) width/height: the viewBox is the fallback
        # for the canvas size.
        vb_width, vb_height = _svg_viewbox(_svg_attr(tag, "viewBox"))
        if width <= 0:
            width = vb_width
        if height <= 0:
            height = vb_height
    return _Parsed(fmt="svg", width=width, height=height)


# ---- dispatch ------------------------------------------------------------

def _parse_bytes(data: bytes) -> _Parsed:
    """Work out what a byte string is, and whether it is sound."""
    if not data:
        return _Parsed(problem="the file is empty")
    if data.startswith(PNG_SIGNATURE):
        return _parse_png(data)
    if data.startswith(JPEG_SOI):
        return _parse_jpeg(data)
    if data.startswith(GIF_SIGNATURES):
        return _parse_gif(data)
    if len(data) >= 12 and data.startswith(RIFF) and data[8:12] == WEBP:
        return _parse_webp(data)
    # SVG is TEXT. Sniff it as XML and let the SVG parser have it.
    #
    # v2.2.315: the sniff is "is this an SVG DOCUMENT?", not "does this
    # text contain an <svg tag?". A React component that renders a logo
    # is not an image, and calling it one makes the kernel say the file
    # is owed when the worker has already written it.
    text = data.decode("utf-8", errors="replace")
    if _svg_document_start(text) >= 0:
        return _parse_svg(text)
    return _Parsed(problem="the bytes are not a recognised image")


def _read_bytes(path: str | Path) -> bytes | None:
    """The bytes of ``path``, or None when it cannot be read as a file."""
    try:
        p = Path(path)
        if not p.is_file():
            return None
        return p.read_bytes()
    except Exception:  # noqa: BLE001
        return None


def _human_bytes(size: int) -> str:
    """A file size a human can read at a glance."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


# ---- public API ----------------------------------------------------------

def read_image(path: str | Path) -> ImageInfo | None:
    """Read what an image file ACTUALLY is, from its bytes.

    Returns an :class:`ImageInfo` when the file exists, is not empty, and
    holds a sound image in PNG, JPEG, GIF, WebP or SVG form. Returns None
    in every other case: a missing file, an empty file, bytes that are
    not an image at all, and images whose header is truncated or
    corrupt.

    Never raises: a malformed file is a None, not an exception.
    """
    data = _read_bytes(path)
    if data is None:
        return None
    parsed = _parse_bytes(data)
    if parsed.problem:
        return None
    return ImageInfo(
        path=str(path),
        fmt=parsed.fmt,
        width=parsed.width,
        height=parsed.height,
        bytes=len(data),
    )


def check_image(path: str | Path, *, min_bytes: int = 1024) -> list[str]:
    """The deterministic checks an image deliverable must pass.

    Returns a list of FAILURE MESSAGES; an empty list means the image is
    acceptable. This is the image-side counterpart of
    ``agentkernel.drafts.check_text``: the same shape, the same contract
    (a list of plain sentences, empty when the deliverable is fine), so
    the QC path can run text checks and image checks the same way.

    It refuses a deliverable that:

    * does not exist;
    * is empty, or smaller than ``min_bytes`` (a 0-byte ``.png`` is not a
      deliverable -- it is a broken download);
    * holds bytes that are not a recognised image at all;
    * holds bytes that disagree with its extension (a text file named
      ``.png`` -- the extension is a claim, the bytes are the truth);
    * is a truncated or corrupt image (a PNG with a cut-off header, a
      JPEG with no frame header);
    * declares zero or negative dimensions;
    * is an SVG that declares neither ``width``/``height`` nor a
      ``viewBox``, so nobody can say how big it is.

    Never raises: a malformed file produces failure messages.
    """
    failures: list[str] = []
    try:
        p = Path(path)
    except Exception:  # noqa: BLE001
        return [f"the path {path!r} is not a usable path"]
    name = p.name or str(path)
    ext = p.suffix.lower()
    expected = EXTENSION_FORMATS.get(ext, "")

    try:
        exists = p.exists()
        is_file = p.is_file()
    except Exception:  # noqa: BLE001
        return [f"{name} -- the file could not be inspected: {path}"]
    if not exists:
        return [f"{name} -- the file is missing: {path}"]
    if not is_file:
        return [f"{name} -- the deliverable is not a regular file: {path}"]
    try:
        data = p.read_bytes()
    except Exception as e:  # noqa: BLE001
        return [f"{name} -- the file could not be read: {e}"]

    size = len(data)
    if size == 0:
        return [f"{name} -- the file is empty (0 bytes): an empty file is "
                "not a deliverable"]
    if size < min_bytes:
        failures.append(
            f"{name} -- the file is only {size} bytes, smaller than the "
            f"{min_bytes}-byte minimum for an image deliverable")

    parsed = _parse_bytes(data)

    if parsed.problem:
        if parsed.corrupt:
            failures.append(f"{name} -- {parsed.problem}")
        else:
            failures.append(
                f"{name} -- the bytes are not a recognised image at all")
    elif not parsed.fmt:
        failures.append(
            f"{name} -- the bytes are not a recognised image at all")

    # The extension is a claim about the contents; the bytes are the truth.
    if expected:
        if parsed.fmt and parsed.fmt != expected:
            actual = FORMAT_LABELS.get(parsed.fmt, parsed.fmt.upper())
            failures.append(
                f"{name} -- the file is named {ext} but its bytes are a "
                f"{actual} image: the extension and the content disagree")
        elif not parsed.fmt:
            label = FORMAT_LABELS.get(expected, expected.upper())
            failures.append(
                f"{name} -- the file is named {ext} but its bytes are not a "
                f"{label} image: the extension and the content disagree")
    elif parsed.fmt:
        actual = FORMAT_LABELS.get(parsed.fmt, parsed.fmt.upper())
        failures.append(
            f"{name} -- the file is named {ext or '(no extension)'} but its "
            f"bytes are a {actual} image: the extension and the content "
            "disagree")

    # Dimensions. The SVG case has its own wording (a size-less SVG is a
    # specific, common mistake), so it does not get the generic message.
    # A corrupt header is skipped too: its dimensions were never READ,
    # so reporting "0x0" would blame the image for the truncation.
    if parsed.fmt == "svg":
        if parsed.width <= 0 and parsed.height <= 0:
            failures.append(
                f"{name} -- the SVG declares neither width/height nor a "
                "viewBox, so its size is undefined")
        elif parsed.width <= 0:
            failures.append(f"{name} -- the SVG declares no width")
        elif parsed.height <= 0:
            failures.append(f"{name} -- the SVG declares no height")
    elif parsed.fmt and not parsed.problem and (
            parsed.width <= 0 or parsed.height <= 0):
        failures.append(
            f"{name} -- the image declares a zero or negative size "
            f"({parsed.width}x{parsed.height})")

    return failures


def describe_image(path: str | Path) -> str:
    """One human-readable line about an image file.

    The shape is ``<name> -- <FORMAT>, <width>x<height>, <size>``, e.g.
    ``poster.png -- PNG, 1200x630, 84.2 KB``. When the file cannot be
    read as an image the line says so plainly:
    ``poster.png -- not a readable image``.

    Never raises.
    """
    try:
        p = Path(path)
        name = p.name or str(path)
    except Exception:  # noqa: BLE001
        name = str(path)
    info = read_image(path)
    if info is None:
        return f"{name} -- not a readable image"
    label = FORMAT_LABELS.get(info.fmt, info.fmt.upper())
    return (f"{name} -- {label}, {info.width}x{info.height}, "
            f"{_human_bytes(info.bytes)}")


def image_summary(paths: list[str | Path]) -> str:
    """One :func:`describe_image` line per path, for a QC prompt.

    The lines are separated by newlines. A path that cannot be read gets
    the "not a readable image" line rather than being dropped, because a
    QC that is not told about a file cannot judge it.

    Never raises, for any input.
    """
    try:
        items = list(paths or [])
    except Exception:  # noqa: BLE001
        return ""
    lines: list[str] = []
    for item in items:
        try:
            lines.append(describe_image(item))
        except Exception:  # noqa: BLE001
            try:
                name = Path(item).name or str(item)
            except Exception:  # noqa: BLE001
                name = str(item)
            lines.append(f"{name} -- not a readable image")
    return "\n".join(lines)
