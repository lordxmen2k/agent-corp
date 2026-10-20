"""Test package for agentkernel.

v2.2.4: reconfigure stdout/stderr to UTF-8 on Windows. The console
default codec is cp1252 there, and the e2e tests print status glyphs
(U+2717 CHECK MARK, U+2713) that cp1252 cannot encode. The tests then
failed with a UnicodeEncodeError that had nothing to do with the code
under test.
"""
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # pragma: no cover - older/odd streams
        pass
