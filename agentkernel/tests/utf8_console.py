"""Force UTF-8 on stdout/stderr for the test suite.

v2.2.4: on Windows the console default codec is cp1252, which cannot
encode the status glyphs the e2e tests print (U+2713 CHECK MARK,
U+2717 BALLOT X, U+2192 RIGHTWARDS ARROW). The tests then died with a
UnicodeEncodeError that had nothing to do with the code under test —
it masked the real assertion in test_e2e_v3 and made the whole run look
broken.

This module is imported by every test module that prints those glyphs.
"""
import sys


def _force_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # pragma: no cover - odd/older streams
            pass


_force_utf8()
