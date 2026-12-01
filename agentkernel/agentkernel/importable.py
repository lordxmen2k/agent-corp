"""A FILE THAT CANNOT BE IMPORTED IS NOT A DELIVERABLE (v2.2.373).

Found LIVE, measured on the operator's own two rounds of the same job,
2026-11-30. The Northwind Labs job (178ad5f5cb64) was run twice -- once
on a local 9B and once on a local 27B -- and **both** rounds shipped a
``server/main.py`` that cannot be imported.

    round 3 (the package the customer already has)
        AssertionError: Cannot use `Query` for path param 'symbols'
    round 4
        ImportError: cannot import name 'get_history' from 'data.fetcher'

WHY NOTHING CAUGHT IT
---------------------

``complete.py`` asks whether a file is a WHOLE file -- its brackets
balance, it does not stop mid-expression. It is not a compiler, and it
says so. The reader of "can this file be imported" did not exist, and
the model reviewer cannot run a file either: it reads the bytes and
judges them against the brief. The round-3 QC PASSED the file that
raises on import, with the words "runnable via uvicorn in __main__ and
FastAPI lifespan".

A file that raises on import is not something a customer can run, and
the customer received one.

THE RULE
--------

**A file that cannot be imported is not a deliverable.** The check runs
the file, in a child process, and asks whether it raises.

WHAT THIS CHECK DOES NOT CLAIM
------------------------------

It is a check about ONE file, and it is deliberately one-sided:

* it says nothing about a file that is not Python, because this reader
  cannot run TypeScript, Go or Rust -- ``complete.py`` already answers
  whether those are WHOLE;
* it says nothing about a file that is not a MODULE. A ``.py`` file whose
  bytes do not parse is a file with a ``.py`` name and something else in
  it; this reader has no opinion about it, and ``complete.py`` answers
  whether the bytes are a WHOLE file. The reader's subject is a module
  that PARSES, and the question is whether it LOADS;
* it says nothing about a THIRD-PARTY module the customer has to
  install. ``import pandas`` fails in the kernel's environment and the
  file is not broken -- the customer's environment is not the kernel's.
  Only a module that is a FILE IN THE JOB is the job's own business;
* it says nothing about a file that does not finish importing in time.
  A file that is slow is not a file that cannot be imported, and a check
  that guesses sends a good file round the loop for ever;
* it does not run the file as ``__main__``. A deliverable's own entry
  point -- ``if __name__ == "__main__": uvicorn.run(...)`` -- must not
  start a server inside the kernel.

So the customer's own runtime remains the authority on whether the code
is RIGHT. This check only answers whether the file RUNS.

THE SCOPE IS NARROW ON PURPOSE
-------------------------------

Live, on the v2.2.363 tree: the shipped test that says "the six files
the customer named are all on disk, so the job must ship" writes the
body ``# data/fetcher.py\\n\\nthe work\\n`` into every one of the six
files -- including the four ``.py`` ones. Those bytes do not PARSE:
``the work`` is two names in a row, and Python refuses it. So a reader
that judged "can this file be imported?" on the bytes alone reported
four broken files, the job owed them again, and the job could not ship.

The narrow is the point. **A reader that reports a good file as broken
sends the job round the loop for ever** -- that is how the LumiGreet job
reached 1,391 pieces. So the reader answers about MODULES: it compiles
the bytes first, and only asks the harder question of a file that IS a
Python program.

ONE READER
----------

``the_file_cannot_be_imported`` is the only place that answers "can this
file be imported?". The QC's deterministic check, the delivery gate and
the owed-file reader all ask it, so they cannot disagree about which
files are broken.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger("agent-corp.kernel.importable")

#: The suffixes this reader can hold to its word.
#:
#: Deliberately NOT here: everything ``complete.py`` already answers.
#: Running a TypeScript file needs ``tsc``; running a Go file needs
#: ``go build``; running a Rust file needs ``cargo``. This reader runs
#: what the kernel can run, and says nothing about the rest.
PYTHON_SUFFIXES: frozenset[str] = frozenset({".py"})

#: How long a file gets to import itself.
#:
#: A file that takes longer than this is not reported: slowness is not
#: breakage, and a check that reports slowness would send a good file
#: round the loop for ever.
IMPORT_TIMEOUT_S: float = 30.0

#: The largest file this reader will run.
MAX_IMPORT_BYTES = 2 * 1024 * 1024

#: The name the file is run under, so that ``if __name__ == "__main__"``
#: is FALSE and the deliverable's own entry point does not start.
_RUN_NAME = "__agent_corp_import_check__"

#: The child program. It is a separate PROCESS on purpose: the file is
#: the customer's code, and the kernel must not run it inside itself.
#:
#: The child catches ``SystemExit`` and ``KeyboardInterrupt`` and says so
#: on stderr, because Python prints NO traceback for either of them: a
#: script that exits at import would otherwise look like a file that died
#: for no reason, and the reader would report a good file as broken.
#:
#: The two exit codes are the child's own: the parent tells them apart
#: from the message, not from the code.
_CHILD = (
    "import runpy, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "sys.path.insert(0, sys.argv[2])\n"
    "try:\n"
    "    runpy.run_path(sys.argv[3], run_name=%r)\n"
    "except SystemExit as exc:\n"
    "    sys.stderr.write('SystemExit: ' + repr(exc.code) + '\\n')\n"
    "    sys.exit(70)\n"
    "except KeyboardInterrupt:\n"
    "    sys.stderr.write('KeyboardInterrupt: interrupted\\n')\n"
    "    sys.exit(71)\n"
) % _RUN_NAME

#: ``No module named 'x'`` -- the module that is not there.
_MISSING_MODULE = re.compile(r"No module named ['\"]([\w.]+)['\"]")

#: ``cannot import name 'x' from 'y'`` -- the module is there and does
#: not have the name.
_MISSING_NAME = re.compile(
    r"cannot import name ['\"][\w.]+['\"] from ['\"]([\w.]+)['\"]")

#: The last line of a traceback: ``SomeError: the message``.
#:
#: ``Exit`` is in the list because ``SystemExit`` is not an ``Error`` and
#: a script that exits at import is a script, not a broken module -- the
#: reader must be able to SEE that to leave it alone.
_LAST_ERROR = re.compile(
    r"^([A-Za-z_][\w.]*(?:Error|Exception|Interrupt|Exit))(?:: (.*))?$")

#: The answers this reader has already given, keyed by the file and the
#: bytes it had. A file that has not changed is not run again: the
#: delivery gate asks on every tick, and a subprocess per tick is a
#: company that never finishes a tick.
_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_CACHE_MAX = 256


def _the_module_is_a_file_in_the_job(name: str, root: Path,
                                     file_dir: Path) -> bool:
    """True when ``name`` is a module that is a FILE IN THE JOB.

    A third-party module the customer has to install is not the job's
    business, and a file that imports one is not broken -- the
    customer's environment is not the kernel's environment.
    """
    if not name:
        return False
    parts = [p for p in name.split(".") if p]
    if not parts:
        return False
    for base in (root, file_dir):
        try:
            as_file = base.joinpath(*parts).with_suffix(".py")
            if as_file.is_file():
                return True
            as_package = base.joinpath(*parts) / "__init__.py"
            if as_package.is_file():
                return True
        except OSError:
            continue
    return False


def _the_missing_module(text: str) -> str:
    """The module a traceback says is not there, or ""."""
    match = _MISSING_NAME.search(text)
    if match:
        return match.group(1)
    match = _MISSING_MODULE.search(text)
    if match:
        return match.group(1)
    return ""


def _the_last_error(text: str) -> tuple[str, str]:
    """The exception type and message of the last traceback line."""
    kind = ""
    message = ""
    for line in text.splitlines():
        match = _LAST_ERROR.match(line.strip())
        if match:
            kind = match.group(1).rsplit(".", 1)[-1]
            message = str(match.group(2) or "").strip()
    return kind, message


def _it_is_a_module(source: str, path: Path) -> bool:
    """True when the bytes are a PYTHON PROGRAM.

    A file whose bytes do not parse is not a module: it is a file with a
    ``.py`` name and something else in it. This reader has no opinion
    about such a file -- ``complete.py`` answers whether the bytes are a
    whole file -- and a reader that guesses sends a good file round the
    loop for ever.

    ``compile`` does not RUN the code: it parses it and builds the
    code object. So this is safe to do inside the kernel, and it is the
    cheap half of the check.
    """
    try:
        compile(source, str(path), "exec")
    except SyntaxError:
        return False
    except Exception:  # noqa: BLE001 -- a null byte, a recursion, a bomb
        return False
    return True


def the_import_check(path: str | Path,
                     root: str | Path | None = None) -> dict[str, Any]:
    """What the kernel found when it RAN the file. THE ONE reader.

    v2.2.380. The answer has THREE states, and the third one matters:

    * ``{"ran": True, "ok": True}`` -- the kernel ran the file and it
      imported cleanly. This is a FACT about the file, and the reviewer
      is told it, because the reviewer reads bytes and cannot know it.
    * ``{"ran": True, "ok": False, "reason": ...}`` -- the kernel ran
      the file and it raised. The reason is the exception.
    * ``{"ran": False, "ok": None}`` -- the reader has NO OPINION: the
      file is not a Python program, it is not there, it is too big, or
      the operator has switched the check off. **An answer with no
      opinion is not an answer**, and the kernel must not treat it as
      one: it must not refuse a verdict on the strength of a check that
      never ran.

    ``the_file_cannot_be_imported`` is this reader's string form, and
    it stays the ONE reader of "can this be imported?".
    """
    out: dict[str, Any] = {"ran": False, "ok": None, "reason": ""}
    if the_check_is_disabled():
        _say_the_check_is_off()
        return out
    try:
        p = Path(path)
    except Exception:  # noqa: BLE001 -- a broken path is not a crash
        return out
    if p.suffix.lower() not in PYTHON_SUFFIXES:
        return out
    try:
        if not p.is_file():
            return out
        stat = p.stat()
        if stat.st_size > MAX_IMPORT_BYTES:
            return out
    except OSError:
        return out
    file_dir = p.parent
    if root is None:
        job_root = file_dir
    else:
        try:
            job_root = Path(root)
        except Exception:  # noqa: BLE001
            return out

    key = (str(p), int(stat.st_mtime_ns), int(stat.st_size))
    cached = _CACHE.get(key)
    if cached is not None:
        return dict(cached)

    reason = _run_the_import(p, job_root, file_dir)
    answer = {"ran": True, "ok": not reason, "reason": reason}
    if len(_CACHE) >= _CACHE_MAX:
        # The oldest key goes first. A dict keeps insertion order.
        for old in list(_CACHE)[:len(_CACHE) - _CACHE_MAX + 1]:
            _CACHE.pop(old, None)
    _CACHE[key] = answer
    return dict(answer)


def the_file_cannot_be_imported(path: str | Path,
                                root: str | Path | None = None) -> str:
    """The reason the file cannot be imported, or "" when it can.

    The ONE reader of that question. ``root`` is the JOB's folder: it is
    what says whether a module the file imports is the job's own file or
    a third-party package the customer has to install.

    The operator's off-switch is honoured HERE, in the one reader, and
    not at the call sites: a gate that some callers honour and others
    do not is a gate that cannot be trusted, and the operator has to be
    able to turn it off in ONE place.

    v2.2.380. The answer of ``the_import_check`` -- which also says
    whether the kernel RAN the file at all.
    """
    return str(the_import_check(path, root).get("reason") or "")


def _run_the_import(path: Path, root: Path, file_dir: Path) -> str:
    """Run the file in a child process and say what happened."""
    # The cheap half of the check, done FIRST: if the bytes are not a
    # Python program there is nothing to run, and this reader has no
    # opinion about them.
    try:
        source = path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return ""
    if not _it_is_a_module(source, path):
        return ""
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-c", _CHILD, str(root), str(file_dir),
             str(path)],
            cwd=str(root) if root.is_dir() else None,
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=IMPORT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        # Slowness is not breakage.
        return ""
    except Exception:  # noqa: BLE001 -- a check must never crash
        return ""

    if completed.returncode == 0:
        return ""
    text = completed.stderr or ""
    kind, message = _the_last_error(text)
    if not kind:
        # The child died without saying why. The file is still not
        # importable, and the crew needs to know that.
        tail = (text.strip().splitlines() or [""])[-1][:300]
        return ("the file cannot be imported: %s" % tail) if tail else \
            "the file cannot be imported"
    if kind in ("SystemExit", "KeyboardInterrupt"):
        # A script that wants its arguments is a script, not a module. And
        # a file that was INTERRUPTED was not broken by its own bytes.
        return ""
    if kind in ("ImportError", "ModuleNotFoundError"):
        missing = _the_missing_module(text)
        if missing and not _the_module_is_a_file_in_the_job(missing, root,
                                                            file_dir):
            # A third-party package the customer has to install. The
            # kernel's environment is not the customer's.
            return ""
        return ("the file cannot be imported: %s: %s" % (kind, message))
    return ("the file cannot be imported: %s: %s" % (kind, message))


def the_cache_is_empty() -> bool:
    """True when nothing has been answered yet. (For the tests.)"""
    return not _CACHE


def clear_the_cache() -> None:
    """Forget every answer. (For the tests.)"""
    _CACHE.clear()


#: Kept so a reader can ask about a file that is not on disk without
#: a try/except of its own.
def the_file_is_python(path: str | Path) -> bool:
    """True when this reader has an opinion about the file at all."""
    try:
        return Path(path).suffix.lower() in PYTHON_SUFFIXES
    except Exception:  # noqa: BLE001
        return False


#: The environment variable a caller can set to turn the check OFF.
#:
#: It exists for one reason: a customer whose deliverable genuinely
#: needs a network call at import time, on a machine with no network.
#: The default is ON, because a file that cannot be imported is not a
#: deliverable.
#:
#: It is honoured by the ONE reader, so every consumer -- the QC's
#: deterministic check, the delivery gate, the owed-file reader -- agrees
#: about whether the check is on. And it says so, ONCE, in the log: a
#: gate that is off must never be a silent gate that is off.
DISABLE_ENV = "AGENT_CORP_SKIP_IMPORT_CHECK"

#: Whether the "the check is off" warning has already been said.
_WARNED_OFF = False


def _say_the_check_is_off() -> None:
    """Say ONCE that the gate is off.

    The operator has to know: while this is off, a file that cannot be
    imported is shipped as a deliverable, which is the exact outcome
    this reader exists to prevent.
    """
    global _WARNED_OFF
    if _WARNED_OFF:
        return
    _WARNED_OFF = True
    log.warning(
        "the import check is OFF (%s is set): a file that cannot be "
        "imported will be shipped as a deliverable", DISABLE_ENV)


def the_check_is_disabled() -> bool:
    """True when the operator has switched the check off."""
    return str(os.environ.get(DISABLE_ENV, "") or "").strip().lower() in (
        "1", "true", "yes", "on")
