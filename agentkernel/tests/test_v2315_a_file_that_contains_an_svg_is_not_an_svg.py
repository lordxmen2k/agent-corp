"""A FILE THAT CONTAINS AN ``<svg>`` IS NOT AN SVG DOCUMENT.

v2.2.315. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), on the deployed v2.2.314
build on 2026-11-22.

THE DEFECT
----------

``imagecheck`` decided what a file was by SEARCHING its bytes for
``<svg``. So a file that CONTAINED an ``<svg`` tag anywhere was an SVG
document.

The declared file ``frontend/src/main.tsx`` is 21,019 bytes of
TypeScript. Its 7,442nd byte opens a JSX template literal::

    <style>{MARK_CSS}</style>
    <svg
      className="lg-mark__svg"

The sniffer called the whole file an SVG. The kernel's declared-file
check (v2.2.297, "a file whose NAME says code and whose BYTES say
picture is OWED") then said the file was owed -- so the worker was told
to write a file it had already written, over and over, and the piece
could never pass. The job could not ship.

THE RULE
--------

An SVG is an XML DOCUMENT. Its root element is ``<svg``, and the only
things that may come before it are an XML declaration, a comment, a
DOCTYPE and whitespace. Anything else -- a JavaScript comment, an
``import``, a brace -- means the bytes are not an SVG document at all.

WHAT MUST NOT CHANGE
--------------------

* A real SVG is still an SVG, and its size is still read from its
  ``width``/``height`` or its ``viewBox``.
* An SVG with an XML declaration, with a leading comment, or with a
  DOCTYPE is still an SVG.
* A file whose name claims text and whose bytes really are a picture is
  still OWED: that rule (v2.2.297) caught a 96 KB JPEG delivered as the
  job's ``compose.yaml``, and it must keep catching it.

These tests fail on the old tree, on the ASSERTION and not on an import.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import imagecheck
from agentkernel.tools import ToolContext


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


#: The shape of the customer's file: a React component that renders a
#: logo, with the SVG inside a template literal.
A_REACT_COMPONENT = (
    "/**\n"
    " * frontend/src/main.tsx -- the browser entry point of the PWA.\n"
    " */\n"
    "import React from 'react';\n"
    "import { createRoot } from 'react-dom/client';\n"
    "\n"
    "const MARK = `\n"
    "      <style>{MARK_CSS}</style>\n"
    "      <svg\n"
    "        className=\"lg-mark__svg\"\n"
    "        viewBox=\"0 0 1024 1024\"\n"
    "        width=\"1024\"\n"
    "        height=\"1024\"\n"
    "      >\n"
    "        <rect width=\"1024\" height=\"1024\" fill=\"#0d2237\" />\n"
    "      </svg>\n"
    "`;\n"
    "\n"
    "createRoot(document.getElementById('root')!).render(<App mark={MARK} />);\n"
)

A_REAL_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60" '
    'viewBox="0 0 120 60"><rect width="120" height="60" fill="#123456"/></svg>'
)

A_REAL_SVG_WITH_A_DECLARATION = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60">'
    '<rect width="120" height="60" fill="#123456"/></svg>'
)

A_REAL_SVG_WITH_A_COMMENT = (
    '<!-- the LumiGreet mark -->\n'
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60">'
    '<rect width="120" height="60" fill="#123456"/></svg>'
)

A_REAL_SVG_WITH_A_DOCTYPE = (
    '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
    '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n'
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60">'
    '<rect width="120" height="60" fill="#123456"/></svg>'
)

#: A real PNG: the 1x1 pixel that the image tests already build.
A_REAL_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000a49444154789c6300010000050001"
    "0d0a2db40000000049454e44ae426082"
)


class TestAFileThatContainsAnSvgIsNotAnSvgDocument(unittest.TestCase):
    """The sniffer asks whether the bytes are an SVG DOCUMENT."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write(self, name: str, body: bytes | str) -> Path:
        path = self.root / name
        if isinstance(body, str):
            body = body.encode("utf-8")
        path.write_bytes(body)
        return path

    def test_a_react_component_that_renders_an_svg_is_not_an_image(self):
        """THE LIVE CASE: ``frontend/src/main.tsx`` is TypeScript that
        renders an SVG, and the sniffer called the whole file an SVG."""
        path = self._write("main.tsx", A_REACT_COMPONENT)
        info = imagecheck.read_image(path)
        self.assertIsNone(
            info,
            "a React component that renders an SVG was sniffed as an %s: "
            "the kernel then says the declared file is OWED and tells the "
            "worker to write a file it has already written" % (
                info.fmt if info else "?"))

    def test_a_real_svg_is_still_an_image(self):
        """THE OLD CASE MUST NOT CHANGE."""
        path = self._write("logo.svg", A_REAL_SVG)
        info = imagecheck.read_image(path)
        self.assertIsNotNone(info, "a real SVG was not read as an image")
        assert info is not None
        self.assertEqual("svg", info.fmt)
        self.assertEqual((120, 60), (info.width, info.height))

    def test_an_svg_with_an_xml_declaration_is_still_an_image(self):
        """THE OLD CASE MUST NOT CHANGE."""
        path = self._write("logo.svg", A_REAL_SVG_WITH_A_DECLARATION)
        info = imagecheck.read_image(path)
        self.assertIsNotNone(
            info, "an SVG with an XML declaration was not read as an image")
        assert info is not None
        self.assertEqual("svg", info.fmt)

    def test_an_svg_with_a_leading_comment_is_still_an_image(self):
        """THE OLD CASE MUST NOT CHANGE."""
        path = self._write("logo.svg", A_REAL_SVG_WITH_A_COMMENT)
        info = imagecheck.read_image(path)
        self.assertIsNotNone(
            info, "an SVG with a leading comment was not read as an image")
        assert info is not None
        self.assertEqual("svg", info.fmt)

    def test_an_svg_with_a_doctype_is_still_an_image(self):
        """THE OLD CASE MUST NOT CHANGE."""
        path = self._write("logo.svg", A_REAL_SVG_WITH_A_DOCTYPE)
        info = imagecheck.read_image(path)
        self.assertIsNotNone(
            info, "an SVG with a DOCTYPE was not read as an image")
        assert info is not None
        self.assertEqual("svg", info.fmt)

    def test_a_png_is_still_a_png(self):
        """THE OLD CASE MUST NOT CHANGE."""
        path = self._write("icon.png", A_REAL_PNG)
        info = imagecheck.read_image(path)
        self.assertIsNotNone(info, "a real PNG was not read as an image")
        assert info is not None
        self.assertEqual("png", info.fmt)


class TestTheDeclaredFileCheck(unittest.TestCase):
    """The rule the live job tripped: a declared file whose bytes are a
    picture is OWED. A file that merely CONTAINS an SVG is not."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-v2315"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.parent = "job-v2315"
        self.folder = (self.root / "companies" / self.cid / "workspace"
                       / "jobs" / self.parent)
        self.folder.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id=self.cid, bus=None, tasks=None,
            state=_StubState(), meter=None, current_task_id=self.parent)

    def _write(self, rel: str, body: bytes | str) -> None:
        path = self.folder / rel.replace("/", os.sep)
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, str):
            body = body.encode("utf-8")
        path.write_bytes(body)

    def _missing(self, declared: list[str]) -> list[str]:
        from agentkernel.tools import _missing_declared_files
        spec = {"deliverable_spec": {"entry": declared[0],
                                      "required_files": declared}}
        return _missing_declared_files(self._ctx(), self.parent, spec)

    def test_a_tsx_file_that_renders_an_svg_is_not_owed(self):
        """THE LIVE CASE: the declared file was on disk, correct, and the
        kernel still said it was owed."""
        self._write("frontend/src/main.tsx", A_REACT_COMPONENT)
        missing = self._missing(["frontend/src/main.tsx"])
        self.assertEqual(
            [], missing,
            "the declared file was reported as OWED even though the worker "
            "wrote it: %r" % (missing,))

    def test_a_picture_named_like_code_is_still_owed(self):
        """THE OLD CASE MUST NOT CHANGE: v2.2.297 caught a 96 KB JPEG
        delivered as the job's ``compose.yaml``, and it must keep
        catching it."""
        self._write("compose.yaml", A_REAL_PNG)
        missing = self._missing(["compose.yaml"])
        self.assertIn(
            "compose.yaml", missing,
            "a PNG delivered as the job's entry point was accepted: the "
            "customer would have got a photograph instead of the app")

    def test_a_file_that_is_not_there_is_still_owed(self):
        """THE OLD CASE MUST NOT CHANGE."""
        missing = self._missing(["compose.yaml"])
        self.assertIn(
            "compose.yaml", missing,
            "a declared file that is not on disk was not reported")


if __name__ == "__main__":
    unittest.main()
