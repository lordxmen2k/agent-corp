"""Reading the tail of a log that may be very large.

v2.2.62. There were THREE copies of the "read the last N lines of a huge
file" helper -- one in ``thread_dispatch.py``, one in
``thread_activity.py``, and one inlined in ``main.py``. They had already
drifted (``main.py`` imported the dispatcher's copy, which had different
defaults). This module is the ONE reader.

It also knows about the kernel's message-log rotation.

The kernel rotates ``messages.jsonl`` when it passes a cap (64 MB) and
keeps the previous generation as ``messages.jsonl.1``. A reader that
opens ONLY the live file sees NOTHING for the messages written just
before the rotation -- the live work view then showed an empty
conversation and "no activity" for a job that was running fine, and the
agent's own context rebuild could lose its brief.

So: read the retained generation first (it is strictly OLDER -- rotation
renames the live file onto it), then the live file.

The byte budget is per file. The worst case is therefore twice the
budget, which is the price of not losing a running job's history at a
rotation boundary.
"""
from __future__ import annotations

import os

# Default budgets. 8000 lines / 8 MB is roughly a working day of
# inter-agent chatter on one company.
TAIL_LINES = 8_000
TAIL_BYTES = 8_000_000


def read_tail_lines(path: str | os.PathLike[str],
                    max_lines: int = TAIL_LINES,
                    max_bytes: int = TAIL_BYTES) -> list[str]:
    """The last ``max_lines`` lines of a possibly huge file, without
    reading the whole thing.

    Never raises: a missing or unreadable file is an empty read, not an
    error. A reader that raises would take the whole endpoint down.
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return []
    try:
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                f.readline()  # drop the partial line the seek landed in
            chunk = f.read()
    except OSError:
        return []
    lines = chunk.decode("utf-8", errors="replace").splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    return lines


def read_log_generations(path: str | os.PathLike[str],
                         max_lines: int = TAIL_LINES,
                         max_bytes: int = TAIL_BYTES) -> list[str]:
    """Read the tail of a message log AND its retained generation.

    The retained generation (``<name>.1``) is strictly older than the
    live file, so the order is: retained first, live second.
    """
    lines: list[str] = []
    prev = f"{path}.1"
    if os.path.exists(prev):
        lines.extend(read_tail_lines(prev, max_lines=max_lines,
                                     max_bytes=max_bytes))
    lines.extend(read_tail_lines(path, max_lines=max_lines,
                                 max_bytes=max_bytes))
    return lines
