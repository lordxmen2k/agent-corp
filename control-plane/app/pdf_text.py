"""THE TEXT OF A PDF, WITHOUT A DEPENDENCY.

WHY (the customer asked for a feature):

    "we need an auto-write feature, maybe as a toggle, that can write
    the brief from the actual files I send as attachments and self
    updates when more are added like if I upload information on what a
    project is and its implementation its able to guide the brief in
    that direction based on what is being asked to be built"

and the files they sent were PDFs.

A PDF's text is not a file format a person can read: the text lives in
content streams, usually compressed, and the letters are drawn by
operators that name a font. To write a brief FROM a PDF, the control
plane has to be able to READ it.

There is no PDF library in this image, and this project does not add
dependencies -- so this reads a PDF with the standard library alone:

  * the content streams are found by scanning for ``stream ... endstream``;
  * each is inflated with ``zlib`` (the PDF's own compression), and the
    ones that are not content streams are ignored;
  * the text is pulled out of the text operators: ``Tj`` and ``'`` show
    a string, ``TJ`` shows an array of pieces, and ``Td``/``TD``/``T*``
    move to the next line;
  * and the LETTERS are decoded through the document's own ``ToUnicode``
    CMap, because a PDF made by a word processor stores the text as
    glyph CODES: without the map, "LumiGreet" comes out as
    "\\x00\\x9c\\x01\\x11\\x00&\\x00\\xf6\\x00\\xe6" and not as a word.

The CMap is read from the same ``stream ... endstream`` scan: the maps
are the streams that hold ``beginbfchar`` / ``beginbfrange``, which is
what every PDF writes for a subset font.

AND THE MAPS ARE KEPT APART PER FONT. A document with two subset fonts
has two maps, and the same glyph code can mean different letters in
each -- merging them turned the title "LumiGreet" into "iumiqeet". So
the content stream says which font it is drawing with ("/F1 12 Tf") and
the letters are read with that font's own map.
"""
from __future__ import annotations

import re
import zlib
from typing import Any

#: A PDF string literal: ( ... ) with escapes, or < ... > hex.
#: A string followed by the operator that shows it.
_SHOW = re.compile(
    rb"(\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)\s*(TJ|Tj|'|\")|"
    rb"(TJ|Tj|'|\")\s*(\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)|"
    rb"(T\*|Td|TD|ET)", re.S)

#: The font a content stream switches to.
_SWITCH_FONT = re.compile(rb"/([A-Za-z0-9#_.+-]+)\s+[\d.]+\s+Tf")


def _inflate(data: bytes) -> bytes | None:
    """Inflate a stream, if it is a deflate stream. None when it is not."""
    try:
        return zlib.decompress(data)
    except zlib.error:
        pass
    try:
        # A PDF stream may be raw DEFLATE (no zlib header).
        return zlib.decompress(data, -15)
    except zlib.error:
        return None


def _hex_to_text(hexed: bytes) -> str:
    """The text of a hex string in a CMap (UTF-16BE, usually)."""
    cleaned = re.sub(rb"[^0-9A-Fa-f]", b"", hexed)
    if not cleaned:
        return ""
    if len(cleaned) & 1:
        cleaned += b"0"
    raw = bytes.fromhex(cleaned.decode("ascii"))
    if raw[:2] == b"\xfe\xff":
        return raw[2:].decode("utf-16-be", errors="replace")
    if not (len(raw) & 1):
        try:
            return raw.decode("utf-16-be", errors="strict")
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1", errors="replace")


def _literal_bytes(raw: bytes) -> bytes:
    """The raw bytes of a PDF string literal (escapes resolved)."""
    if raw.startswith(b"<"):
        cleaned = re.sub(rb"[^0-9A-Fa-f]", b"", raw)
        if len(cleaned) & 1:
            cleaned += b"0"
        try:
            return bytes.fromhex(cleaned.decode("ascii"))
        except ValueError:
            return b""
    body = raw[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == 0x5C and i + 1 < len(body):  # a backslash
            nxt = body[i + 1]
            simple = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}
            if nxt in simple:
                out.append(simple[nxt])
                i += 2
                continue
            if 0x30 <= nxt <= 0x37:  # octal
                digits = bytearray()
                for d in body[i + 1:i + 4]:
                    if 0x30 <= d <= 0x37:
                        digits.append(d)
                    else:
                        break
                out.append(int(digits.decode("ascii"), 8) & 0xFF)
                i += 1 + len(digits)
                continue
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return bytes(out)


def _parse_one_cmap(plain: bytes) -> tuple[dict[int, str], int]:
    """The code -> text map in ONE CMap stream, and the width of a code."""
    merged: dict[int, str] = {}
    code_len = 2
    space = re.search(rb"begincodespacerange(.*?)endcodespacerange",
                      plain, re.S)
    if space:
        hexes = re.findall(rb"<([0-9A-Fa-f]+)>", space.group(1))
        if hexes:
            code_len = max(1, len(hexes[0]) // 2)
    for block in re.finditer(rb"beginbfchar(.*?)endbfchar", plain, re.S):
        for src, dst in re.findall(
                rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block.group(1)):
            merged[int(src, 16)] = _hex_to_text(dst)
    for block in re.finditer(rb"beginbfrange(.*?)endbfrange", plain, re.S):
        for lo, hi, dst in re.findall(
                rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>",
                block.group(1)):
            start, end = int(lo, 16), int(hi, 16)
            base = int(dst, 16)
            for i in range(min(end - start + 1, 65536)):
                merged[start + i] = chr(base + i)
        for lo, _hi, arr in re.findall(
                rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[(.*?)\]",
                block.group(1), re.S):
            start = int(lo, 16)
            for i, dst in enumerate(re.findall(rb"<([0-9A-Fa-f]+)>", arr)):
                merged[start + i] = _hex_to_text(dst)
    return merged, code_len


def _font_maps(data: bytes) -> dict[str, tuple[dict[int, str], int]]:
    """The code -> text map of each FONT RESOURCE NAME.

    A document with two subset fonts has two maps, and the SAME glyph
    code can mean different letters in each of them. So the maps are not
    merged: the content stream says which font it is drawing with
    ("/F1 12 Tf"), and the letters are read with that font's map.
    """
    objects: dict[int, bytes] = {}
    for m in re.finditer(rb"(?:^|[\r\n>])(\d+)\s+0\s+obj(.*?)endobj",
                         data, re.S):
        objects[int(m.group(1))] = m.group(2)

    to_unicode: dict[int, tuple[dict[int, str], int]] = {}
    for num, body in objects.items():
        ref = re.search(rb"/ToUnicode\s+(\d+)\s+0\s+R", body)
        if not ref:
            continue
        stream = objects.get(int(ref.group(1)))
        if stream is None:
            continue
        found = re.search(rb"stream\r?\n(.*?)\r?\nendstream", stream, re.S)
        if not found:
            continue
        plain = _inflate(found.group(1))
        if plain is None:
            plain = found.group(1)
        # Keyed by the FONT's own object number: the page's resources
        # name the font ("/F4 4 0 R"), and the font points at the map.
        to_unicode[num] = _parse_one_cmap(plain)

    names: dict[str, tuple[dict[int, str], int]] = {}
    for body in objects.values():
        block = re.search(rb"/Font\s*<<(.*?)>>", body, re.S)
        entries = block.group(1) if block else body
        found = re.findall(rb"/([A-Za-z0-9#_.+-]+)\s+(\d+)\s+0\s+R", entries)
        if not found:
            continue
        for fname, fnum in found:
            cmap = to_unicode.get(int(fnum))
            if cmap:
                names[fname.decode("latin-1")] = cmap
    return names


#: The tokens of a content stream: a literal, a name, a number, an operator.
_TOKEN = re.compile(
    rb"(?P<lit>\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)"
    rb"|(?P<name>/[A-Za-z0-9#_.+-]+)"
    rb"|(?P<num>[-+]?[0-9]*\.?[0-9]+)"
    rb"|(?P<op>[A-Za-z'\"*]+)", re.S)


def _codes_to_text(raw: bytes, cmap: dict[int, str], code_len: int) -> str:
    """The text of a string of glyph codes."""
    if not cmap:
        return raw.decode("latin-1", errors="replace")
    out: list[str] = []
    i = 0
    while i < len(raw):
        code = 0
        for byte in raw[i:i + code_len]:
            code = (code << 8) | byte
        i += code_len
        text = cmap.get(code)
        if text is None:
            # Not in the map: keep the character, so a word is never LOST
            # because one letter was not mapped.
            text = chr(raw[i - code_len]) if i >= code_len else ""
        out.append(text)
    return "".join(out)


def _text_from_content(content: bytes, fonts: dict[str, Any],
                       fallback: tuple[dict[int, str], int]) -> str:
    """The text of one content stream, with its own fonts.

    A word processor's PDF places EVERY GLYPH on its own ("(L) Tj 0 -12
    Td (u) Tj ..."), so a line break cannot be taken from the operator
    alone: the line is the row the glyphs are drawn on. So the position
    is tracked -- ``Td``/``TD``/``Tm`` carry it -- and a NEWLINE is
    written when the row changes, not every time a glyph moves.
    """
    pieces: list[str] = []
    current: tuple[dict[int, str], int] = fallback
    operands: list[Any] = []
    last_y: float | None = None

    def emit(literal: bytes) -> None:
        pieces.append(_codes_to_text(_literal_bytes(literal),
                                     current[0], current[1]))

    for m in _TOKEN.finditer(content):
        if m.group("lit") is not None:
            operands.append(("lit", m.group("lit")))
            continue
        if m.group("name") is not None:
            operands.append(("name", m.group("name")[1:].decode("latin-1")))
            continue
        if m.group("num") is not None:
            operands.append(("num", float(m.group("num"))))
            continue
        op = m.group("op").decode("latin-1")
        if op == "Tf":
            for kind, value in reversed(operands):
                if kind == "name":
                    found = fonts.get(value)
                    if found:
                        current = found
                    break
        elif op in ("Td", "TD"):
            nums = [v for k, v in operands if k == "num"]
            if len(nums) >= 2:
                # Td MOVES the text: its y is relative to where the pen
                # is. Adding it is the difference between "one letter
                # per line" and a paragraph.
                y = (last_y or 0.0) + nums[-1]
                if last_y is None or abs(y - last_y) > 0.1:
                    pieces.append("\n")
                last_y = y
        elif op == "Tm":
            nums = [v for k, v in operands if k == "num"]
            if len(nums) >= 6:
                y = nums[-1]
                if last_y is None or abs(y - last_y) > 0.1:
                    pieces.append("\n")
                last_y = y
        elif op == "T*":
            pieces.append("\n")
            last_y = None
        elif op in ("Tj", "'"):
            for kind, value in reversed(operands):
                if kind == "lit":
                    emit(value)
                    break
        elif op == '"':
            for kind, value in reversed(operands):
                if kind == "lit":
                    emit(value)
                    break
        elif op == "TJ":
            for kind, value in operands:
                if kind == "lit":
                    emit(value)
                elif kind == "num" and value < -120:
                    pieces.append(" ")
        operands = []
    text = "".join(pieces)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text(data: bytes) -> str:
    """The text of a PDF, as far as it can be read without a library."""
    if not data or not data[:5].startswith(b"%PDF"):
        return ""
    fonts = _font_maps(data)
    merged: dict[int, str] = {}
    code_len = 2
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        plain = _inflate(m.group(1))
        if plain is None:
            plain = m.group(1)
        if b"beginbfchar" not in plain and b"beginbfrange" not in plain:
            continue
        one, length = _parse_one_cmap(plain)
        merged.update(one)
        code_len = length
    fallback = (merged, code_len)

    chunks: list[str] = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw = m.group(1)
        plain = _inflate(raw)
        if plain is None:
            plain = raw
        if b"BT" not in plain and b"Tj" not in plain and b"TJ" not in plain:
            continue
        text = _text_from_content(plain, fonts, fallback)
        if text:
            chunks.append(text)
    return "\n".join(chunks).strip()


def looks_binary(name: str, data: bytes) -> bool:
    """Is this file one we cannot read as text?"""
    if name.lower().endswith(".pdf"):
        return True
    if b"%PDF" in data[:1024]:
        return True
    if b"\x00" in data[:4096]:
        return True
    return False


def text_of(name: str, data: bytes) -> str:
    """The readable text of a file, whatever it is."""
    if data[:5].startswith(b"%PDF"):
        return extract_text(data)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1", errors="replace")


def describe(name: str, data: bytes) -> dict[str, Any]:
    """What we could get out of a file -- and what we could not."""
    if data[:5].startswith(b"%PDF"):
        text = extract_text(data)
        return {"name": name, "kind": "pdf", "chars": len(text),
                "text": text, "readable": bool(text.strip())}
    try:
        text = data.decode("utf-8")
        return {"name": name, "kind": "text", "chars": len(text),
                "text": text, "readable": True}
    except UnicodeDecodeError:
        text = data.decode("latin-1", errors="replace")
        return {"name": name, "kind": "binary", "chars": len(text),
                "text": "", "readable": False}
