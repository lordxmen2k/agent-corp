"""A DELIVERABLE THAT POINTS AT A CONFIG FILE THE PACKAGE DOES NOT HOLD.

v2.2.320. Found LIVE on the customer's own job, measured on the deployed
v2.2.319 build, 2026-11-22. The LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED
-------------

The customer's brief names THIRTY files, and one of them is
``playwright.config.ts``. The Programmer wrote it, and line 216 of the file
says this::

    return 'npx vite --config frontend/vite.config.ts';

So the deliverable POINTS AT ``frontend/vite.config.ts`` -- the Playwright
web server is told to read it -- and the package does not hold it. The QC
found it, and failed the job on exactly that::

    FAIL -- 2 must-fix defects in the delivered file set for job 44c4247c.
    (1) frontend/vite.config.ts DOES NOT EXIST on disk ... Fix: write
    jobs/44c4247c-.../frontend/vite.config.ts with root:'frontend', ...

AND THE JOB COULD NOT FIX IT
----------------------------

The contract is what the kernel enforces, and the contract was closed over
the customer's words and the manifest's assets (v2.2.318). So:

  * the WRITE GATE (``tools._declared_set``) did not allow the path, so
    every attempt to write it was REFUSED as "not one of this deliverable's
    files";
  * the OWED reader did not know about it, so NO PIECE was planned for it;
  * the QC could not pass the job while the file was missing, and the job
    could not ship.

This is v2.2.314's rule, one pointer further. v2.2.314 said "a file a
MANIFEST points at must be in the package". The manifest was only the first
kind of pointer a deliverable has.

THE RULE
--------

**A file the deliverable POINTS AT is a file the job owes.**

The pointer this check reads is a TOOL'S CONFIG FLAG: ``--config <path>``
or ``--config=<path>``. A flag that says "read this file" is a pointer to a
file that has to be in the package. It is not a guess about what the tool
might want -- it is the deliverable's own bytes naming the file.

WHAT IS NOT A POINTER
---------------------

* **A path that is not a config file.** ``--project=desktop-chrome`` names a
  Playwright PROJECT, and ``--config=off`` names nothing at all. Only a
  value that carries a config file's suffix is a pointer.
* **A path outside the package.** ``--config /etc/nginx/nginx.conf`` is the
  machine's file, not the deliverable's, and a relative path that climbs
  out of the package is not this package's file either.
* **A glob.** ``--config '*.json'`` names a set, and the kernel does not
  read sets.
* **A MENTION in prose.** A README may write "run it with --config
  foo.json" as an example. Only the CONFIG files are read: a README is
  documentation, and documentation may mention anything.

The check is a FUNCTION of the content and the folder, with no kernel state
in it, so the write gate and the plan cannot disagree about what a pointer
means.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

#: The suffixes a pointed-at CONFIG FILE may carry. A value that does not
#: end with one of these is not a config file -- it is a project name, a
#: flag value, or a path to something else.
CONFIG_SUFFIXES: tuple[str, ...] = (
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".conf", ".cfg",
    ".webmanifest",
)

#: The files this check READS. Only a CONFIG file points at another
#: config file; a README may mention anything, and a source module names
#: its imports, not its tool flags.
CONFIG_FILE_PATTERNS: tuple[str, ...] = (
    "package.json",
    "tsconfig*.json",
    "jsconfig*.json",
    "*.config.js", "*.config.cjs", "*.config.mjs",
    "*.config.ts", "*.config.mts", "*.config.cts",
    "*.webmanifest", "manifest.json",
    "*.yml", "*.yaml",
    "Dockerfile", "Dockerfile.*",
    ".env.example",
    "Makefile", "*.mk",
)

#: The flag that says "read this file". The value is either the next token
#: or everything up to the next separator.
_CONFIG_FLAG = re.compile(r"--config(?:=|\s+)[\"']?([^\s\"',;`)\]]+)")

#: The largest declared file this check will read. A config file is a
#: config file; a 50 MB "config" is not one.
MAX_CONFIG_BYTES = 512 * 1024


def is_config_file(path: str) -> bool:
    """True when ``path`` names a file this check reads."""
    from fnmatch import fnmatch

    name = str(path or "").replace("\\", "/").rsplit("/", 1)[-1]
    if not name:
        return False
    for pattern in CONFIG_FILE_PATTERNS:
        if fnmatch(name, pattern):
            return True
    return False


def named_config_paths(content: str) -> list[str]:
    """The config files the text POINTS AT, unresolved.

    A pure function of the content: it does not know where the package is,
    so it cannot decide whether a pointer is inside it. That is the
    resolver's job.
    """
    out: list[str] = []
    for match in _CONFIG_FLAG.finditer(content or ""):
        raw = str(match.group(1) or "").strip().strip("\"'")
        if not raw or raw.startswith("-"):
            continue
        if any(ch in raw for ch in "*?[]"):
            continue
        low = raw.lower()
        if low.startswith(("http://", "https://", "file:", "data:")):
            continue
        # An ABSOLUTE path is the machine's file, not the package's.
        if raw.startswith("/") or raw.startswith("\\"):
            continue
        if not low.endswith(CONFIG_SUFFIXES):
            continue
        if raw not in out:
            out.append(raw)
    return out


def _inside(root: Path, rel: str) -> str:
    """The package path ``rel`` names, or "" when it leaves the package."""
    parts: list[str] = []
    for part in str(rel or "").replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return ""
            parts.pop()
            continue
        parts.append(part)
    if not parts:
        return ""
    return "/".join(parts)


def referenced_config_paths(folder: str | Path, rel: str,
                            content: str) -> list[str]:
    """The PACKAGE paths the config files a file points at resolve to.

    A relative pointer that starts with ``./`` or ``../`` is resolved
    against the FOLDER OF THE FILE THAT POINTS AT IT -- that is what a
    relative path means. Every other pointer is resolved against the
    PACKAGE ROOT, because that is where a command in an npm script runs.

    A pointer that climbs out of the package names the machine's file, and
    it is not this package's business.
    """
    refs = named_config_paths(content)
    if not refs:
        return []
    root = Path(folder)
    base = str(rel or "").replace("\\", "/").rsplit("/", 1)[0] \
        if "/" in str(rel or "") else ""
    out: list[str] = []
    for ref in refs:
        if ref.startswith("./") or ref.startswith("../"):
            rel_try = f"{base}/{ref}" if base else ref
        else:
            rel_try = ref
        resolved = _inside(root, rel_try)
        if not resolved:
            continue
        if resolved not in out:
            out.append(resolved)
    return out


def missing_references(content: str, folder: str | Path,
                       is_owned: Any = None) -> list[str]:
    """The config files a file points at that the package does not hold."""
    root = Path(folder)
    if not root.is_dir():
        return []
    out: list[str] = []
    for ref in named_config_paths(content):
        resolved = _inside(root, ref)
        if not resolved:
            continue
        if (root / resolved).exists():
            continue
        if is_owned is not None:
            try:
                if is_owned(resolved):
                    continue
            except Exception:  # noqa: BLE001
                pass
        out.append(resolved)
    return out
