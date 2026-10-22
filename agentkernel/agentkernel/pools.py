"""Agent pool sizing (v2.2.34).

The bus supports **pool dispatch**: several subscribers of one role get
round-robin'd to whichever queue is empty, so N instances of a role can
work on N items at the same time.

Not every role should be pooled.

* The **CEO / Sales / CFO / COO** chain is naturally serial. One of each
  is right; a second CEO would fight the first one over the same task.
* The **workers** (Copywriter, Designer, ...) are embarrassingly parallel:
  two briefs can be drafted at once. They have been pooled at 3 for a
  while.
* The **QC** was pinned to 1 -- and that was wrong. QC reviews are
  INDEPENDENT per subtask: three files can be reviewed three ways at
  once, and nothing about reviewing file B depends on reviewing file A.
  With one QC, the review stage of every job was the SUM of all its
  review times instead of the MAX.

So the QC gets a pool of its own (``QC_CONCURRENCY``, default 2) while
the other orchestrators stay at 1.

Concurrency safety
------------------
A pool only means anything if N instances cannot corrupt the shared
state. For this kernel:

1. ``TaskStore`` writes are **synchronous** and **atomic** -- a temp file
   plus ``replace()``. There is no await inside a write and no partially
   written file is ever observable.
2. All kernel handlers run on **one asyncio event loop**, so an ``await``
   is the only place another instance can interleave.
3. ``TaskStore.get_subtask`` returns the **live object**, not a copy, so
   two instances acting on the same subtask mutate the *same* object and
   neither can lose the other's update.
4. The logical actions a QC instance performs are idempotent: a verdict
   is tied to the content hash it judged, and the ``all_final_passed``
   event fires once per set of passed finals.
"""
from __future__ import annotations

import os

# v2.2.46: the canonical worker roster lives in agentkernel.roster. This
# copy was missing "Programmer", so the role that writes code was never
# pooled -- every code subtask queued behind the one before it while the
# Designer, whose deliverable is a spec document, got three slots.
from .roster import WORKER_ROLES as _CANONICAL_WORKER_ROLES

# The worker roles that have always been pooled.
WORKER_ROLES = frozenset(_CANONICAL_WORKER_ROLES)

DEFAULT_WORKER_CONCURRENCY = 3
DEFAULT_QC_CONCURRENCY = 2


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def pool_size_for(role: str, worker_concurrency: int | None = None,
                  qc_concurrency: int | None = None) -> int:
    """How many instances of ``role`` the company should start.

    * a worker role -> ``WORKER_CONCURRENCY`` (default 3)
    * QC            -> ``QC_CONCURRENCY`` (default 2)
    * anything else -> 1 (the serial orchestrator chain)
    """
    if worker_concurrency is None:
        worker_concurrency = _env_int("WORKER_CONCURRENCY",
                                      DEFAULT_WORKER_CONCURRENCY)
    if qc_concurrency is None:
        qc_concurrency = _env_int("QC_CONCURRENCY", DEFAULT_QC_CONCURRENCY)
    if role in WORKER_ROLES:
        return max(1, int(worker_concurrency))
    if role == "QC":
        return max(1, int(qc_concurrency))
    return 1


def pool_sizes(roles, worker_concurrency: int | None = None,
               qc_concurrency: int | None = None) -> dict[str, int]:
    """The pool size for every role in ``roles``."""
    return {
        str(r): pool_size_for(str(r), worker_concurrency, qc_concurrency)
        for r in roles
    }
