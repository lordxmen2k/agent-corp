"""In-process message bus + append-only audit log.

publish() fans out to subscriber queues AND writes to messages.jsonl.
The log is the source of truth for the visible board in the UI.

v3: the Bus also tracks **barriers** for the CEO's fan-in. When the
CEO sends N parallel requests, the harness records the pending set and
fires a single wake-up event once all N replies land.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
import uuid
from collections import defaultdict
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator

from .message import Message, MessageKind, OWNER
from .package import EXCLUDED_NAMES as _KERNEL_OWN_FILE_NAMES
from .paths import (REJECTION_STILL_OWES, _STALE_NOTES_HEAD,
                    exhausted_files_for_a_job,
                    failed_piece_is_still_owed,
                    failed_piece_replacements,
                    job_relative_name, notes_are_about_this_file,
                    piece_is_exhausted, piece_output_path, piece_record,
                    piece_spec, reviewer_notes_only,
                    replacement_plan_payload, the_rejection_of_a_piece)
from .budgets import max_stall_reasks as _max_stall_reasks
from .budgets import max_stall_noops as _max_stall_noops
# v2.2.316. THE READER OF "DO THESE NOTES NAME A DEFECT". A verdict that
# names none is not wrapped around the kernel's own sentence: a hollow
# verdict must not come back wearing the kernel's clothes.
from .verdicts import actionable_notes
from . import brief as brief_contract
# v2.2.357: THE COMPANY'S STANDING POLICY. The bus asks it whether a
# red verdict may end a job, and the tool layer asks it whether a
# model's decline may stand.
from . import company_policy
from . import set_nudges
from . import task_flow

# v2.2.4: module-level logger. The rotation helper ran before a logger was
# in scope and raised `NameError: name 'log' is not defined`, which killed
# the company subprocess the first time the log hit the rotation cap.
log = logging.getLogger("agentkernel.bus")


def _max_replan_asks() -> int:
    """How many times the kernel may ask the COO to re-plan one job.

    v2.2.290. The asks are an INTERVENTION, and an intervention with no
    cap is a loop: the gate runs every fifteen seconds, so an uncapped
    ask is a message every fifteen seconds for ever.

    The cap ends in a STATE -- the job FAILS with the truth -- because a
    job that cannot ship must not spin for ever. Three is the same number
    the stall watchdog gives a worker, and it is the same number the
    hand-over refusal gives a piece (v2.2.279).
    """
    try:
        return max(1, int(os.environ.get("AGENT_REPLAN_MAX", "3")))
    except (TypeError, ValueError):
        return 3


def _replan_backoff_seconds() -> float:
    """How long the kernel waits before asking the COO again.

    v2.2.290. The COO is a worker like any other: it may be mid-turn. A
    backoff of five minutes is long enough for a plan to be written and
    short enough that a job is not left for hours.
    """
    try:
        return max(0.0, float(
            os.environ.get("AGENT_REPLAN_BACKOFF_SECONDS", "300")))
    except (TypeError, ValueError):
        return 300.0

# v2.2.275: the file a JOB's conversation is kept in, next to its
# deliverable, and the cap on that file.
#
# The company's message log rotates, and a rotated-away conversation is a
# conversation the customer can never read -- which is what happened:
# 358 of 359 jobs read as "nothing has been said on this job yet". The
# job's own folder does not rotate, so the conversation lives there.
JOB_CONVERSATION_NAME = "conversation.jsonl"

#: The cap on ONE job's conversation. A single busy job can write tens of
#: megabytes of messages (the live one wrote 4581 messages in seven
#: minutes), so the cap is generous -- and when it is reached the
#: reader is told the conversation was cut, because a cut that is named
#: is honest and a file that quietly stops is not.
JOB_CONVERSATION_MAX_BYTES = 32 * 1024 * 1024


def _failure_reason(sub: Any) -> str:
    """Why this subtask failed, in the words of whoever failed it.

    v2.2.82. The QC's verdict is ONE way a piece fails. The
    deterministic check, the model-time budget and the COO are others
    -- and only the QC writes ``last_verdict``.

    So the reason is read from ``last_notes`` when there is one, and
    from the HISTORY of the transition into "failed" when there is not.
    The history is the kernel's own record of the failure, so it is
    always there.

    Works on a subtask object and on a subtask dict.
    """
    def _get(name: str, default: Any = "") -> Any:
        if isinstance(sub, dict):
            return sub.get(name, default)
        return getattr(sub, name, default)

    notes = str(_get("last_notes", "") or "").strip()
    if notes:
        return notes[:4000]
    hist = _get("history", None) or []
    try:
        entries = list(hist)
    except TypeError:
        entries = []
    for h in reversed(entries):
        if not isinstance(h, dict):
            continue
        if str(h.get("to") or "") != "failed":
            continue
        note = str(h.get("note") or "").strip()
        if note:
            by = str(h.get("by") or "").strip()
            return ("%s: %s" % (by, note) if by else note)[:4000]
    return "the subtask was failed (no reason was recorded)"


def _piece_file_name(sub: Any) -> str:
    """The file a piece owns, by name.

    v2.2.174. ONE reader for "which file is this piece about?", so the
    reader that says "this failed piece was replaced" and the reader that
    says "this piece owns the stylesheet" cannot disagree.
    """
    def _get(name: str, default: Any = "") -> Any:
        if isinstance(sub, dict):
            return sub.get(name, default)
        return getattr(sub, name, default)

    path = str(_get("deliverable_path", "") or "")
    if not path:
        spec = _get("spec", None)
        if isinstance(spec, dict):
            path = str(spec.get("output_path") or "")
    name = path.rsplit("/", 1)[-1].strip() if path else ""
    if not name or "." not in name:
        # A piece that owns a FOLDER (the packaging piece) owns no single
        # file, so it can never be the replacement of a file's piece.
        return ""
    return name


def _piece_owns_a_folder(sub: Any, company_id: str = "",
                         task_id: str = "") -> bool:
    """Does this piece deliver a FOLDER instead of a file?

    v2.2.182. A PIECE THAT OWNS A FOLDER CANNOT PASS, SO IT MUST NOT
    BLOCK.

    The packaging piece of a job owns the JOB FOLDER: there is no file
    to write, and the kernel builds the package itself when the job
    ships. Handed to a worker, the piece can only fail -- "file not
    found: jobs/<task>/" -- and a failed piece blocks the ship gate for
    ever.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. The packaging piece failed with "file not found:
    jobs/13f6a6c9-28f1-4211-82da-9377e943441a/", the kernel's own
    rescue replaced it with the same impossible piece, and the gate
    logged "auto-deliver: task 13f6a6c9 has FAILED subtask; skipping"
    every fifteen seconds while the six required files sat on disk,
    complete and correct.

    So a piece that delivers a FOLDER is not a blocker: it is a piece
    no worker can do. (v2.2.178 is the other half of this rule: a
    piece that owns NO file at all is a CHECK, and a check still has to
    pass.)
    """
    # v2.2.350. ONE READER. The bus used to ask the PROXY ("the last
    # segment of the path has no dot in it"), which read ``Dockerfile``
    # and ``infra/Caddyfile`` -- two real files -- as folder pieces.
    from . import paths as job_paths

    def _get(name: str, default: Any = "") -> Any:
        if isinstance(sub, dict):
            return sub.get(name, default)
        return getattr(sub, name, default)

    spec = _get("spec", None)
    spec = spec if isinstance(spec, dict) else {}
    return job_paths.piece_owns_a_folder(
        spec, str(_get("deliverable_path", "") or ""),
        str(company_id or ""), str(task_id or ""))


def _the_rejection_of_a_piece(failed: Any, task_id: str = "") -> tuple[str, str]:
    """The reviewer's rejection of a piece, and the file it was about.

    ONE place that answers "what was this piece rejected for, and was it
    rejected for ITS OWN file".

    v2.2.333. The notes are read with the readers the kernel already
    has -- ``reviewer_notes_only`` (the kernel's own sentence is not the
    reviewer's feedback) and ``actionable_notes`` (a verdict that names
    no defect is not a verdict). The file is the JOB-relative name, so
    the reader that decides "are these notes about this file" is asked
    with the same key the rest of the kernel uses.

    Returns ``(notes, name)``. The notes are "" when the piece was
    never rejected for anything -- and that is the answer that matters:
    there is no rejection to answer.

    v2.2.337. The IMPLEMENTATION lives in ``paths`` now, next to the
    other file readers, so the ship gate and the planner ask ONE reader.
    This is the name the kernel has always used for it.
    """
    return the_rejection_of_a_piece(failed, task_id)


def _failed_piece_is_still_owed(company_id: str, task_id: str,
                                 failed: Any) -> bool:
    """Is this FAILED piece's rejection STILL owed?

    v2.2.235. THE FILE ON DISK IS THE TRUTH.

    A failed piece blocks the ship gate while its file is still the
    version the reviewer rejected. When the file has been REWRITTEN --
    the bytes are not the ones that were rejected -- the work was done:
    the old rejection is history, and it must not hold the job for ever.

    Live proof -- the Neuragreet web-app job (13f6a6c9), measured on
    the v2.2.223 build. The Programmer did the work the reviewer asked
    for: the file on disk no longer carries the active-state hook the
    reviewer rejected. The two revisions of that piece FAILED anyway --
    they were handed over before the rewrite landed -- and the gate
    logged "auto-deliver: task 13f6a6c9 has FAILED subtask; skipping"
    every fifteen seconds, with six correct files on disk and no way
    out.

    The reconciler already knows this rule (v2.2.174): "a rejection
    survives as long as the file is byte-for-byte what the reviewer
    rejected". The gate now asks the same question with the same reader
    (``tools._file_content_hash``), so the two cannot disagree.

    A piece with no recorded hash, or a file that cannot be read, is
    still owed: the gate never ships a job on a guess.

    v2.2.327. A PIECE THAT SPENT THE CAP IS NOT A BLOCKER.

    The cap ends the file's rework (v2.2.325): the file is not planned
    again, so the job is not waiting for a piece that cannot exist. A
    FAILED piece whose file spent its cap therefore holds the job for
    ever -- the gate says "the work is still owed", the planner says "the
    file is finished", and the job never ships.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the deployed v2.2.325 build, 2026-11-22: two of the thirty declared
    files were whole on disk, owned by no live piece, and blocked the
    ship gate by exactly this route.

    v2.2.333. A PIECE IS OWED A REWORK ONLY WHEN IT WAS REALLY REJECTED,
    FOR ITS OWN FILE, AND THE FILE ON DISK IS STILL THE ONE THAT WAS
    REJECTED.

    The gate and the planner must agree about what is owed. The planner
    asks "is this file finished?" -- and it says the file is finished
    when the file on disk is whole and the deterministic checks pass. The
    gate asks "is this piece still owed?" -- and it used to answer "yes"
    for ANY failed piece whose rejection was not recorded as a reviewer
    "fail" with a matching hash. Two readers, two answers, and the job
    waits for ever.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the deployed v2.2.332 build, 2026-11-22. SEVEN failed pieces held
    the job, and SIX of the seven had never been rejected for anything:

        99396aae  README.md          no verdict, no notes
        f1f372e3  tests/e2e/...      the verdict was about vite.config.ts
        4757e0df  frontend/src/...   the verdict was about package-lock.json
        78756d62  icons/icon-192.png the notes say the file was REWRITTEN
        3e3d2f6a  .github/...        the notes say the file was REWRITTEN
        30cdcdbd  backend/src/...    the notes are "null"
        cfc72419  backend/src/...    there are no notes at all

    Every one of those files was WHOLE on disk, and the planner -- the
    reader that decides what the job owes -- said so: the only file the
    job still owed was tests/e2e/flows.spec.ts. So the job had one file
    of real work to do and seven pieces it would never finish, and it
    could not ship for ever.

    So a failed piece holds the job only when ALL of these are true:

    1. the notes NAME A DEFECT (``actionable_notes`` is not empty);
    2. the notes are ABOUT THIS PIECE'S OWN FILE
       (``notes_are_about_this_file`` -- the same reader the brief
       uses, so the two cannot disagree);
    3. the file on disk has NOT been rewritten since the notes were
       written (the kernel's own stale-notes warning says so when it
       has); and
    4. the file on disk is still the version that was rejected (the
       v2.2.235 hash test).

    A real rejection of a real file still holds the job until the file
    is rewritten. What stops holding the job is a rejection that was
    never made, a rejection of a DIFFERENT file, and a rejection of a
    version that is gone.

    v2.2.337. The IMPLEMENTATION lives in ``paths`` now, so the ship
    gate and the PLANNER ask ONE reader -- and a plan may not plan work
    the gate does not think is owed.
    """
    return failed_piece_is_still_owed(failed, str(task_id or ""),
                                       company_id=str(company_id or ""))


def _failed_piece_was_replaced(parent_subs: list[Any], failed: Any) -> bool:
    """Was this FAILED piece replaced by a LATER piece for the same file?

    v2.2.174. A FAILED PIECE THAT WAS REPLACED IS NOT A BLOCKER.

    A failed piece blocks the ship gate while its file is still owed.
    Once a LATER piece owns the same file, the failed piece is a dead
    branch -- the same idea as v2.2.103's closed change request -- and
    the replacement is the piece the QC must rule on.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. Four pieces failed (the stylesheet, the script, the
    README and the packaging piece) and the kernel replaced them. The
    watchdog then logged "auto-deliver: task 13f6a6c9 has FAILED subtask;
    skipping" every fifteen seconds for the rest of the job: the
    deliverable was on disk and complete, and the gate refused to ship it
    because the pieces it had already replaced were still FAILED.
    """
    failed_name = _piece_file_name(failed)
    if not failed_name:
        return False
    def _get(name: str, default: Any = "") -> Any:
        if isinstance(failed, dict):
            return failed.get(name, default)
        return getattr(failed, name, default)

    failed_at = float(_get("created_at", 0) or 0)
    for other in parent_subs:
        if other is failed:
            continue
        state = str((other.get("state") if isinstance(other, dict)
                     else getattr(other, "state", "")) or "")
        if state in ("failed", "superseded"):
            continue
        created = float((other.get("created_at") if isinstance(other, dict)
                         else getattr(other, "created_at", 0)) or 0)
        if created <= failed_at:
            continue
        if _piece_file_name(other) == failed_name:
            return True
    return False


def _trim_log_file(path: os.PathLike[str] | str, keep_bytes: int) -> bool:
    """Trim a log file to its last ``keep_bytes``, in place.

    v2.2.62. The retained generation of the message log was unbounded:
    the live company was sitting on a 1.59 GB ``messages.jsonl.1`` --
    the pre-cap history, "kept for debugging". A company directory of
    1.8 GB for ~250 jobs is a disk leak, not a feature.

    The TAIL is kept, not the head: a debugger wants the recent
    history, and the head of a 1.59 GB log is from a job nobody is
    looking at any more.

    Never raises. A trim that fails leaves the file as it was.
    """
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        return False
    if size <= keep_bytes:
        return False
    tmp = p.with_name(p.name + ".trim")
    try:
        with open(p, "rb") as src, open(tmp, "wb") as dst:
            dst.write(
                f"# trimmed {size} -> {keep_bytes} bytes by agentkernel "
                f"(the head of this log was dropped)\n".encode("utf-8"))
            src.seek(size - keep_bytes)
            src.readline()  # drop the partial first line
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
        os.replace(tmp, p)
        log.info("trimmed %s from %d to %d bytes", p.name, size,
                 keep_bytes)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("could not trim %s: %s", p.name, e)
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        return False


def _read_tail_lines(path: str | os.PathLike[str], max_lines: int = 200,
                     max_bytes: int = 4_000_000) -> list[str]:
    """Return the last ``max_lines`` lines of a (possibly huge) text file
    without reading the whole thing.

    v2.2.4: the message log grew to 1.59 GB on the long-running company.
    ``f.readlines()`` on that took ~19 s and then began timing out. The
    agent loop calls ``bus.replay()`` on EVERY model turn, so that cost
    was paid on every turn of every agent.
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return []
    try:
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                # The seek lands mid-line; drop that partial line.
                f.readline()
            chunk = f.read()
    except OSError:
        return []
    lines = chunk.decode("utf-8", errors="replace").splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    return lines


def _read_log_generations(log_path: str | os.PathLike[str],
                          max_lines: int = 200,
                          max_bytes: int = 4_000_000) -> list[str]:
    """Return the tail of the message log AND of its retained generation.

    v2.2.62. Rotation renames the live log to ``<name>.1`` and starts a
    fresh one, so a reader that opens ONLY the live file sees NOTHING for
    the messages written just before the rotation -- and the window it
    just lost can be a full 64 MB of traffic.

    That hole was invisible until now, because the rotation deleted the
    previous generation outright: there was nothing to read. v2.2.62
    bounds the retained generation instead of deleting it, which makes
    the retained generation USEFUL -- and makes reading it necessary. A
    reader that ignores it is exactly the "half-written state" bug the
    dashboard had: it sees an empty conversation and reports "no
    activity" for a job that is running fine.

    Order is oldest first: the retained generation is strictly older than
    the live file (rotation renames the live file onto it).
    """
    p = Path(log_path)
    prev = p.with_name(p.name + ".1")
    lines: list[str] = []
    if prev.exists():
        lines.extend(_read_tail_lines(prev, max_lines=max_lines,
                                     max_bytes=max_bytes))
    lines.extend(_read_tail_lines(p, max_lines=max_lines,
                                  max_bytes=max_bytes))
    return lines


@dataclass
class Barrier:
    """A pending set of replies the CEO is waiting on.

    The harness records one Barrier per (task_id, barrier_id). When a
    reply arrives whose `in_reply_to` matches an expected sender, the
    reply is added. Once all expected senders have replied (or the
    timeout fires), the barrier is "complete" and a single wake-up
    event is emitted to the CEO with all replies attached.
    """
    barrier_id: str
    task_id: str                    # parent task this barrier belongs to
    expected: set[str] = field(default_factory=lambda: set())  # sender roles
    received: list[Message] = field(default_factory=list)
    created_at: float = 0.0
    timeout_s: float = 120.0
    completed: bool = False
    timed_out: bool = False
    by_sender: dict[str, Message] = field(default_factory=dict)

    def is_complete(self) -> bool:
        return self.completed

    def add_reply(self, msg: Message) -> bool:
        """Record a reply. Returns True if this was the last expected reply."""
        if self.completed:
            return False
        if msg.from_role in self.expected and msg.from_role not in self.by_sender:
            self.by_sender[msg.from_role] = msg
            self.received.append(msg)
            if self.by_sender.keys() >= self.expected:
                self.completed = True
                return True
        return False

    def summary(self) -> dict[str, Any]:
        return {
            "barrier_id": self.barrier_id,
            "task_id": self.task_id,
            "expected": sorted(self.expected),
            "received_from": sorted(self.by_sender.keys()),
            "missing": sorted(self.expected - self.by_sender.keys()),
            "completed": self.completed,
            "timed_out": self.timed_out,
        }


# Counters that are STATISTICS, not interventions.
#
# They describe normal work -- how many deterministic checks we ran, how
# many drafts were replaced -- rather than a place where the model needed
# the kernel to step in. Counting them against the quality budget would
# make the budget meaningless.
STATISTIC_COUNTERS = frozenset({
    "deterministic_qc_check",   # how many checks we ran
    "draft_replaced",           # a candidate took the pinned deliverable path
    "draft_rejected",           # a candidate was parked in a sidecar
    # The role did its job and the kernel ended the turn for it. That is
    # the DESIGNED flow, not a rescue: it says the prompt could be
    # clearer, not that the deliverable is at risk.
    "role_turn_end_on_send",
    "ceo_fanout_turn_end",      # the CEO's fan-out completed normally
    # v2.2.125: the worker replaced its deliverable. The kernel watched
    # the file, noticed it was changing, and counted it -- the same
    # shape as "draft_replaced": the model wrote again and the kernel
    # handled it. It is a measure of the work, not a rescue.
    "deliverable_replaced",
    # v2.2.45: the deliverable contract noticing something, rather than
    # the model needing a rescue.
    #
    # A stale pin means the CONTEXT was stale -- the kernel was holding a
    # subtask id from another task. The model did nothing wrong, and
    # charging it for the kernel's bookkeeping would make the quality
    # budget a measure of the kernel's housekeeping.
    "stale_subtask_pin_refused",
    # A pin that named a ruled subtask means the worker wrote to a file
    # the QC had already ruled. That IS a model behaviour -- and it is
    # ALREADY counted, as "duplicate_write_blocked", which is the same
    # behaviour seen from the contract's side. Counting both charged one
    # behaviour twice: the live PawPal job hit 20 interventions (budget
    # 16) instead of 15, was parked for a human, and its deliverable
    # then scored 1.000 on every rubric dimension. One behaviour, one
    # counter.
    "terminal_subtask_pin_refused",
    # v2.2.46: the kernel refusing an assignment to a role that has no
    # agent. The model picked a role the company does not staff -- a
    # mistake the PROMPT used to cause, because the roster it was
    # given came from the role-card catalog while the company staffed
    # a different list. The refusal names the legal roles so the model
    # can fix it in the same turn.
    #
    # This is a statistic, not an intervention: the deliverable was
    # never at risk, the kernel simply refused work that could not
    # have started. Charging it against the quality budget would make
    # the budget a measure of the prompt's accuracy.
    "assignment_refused",
    # v2.2.54: the gate's OWN bookkeeping. The model did nothing wrong
    # here -- the kernel is recording that IT refused a delivery. Counting
    # the gate as an intervention meant the gate measured its own reaction:
    # every refusal added to the very total the refusal was reading, and one
    # parked job ended up with 660 "interventions" of which 568 were the
    # gate counting itself.
    "crutch_budget_exceeded",
    "delivery_blocked_by_budget",
    # v2.2.68: the deliverable's files did not hang together (the page
    # used one class vocabulary and the stylesheet another). The kernel
    # refused the hand-off and named the mismatches; the worker fixes
    # them and writes the file again. That is the SAME shape as the
    # incomplete-set refusal: a statistic, not a rescue. The job was
    # never at risk -- the kernel caught it before the reviewer did.
    "deliverable_inconsistent",
    # v2.2.129: the hand-over was REFUSED because the file on disk was
    # still the version the QC REJECTED. The kernel compared the
    # content hash, caught it, and told the worker to redo the work
    # instead of shipping the rejected bytes.
    #
    # This is the SAME shape as "deliverable_inconsistent": a statistic,
    # not a rescue. The job was never at risk -- the kernel caught it
    # BEFORE the reviewer, and the reviewer is the one who used to see
    # the same file twice. Counting it as an intervention would make
    # the quality budget a measure of the kernel's own gate, which is
    # exactly the mistake v2.2.54 fixed.
    "revision_handoff_refused",
    # v2.2.389: the WRITE was refused because the content says the same
    # thing as the bytes already on disk -- and those bytes are the ones
    # the QC REJECTED. It is a STATISTIC, and it is the same shape as
    # "revision_handoff_refused": the kernel caught it at the WRITE,
    # before the reviewer could rule on the same bytes, so the job was
    # never at risk.
    "no_op_write_refused",
    # v2.2.286: the refusal was the PROVIDER's, not the worker's. The
    # provider refused the turn, so the worker never got the chance to
    # rewrite the file.
    #
    # This is a statistic for the same reason "revision_handoff_refused"
    # is one -- the kernel caught it before the reviewer did -- and for
    # one more: it is ALREADY counted by "revision_handoff_refused",
    # which is incremented beside it. Counting it against the quality
    # budget as well would charge the job twice for one refusal, and
    # charge it for the PROVIDER's rate limit.
    "revision_handoff_refused_by_provider",
    # v2.2.133: the kernel told the worker, inside its own turn, that
    # the piece was not done -- the model had answered with prose
    # instead of writing the file. The kernel caught it BEFORE the
    # piece could be stranded, so the job was never at risk: this is
    # the same shape as "revision_handoff_refused".
    "piece_correction_given",
    # v2.2.133: the kernel re-dispatched a piece the worker kept
    # leaving unfinished. It re-asked the worker -- the kernel doing
    # its job, not the job being at risk.
    "piece_redispatched",
    # v2.2.246: the kernel told the worker, inside its own turn, that
    # the file it owns was still not on disk. The model had spent the
    # turn running scripts and printing their output instead of writing
    # the file. The kernel caught it BEFORE the reviewer, so the job was
    # never at risk: the same shape as "piece_correction_given".
    "piece_file_missing",
    # v2.2.247: the kernel refused a script, because a script cannot
    # produce the file the piece owes. The model had already been told
    # the file was not there and chose to look at the project instead.
    "explore_instead_of_write",
})


# Counters that mean THE DELIVERABLE is at risk.
#
# v2.2.54. The quality budget used to count every counter that was not a
# statistic, so it counted the kernel's HOUSEKEEPING: a CEO that re-delegated
# 31 times, a worker that re-wrote a file it had already written, a model
# that tried to drag a task backwards down the phase ladder.
#
# The measurement said that number does not predict the deliverable. Over the
# 20-brief live eval the Pearson correlation between a job's intervention
# count and its rubric score was +0.06; the six jobs OVER the budget
# averaged 1.000, and the ONE job that failed (0.800) was UNDER it. So the
# budget was parking good work and missing the bad one -- which is exactly
# backwards, and it re-opened the manual last mile the product was supposed
# to close.
#
# So the budget now counts the events where the kernel could NOT put the job
# right on its own. Those are the ones a human should look at before the job
# ships. Everything else stays in the breakdown, where it is still a good
# measure of prompt friction -- it just no longer decides whether a job
# ships unattended.
#
# The rule for membership: the kernel tried, and the job was still in
# trouble. A rescue the kernel COMPLETED (it kept the better draft, it
# re-asked the worker, it refused a duplicate write) is the kernel doing its
# job, and charging it to the deliverable's risk is how a good job ends up
# parked for a human who has nothing to look at.
DELIVERABLE_RISK_COUNTERS = frozenset({
    # The QC rejected the same subtask again and again and the kernel
    # escalated: the artifact is not converging.
    "revision_cap_escalation",
    # The stall watchdog gave up: no progress, no deliverable.
    "stall_recovery_gave_up",
    # v2.2.133: a piece was FAILED because the worker never produced
    # the deliverable. The kernel tried (it corrected the model and it
    # re-dispatched the piece) and the job was STILL in trouble: this
    # is exactly the shape the risk counter is for.
    "piece_failed_no_work",
    # v2.2.345: a piece was left RUNNING by a turn that ended without
    # handing the deliverable over, so the kernel failed it so the COO can
    # re-plan it. It is the same shape as "piece_failed_no_work" -- the
    # kernel stopped a stall and the job's plan changed -- so it is an
    # INTERVENTION, and an intervention is registered here rather than
    # invented at the call site.
    "piece_failed_no_handover",
    # v2.2.146: a piece was FAILED because the deliverable is a SET and
    # the kernel asked for the missing files too many times without
    # getting them. The kernel tried (it named the missing file, by
    # path, over and over) and the job was STILL in trouble: the same
    # shape as "piece_failed_no_work", and the same shape of risk.
    "piece_failed_set_incomplete",
    # The kernel took over on this job again and again and the job was
    # STILL not right -- so it hit the takeover cap and the kernel
    # stopped taking over. It ran out of rescues. That is exactly the
    # shape of a deliverable-risk event: the same shape as
    # "stall_recovery_gave_up" (the watchdog gave up: no progress, no
    # deliverable) and "piece_failed_no_work" (the piece was failed
    # because the worker never produced the deliverable).
    "force_progress_cap_reached",
    # The model reported a deliverable path that did not exist, so the
    # artifact may not be where the kernel thinks it is.
    "deliverable_path_corrected",
    # The provider cut the response off mid-write (v2.2.52): the file on
    # disk can be a fragment of the document.
    "model_response_truncated",
    # v2.2.361: the answer did not fit the room, so the kernel gave the
    # room back by giving up the TEACHING -- the reasoning first, then
    # the teaching in the tool schema, then the teaching in the prompt.
    "room_given_back_for_the_reasoning",
    "room_given_back_for_the_tool_teaching",
    "room_given_back_for_the_prompt_teaching",
    # The turn used its whole model-time budget: the work may be
    # unfinished, and the kernel has already told the owner.
    "model_time_budget_exhausted",
    # v2.2.141: the provider REFUSED the credential (401/403, out of
    # quota, out of credit). The kernel stopped calling it instead of
    # retrying, so nothing was produced -- and only a human can fix
    # the key. Same shape as "stall_recovery_gave_up": no progress, no
    # deliverable, and the kernel has already told the owner.
    "provider_dead_key",
    # v2.2.145: the provider's ACCOUNT is out of quota for now. The
    # same shape as "provider_dead_key" -- the provider refused, the
    # kernel stopped calling it, and the owner has been told -- but
    # this one is a WINDOW: the key comes back on its own and the job
    # is parked behind it. It is a statistic (an outage, not a rescue)
    # and it is a deliverable risk (the job is in trouble until the
    # provider answers again).
    "provider_periodic_limit",
    # v2.2.154: the provider does not SERVE one of the models in the
    # chain ("unknown model"). The kernel skipped that link and carried
    # on with the next one, so the job was NOT lost -- but a chain with
    # a dead link is a chain with one fewer chance, and the operator has
    # been told to fix the chain. It is a statistic (an outage, not a
    # rescue): the deliverable is still at risk only if every other link
    # fails too.
    "provider_dead_model_link",
})


# v2.2.59: how many times the kernel may ask a worker to finish an
# incomplete deliverable set. Every ask starts a turn, so this has to
# be bounded: a worker that cannot write the missing files must not
# spin forever.
MAX_SET_ASKS = 5

# v2.2.63: how many guidance messages an orchestrator may send to ONE
# worker about ONE subtask.
#
# The live failure this fixes: on the Tico Coffee landing page the COO
# sent the Engineer TWENTY messages about the same subtask ("CORRECTION
# TO MY EARLIER INSTRUCTIONS", "PRIORITY CORRECTION", "URGENT --
# BUDGET DISCIPLINE", ...) inside one turn. It kept finding new things
# to correct in its own previous messages -- it had quoted the
# subscription price wrongly (EUR 21) and then corrected itself to EUR
# 15 and then to EUR 13. The Engineer was interrupted on every
# iteration, the job never shipped, and the 40-minute eval timed out
# with the job still in "working:delivered".
#
# A healthy flow sends ONE brief and, after a QC rejection, ONE
# revision instruction. Three leaves room for a correction and a
# re-send without letting a turn become a conversation with itself.
MAX_WORKER_GUIDANCE = 3


class CrutchCounters(dict):
    """The kernel's intervention counters, with per-job attribution.

    v2.2.35. A counter that is never read is a log line, not a control.
    These now feed a per-job QUALITY BUDGET: a job that needed too many
    kernel interventions is not allowed to ship unattended, because every
    intervention is a place where the model did not do the thing the
    kernel had to do for it.

    Attribution works by **scope**, not by editing the ~20 increment
    sites: the kernel sets the current task around a tool dispatch and
    every counter that moves inside that scope is charged to that task.

    The scope is a ``ContextVar``, not a plain attribute, because two
    agents run concurrently. Each asyncio task carries its own context,
    so agent A's counters can never be charged to agent B's job.

    A bulk mode suspends attribution, which matters when state is
    restored: replaying a saved counter total is not an intervention.
    """

    _scope: ContextVar = ContextVar("agentkernel_crutch_scope", default=None)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # task_id -> {counter name: count}
        self.per_task: dict[str, dict[str, int]] = {}

    # -- scope -----------------------------------------------------------

    @contextlib.contextmanager
    def scope(self, task_id: str | None):
        """Charge every counter that moves inside this block to ``task_id``."""
        token = CrutchCounters._scope.set(task_id or None)
        try:
            yield self
        finally:
            CrutchCounters._scope.reset(token)

    @contextlib.contextmanager
    def bulk(self):
        """Suspend attribution (used while restoring persisted state)."""
        token = CrutchCounters._scope.set(None)
        try:
            yield self
        finally:
            CrutchCounters._scope.reset(token)

    # -- recording -------------------------------------------------------

    def __setitem__(self, key: str, value: Any) -> None:
        old = self.get(key, 0)
        super().__setitem__(key, value)
        task_id = CrutchCounters._scope.get()
        if not task_id:
            return
        try:
            delta = int(value) - int(old)
        except (TypeError, ValueError):
            return
        if delta <= 0:
            return
        bucket = self.per_task.setdefault(task_id, {})
        bucket[key] = bucket.get(key, 0) + delta

    def record(self, name: str, task_id: str | None = None,
               amount: int = 1) -> int:
        """Increment a counter, attributing it to ``task_id``.

        Use this from code that runs OUTSIDE an agent turn (the bus's
        watchdogs), where there is no scope to rely on.
        """
        if task_id:
            with self.scope(task_id):
                self[name] = self.get(name, 0) + amount
        else:
            self[name] = self.get(name, 0) + amount
        return int(self.get(name, 0))

    # -- reading ---------------------------------------------------------

    def total_for(self, task_id: str) -> int:
        """How many kernel interventions this job needed.

        Pure STATISTICS are excluded: they describe normal work (how
        many checks we ran) rather than a place where the model needed
        the kernel to step in. Counting them would make the budget
        meaningless.

        This is the DIAGNOSTIC total -- how much friction the kernel had
        with this job. It is not what the quality budget reads: the budget
        reads :meth:`deliverable_risk_for`, because the intervention count
        does not predict the deliverable (see ``DELIVERABLE_RISK_COUNTERS``).
        """
        bucket = self.per_task.get(task_id, {})
        return int(sum(count for name, count in bucket.items()
                       if name not in STATISTIC_COUNTERS))

    def deliverable_risk_for(self, task_id: str) -> int:
        """How many times the kernel could NOT put this job right.

        This is the number the quality budget is about. Every counter in
        it means the same thing: the kernel tried to rescue the deliverable
        and the job was still in trouble, so a human should look before it
        ships.
        """
        bucket = self.per_task.get(task_id, {})
        return int(sum(count for name, count in bucket.items()
                       if name in DELIVERABLE_RISK_COUNTERS))

    def by_name(self, task_id: str) -> dict[str, int]:
        """The breakdown of interventions for this job."""
        return dict(self.per_task.get(task_id, {}))

    def task_ids(self) -> list[str]:
        return sorted(self.per_task.keys())


class _NoTaskLookup:
    """The task store that is not there.

    v2.2.115. The bus can serve a company before its store is wired in,
    and the deciding place reads the parent job's own brief through the
    store. Without one there is nothing to read, and a missing store is
    not a crash.
    """

    def get(self, *_args: Any, **_kwargs: Any) -> Any:
        return None


class _DeliverableContext:
    """The little context the ONE deciding place needs.

    v2.2.115. ``tools._deliverable_consistency`` reads three things off
    its context: the company the deliverable's files live in, the task
    store (the parent job's own brief can carry the file contract) and
    the job the deliverable belongs to. This is that context, and
    nothing else -- so the bus asks the SAME question, through the SAME
    place, as the hand-off gate.
    """

    def __init__(self, company_id: str, tasks: Any = None,
                 task_id: str = "") -> None:
        self.company_id = str(company_id or "")
        self.tasks = tasks if tasks is not None else _NoTaskLookup()
        self.current_task_id = str(task_id or "")


def _start_a_new_attempt(bus: Any, task_id: str) -> None:
    """The re-plan counters of a revived job start again.

    v2.2.299. A REVIVE IS A NEW ATTEMPT.

    The re-plan counter (v2.2.290) is DURABLE, and it must be: a cap
    that resets on a restart is not a cap. But a durable cap that
    survives a REVIVE is a cap that has already been spent.

    Live proof -- the customer's LumiGreet job (8d350c8a), measured on
    the deployed build: the kernel asked the COO to re-plan three times
    ("ask 1 of 3", "ask 2 of 3", "ask 3 of 3"), the cap ended in a STATE
    and the job FAILED -- and the count went to four, one past the cap.
    The customer then pressed RESUME, the job came back to life, and
    the gate that asks the COO found the count at four: past the cap, so
    it asked NOTHING and failed NOTHING. The job was alive and mute at
    the same time.

    The counter belongs to the ATTEMPT, not to the job's id for ever.

    It is a module-level function and it CANNOT RAISE: the resume is
    the customer's way of saying "carry on", and a resume that raises
    because a counter is missing would lose the customer's work -- which
    is the class of bug this project keeps meeting.
    """
    asked = getattr(bus, "_replan_asked", None)
    # v2.2.388. The GIVE-UP belongs to the attempt too, so it is cleared
    # with the count -- and it is cleared even when the job has no count
    # at all, because a marker that outlives the attempt it belongs to
    # is a job the customer can never try again.
    gave_up = getattr(bus, "_replan_give_up", None)
    if isinstance(gave_up, dict):
        gave_up.pop(task_id, None)
    if not isinstance(asked, dict) or task_id not in asked:
        if isinstance(gave_up, dict):
            try:
                bus._save_state()
            except Exception:  # noqa: BLE001
                log.exception("could not save the new attempt of %s",
                              task_id[:8])
        return
    asked[task_id] = 0
    at = getattr(bus, "_replan_asked_at", None)
    if isinstance(at, dict):
        at[task_id] = 0.0
    try:
        bus._save_state()
    except Exception:  # noqa: BLE001
        log.exception("could not save the new attempt of %s", task_id[:8])
        return
    log.info("the resume of %s starts a new attempt: the re-plan asks are "
             "counted from zero again", task_id[:8])


class MessageBus:
    def _hash_reader(self, task_id: str = "") -> Any:
        """The reader that answers "are these the same bytes?".

        v2.2.237. ONE reader, ``tools._file_content_hash``, so the hash the
        reviewer recorded and the hash the notes are compared against are
        the same kind of hash of the same file.
        """
        company_id = str(getattr(self, "_company_id", "") or "")
        tid = str(task_id or "")

        def _reader(rel_path: str) -> str:
            if not company_id or not rel_path:
                return ""
            try:
                from .tools import _file_content_hash
                return _file_content_hash(company_id, tid, str(rel_path))
            except Exception:  # noqa: BLE001
                return ""

        return _reader

    def _current_file_hash(self, task_id: str, sub: Any) -> str:
        """The hash of the file a piece owns, right now."""
        path = ""
        try:
            spec = getattr(sub, "spec", None) or {}
            path = str(getattr(sub, "deliverable_path", "") or "") or str(
                spec.get("output_path") or "")
        except Exception:  # noqa: BLE001
            path = ""
        if not path:
            return ""
        try:
            return str(self._hash_reader(task_id)(path) or "")
        except Exception:  # noqa: BLE001
            return ""

    def _dead_branch_revisions(self, task_id: str, parent_subs: list[dict],
                               company_id: str = "") -> dict[str, str]:
        """The failed revisions of this job that are DEAD BRANCHES.

        v2.2.103. THE LIVE DEFECT: the Tico Coffee job (``fd52ea79``).

        The auto-deliver watchdog skipped that job every 15 seconds,
        for ever, with::

            auto-deliver: task fd52ea79 has FAILED subtask; skipping

        The FAILED subtask was ``e94f366c`` -- the revision the
        customer asked for. It FAILED, it was rolled back, and it is a
        DEAD BRANCH: the change did not go through, the delivered
        version stands, and nobody is working on that piece any more.
        It is exactly like a SUPERSEDED piece -- not work in flight,
        and not work that has to be on disk -- so it must not block the
        job for ever.

        A failed piece is a dead branch when ALL THREE hold:

          * its spec has a ``change_request`` -- it is a revision the
            kernel created for the customer, not the job's own work;
          * the change request behind it is CLOSED (not open, not
            working): the customer was told the change did not go
            through;
          * it is not the piece a LIVE revision is writing RIGHT NOW.
            A live revision (a running/in_qc change-request piece) is
            judged by the gate's own rules -- the job waits for it.

        And it is NOT a dead branch when:

          * the failed piece has NO change request behind it. That is
            the job's own work failing, and the job must not ship on
            top of it;
          * the request behind it is still open or working. The change
            is still expected, and the job cannot ship without it.

        Returns the dead branches as ``{subtask_id: change_request_id}``.
        """
        from . import changes as change_contract
        from .task import SubtaskState

        cid = str(company_id or getattr(self, "_company_id", "") or "")
        if not cid:
            return {}
        # The cheap pass first: a job with no failed piece cannot have a
        # dead branch, and the watchdog asks this for EVERY task it
        # looks at.
        candidates = [s for s in parent_subs
                      if str(s.get("state") or "") == SubtaskState.FAILED.value
                      and str((s.get("spec") or {}).get("change_request")
                              or "")]
        if not candidates:
            return {}
        try:
            requests = change_contract.store_for(cid).all(task_id)
        except Exception:  # noqa: BLE001
            return {}
        by_subtask = {cr.subtask_id: cr for cr in requests if cr.subtask_id}
        try:
            live = change_contract.live_revision_ids(
                cid, task_id, getattr(self, "_task_store", None))
        except Exception:  # noqa: BLE001
            live = set()
        dead: dict[str, str] = {}
        for s in candidates:
            sub_id = str(s.get("id") or "")
            cr = by_subtask.get(sub_id)
            if cr is None:
                continue
            if cr.status in (change_contract.STATUS_OPEN,
                             change_contract.STATUS_WORKING):
                continue
            if sub_id in live:
                continue
            dead[sub_id] = cr.id
        return dead

    async def _auto_deliver_watchdog(self) -> None:
        """Background watchdog: every 15s, check all tasks owned
        by this bus. For any task where:
        - state != DELIVERED
        - all final subtasks have deliverable_path files on disk
        - all final subtasks have last_verdict=pass OR no QC response yet
        - task is older than 60s (give the model a chance first)
        Then auto-deliver the task. Counter: auto_delivered_slow_ceo.

        This is a kernel crutch for slow CEOs that produce the
        deliverable but never call update_task(delivered)."""
        import os
        import json
        import asyncio
        import logging
        from .task import TaskState, SubtaskState
        log = logging.getLogger("agentkernel")
        agc = os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane")

        def _resolve_company_paths(cid: str) -> tuple[Path, Path, Path] | None:
            """v2.1.4: probe every plausible data layout for the
            legacy runtime's task/subtask/workspace files. The
            auto-deliver watchdog historically hard-coded one layout,
            which silently no-oped on hosts that nest a `companies/`
            layer the runtime wasn't aware of. Returns (tasks,
            subtasks, workspace) or None if neither layout has any
            data. Mirrors the same path resolution used by
            thread_dispatch._resolve_legacy_file.
            """
            if not cid:
                return None
            candidates = [
                # layout 1: $AGENT_CORP_DATA/companies/{id}
                f"{agc}/companies/{cid}",
                # layout 2: $AGENT_CORP_DATA/companies/companies/{id}
                f"{agc}/companies/companies/{cid}",
                # layout 3: $AGENT_CORP_DATA/{id}
                f"{agc}/{cid}",
            ]
            for base in candidates:
                tp = Path(base) / "tasks.json"
                sp = Path(base) / "subtasks.json"
                wp = Path(base) / "workspace"
                if tp.exists() and sp.exists():
                    log.info("auto-deliver: resolved paths under %s", base)
                    return tp, sp, wp
            return None

        while True:
            try:
                await asyncio.sleep(15)
            except Exception:
                return
            try:
                cid = self._company_id or ""
                resolved = _resolve_company_paths(cid)
                if resolved is None:
                    log.info(
                        "auto-deliver watchdog tick: company_id=%s no tasks/subtasks.json "
                        "found under any candidate under %s",
                        cid, agc,
                    )
                    continue
                tasks_path, subtasks_path, workspace = resolved
                log.info("auto-deliver watchdog tick: tasks_path=%s exists=%s company_id=%s",
                         tasks_path, tasks_path.exists(), self._company_id)
                if not tasks_path.exists() or not subtasks_path.exists():
                    continue
                tasks = json.loads(tasks_path.read_text()).get("tasks", [])
                subs_list = json.loads(subtasks_path.read_text()).get("subtasks", [])
                subs_by_id = {s["id"]: s for s in subs_list}
                # Group subtasks by parent_id
                subs_by_parent: dict[str, list[dict]] = {}
                for s in subs_list:
                    subs_by_parent.setdefault(s.get("parent_id", ""), []).append(s)
                # `workspace` was resolved earlier from the same
                # layout probe as tasks_path/subtasks_path.
                now = asyncio.get_event_loop().time() if hasattr(asyncio, "get_event_loop") else 0

                for t in tasks:
                    # v2.2.40: consult the SINGLE WRITER for the state.
                    #
                    # The guard used to read the state from the raw JSON
                    # snapshot this loop had just read from disk, while
                    # the transition itself used the TaskStore object.
                    # Those two can disagree: the store is the
                    # authoritative in-memory copy, and the disk snapshot
                    # can be stale.
                    #
                    # The symptom was large. A task the operator had
                    # RETIRED was still "in_progress" in the snapshot, so
                    # the watchdog tried to auto-deliver it every 15
                    # seconds, Task.transition refused each time, and
                    # every refusal appended a REJECTED history entry
                    # and rewrote tasks.json. The live company had
                    # accumulated 958 of them -- 87% of ALL the refused
                    # transitions in the task history -- for jobs that
                    # were never going to ship.
                    store = getattr(self, "_task_store", None)
                    task_obj = store.get(t["id"]) if store is not None else None
                    state = (task_obj.state.value if task_obj is not None
                             else str(t.get("state") or ""))
                    # v2.2.31: only a task that is still OPEN can be
                    # shipped. The watchdog skipped DELIVERED but not
                    # DECLINED / RETIRED / FAILED, so a task the OWNER
                    # had retired was auto-delivered behind the
                    # operator's back.
                    #
                    # v2.2.41: a task PARKED for a human is not ours to
                    # ship either. It is waiting for a decision, and
                    # the decision is the operator's -- the whole point
                    # of parking it was to stop it shipping unattended.
                    # v2.2.244. AWAITING_USER_APPROVAL IS NOT A HOLD.
                    #
                    # The state used to mean "a person must decide", and
                    # the watchdog skipped the job while it sat there --
                    # so a job could never ship unattended. Zero human in
                    # the loop: the decision is the CEO's, and a complete
                    # and working project is the goal. A job in this
                    # state is judged like any other: if its deliverable
                    # is ready, it ships.
                    if state in (
                        TaskState.DELIVERED.value,
                        TaskState.DECLINED.value,
                        TaskState.RETIRED.value,
                        TaskState.FAILED.value,
                        # v2.2.145: a job PARKED on the provider's plan
                        # limit is not ours to ship either. It is waiting
                        # for the provider's window to reset, and the
                        # kernel resumes it by itself. Shipping it now
                        # would deliver whatever happened to be in the
                        # folder -- which is exactly the premature
                        # delivery the rule above exists to prevent.
                        TaskState.PARKED.value,
                    ):
                        continue
                    # v2.2.127: A JOB THAT HAS NOT BEEN PLANNED CANNOT
                    # BE SHIPPED BY THE WATCHDOG.
                    #
                    # Live proof: the Marigold Press spring cover. The CEO
                    # fanned out for a quote and its turn ended before
                    # the plan was submitted. The Sales agent -- asked for
                    # a scope verdict, and holding the company's image
                    # capability -- rendered the cover instead of
                    # answering, so the render landed in the job folder.
                    #
                    # And then the watchdog shipped it: for a job with NO
                    # subtasks it falls back to "are there files in the
                    # job folder?", and the file was there. No plan, no
                    # QC, no reviewer: the customer received a file that
                    # nobody had looked at. The rule that was already
                    # there ("do not ship while QC has not ruled") only
                    # applied to jobs WITH subtasks, so a job that never
                    # got a plan sailed past it.
                    #
                    # A file in the job folder is not a deliverable until
                    # the job has been planned. The ladder says when the
                    # work starts: COO_ASSIGNED, where the plan is
                    # submitted. Before that, what is in the folder is
                    # somebody's work in progress.
                    if state in (
                        TaskState.SUBMITTED.value,
                        TaskState.QUOTING.value,
                        TaskState.QUOTED.value,
                        TaskState.SALES_REVIEW.value,
                    ):
                        log.info(
                            "auto-deliver: task %s is still %s -- the plan "
                            "has not been submitted, so nothing in the job "
                            "folder is a deliverable yet; skipping",
                            t["id"][:8], state)
                        continue
                    # v2.2.57: reconcile the plan BEFORE reading the
                    # pieces.
                    #
                    # The delivery gate used to read EVERY piece ever
                    # created for this task. A plan the COO has already
                    # replaced leaves its pieces behind -- ``ready``
                    # (nobody will dispatch them, the plan is locked)
                    # and ``failed`` (they block the gate forever). So
                    # the job could neither ship nor fail, and the
                    # watchdog logged "has FAILED subtask; skipping"
                    # every 15 seconds, forever.
                    #
                    # The plan that is LOCKED is the plan that is
                    # enforced. The pieces it dropped, and that cannot
                    # move on their own, are superseded here -- which
                    # also cleans up the residue a job picked up before
                    # this rule existed, without needing a re-plan.
                    store = getattr(self, "_task_store", None)
                    if store is not None:
                        try:
                            from . import plan_reconcile as plan_reconcile
                            plan_reconcile.reconcile(
                                store, t["id"], self._existing_plans.get(t["id"]),
                                company_id=self._company_id_for(t["id"])
                                or getattr(self, "_company_id", "") or "")
                        except Exception:  # noqa: BLE001
                            log.exception(
                                "auto-deliver: plan reconciliation failed for %s",
                                t["id"][:8])
                        # v2.2.171. A piece must not wait for a piece that
                        # no longer exists, and a piece whose dependencies
                        # are all satisfied must RUN.
                        #
                        # The reconcile is what creates the corpse: it
                        # supersedes the pieces the current plan dropped.
                        # The repair is what makes the graph honest again,
                        # and the release is what makes the job move.
                        # Live proof: the Tico Coffee brew calculator (job
                        # 42a21ee4) sat in qc_review until the evaluation
                        # timed out, because its Integrator -- the last
                        # owner of index.html -- waited for a piece that
                        # had been superseded and could never pass.
                        try:
                            from . import plan_reconcile as plan_reconcile
                            plan_reconcile.repair_dead_edges(
                                store, t["id"], self._existing_plans.get(t["id"]))
                        except Exception:  # noqa: BLE001
                            log.exception(
                                "auto-deliver: the edge repair failed for %s",
                                t["id"][:8])
                        try:
                            from . import tools as _tools
                            cid = (self._company_id_for(t["id"])
                                   or getattr(self, "_company_id", "") or "")
                            await _tools._release_ready_dependents(
                                _tools._DispatchCtx(store, self, cid), t["id"])
                        except Exception:  # noqa: BLE001
                            log.exception(
                                "auto-deliver: the release sweep failed for %s",
                                t["id"][:8])
                    parent_subs = subs_by_parent.get(t["id"], [])
                    # v2.2.40: the subtask guards below read subtask
                    # state, so they must read it from the single writer
                    # too. A subtask the QC just passed lives in the
                    # store before the disk snapshot catches up, and a
                    # stale "in_qc" makes the watchdog skip a job that
                    # is ready to ship.
                    if store is not None:
                        try:
                            live_subs = store.all_subtasks(t["id"])
                        except Exception:
                            live_subs = []
                        if live_subs:
                            # v2.2.338. THE RECORD CARRIES THE FACTS.
                            #
                            # The record used to be built here, field by
                            # field, and it carried FIVE of them: id,
                            # state, deliverable_path, spec and title. The
                            # reader that answers "is this piece's
                            # rejection still owed" needs FOUR more --
                            # the notes (where the refusal cap is
                            # recorded), the verdict, the reviewer's
                            # notes and the hash of the bytes they
                            # judged -- so the gate could not see that an
                            # EXHAUSTED piece was exhausted, and the job
                            # was blocked by a debt that did not exist.
                            #
                            # Live proof -- the customer's LumiGreet job
                            # (44c4247c), measured on the deployed
                            # v2.2.337 build, 2026-11-23: piece 5db1921d
                            # (README.md) reads "still owed: True" through
                            # this dict and "still owed: False" through the
                            # piece itself. The record is built in ONE
                            # place now -- ``paths.piece_record`` -- and it
                            # carries every fact the readers read.
                            parent_subs = [piece_record(s) for s in live_subs]
                    # v2.2.57: a SUPERSEDED piece is not a piece of the
                    # job.
                    #
                    # It was replaced by a revision, so it is neither
                    # work in flight nor work that has to be on disk.
                    # The file check below read it as a piece with no
                    # deliverable -- "no path: the Designer piece" --
                    # and refused the job. So a job whose earlier
                    # attempt was replaced could never ship, even after
                    # the plan was reconciled.
                    #
                    # This is the same rule the delivery helpers
                    # (``_delivery_is_allowed``, ``all_finals_passed``)
                    # already follow: a superseded piece is excluded.
                    parent_subs = [
                        s for s in parent_subs
                        if str(s.get("state") or "") != SubtaskState.SUPERSEDED.value
                    ]
                    # v2.2.103: a DEAD BRANCH does not block the job.
                    #
                    # A failed revision whose change request is CLOSED is
                    # not work in flight: the change did not go through,
                    # the delivered version stands, and the piece is
                    # finished with. It is excluded here exactly like a
                    # SUPERSEDED piece above.
                    #
                    # The live Tico Coffee job (``fd52ea79``) is why
                    # this matters: its failed revision ``e94f366c``
                    # made the watchdog log "has FAILED subtask;
                    # skipping" every 15 seconds, for ever, and the
                    # customer could not ask for the change they wanted
                    # because the job could neither ship nor fail.
                    dead_branches = self._dead_branch_revisions(
                        t["id"], parent_subs,
                        company_id=getattr(self, "_company_id", "") or "")
                    if dead_branches:
                        for _sub_id, _cr_id in dead_branches.items():
                            log.info("auto-deliver: task %s has a dead-branch "
                                     "failed revision; ignoring it",
                                     t["id"][:8])
                        parent_subs = [
                            s for s in parent_subs
                            if str(s.get("id") or "") not in dead_branches
                        ]
                    # v2.2.363. THE OWED FILES. ASKED ONCE.
                    #
                    # The brief's file contract, read by the ONE reader
                    # (``tools.missing_deliverable_files``, which asks
                    # ``brief.contract_for``). The answer is needed in
                    # two places -- the no-pieces fallback below, and
                    # the contract gate further down -- so it is asked
                    # once and used twice, and the two can never
                    # disagree about what the job owes.
                    try:
                        from .tools import missing_deliverable_files
                        contract_missing = missing_deliverable_files(
                            self._company_id or "", t["id"],
                            t.get("spec") or {})
                    except Exception:  # noqa: BLE001
                        contract_missing = []
                    # v2.1.4: tolerate tasks that have NO subtasks
                    # yet (e.g. Sales Yellow verdict + COO produced a
                    # final output as the parent task itself, not as a
                    # subtask). Fall back to scanning the workspace
                    # jobs/<task_id>/ directory.
                    workspace_files_for_task: list[str] = []
                    if not parent_subs:
                        jobs_dir = workspace / "jobs" / t["id"]
                        if jobs_dir.is_dir():
                            try:
                                # v2.2.277. THE KERNEL'S OWN FILES DO NOT
                                # MAKE A JOB FINISHED.
                                #
                                # The job folder holds the customer's
                                # deliverable AND the kernel's own
                                # bookkeeping: the conversation (v2.2.275),
                                # the manifest, the revisions folder. A
                                # watchdog that counts them thinks a job
                                # that shipped NOTHING is finished.
                                #
                                # Live proof -- the FINAL measurement's own
                                # Neuragreet job (7be25224), 2026-11-10, on
                                # the build that ships. At 15:12:09 the plan
                                # had NOT landed yet (the COO submitted it
                                # eight seconds later), so the job had no
                                # pieces and the fallback below counted the
                                # folder: one file -- ``conversation.jsonl``,
                                # the kernel's own transcript. The job was
                                # AUTO-DELIVERED at 385 s with an EMPTY
                                # package, and the pieces that were about
                                # to write the deliverable were dropped as
                                # events for a "terminal" task.
                                #
                                # The package already knows which names are
                                # the kernel's own (package.EXCLUDED_NAMES,
                                # v2.2.175 -- it is the SAME list that
                                # keeps the transcript out of the customer's
                                # archive). So the watchdog uses THAT reader
                                # and not a second one that disagrees with
                                # it.
                                workspace_files_for_task = [
                                    str(p) for p in jobs_dir.iterdir()
                                    if p.is_file()
                                    and p.name not in _KERNEL_OWN_FILE_NAMES
                                ]
                            except Exception:
                                workspace_files_for_task = []
                        # v2.2.363. THE JOB'S OWN FILES, NOT THE
                        # FOLDER'S FILES.
                        #
                        # The scan above sees the job folder's ROOT. A
                        # job whose files live in SUBFOLDERS --
                        # frontend/, server/, tests/ -- has no root file,
                        # so the gate used to say "this job shipped
                        # nothing" and skip it, and a job that had done
                        # every file it owed could never ship.
                        #
                        # The files the customer asked for are the files
                        # that count. So when the folder's root is
                        # empty, the gate asks the contract reader --
                        # the answer it already computed -- and if the
                        # job owes a set and the whole set is on disk,
                        # the job has its files.
                        #
                        # Live proof -- the customer's stock-dashboard
                        # job (5276f8e4) names six files in SUBFOLDERS
                        # (data/fetcher.py, server/main.py,
                        # frontend/index.html, frontend/styles.css,
                        # tests/test_fetcher.py, packaging/build.py),
                        # and the gate could not see a single one of
                        # them.
                        if not workspace_files_for_task:
                            owed: list[str] = []
                            try:
                                from .brief import contract_for as _contract_for
                                owed = list(
                                    (_contract_for(t.get("spec") or {}) or {})
                                    .get("required_files") or [])
                            except Exception:  # noqa: BLE001
                                owed = []
                            if owed and not contract_missing:
                                workspace_files_for_task = owed
                            elif owed:
                                # v2.2.364. THE GATE SAYS WHAT THE JOB OWES.
                                #
                                # The old line -- "no subtasks and no workspace
                                # files" -- was TRUE and useless: a job that
                                # owes six files and has none of them looks
                                # exactly like a job that owes nothing, and
                                # the operator's next question is always the
                                # same: "what does it owe?".
                                #
                                # Measured on the deployed v2.2.363 build,
                                # 2026-11-30: the live job ba9706e8 was
                                # skipped every 15 seconds with that line
                                # and nothing else. The gate knew the
                                # contract names six files and five of them
                                # are missing. It did not say so.
                                log.info(
                                    "auto-deliver: task %s (%s) owes %d file(s) "
                                    "and %d of them are missing (%s); skipping",
                                    t["id"][:8], t.get("title", "")[:30],
                                    len(owed), len(contract_missing),
                                    ", ".join(str(m) for m in contract_missing[:8]))
                                continue
                        if not workspace_files_for_task:
                            log.info(
                                "auto-deliver: task %s (%s) — no subtasks and no workspace files; skipping",
                                t["id"][:8], t.get("title", "")[:30],
                            )
                            continue
                        log.info(
                            "auto-deliver: task %s (%s) — no subtasks but %d workspace file(s) found",
                            t["id"][:8], t.get("title", "")[:30], len(workspace_files_for_task),
                        )
                    else:
                        log.info(
                            "auto-deliver: task %s (%s) state=%s subtasks=%d",
                            t["id"][:8], t.get("title", "")[:30],
                            t.get("state"), len(parent_subs),
                        )
                    # v2.2.184. THE CONTRACT IS CHECKED ON THE FILES
                    # THAT ARE ON DISK.
                    #
                    # The gate below asks "is every piece's file on
                    # disk?" and the contract check asks "is every file
                    # the customer asked for on disk?". Neither asks
                    # whether the file on disk BREAKS the contract, and a
                    # contract that is only checked when a file is
                    # handed to the QC is not a contract at all: a file
                    # that was judged once and then went stale is never
                    # judged again.
                    #
                    # Live proof -- the Neuragreet web-app job
                    # (13f6a6c9), deployed 2026-10-27. The
                    # Copywriter's piece wrote README.md and handed over
                    # SHIP_HYGIENE.md; the QC judged SHIP_HYGIENE.md and
                    # the piece passed, while README.md still said
                    # "placeholder", which the job's own
                    # deliverable_spec bans.
                    #
                    # So the gate checks the contract's own rules against
                    # the files on disk, and a file that breaks them
                    # sends the piece that OWNS it back for revision --
                    # the same path a QC rejection takes.
                    try:
                        breaks = self._contract_breaks_on_disk(
                            t, workspace, task_id=str(t.get("id") or ""))
                    except Exception:  # noqa: BLE001
                        log.exception(
                            "auto-deliver: the contract check failed for %s",
                            t["id"][:8])
                        breaks = []
                    if breaks:
                        for _name, _why in breaks:
                            log.info(
                                "auto-deliver: task %s file %s breaks the "
                                "deliverable contract (%s)",
                                t["id"][:8], _name, _why)
                        reopened = self._reopen_the_owner_of_a_break(
                            t["id"], parent_subs, breaks)
                        if reopened:
                            log.info(
                                "auto-deliver: task %s sent %d piece(s) back "
                                "for revision", t["id"][:8], len(reopened))
                        continue
                    # Check that no subtask is in FAILED state
                    #
                    # v2.2.174: a FAILED piece that a LATER piece has
                    # already replaced is a dead branch, not a blocker --
                    # the replacement is the piece the QC must rule on.
                    # Without this the job could never ship: the pieces it
                    # replaced stayed FAILED for ever.
                    failed_subs = [s for s in parent_subs
                                   if s.get("state") == SubtaskState.FAILED.value]
                    # v2.2.235. A failed piece whose file has been
                    # REWRITTEN is not a blocker: the work was done, the
                    # old rejection is history, and the job is free to
                    # ship what is on disk.
                    blocking_failed = [s for s in failed_subs
                                       if not _failed_piece_was_replaced(
                                           parent_subs, s)
                                       and not _piece_owns_a_folder(s)
                                       and _failed_piece_is_still_owed(
                                           cid, str(t.get("id") or ""), s)]
                    if blocking_failed:
                        log.info("auto-deliver: task %s has FAILED subtask; skipping", t["id"][:8])
                        # v2.2.290. THE KERNEL ASKS.
                        #
                        # The gate is the thing that KNOWS this job cannot
                        # ship while a piece is FAILED, and it knows it
                        # every fifteen seconds. So it asks the COO to
                        # re-plan -- ONCE per window, with a durable
                        # count, and at the cap the job FAILS with the
                        # truth instead of spinning.
                        #
                        # Live proof -- the customer's LumiGreet job
                        # (8d350c8a), measured on the v2.2.289 build: the
                        # gate logged this line NINETY-ONE times and the
                        # COO was never asked. Not once, in nine hours.
                        #
                        # v2.2.313. The ASK itself decides whether the
                        # job is ready to be re-planned -- see
                        # ``_request_a_replan_for_failed_pieces``: a job
                        # that is still WORKING is not asked, because the
                        # plan would take the files away from the
                        # workers who are writing them.
                        try:
                            await self._request_a_replan_for_failed_pieces(
                                str(t.get("id") or ""))
                        except Exception:  # noqa: BLE001
                            log.exception(
                                "auto-deliver: could not ask the COO to "
                                "re-plan %s", t["id"][:8])
                        continue
                    # v2.2.8: do NOT ship while QC has not ruled yet.
                    #
                    # A subtask in "running" (the worker has not handed
                    # its file over) or "in_qc" (QC is reviewing) means
                    # the deliverable has NOT been validated. The
                    # watchdog used to ship those, so a task could be
                    # marked delivered with an unreviewed file on disk
                    # -- a false delivery. The whole point of QC is to
                    # review before the CEO ships.
                    # v2.2.350. A PIECE THAT OWNS A FOLDER IS A CHECK,
                    # NOT A DELIVERABLE IN FLIGHT. It can never be handed
                    # over, so it must not hold the gate shut.
                    if any(s.get("state") in (SubtaskState.RUNNING.value,
                                              SubtaskState.IN_QC.value)
                           and not _piece_owns_a_folder(
                               s, cid, str(t.get("id") or ""))
                           for s in parent_subs):
                        log.info(
                            "auto-deliver: task %s has a subtask QC has not "
                            "ruled on yet; skipping", t["id"][:8])
                        continue
                    # Check that no subtask is in READY (unstarted) or BLOCKED
                    if any(s.get("state") in (SubtaskState.READY.value, SubtaskState.BLOCKED.value)
                           for s in parent_subs):
                        log.info("auto-deliver: task %s has READY/BLOCKED subtask; skipping", t["id"][:8])
                        continue
                    # Check that every subtask has its deliverable file
                    # on disk. This is the strongest signal: the file
                    # exists, the model produced it. We don't gate on
                    # `final` because the model sometimes doesn't mark
                    # subtasks as final even when they're the only ones.
                    all_files_exist = bool(workspace_files_for_task) if not parent_subs else True
                    missing_files = []
                    for s in parent_subs:
                        # v2.2.285. The reader that never raises. A spec
                        # that is not a dict is an empty spec -- the
                        # piece still owns its deliverable_path, so the
                        # check below still asks the right question.
                        dp = (s.get("deliverable_path")
                              or piece_spec(s).get("output_path", ""))
                        if not dp:
                            # v2.2.178. A PIECE THAT OWNS NO FILE IS NOT A
                            # BLOCKER.
                            #
                            # The check below asks one question: "is the file
                            # this piece delivered on disk?". A piece that
                            # owns NO file -- the final-assembly piece, the
                            # piece that CHECKS the set -- has no file to be
                            # on disk, so it cannot fail that question. It
                            # still has to PASS: the checks above rule out
                            # failed, running, in-qc, ready and blocked, and
                            # the contract check below makes sure that every
                            # file the customer asked for IS on disk.
                            #
                            # Live proof -- the Neuragreet web-app job
                            # (13f6a6c9), deployed 2026-10-27. Its plan
                            # ended with "Final assembly and delivery check",
                            # a piece that owns no file, and the gate logged
                            # "missing files: ['no path: Final assembly and
                            # delivery check']" on every tick, for ever: the
                            # deliverable was complete and correct on disk
                            # and the job could not ship.
                            log.info(
                                "auto-deliver: task %s piece %s owns no file; "
                                "it is a check, not a deliverable",
                                t["id"][:8], s.get("id", "?")[:8])
                            continue
                        # v0.8.2: the Copywriter may have written to an
                        # absolute path (e.g. /tmp/verdant-health/ig-captions.md)
                        # rather than the workspace-relative path. Check
                        # both. If either exists, the deliverable is on disk.
                        from pathlib import Path as _P
                        dp_path = _P(dp)
                        if dp_path.is_absolute():
                            full = dp_path
                        else:
                            full = workspace / dp
                        if not full.exists():
                            all_files_exist = False
                            missing_files.append(dp)
                            break
                    if not all_files_exist:
                        log.info("auto-deliver watchdog: task %s missing files: %s",
                                 t["id"][:8], missing_files)
                        continue
                    # v2.2.75: the brief's FILE CONTRACT is part of the
                    # deliverable.
                    #
                    # The checks above ask "is each subtask's own file on
                    # disk". They never ask "are the files the customer
                    # asked for on disk" -- and the two are not the same
                    # question when the plan delivers a part.
                    #
                    # Live proof: the Rainshadow Coffee job. The brief
                    # declared index.html + styles.css + app.js. The plan
                    # degraded to a copy deck, and at 21:59:06 the
                    # watchdog delivered the job with copy-deck.md as the
                    # WHOLE deliverable: the customer was told the job
                    # shipped, and what shipped was not the landing page.
                    # v2.2.363. The answer was asked ONCE, above, so
                    # this gate and the no-pieces fallback can never
                    # disagree about what the job owes.
                    if contract_missing:
                        log.info(
                            "auto-deliver: task %s is missing the declared "
                            "file(s) %s; skipping", t["id"][:8],
                            contract_missing)
                        continue
                    # Age check: task must be at least 60s old
                    import time as _time
                    try:
                        created = float(t.get("created_at", 0))
                        if created > 1e10:  # milliseconds
                            created = created / 1000.0
                    except Exception:
                        continue
                    import time as _time
                    if _time.time() - created < 60:
                        continue
                    # v2.1.4: when subtasks are empty but workspace
                    # files exist for the task, count those too so
                    # the log message is accurate.
                    file_count = (
                        len(workspace_files_for_task)
                        if workspace_files_for_task
                        else sum(1 for _ in parent_subs)
                    )
                    # v2.2.35: the per-job QUALITY BUDGET.
                    #
                    # The watchdog ships jobs the CEO forgot about. It
                    # must not ship a job that needed a lot of kernel
                    # interventions: that is precisely the job a human
                    # should look at. The same rule the CEO's own
                    # update_task(delivered) path follows.
                    over, detail = self.crutch_budget_exceeded(t["id"])
                    if over:
                        # v2.2.54: escalate ONCE per job.
                        #
                        # The breach used to be counted and the owner pinged
                        # on EVERY tick, and those counts were charged to the
                        # very budget they were measuring -- so the gate
                        # inflated the number the gate read, and one parked
                        # job produced 284 counts and 284 owner pings.
                        first = self.escalate_quality_budget(t["id"])
                        if first:
                            self.count_crutch("crutch_budget_exceeded", t["id"])
                            self.count_crutch("delivery_blocked_by_budget", t["id"])
                            log.warning(
                                "auto-deliver: task %s is over its quality budget "
                                "(%s); not shipping it unattended",
                                t["id"][:8], detail,
                            )
                        # v2.2.244. ZERO HUMAN IN THE LOOP. THE CEO
                        # DECIDES, AND THE CEO MAY NOT STOP THE JOB.
                        #
                        # "all jobs and decisions are to be fully automated
                        # and decisions made by the bots" ... "ZERO HUMAN
                        # IN THE LOOP EVER" ... "the CEO is the ultimate
                        # boss ... he does not get to stop the completion
                        # of the project, that is the ultimate goal, to
                        # deliver a complete and working project, nothing
                        # else matters more than that"
                        #
                        # v2.2.41 parked the job in awaiting_user_approval
                        # so a PERSON would release it, and the watchdog
                        # skipped it from then on -- so the job could not
                        # ship unattended, ever. That is a human in the
                        # loop, and the loop had nobody in it: the
                        # LumiGreet job (8d350c8a) sat in
                        # awaiting_user_approval with twenty-one pieces
                        # still running, and it only moved when a person
                        # pressed a button -- which shipped a set with
                        # fourteen of its twenty-eight files missing.
                        #
                        # So: nobody is parked, nobody is pinged, and the
                        # job SHIPS. The deliverable was judged by the QC
                        # -- a bot -- and the QC's verdict is what the
                        # product ships on. The CEO is told, because the
                        # CEO is the boss and may direct a fix; but the
                        # CEO's decision may NOT stop the completion,
                        # because a complete and working project is the
                        # goal and nothing outranks it.
                        if first:
                            try:
                                await self.publish(Message.new(
                                    from_role="kernel",
                                    to_role="CEO",
                                    kind=MessageKind.REQUEST,
                                    body={
                                        "reason": "quality budget exceeded",
                                        "task_id": t["id"],
                                        "detail": detail,
                                        "suggested_action": (
                                            "This job needed unusually many "
                                            "kernel interventions. The QC "
                                            "judged the deliverable and the "
                                            "job is shipping. You are the "
                                            "decider: review it and direct a "
                                            "fix if you disagree -- but the "
                                            "job is not held for you and "
                                            "nothing stops the completion."
                                        ),
                                    },
                                    task_id=t["id"],
                                ))
                            except Exception:  # noqa: BLE001
                                pass
                    # Auto-deliver!
                    self.count_crutch("auto_delivered_slow_ceo", t["id"])
                    log.warning(
                        "auto-deliver: task %s has all %d deliverable file(s) on disk "
                        "and is %ds old; CEO hasn't called update_task(delivered). "
                        "Auto-delivering (kernel crutch).",
                        t["id"][:8], file_count, int(_time.time() - created),
                    )
                    # Mutate the task on disk
                    #
                    # v2.2.11: prefer the TaskStore as the single writer.
                    # The store holds the authoritative in-memory task
                    # (including the phase transitions the tools made).
                    # Writing the file straight from this snapshot could
                    # clobber a phase change that landed in between, and
                    # the job would appear to slide back to "submitted".
                    #
                    # v2.2.40: the store object was already resolved
                    # above for the state guard -- the same object, so
                    # the guard and the transition can never disagree.
                    if store is not None and task_obj is not None:
                        task_obj.transition(
                            TaskState.DELIVERED, by="kernel",
                            note="auto-delivered by kernel watchdog: deliverable files exist",
                        )
                        store.save(task_obj)
                        # v2.2.71: rebuild the package so the archive the
                        # customer downloads describes the files as they
                        # are at the moment the job SHIPS. The package was
                        # built at hand-off, and a worker may have written
                        # a better draft since then.
                        try:
                            from types import SimpleNamespace
                            from .tools import refresh_task_package
                            refresh_task_package(
                                SimpleNamespace(
                                    company_id=self._company_id or "",
                                    tasks=store,
                                ),
                                t["id"],
                            )
                        except Exception:  # noqa: BLE001
                            log.exception(
                                "auto-deliver: could not refresh the package "
                                "for %s", t["id"][:8])
                        t["state"] = TaskState.DELIVERED.value
                        t["updated_at"] = _time.time()
                        continue
                    new_state = TaskState.DELIVERED.value
                    # v2.2.40: the fallback write must not clobber.
                    #
                    # This branch runs when the store does not know the
                    # task. It used to write the WHOLE snapshot this
                    # tick read back over tasks.json -- and that snapshot
                    # is minutes old by the time the write happens. Any
                    # state change that landed in between (a task the
                    # operator retired, the kernel delivering another
                    # job) was silently reverted on disk.
                    #
                    # That is how a RETIRED task came back to life: the
                    # store still said "retired", the file said
                    # "in_progress", and the watchdog spent the next
                    # hour trying to deliver a job nobody was ever
                    # going to ship -- one refused transition, and one
                    # full rewrite of tasks.json, every 15 seconds.
                    #
                    # So: re-read the file, change ONLY this task, and
                    # write that back. Everything else on disk stays
                    # exactly as it is.
                    try:
                        fresh = json.loads(tasks_path.read_text()).get("tasks", [])
                    except Exception:
                        fresh = list(tasks)
                    for entry in fresh:
                        if entry.get("id") != t["id"]:
                            continue
                        entry.setdefault("history", []).append({
                            "from_state": entry.get("state"), "to_state": new_state,
                            "by": "kernel", "at": _time.time(),
                            "note": "auto-delivered by kernel watchdog: deliverable files exist",
                        })
                        entry["state"] = new_state
                        entry["updated_at"] = _time.time()
                        break
                    else:
                        fresh.append({
                            "id": t["id"], "title": t.get("title", ""),
                            "spec": t.get("spec", {}), "state": new_state,
                            "created_at": t.get("created_at", _time.time()),
                            "updated_at": _time.time(),
                            "created_by": t.get("created_by", "kernel"),
                            "history": [{
                                "from_state": t.get("state"), "to_state": new_state,
                                "by": "kernel", "at": _time.time(),
                                "note": "auto-delivered by kernel watchdog: deliverable files exist",
                            }],
                        })
                    tasks_path.write_text(json.dumps({"tasks": fresh}, indent=2, default=str))
                    # v2.2.71: the fallback path delivers too, so the
                    # package is refreshed here as well -- the archive
                    # must describe the files at the moment the job
                    # ships on EITHER path.
                    try:
                        from types import SimpleNamespace
                        from .tools import refresh_task_package
                        refresh_task_package(
                            SimpleNamespace(
                                company_id=self._company_id or "",
                                tasks=store,
                            ),
                            t["id"],
                        )
                    except Exception:  # noqa: BLE001
                        log.exception(
                            "auto-deliver: could not refresh the package "
                            "for %s", t["id"][:8])
            except Exception as e:
                log.exception("auto_deliver_watchdog: %s", e)
                continue

    async def _deadline_watchdog(self) -> None:
        """v0.8.18.2: periodic deadline watcher.

        The CEO's per-task deadline check only fires when the CEO is
        woken up to process that task. If the CEO is idle (no events),
        tasks past their deadline sit in `submitted` forever. The live
        v0.8.18 bug had task 18e69e9b sitting at submitted for hours
        past its deadline because the CEO never woke up.

        This loop ticks every 60s and auto-declines any task whose
        deadline_at is in the past AND state isn't already terminal.
        Same constraint as the CEO's deadline watchdog: only operates
        on tasks in non-terminal states.
        """
        import os
        import time as _time
        import asyncio
        import logging
        from .task import TaskState
        log = logging.getLogger("agentkernel")
        agc = os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane")
        # v2.1.4: make sure json is in scope here so the body doesn't
        # crash on tasks_data = json.loads(...). Earlier revisions
        # imported it lazily inside the loop body and that worked as
        # long as nothing else got refactored; the auto-deliver
        # watchdog crash taught us not to rely on that.
        import json  # noqa: F401  (kept here so the body's json.loads works)
        # auto-deliver watchdog does — historically the hard-coded
        # path silently no-oped on hosts that nest companies/ inside
        # AGENT_CORP_DATA/companies/.
        def _resolve_tasks_path(cid: str) -> Path | None:
            for base in (
                f"{agc}/companies/{cid}",
                f"{agc}/companies/companies/{cid}",
                f"{agc}/{cid}",
            ):
                tp = Path(base) / "tasks.json"
                if tp.exists():
                    return tp
            return None

        while True:
            try:
                await asyncio.sleep(60)
            except Exception:
                return
            try:
                tasks_path = _resolve_tasks_path(self._company_id or "")
                if tasks_path is None or not tasks_path.exists():
                    continue
                tasks_data = json.loads(tasks_path.read_text())
                tasks = tasks_data.get("tasks", [])
                terminal = {s.value for s in TaskState}
                declined_count = 0
                for t in tasks:
                    if t.get("state") in terminal:
                        continue
                    dl = t.get("deadline_at")
                    if not dl:
                        continue
                    if dl > _time.time():
                        continue
                    # v2.2.16: a job that has already produced something
                    # is NOT declined. The FlowSync landing page was
                    # written, QC-passed and shipped, and then this
                    # watchdog declined it because the default 30-minute
                    # deadline had passed while it waited in the QC
                    # queue. Only a job that never got going is dropped.
                    if task_flow.has_progress(self._task_store, t.get("id")):
                        log.info(
                            "deadline watchdog (periodic): task %s is past its "
                            "deadline but has progress -- leaving it alone",
                            str(t.get("id", ""))[:8],
                        )
                        continue
                    old = t.get("state")
                    # v2.2.357. "declined" means THE COMPANY WILL NOT DO
                    # IT. A company whose policy forbids declining does
                    # not refuse a job that ran out of time -- the attempt
                    # FAILED, and the customer can see that it was tried.
                    end_state = TaskState.DECLINED
                    end_note = (f"deadline reached at {dl:.0f}; periodic "
                                "watchdog declined")
                    if self.company_never_declines(t.get("id")):
                        end_state = TaskState.FAILED
                        end_note = (f"deadline reached at {dl:.0f}; the "
                                    "company's policy forbids refusing a "
                                    "job, so the attempt failed")
                    # v2.2.16: mutate through the TaskStore when it is
                    # attached. The store is the single writer, and
                    # writing tasks.json from this snapshot could
                    # clobber a phase change that landed in between.
                    store = getattr(self, "_task_store", None)
                    done = False
                    if store is not None:
                        try:
                            obj = store.get(t["id"])
                        except Exception:  # noqa: BLE001
                            obj = None
                        if obj is not None:
                            obj.transition(
                                end_state, by="deadline-watchdog-periodic",
                                note=end_note,
                            )
                            store.save(obj)
                            t["state"] = end_state.value
                            done = True
                    if not done:
                        history = t.setdefault("history", [])
                        history.append({
                            "from_state": old, "to_state": end_state.value,
                            "by": "deadline-watchdog-periodic",
                            "at": _time.time(),
                            "note": end_note,
                        })
                        t["state"] = end_state.value
                    t["updated_at"] = _time.time()
                    declined_count += 1
                    log.warning(
                        "deadline watchdog (periodic): ending task %s as %s — deadline %s passed",
                        t["id"][:8], end_state.value,
                        _time.strftime("%Y-%m-%d %H:%M:%S", _time.localtime(dl)),
                    )
                if declined_count and not getattr(self, "_task_store", None):
                    tasks_path.write_text(json.dumps(tasks_data, indent=2, default=str))
            except Exception as e:
                log.debug("deadline_watchdog: %s", e)
                continue

    async def _stall_watchdog(self) -> None:
        """v2.2.18: re-ask a role that stopped working on a task.

        Live symptom: task ``cb1b3337`` sat in ``coo_assigned`` with
        ZERO subtasks for more than ten minutes. The COO had received
        the delegation, but its model call hit the 240 s per-call
        timeout; when the turn gave up the event was gone and nobody
        asked the COO again. The job could never finish and could
        never fail -- it just sat there.

        The kernel owns the task lifecycle, so the kernel must own the
        recovery. Every tick this watchdog looks for a task that has
        been in the SAME phase for longer than ``AGENT_STALL_SECONDS``
        (default 420 s, comfortably longer than the 240 s model-call
        timeout so a slow-but-healthy role is never interrupted) and
        re-publishes the request to the role that owes the reply.
        """
        import asyncio
        import json
        import os
        import time as _time
        from . import stall as _stall

        agc = os.environ.get("AGENT_CORP_DATA", "/data")
        # v2.2.33: the threshold is DERIVED from the turn's model budget.
        #
        # It has to stay longer than the longest legitimate model turn, or
        # the watchdog interrupts a healthy role that is still thinking.
        # A hard-coded 420 s was only safe while a model call could never
        # exceed 240 s; with a 600 s turn budget it would have fired in
        # the middle of every slow-but-fine turn.
        from .budgets import default_stall_seconds
        stall_seconds = default_stall_seconds()
        tick = float(os.environ.get("AGENT_STALL_TICK", "30"))
        # v2.2.22: back off between re-asks. Without it a task that is
        # abandoned for hours generated a message every 30 s forever,
        # which floods the role's queue and starves the live work.
        again_seconds = float(os.environ.get("AGENT_STALL_REASK_SECONDS", "900"))

        def _resolve(cid: str):
            for base in (
                f"{agc}/companies/{cid}",
                f"{agc}/companies/companies/{cid}",
                f"{agc}/{cid}",
            ):
                tp = Path(base) / "tasks.json"
                sp = Path(base) / "subtasks.json"
                if tp.exists() and sp.exists():
                    return tp, sp
            return None, None

        while True:
            try:
                await asyncio.sleep(tick)
            except Exception:
                return
            try:
                cid = self._company_id or ""
                tasks_path, subtasks_path = _resolve(cid)
                if tasks_path is None or not tasks_path.exists():
                    continue
                tasks = json.loads(tasks_path.read_text()).get("tasks", [])
                subs = json.loads(subtasks_path.read_text()).get("subtasks", [])
                stalled = _stall.stalled_tasks(tasks, subs,
                                               now=_time.time(),
                                               stall_seconds=stall_seconds)
                # v2.2.86: the one rule that has to look at the FILE.
                #
                # A revision piece carries the path of the file it
                # replaces, so the record says "the worker has a file"
                # and every pure rule says "it is working". The file
                # on disk is the version the QC already ruled on -- the
                # work has not been redone.
                try:
                    stalled = stalled + self._unchanged_revision_items(
                        tasks, subs, _time.time(), stall_seconds)
                except Exception:  # noqa: BLE001
                    log.exception("stall watchdog: could not check the "
                                  "unchanged revisions")
                for item in stalled:
                    task_id = item["task_id"]
                    role = item["role"]
                    # v2.2.22: do not re-ask the same task twice inside
                    # the backoff window.
                    last = self._stall_reasked.get(task_id, 0.0)
                    if _time.time() - last < again_seconds:
                        continue
                    # v2.2.42: cap the re-asks.
                    #
                    # The watchdog re-asks every AGENT_STALL_REASK_SECONDS
                    # and it had no cap at all. A worker that cannot
                    # produce a file -- a role whose turn keeps dying, a
                    # brief the role cannot serve -- meant the job was
                    # re-asked FOREVER. Live symptom: the tico-logo eval
                    # brief ran 60 minutes and timed out. The Designer
                    # produced no file, the watchdog re-dispatched it at
                    # 15 and 30 minutes, and the job sat there until the
                    # runner gave up on it.
                    #
                    # A job that hangs is worse than a job that fails
                    # fast and says why. After AGENT_STALL_MAX_REASKS
                    # re-asks the kernel gives up ON PURPOSE: the job
                    # fails, the reason is recorded, the owner is told.
                    #
                    # v2.2.84: the budget counts the re-asks that
                    # HAPPENED.
                    #
                    # The count used to be charged BEFORE the recovery
                    # ran. A recovery that found nothing to act on
                    # (v2.2.82: it required a QC verdict, and the piece
                    # had none) did not re-ask anybody -- and the job
                    # was charged for it anyway. So the Verdem job
                    # (83f44f0f) had spent its whole budget on phantom
                    # re-asks, and the first REAL re-ask found the job
                    # already over its cap and gave up on it.
                    #
                    # A counter that is charged for something that did
                    # not happen is not a budget; it is a countdown to
                    # the wrong thing.
                    tries = self._stall_reask_count.get(task_id, 0)
                    if tries >= _max_stall_reasks():
                        # v2.2.200. THE GIVE-UP PATH HAD NO BACKOFF.
                        #
                        # Every other recovery is spaced by
                        # AGENT_STALL_REASK_SECONDS. This one was not:
                        # once a job had spent its re-asks, EVERY tick
                        # of the watchdog ran the give-up path again --
                        # and since v2.2.180 the give-up path RESUMES
                        # the job in place, so every thirty seconds the
                        # job wrote a new plan, superseded the piece
                        # the worker was running, and started again.
                        #
                        # Live proof -- the Neuragreet web-app job
                        # (13f6a6c9): 412 pieces in one afternoon, six
                        # new pieces every thirty seconds, and not one
                        # file changed. The customer's words: "This
                        # system cant be wasting computational resources
                        # the whole point is to save tokens not waste
                        # more."
                        #
                        # A resume is a re-ask like any other: it gets
                        # the same window, so the worker that was
                        # superseded has time to finish its work.
                        self._stall_reasked[task_id] = _time.time()
                        await self._fail_stalled_task(task_id, role, tries)
                        continue
                    published = False
                    _settled_before = int(self._stall_settled.get(task_id, 0)
                                          or 0)
                    try:
                        published = await self._publish_stall_recovery(
                            task_id, role, item.get("reason", ""),
                            redispatch=bool(item.get("redispatch_subtask")),
                            with_file=bool(item.get("redispatch_with_file")),
                            include_ready=bool(item.get("redispatch_ready")),
                        )
                    except Exception:  # noqa: BLE001
                        log.exception("stall watchdog: could not re-ask %s for %s",
                                      role, task_id[:8])
                    _settled_after = int(self._stall_settled.get(task_id, 0)
                                         or 0)
                    if not published and _settled_after > _settled_before:
                        # v2.2.347. THE RECOVERY CHANGED THE STATE OF THE
                        # STUCK THING, SO THIS IS NOT A NO-OP.
                        #
                        # The piece that was running is not running any
                        # more, so the job is no longer waiting for a
                        # worker that is not there, and the delivery gate
                        # can stop refusing it. The budget is NOT charged
                        # -- a settle asks nobody anything, and the
                        # v2.2.84 rule says a job must not pay for an ask
                        # that asked nobody.
                        self._stall_reasked[task_id] = _time.time()
                        continue
                    if not published:
                        # v2.2.347. A DETECTION THAT CANNOT ACT IS A
                        # STALL OF ITS OWN -- AND IT MUST END IN A STATE.
                        #
                        # The old line continued: no backoff, no count, no
                        # state. The watchdog detected the same stall
                        # every thirty seconds for the rest of the job's
                        # life, and the job could neither ship nor fail.
                        #
                        # Live proof -- the Beacon & Form eval job
                        # (aaac9fdc), measured on the build that ships,
                        # 2026-11-25: the job entered in_progress at
                        # 08:12:02, the watchdog detected the stall at
                        # 08:52:06, and it detected it twenty-five more
                        # times before the runner gave up at 09:04:45.
                        # Every one of them published nothing, and the job
                        # ran out its hour with every declared file on
                        # disk and no way to ship.
                        #
                        # The re-ask budget could not have stopped it:
                        # that budget counts the re-asks that HAPPENED,
                        # and a recovery that published nothing is not
                        # one. So the detection has its OWN cap, and
                        # reaching it ENDS THE JOB -- a failed job with a
                        # reason is a reportable outcome, and a job that
                        # hangs is a silent one.
                        noops = int(self._stall_noop_count.get(task_id, 0)) + 1
                        self._stall_noop_count[task_id] = noops
                        # The backoff applies here too: the watchdog must
                        # not spend the whole life of the job shouting
                        # at a wall.
                        self._stall_reasked[task_id] = _time.time()
                        cap = _max_stall_noops()
                        log.warning(
                            "stall watchdog: task %s owes %s a re-ask but "
                            "nothing was published (attempt %d of %d)",
                            task_id[:8], role, noops, cap)
                        if noops >= cap:
                            await self._fail_stalled_task(
                                task_id, role, tries,
                                because=("the kernel could not re-ask "
                                         "anybody: the recovery found "
                                         "nothing to act on"))
                            self._stall_noop_count[task_id] = 0
                        continue
                    self._stall_reasked[task_id] = _time.time()
                    self.count_crutch("stall_recovery_redelegate", task_id)
                    self._stall_reask_count[task_id] = tries + 1
                    # v2.2.347. A recovery that ACTED resets the no-op
                    # count: the job is moving again.
                    self._stall_noop_count[task_id] = 0
                    # v2.2.69: persist the count. It was in memory, so a
                    # restart reset it and the cap was not a cap: a job
                    # that cannot finish was re-asked forever, and it
                    # pulled the shared worker pool off the jobs that
                    # could finish.
                    try:
                        self._save_state()
                    except Exception:  # noqa: BLE001
                        log.exception("stall watchdog: could not persist the "
                                      "re-ask count for %s", task_id[:8])
                    log.warning(
                        "stall watchdog: task %s has been in %s for %ds "
                        "with nobody acting -- re-asking %s",
                        task_id[:8], item["phase"], int(item["waited"]), role,
                    )
            except Exception as e:
                log.debug("stall_watchdog: %s", e)
                continue

    def _revision_still_unchanged(self, task_id: str, sub: Any,
                                   path: str) -> str | None:
        """Is this revision's file still the version the QC rejected?

        v2.2.69. Returns the note to send the worker when the file on
        disk is UNCHANGED since the QC ruled on it (so the revision has
        not been redone), and ``None`` when the file has changed (so
        the worker wrote a new version and only the hand-off is left).

        The test is the hash, for the same reason the verdict is tied
        to a hash: a verdict is about a piece of content, and "did the
        work change?" is a question about content.
        """
        spec = getattr(sub, "spec", None)
        spec = spec if isinstance(spec, dict) else {}
        revision_of = str(spec.get("revision_of") or "")
        if not revision_of:
            return None
        old = None
        try:
            old = self._task_store.get_subtask(revision_of)
        except Exception:  # noqa: BLE001
            old = None
        if old is None:
            return None
        old_hash = str(getattr(old, "qc_content_hash", "") or "")
        if not old_hash:
            # The QC never recorded a hash for the piece this revises,
            # so there is nothing to compare against. Do NOT guess.
            return None
        # v2.2.121: the fingerprint is computed with the SPEC of the piece
        # that was JUDGED -- the one whose hash is stored above. A set
        # deliverable is fingerprinted as a whole set, and the set is
        # what that piece's spec declares.
        current = self._file_hash(task_id, path,
                                  spec=getattr(old, "spec", None))
        if not current or current != old_hash:
            # The file changed (or cannot be hashed): the worker has
            # written a new version.
            return None
        # v2.2.204. THE NOTES ARE IN THE MESSAGE.
        #
        # The message used to tell the worker to "address every point in
        # the QC's feedback" and carry no feedback. A worker cannot act
        # on notes it cannot see, so it looked for them and wrote
        # nothing.
        from .paths import piece_redo_notes, revision_redo_note
        notes = piece_redo_notes(
            self._task_store, task_id, str(getattr(sub, "id", "") or ""),
            current_hash=self._current_file_hash(task_id, sub))
        return revision_redo_note(notes)

    def deliverable_set_action(self, task_id: str, sub: Any) -> tuple[str, list[str]]:
        """What the worker must do next about this deliverable SET.

        v2.2.104. The bus side of the ONE decision
        (``tools.set_completion_action``): ("missing", [<paths>]) when a
        declared file is not on disk, ("inconsistent", [<problems>]) when
        the set is complete and the files disagree, ("ok", []) when there
        is nothing to say.

        The bus asks the SAME question the hand-off gate asks, so the
        watchdog and the gate cannot give the worker two different
        instructions about the same set.

        Live proof: the Verdem Coffee landing page (task ``dc1c9104``).
        The worker wrote ``index.html`` and stopped. The set was
        missing ``app.js`` -- and the consistency check, run on the
        half-written set, called ``app.js`` "not part of the
        deliverable" and told the worker to "write the file again". The
        worker rewrote ``index.html`` four times, never wrote
        ``app.js``, and the job shipped nothing. A set that is missing a
        file cannot be judged for consistency, so it is not judged: it
        is called incomplete, and the ONE action is to write the
        missing files.
        """
        try:
            from .tools import set_completion_action
            spec = getattr(sub, "spec", None)
            spec = spec if isinstance(spec, dict) else {}
            # The company is the one the bus itself was built with: that
            # is the folder the deliverable was written to. The per-task
            # resolver is the fallback for a bus that serves several
            # companies.
            company_id = (self._company_id_for(task_id)
                          or getattr(self, "_company_id", "") or "")
            return set_completion_action(
                company_id, str(task_id or ""),
                spec, tasks=self._task_store,
                subtask_id=str(getattr(sub, "id", "") or ""))
        except Exception:  # noqa: BLE001
            log.exception("could not decide the deliverable set of %s",
                          str(task_id)[:8])
            return ("ok", [])

    def deliverable_problems(self, task_id: str, sub: Any) -> str:
        """What is wrong with this deliverable's set of files, in one line.

        v2.2.70. The same check the hand-off runs (v2.2.68), asked here
        so the WATCHDOG can put the answer in the message it sends. The
        worker should never have to go looking for a defect the kernel
        already knows about.

        v2.2.115. ONE DECIDING PLACE. The question is asked through
        ``tools._deliverable_consistency`` -- the same function the
        hand-off gate uses -- so this answer and the gate's answer
        cannot drift apart.

        Live proof: the Tico Coffee job (``fd52ea79``), revision piece
        ``bb885f64``. This method asked ``static_check.check_web_set``
        with NO baseline, so a REVISION was judged against NOTHING and
        every problem the DELIVERED version already had came back as
        the revision's. The delivered landing page had two dead rules
        (``.wordmark-name``, ``.contact-wrap``); the customer asked for
        ONE declaration (``width: 100%``) in ``.hero-cta``; the
        force-progress takeover said the deliverable "does not hang
        together", the worker rewrote the stylesheet and DELETED two
        rules the customer had already approved, and the change request
        never closed.

        Returns "" when the set is fine or when it is not a web set --
        the watchdog must not invent a problem.
        """
        try:
            from .tools import (_declared_file_names, _deliverable_consistency,
                                piece_owned_files, problems_for_owned_files)
            spec = getattr(sub, "spec", None)
            spec = spec if isinstance(spec, dict) else {}
            # The company is the one the bus itself was built with: that
            # is the folder the deliverable was written to. The per-task
            # resolver is the fallback for a bus that serves several
            # companies.
            company_id = (self._company_id_for(task_id)
                          or getattr(self, "_company_id", "") or "")
            ctx = _DeliverableContext(
                company_id, getattr(self, "_task_store", None),
                str(task_id or ""))
            _findings, problems, _judged = _deliverable_consistency(
                ctx, str(task_id or ""), spec)
            # v2.2.174. ONLY THE FILES THIS PIECE OWNS.
            #
            # The set is checked as a whole, so the findings cover every
            # file of the deliverable. The worker that is told about them
            # is the worker of ONE piece, and a piece owns ONE file (or
            # the folder). Telling it about the whole set is how the
            # Copywriter of the Neuragreet README was told about
            # twenty-six dead rules in the stylesheet, and rewrote its
            # README thirty-one times while the job shipped nothing.
            try:
                owned = piece_owned_files(ctx, str(task_id or ""), spec, sub)
                declared = _declared_file_names(ctx, str(task_id or ""), spec)
                problems = problems_for_owned_files(
                    _findings, owned, declared)
            except Exception:  # noqa: BLE001
                log.exception("could not scope the problems of %s",
                              str(task_id)[:8])
            # v2.2.189. THE CONTRACT'S RULES TOO.
            #
            # The reader above answers ONE question: do the files hang
            # together? The deliverable contract asks a second one -- may
            # these files contain "placeholder"? -- and only the QC asked
            # it, on the file the worker handed over.
            #
            # So a worker whose file breaks the contract was told "your
            # file is already written, send it to the QC now", and handed
            # over the file the reviewer had already refused. The
            # refusal came back, the piece failed, and the round cost a
            # full turn of model time for nothing.
            #
            # Live proof -- the Neuragreet web-app job (13f6a6c9),
            # deployed 2026-10-27: the Copywriter's README was revived
            # because it breaks the contract, the file was still on disk,
            # and the watchdog told the Copywriter to send the stale
            # README to the QC instead of fixing it.
            try:
                from . import brief as brief_contract
                from .tools import _banned_phrases_in_owned_files
                file_checks = brief_contract.contract_file_checks(
                    brief_contract.contract_for(spec))
                if file_checks:
                    problems = list(problems) + list(
                        _banned_phrases_in_owned_files(
                            ctx, str(task_id or ""), sub, spec, file_checks,
                            ""))
            except Exception:  # noqa: BLE001
                log.exception("could not read the contract rules of %s",
                              str(task_id)[:8])
            if not problems:
                return ""
            return "; ".join(str(p) for p in problems[:4])
        except Exception:  # noqa: BLE001
            log.exception("could not check the deliverable of %s",
                          str(task_id)[:8])
            return ""

    def _file_hash(self, task_id: str, rel_path: str,
                   spec: dict[str, Any] | None = None) -> str:
        """The fingerprint of a deliverable, or "" if it cannot be read.

        The path is resolved with the SAME helper ``write_file`` used
        (v2.2.51), so the kernel hashes the file the worker actually
        wrote -- not a path that merely looks right.

        v2.2.87: it is the SAME fingerprint the QC's verdict records.
        The two sides used different algorithms (truncated sha256 versus
        the full sha256), so they could never be equal and every
        "has this file changed?" question answered wrongly.

        v2.2.121: a SET deliverable is fingerprinted as the WHOLE SET, so
        the piece's ``spec`` is needed: it says which files the set has.
        A piece that declares no set keeps the plain content hash of its
        file, byte for byte.

        The value comes from ``tools._deliverable_fingerprint`` -- ONE
        implementation, the same one the verdict handler stores -- so the
        two sides cannot disagree.
        """
        if not rel_path:
            return ""
        try:
            from .tools import (_deliverable_fingerprint,
                                effective_deliverable_spec)
            company_id = (self._company_id_for(task_id)
                          or getattr(self, "_company_id", "") or "")
            effective = effective_deliverable_spec(
                company_id, task_id, spec or {},
                getattr(self, "_task_store", None))
            return _deliverable_fingerprint(
                company_id, task_id, rel_path, effective)
        except Exception:  # noqa: BLE001
            return ""

    def _contract_breaks_on_disk(
            self, task: Any, workspace: Any,
            task_id: str = "") -> list[tuple[str, str]]:
        """The files ON DISK that break the job's deliverable contract.

        v2.2.184. THE CONTRACT IS CHECKED ON THE FILES THAT EXIST.

        The gate asks "is every file the customer asked for on disk?" and
        the QC asks "is this file clean?". Neither asks whether a file
        that was judged ONCE and then went stale still breaks the
        contract -- and a contract that is only checked at the moment a
        file is handed over is not a contract at all.

        Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
        2026-10-27. The Copywriter's piece wrote README.md and handed
        over SHIP_HYGIENE.md; the QC judged SHIP_HYGIENE.md and the
        piece passed, while README.md -- the file the customer reads
        first -- still said "placeholder", which the job's own
        deliverable_spec bans. The customer would have received a README
        one word away from failing their acceptance test, and nothing in
        the system would ever have said so.

        Returns a list of (file name, why) pairs.
        """
        try:
            from . import brief as brief_contract
            from . import drafts
        except Exception:  # noqa: BLE001
            log.exception("could not load the contract readers")
            return []
        # v2.2.188c. THE READER READS A TASK, NOT A DICT.
        #
        # The task store hands out TASK OBJECTS, so reading the spec as a
        # dict found no contract at all: the gate and the resume both saw
        # a clean set and the broken file went unnoticed.
        if isinstance(task, dict):
            spec = task.get("spec")
            task_id = task_id or str(task.get("id") or "")
        else:
            spec = getattr(task, "spec", None)
            task_id = task_id or str(getattr(task, "id", "") or "")
        contract = brief_contract.contract_for(spec)
        banned = brief_contract.contract_file_checks(
            contract).get("no_banned_phrases") or []
        if not banned:
            return []
        required = [str(n) for n in (contract.get("required_files") or [])]
        if not required:
            return []
        folder = workspace / "jobs" / str(task_id or "")
        out: list[tuple[str, str]] = []
        for name in required:
            try:
                path = folder / name
                if not path.exists() or not path.is_file():
                    continue
                content = path.read_text(encoding="utf-8", errors="ignore")
            except Exception:  # noqa: BLE001
                continue
            try:
                problems = drafts.check_text(
                    content, {"no_banned_phrases": list(banned)}, path=name)
            except Exception:  # noqa: BLE001
                log.exception("could not check %s", name)
                continue
            for problem in problems or []:
                out.append((name, str(problem)))
        return out

    def _reopen_the_owner_of_a_break(
            self, task_id: str, parent_subs: list[Any],
            breaks: list[tuple[str, str]]) -> list[str]:
        """Send the piece that OWNS a broken file back for revision.

        v2.2.184. A FILE THAT BREAKS THE CONTRACT IS THE OWNER'S DEBT.

        The piece that wrote the file is the one that owes the fix, and
        a piece that already PASSED cannot be told to do anything -- so
        it is re-opened, with the machine's own verdict as the note, and
        the kernel's replacement planner takes it from there: the SAME
        path a QC rejection takes.

        Only a piece that has PASSED is re-opened. A piece that is
        running, waiting for the QC or ready to start is already on its
        way to be judged, and the QC path (v2.2.183) judges it there.
        """
        store = getattr(self, "_task_store", None)
        if store is None:
            return []
        from .task import SubtaskState
        reopened: list[str] = []
        for name, why in breaks:
            owner_id = ""
            for s in parent_subs:
                path = str(s.get("deliverable_path") or "")
                if not path:
                    spec = s.get("spec") or {}
                    path = str(spec.get("output_path") or "")
                if path.rsplit("/", 1)[-1] == name:
                    owner_id = str(s.get("id") or "")
            if not owner_id:
                continue
            try:
                sub = store.get_subtask(owner_id)
            except Exception:  # noqa: BLE001
                sub = None
            if sub is None:
                continue
            state = str(getattr(sub.state, "value", sub.state))
            if state != SubtaskState.PASSED.value:
                continue
            note = "the deliverable contract is broken: %s" % why
            sub.transition(SubtaskState.FAILED, by="kernel", note=note,
                           force=True)
            sub.last_verdict = "fail"
            sub.last_notes = note
            try:
                store.save_subtask(sub)
            except Exception:  # noqa: BLE001
                log.exception("could not save the reopened piece %s",
                              owner_id[:8])
                continue
            reopened.append(owner_id)
        return reopened

    def _revive_the_pieces_the_job_still_owes(
            self, ctx: Any, task_id: str, store: Any) -> int:
        """The pieces the job still OWES, brought back to life.

        v2.2.188. A RESUME PLANS THE WORK THE JOB STILL OWES.

        The rescue planner replaces the FAILED pieces. But a job that owes
        work can have NO failed piece:

        * a piece the reviewer REJECTED and whose file on disk is still
          the rejected bytes is still owed (v2.2.179 answers that
          question), and the plan reconciler may have SUPERSEDED it;
        * a piece that PASSED and whose file breaks the deliverable
          contract is also owed (v2.2.184 answers that question), and a
          passed piece is not failed.

        Either way the resume found nothing to replace, planned nothing,
        and the job stayed dead with the work still owed.

        Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
        2026-10-27. Every piece of the job had been superseded by a
        plan that dispatched nothing, so the resume found no failed
        piece, no plan and no work -- with index.html, app.js and
        README.md still the versions the reviewer rejected.

        So the resume takes the job's debts back: every file the job
        still owes gets ONE piece brought back to life, with the
        reviewer's notes, and the rescue planner replaces it like any
        other owed piece.
        """
        from .task import SubtaskState
        try:
            from .plan_reconcile import _rejection_still_owes
        except Exception:  # noqa: BLE001
            log.exception("could not load the rejection reader")
            return 0
        company_id = str(getattr(ctx, "company_id", "") or "")
        breaks: dict[str, str] = {}
        try:
            task = store.get(task_id)
            from . import tools as kernel_tools
            folder = kernel_tools._job_folder(ctx, task_id)
            if task is not None and folder is not None:
                for name, why in self._contract_breaks_on_disk(
                        task, folder.parent.parent, task_id=task_id):
                    breaks[str(name)] = str(why)
        except Exception:  # noqa: BLE001
            log.exception("could not read the contract of %s", task_id[:8])
        candidates: dict[str, list[Any]] = {}
        try:
            subs = list(store.all_subtasks(parent_id=task_id))
        except Exception:  # noqa: BLE001
            log.exception("could not read the pieces of %s", task_id[:8])
            return 0
        # v2.2.194. A TITLE THAT IS ALREADY OWED STAYS OWED.
        #
        # A failed piece is already in the plan the rescue planner
        # builds. Reviving a piece with the SAME title asks for the same
        # work twice under the same name -- and the plan that names
        # both is REFUSED ("duplicate title"), so the job cannot move at
        # all.
        #
        # Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
        # 2026-10-27: the revive brought back the piece the QC rejected
        # while its FAILED replacement -- the same file, the same title
        # -- was still in the plan, and the whole resume was refused.
        owed_titles: set[str] = set()
        for sub in subs:
            if str(getattr(sub.state, "value", sub.state)) == "failed":
                owed_titles.add(str(getattr(sub, "title", "") or ""))
        for sub in subs:
            state = str(getattr(sub.state, "value", sub.state))
            if state not in (SubtaskState.SUPERSEDED.value,
                             SubtaskState.PASSED.value):
                continue
            names = set()
            # v2.2.285. A SPEC THAT IS NOT A DICT IS AN EMPTY SPEC.
            #
            # This line read the piece's spec with a bare
            # ``(getattr(sub, "spec", None) or {}).get("output_path")``,
            # and a spec that is a STRING has no ``.get`` -- so it raised
            # ``AttributeError: 'str' object has no attribute 'get'``
            # and the WHOLE REVIVE died. The job could not be
            # resumed at all, and the exception was swallowed one
            # level up, so the customer saw "resumed" and nothing
            # happened.
            #
            # Live proof -- the LumiGreet job (8d350c8a), piece
            # f128b7ae, whose spec is the model's own sentence ("URGENT
            # - the manifest still on disk is the OLD rejected
            # revision. Overwrite it now with write_file..."). The
            # reader ``paths.piece_spec`` already existed for exactly
            # this record (v2.2.266); this call site had simply never
            # been moved onto it. ONE reader, and it never raises.
            for raw in (str(getattr(sub, "deliverable_path", "") or ""),
                        str(piece_spec(sub).get("output_path") or "")):
                name = raw.rsplit("/", 1)[-1].strip()
                if name and "." in name:
                    names.add(name)
            if not names:
                continue
            # The title is already owed by a failed piece: the plan will
            # name that one, and a second piece with the same title makes
            # the plan unsubmittable.
            if str(getattr(sub, "title", "") or "") in owed_titles:
                continue
            why = ""
            if state == SubtaskState.SUPERSEDED.value:
                if not _rejection_still_owes(sub, company_id, task_id):
                    continue
                why = REJECTION_STILL_OWES
            else:
                why = ""
                for name in names:
                    if name in breaks:
                        why = breaks[name]
                        break
                if not why:
                    continue
            for name in names:
                candidates.setdefault(name, []).append((sub, why))
        revived = 0
        for name, entries in candidates.items():
            # ONE piece per file. The live job had three pieces pointing
            # at index.html and two at app.js; a plan that replaced all
            # of them would pay for the same fix twice.
            # The OLDEST piece that carries the reviewer's notes comes
            # back: it is the one the reviewer actually talked about,
            # and its notes travel with the replacement.
            entries.sort(key=lambda pair: (
                0 if str(getattr(pair[0], "last_notes", "") or "") else 1,
                float(getattr(pair[0], "created_at", 0) or 0)))
            sub, why = entries[0]
            # v2.2.258. THE REVIEWER'S NOTES ARE THE REVIEWER'S NOTES.
            #
            # The note carried forward used to be the WHOLE of the piece's
            # last note -- which, after one revive, is the kernel's own
            # sentence wrapped around the reviewer's notes. So every round
            # added a level, and the worker was asked to "address EVERY
            # point in the QC feedback" where the feedback was the
            # kernel's sentence and the real defects were at the bottom.
            #
            # Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the
            # notes for backend/src/routes.ts read "the reviewer rejected
            # this file and the file on disk is still the version that
            # was rejected" twice, and then the real verdict.
            # v2.2.316. A VERDICT THAT NAMES NO DEFECT IS NOT WRAPPED.
            #
            # The note a piece carries is the kernel's own fact about the
            # FILE with the reviewer's notes under it. When the reviewer's
            # notes name no defect -- a hollow review, or a note about
            # the REVIEWER's own trouble -- there is nothing to put
            # under it, so the note is the kernel's fact ALONE. The next
            # round then reads "no reviewer's notes" instead of reading
            # a verdict nobody made.
            #
            # Live proof -- the customer's LumiGreet job (44c4247c),
            # measured on the deployed v2.2.315 build, 2026-11-22: three
            # pieces carried "placeholder - not a real review" under the
            # kernel's sentence, and each was told to redo its file with
            # those points in hand.
            notes = actionable_notes(reviewer_notes_only(
                str(getattr(sub, "last_notes", "") or "")))
            note = why
            if notes and notes not in why:
                note = "%s\n\nThe reviewer's notes on the last version:\n%s" % (
                    why, notes)
            try:
                sub.transition(SubtaskState.FAILED, by="kernel", note=note,
                               force=True)
                sub.last_verdict = "fail"
                # v2.2.258. THE NOTE IS THE SAME NOTE, EVERY ROUND.
                #
                # The piece kept the WHOLE note -- the kernel's own
                # sentence wrapped around the reviewer's notes -- and the
                # next round wrapped that again, so the note grew a level
                # per round and the worker was asked to "address EVERY
                # point in the QC feedback" where the feedback was the
                # kernel talking to itself.
                #
                # So the note is rebuilt from two things that do not
                # change: the kernel's fact about the FILE, and the
                # reviewer's notes -- read OUT of the previous note, so
                # the wrapper is never carried forward.
                sub.last_notes = note
                store.save_subtask(sub)
            except Exception:  # noqa: BLE001
                log.exception("could not revive the piece %s",
                              str(getattr(sub, "id", ""))[:8])
                continue
            revived += 1
        return revived

    async def _hand_the_piece_to_the_reviewer(self, task_id: str,
                                               sub: Any) -> bool:
        """Put a piece with the reviewer that was never told.

        v2.2.191. A PIECE WITH A REVIEWER THAT WAS NEVER TOLD.

        The worker said "delivered"; the piece moved to in_qc. The
        reviewer was never told, so no verdict came, so the piece sat in
        in_qc for ever -- the ship gate waits for a verdict nobody is
        going to give, and the job can neither ship nor fail.

        Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
        2026-10-27: the Programmer wrote the new app.js at 16:14:31,
        the piece went to in_qc, the QC's inbox stayed empty, and the
        job sat there.

        The file is already on disk and the machine checks ran when it
        was written, so the piece only needs the REVIEWER now.
        """
        path = str(getattr(sub, "deliverable_path", "") or "")
        if not path:
            try:
                spec = getattr(sub, "spec", None) or {}
                path = piece_output_path(
                    spec if isinstance(spec, dict) else {})
            except Exception:  # noqa: BLE001
                path = ""
        if not path:
            return False
        body = {
            "text": "Deliverable ready for review.",
            "deliverable_path": path,
            "subtask_id": str(getattr(sub, "id", "") or ""),
            "role": "HARNESS",
            "is_final": bool(getattr(sub, "final", False)),
        }
        # v2.2.328. THE REVIEWER GETS THE FILE ON THIS PATH TOO.
        #
        # This hand-over told the reviewer WHERE the file was and gave it
        # NOTHING to read. The QC has no read_file (v2.2.15): the kernel
        # hands it the bytes, and this path never did. The reviewer then
        # says it cannot open the file and refuses to certify what it has
        # not seen -- and the piece is failed for that.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), the
        # deployed v2.2.327 build, 2026-11-22.
        try:
            from .tools import _ReviewCtx, attach_review_input
            # The company the REVIEWER's files live in. The resolver is
            # the authority, and the bus's own company is the fallback:
            # a hand-over with no company cannot resolve a file, and a
            # review of a file nobody can name is a review of nothing.
            company = (self._company_id_for(task_id)
                       or getattr(self, "_company_id", "")
                       or "")
            rctx = _ReviewCtx(
                company, task_id,
                str(getattr(sub, "id", "") or ""), self, self._task_store)
            body = attach_review_input(
                rctx, body, sub,
                str(getattr(sub, "parent_id", "") or task_id or ""))
        except Exception:  # noqa: BLE001
            log.exception("could not attach the deliverable for the "
                          "hand-over of %s", str(getattr(sub, "id", ""))[:8])
        try:
            await self.publish(Message.new(
                from_role="HARNESS", to_role="QC", kind=MessageKind.REQUEST,
                body=body, task_id=task_id,
                company_id=self._company_id_for(task_id) or "",
            ))
        except Exception:  # noqa: BLE001
            log.exception("could not publish the review request for %s",
                          str(getattr(sub, "id", ""))[:8])
            return False
        try:
            sub.deliverable_path = path
            self._task_store.save_subtask(sub)
        except Exception:  # noqa: BLE001
            log.exception("could not record the hand-over of %s",
                          str(getattr(sub, "id", ""))[:8])
        return True

    async def _resume_the_job_in_place(self, task_id: str, store: Any) -> bool:
        """Plan the replacement the failed pieces owe, and carry on.

        v2.2.180. A JOB THAT CANNOT PROGRESS RESUMES IN PLACE.

        The kernel already knows how to build a replacement: the failed
        piece's role, its own FILE and the notes that killed it
        (``failed_piece_replacements`` -- the ONE reader). It submits that
        plan through the kernel's OWN ``submit_plan``, so the pieces are
        created, dispatched and locked exactly as a plan the COO wrote
        would be. The work is still done by workers and still judged by
        the QC; the kernel is only doing the planning the model could not.

        Returns True when the job was resumed (a plan went through).
        """
        # v2.2.299. A REVIVED JOB GETS A FRESH SET OF ASKS.
        #
        # The re-plan counter (v2.2.290) is DURABLE, and it must be: a
        # cap that resets on a restart is not a cap. But a durable cap
        # that survives a REVIVE is a cap that has already been spent.
        #
        # The reset lives in ``_start_a_new_attempt`` -- a module-level
        # function that CANNOT RAISE. This method is BORROWED by the
        # tests' partial buses, and a borrowed method must not demand a
        # state field the borrower does not have: when the reset was
        # written inline it raised AttributeError on a bus without
        # ``_replan_asked``, and the customer's resume died before it
        # could plan anything.
        _start_a_new_attempt(self, task_id)
        # v2.2.206. THE CUSTOMER'S RESUME LIFTS THE ABANDONMENT.
        #
        # The kernel marks a task abandoned when the CEO's fan-out
        # barrier times out three times in a row -- the "no progress"
        # loop. That break is right, and it stays. But it used to be the
        # LAST word: the flag refused every tool call on the task, so
        # the resume -- which is a tool call -- could not plan the
        # replacement, and the customer was told to re-submit the brief.
        # Live proof: the Neuragreet job 13f6a6c9 was abandoned after
        # 815 pieces of real work and could not be resumed at all.
        #
        # The customer asking for the job to carry on IS the answer to
        # "should this job be given up on". So the resume clears the
        # flag -- and the counter with it, because the counter is what
        # abandoned the job, and a job abandoned at three would be
        # abandoned again by the next slow advisor.
        abandoned = getattr(self, "_task_abandoned", None)
        if abandoned is not None and abandoned.pop(task_id, None):
            counters = getattr(self, "_barrier_timeout_count", None)
            if counters is not None:
                counters[task_id] = 0
            save = getattr(self, "_save_state", None)
            if callable(save):
                save()
            log.info("the resume of %s lifted the abandonment: the customer "
                     "asked for this job to carry on", task_id[:8])
        try:
            from .agent import _replacement_rescue_plan
            from .tools import ToolContext, _submit_plan
        except Exception:  # noqa: BLE001
            log.exception("could not load the replacement planner")
            return False
        company_id = (self._company_id_for(task_id)
                      or getattr(self, "_company_id", "") or "")
        try:
            async def _no_ping(reason: str, suggested: str) -> None:
                return None

            ctx = ToolContext(
                role="COO",
                company_id=company_id,
                bus=self,
                tasks=store,
                state={},
                meter=getattr(self, "_meter", None),
                on_ping_user=_no_ping,
                current_task_id=task_id,
            )
        except Exception:  # noqa: BLE001
            log.exception("could not build the context of %s", task_id[:8])
            return False
        # v2.2.188. THE JOB OWNS MORE THAN ITS FAILED PIECES.
        #
        # A piece the reviewer rejected whose file on disk is still the
        # rejected bytes is still owed, and so is a passed piece whose
        # file breaks the deliverable contract. Neither is FAILED, so the
        # planner below found nothing to replace and the resume produced
        # an empty plan -- with the work still owed.
        try:
            revived = self._revive_the_pieces_the_job_still_owes(
                ctx, task_id, store)
        except Exception:  # noqa: BLE001
            log.exception("could not revive the owed pieces of %s",
                          task_id[:8])
            revived = 0
        if revived:
            log.info("the resume of %s took back %d piece(s) the job still "
                     "owes", task_id[:8], revived)
        try:
            # v2.2.318: the company id is needed to find the job's folder,
            # so the owed-file reader can see the assets the job's own
            # manifests name. Without it the rescue plan knew only the
            # customer's words, and a file the deliverable names itself
            # was owed by nobody.
            plan = _replacement_rescue_plan(store, task_id, company_id)
        except Exception:  # noqa: BLE001
            log.exception("could not read the failed pieces of %s", task_id[:8])
            return False
        if not plan:
            return False
        try:
            out = await _submit_plan.fn(
                {"task_id": task_id, "subtasks": plan}, ctx)
        except Exception:  # noqa: BLE001
            log.exception("could not plan the replacement for %s", task_id[:8])
            return False
        if isinstance(out, dict) and out.get("error"):
            log.warning("the kernel could not plan the replacement for %s: %s",
                        task_id[:8], str(out.get("error"))[:200])
            return False
        # v2.2.187. A RESUME THAT DISPATCHES NOTHING IS NOT A RESUME.
        #
        # The plan can go through and still dispatch NO piece: the piece
        # it wanted to revive had already passed, so the READY
        # transition was refused and the plan created work for nobody.
        # The resume then said "the job resumes in place", the job sat
        # in in_progress with nothing to do, and nothing could fail it
        # either -- a job that hangs for ever.
        #
        # Live proof -- the kernel's own stall test, 2026-10-27: the
        # rescue plan named a piece that had already passed, the plan
        # dispatched nothing, and the job was still in_progress when
        # the test ended. An ordinary job on the stall path must still
        # FAIL.
        dispatched = list(out.get("dispatched") or []) if isinstance(out, dict) else []
        deferred = list(out.get("deferred") or []) if isinstance(out, dict) else []
        if not dispatched and not deferred:
            refused = out.get("refused") if isinstance(out, dict) else None
            log.warning(
                "the replacement plan for %s dispatched nothing (%s): the "
                "job cannot resume in place",
                task_id[:8],
                ", ".join(str(r.get("subtask_id") or "")[:8]
                          for r in (refused or [])) or "no pieces")
            return False
        return True

    async def _fail_stalled_task(self, task_id: str, role: str,
                                 tries: int, because: str = "") -> None:
        """Give up on a job nobody is working on, and say so.

        v2.2.349. A failure can be TERMINAL: "this job is finished for
        now, and the kernel must not bring it back by itself". It is the
        state the re-plan cap (v2.2.290) ends in, and the one thing that
        cap was missing: a state that STICKS.

        The caller says so out of band -- it adds the job to
        ``bus._terminal_failures`` for the duration of the call -- because
        the caller is the one that knows WHY the job is being given up
        on, and a borrowed method must not demand a signature the
        borrower does not have. See
        ``_fail_a_job_that_cannot_be_replanned``.

        v2.2.42. The stall watchdog could re-ask a worker forever. A
        worker that cannot produce its file -- a role whose turn keeps
        dying, a brief the role cannot serve -- left the job hanging
        until something else gave up on it. The live eval lost 60
        minutes to one such job.

        So the kernel gives up ON PURPOSE: the job is marked failed,
        the reason is recorded on the job and on the subtasks, and the
        owner is told. A failed job with a reason is a reportable
        outcome; a job that hangs is a silent one.

        The subtasks are closed FIRST, because a finished task has no
        open subtasks (v2.2.39) and the store enforces that on save.

        v2.2.103. A failed CHANGE is not a failed JOB.

        The live Tico Coffee job (``fd52ea79``) proved it. Its revision
        piece died on the STALL path -- "no progress: Programmer never
        produced the file after 3 re-asks" -- and this method failed the
        JOB, which left the customer with a job that could not ship, a
        change they could not ask again for (the API refuses a change
        while a job is running), and the delivered version sitting
        overwritten by the failed attempt.

        So the rule now is: the piece that failed decides. If it is a
        change-request revision -- its spec carries ``change_request``,
        which is how ``changes.open_change_request`` marks one -- the
        change is rolled back (the delivered version is restored, the
        request is recorded as failed, the job goes back to delivered)
        and the JOB is NOT failed. The customer's delivery stands.

        Any other failed piece keeps today's behaviour exactly: the job
        is failed, the reason is recorded, the counter is charged and
        the owner is told.
        """
        from .task import SubtaskState, TaskState

        store = self._task_store
        if store is None:
            return
        reason = (f"no progress: {role} never produced the file after "
                  f"{tries} re-asks (limit {_max_stall_reasks()})")
        # v2.2.159: SAY WHICH PIECE FAILED AND WHY.
        #
        # The reason above is the truth for a WORKER that dropped its
        # assignment. It is NOT the truth for the case the live Tico
        # Coffee brew calculator (job db281b55) hit: the job owed a
        # REVISION, the replacement was never planned, and the job
        # would have been failed with "COO never produced the file" --
        # which names a file nobody was asked to produce and says
        # nothing about the deliverable that actually failed.
        #
        # The customer reads this reason. It has to name the piece and
        # the notes that killed it.
        failed_pieces = failed_piece_replacements(
            store, task_id, hash_reader=self._hash_reader(task_id))
        if failed_pieces:
            names = ", ".join(
                "%s (%s)" % (r["subtask_id"][:8],
                             r["output_path"] or (r["title"] or "no path")[:40])
                for r in failed_pieces)
            notes = "; ".join(
                (r["qc_feedback"] or "no notes").strip().replace("\n", " ")[:300]
                for r in failed_pieces)
            reason = (
                "the piece(s) %s failed and no replacement was planned "
                "after %d re-asks (limit %d): %s"
                % (names, tries, _max_stall_reasks(), notes)
            )
        # v2.2.325. THE FILES THAT ARE FINISHED ARE NAMED.
        #
        # A file whose refusal cap was spent is not planned again (the
        # replacement planner skips it), so it is not in the list above --
        # and the customer would read a reason that does not mention the
        # file that is missing. The reason is the report the customer
        # gets, so it has to name the file.
        exhausted = exhausted_files_for_a_job(store, task_id)
        if exhausted:
            reason = (reason + "; the file(s) %s spent their refusal cap "
                      "and are not being worked on again"
                      % ", ".join(exhausted[:12]))
        # v2.2.290. The caller knows WHY it is giving up, and the customer
        # reads this reason -- so the caller's reason wins over the
        # default one. There is ONE place that ends a job, and the
        # reason it writes is the truth about that job.
        if because:
            reason = because
        try:
            t = store.get(task_id)
        except Exception:  # noqa: BLE001
            t = None
        if t is None or t.state in TaskState.terminal():
            return
        # The pieces that were still in flight. They are the ones that
        # get closed, and they are the ones that say whether this is a
        # CHANGE that failed or the JOB's own work that failed.
        closed: list[Any] = []
        try:
            for sub in store.all_subtasks(parent_id=task_id):
                if sub.state in (SubtaskState.RUNNING, SubtaskState.IN_QC):
                    sub.transition(SubtaskState.FAILED, by="kernel",
                                   note=reason)
                    store.save_subtask(sub)
                    closed.append(sub)
        except Exception:  # noqa: BLE001
            log.exception("stall watchdog: could not close the subtasks "
                          "of %s", task_id[:8])
        # v2.2.103: the revision, if the piece that died was one. The
        # LAST one wins: it is the newest attempt, and it is the one
        # the customer is waiting for.
        revision = None
        for sub in reversed(closed):
            spec = getattr(sub, "spec", None) or {}
            if str(spec.get("change_request") or ""):
                revision = sub
                break
        if revision is not None:
            rolled = self._roll_back_failed_change(task_id, revision, reason,
                                                    store)
            if rolled:
                # The counter is NOT charged: it counts the jobs the
                # watchdog gave up on, and this job was rescued -- the
                # delivered version is live again and the job stands.
                log.warning("stall watchdog: the change on %s did not go "
                            "through -- %s. The delivered version %d is "
                            "live again and the job stands.",
                            task_id[:8], reason,
                            int(rolled.get("version") or 0))
                try:
                    await self.publish(Message.new(
                        from_role="kernel",
                        to_role="CEO",
                        kind=MessageKind.REQUEST,
                        body={
                            "reason": "the change did not go through",
                            "task_id": task_id,
                            "detail": str(rolled.get("detail") or reason),
                            "suggested_action": (
                                "Open the job's Changes area to see what "
                                "happened, and ask again when you are ready."
                            ),
                        },
                        task_id=task_id,
                    ))
                except Exception:  # noqa: BLE001
                    log.exception("stall watchdog: could not notify the "
                                  "owner about the failed change on %s",
                                  task_id[:8])
                return
        # v2.2.180. THE JOB RESUMES IN PLACE.
        #
        # The job is not given up on: the kernel PLANS the replacement the
        # failed pieces owe, and the job carries on. The pieces that passed
        # keep their work, the failed pieces get replacements that carry the
        # reviewer's notes, and the crew does the work it was asked to do.
        #
        # Why this matters -- the cost of NOT having it. A job whose pieces
        # failed could only be recovered by rewinding the whole job (the
        # state of every piece goes back) or by starting a new one (every
        # file is written again). Both throw away work that is already on
        # disk, and both cost the customer a full run of model time to fix
        # one file. The Neuragreet web-app job (13f6a6c9) was rewound
        # twice on the deployed build for exactly this reason, and it was
        # nearly lost: the crew was locked on another job while the
        # watchdog spent its three re-asks, and the job was failed at
        # 07:10:16 with six files already on disk.
        #
        # The kernel can plan this replacement itself -- it already builds
        # it for the force-progress rescue (``_replacement_rescue_plan``),
        # and it is the SAME plan, through the SAME submit_plan, that the
        # COO would have submitted.
        # v2.2.349. THE CAP ENDS IN A STATE THAT STICKS.
        #
        # The re-plan cap (v2.2.290) ends in a STATE: the job FAILS with
        # the truth, because a job that cannot ship must not spin for
        # ever. But the fail path then RESUMED the job in place
        # (v2.2.180) -- and the resume resets the re-plan counter
        # (v2.2.299), so the cap could be spent again, and again, and the
        # job never reached a terminal state at all.
        #
        # Live proof -- the NimbusDesk eval job (9a17eb2c), measured on the
        # deployed v2.2.348 build, 2026-11-25. The gate asked the COO to
        # re-plan three times ("ask 1 of 3" ... "ask 3 of 3"), the cap
        # failed the job at 13:51:02 -- and the SAME tick resumed it::
        #
        #     13:50:47  asked the COO to re-plan it (ask 3 of 3)
        #     13:51:02  the resume of 9a17eb2c starts a new attempt: the
        #                re-plan asks are counted from zero again
        #
        # The job then sat in qc_review for the remaining twenty-seven
        # minutes of its hour, logging "auto-deliver: task 9a17eb2c has
        # FAILED subtask; skipping" every fifteen seconds, and the
        # measurement retired it on timeout instead of the job ending in a
        # state.
        #
        # So the job that SPENT ITS CAP is not resumed by the kernel. The
        # CUSTOMER's resume is a different thing: it is a decision, it
        # goes through ``_resume_the_job_in_place`` directly (the control
        # plane's /api/tasks/<id>/resume), and it starts a new attempt on
        # purpose. The kernel's own revive is a loop, and a loop does not
        # get to reset the cap that ends it.
        _terminal = False
        try:
            _terminal_failures = getattr(self, "_terminal_failures", None)
            _terminal = bool(_terminal_failures) and (
                str(task_id) in _terminal_failures)
        except Exception:  # noqa: BLE001
            _terminal = False
        if (not _terminal) and await self._resume_the_job_in_place(
                task_id, store):
            # The counter is NOT charged: it counts the jobs the watchdog
            # gave up on, and this job was not given up on.
            log.warning("stall watchdog: task %s could not be planned by the "
                        "crew, so the kernel planned the replacement itself "
                        "-- the job resumes in place", task_id[:8])
            return
        try:
            t.transition(TaskState.FAILED, by="kernel", note=reason)
            store.save(t)
        except Exception:  # noqa: BLE001
            log.exception("stall watchdog: could not fail task %s", task_id[:8])
            return
        self.count_crutch("stall_recovery_gave_up", task_id)
        log.warning("stall watchdog: giving up on task %s -- %s",
                    task_id[:8], reason)
        # v2.2.244. ZERO HUMAN IN THE LOOP: the CEO is asked, not a
        # person. The job is marked failed rather than left hanging, and
        # the CEO -- the boss -- is the one who carries it on.
        try:
            await self.publish(Message.new(
                from_role="kernel",
                to_role="CEO",
                kind=MessageKind.REQUEST,
                body={
                    "reason": "no progress",
                    "task_id": task_id,
                    "detail": reason,
                    "suggested_action": (
                        "The worker assigned to this job never produced its "
                        "file and the kernel ran out of things to try, so "
                        "the job is marked failed rather than left hanging. "
                        "Re-run it once the cause is fixed."
                    ),
                },
                task_id=task_id,
            ))
        except Exception:  # noqa: BLE001
            log.exception("stall watchdog: could not notify the owner "
                          "about %s", task_id[:8])

    def _roll_back_failed_change(self, task_id: str, sub: Any, reason: str,
                                  store: Any) -> dict[str, Any] | None:
        """Roll a failed CHANGE back, instead of failing the JOB.

        v2.2.103. The stall path is the THIRD way a revision can fail
        (the QC verdict and the boot recovery are the other two), and it
        was the only one with no rollback: the job was failed and the
        customer was left with a job that could not ship.

        The rollback itself is NOT here: it is
        ``changes.rollback_failed_change``, the ONE implementation, so
        the QC verdict path, the boot recovery and this path cannot
        drift apart. This method only finds the company and calls it.

        Returns the rollback detail, or None when this piece was not a
        change-request revision -- an ordinary failed piece is the
        job's own business and the job really did fail.
        """
        from . import changes as change_contract

        company_id = (self._company_id_for(task_id)
                      or getattr(self, "_company_id", "") or "")
        if not company_id:
            log.warning("stall watchdog: no company for %s, so the failed "
                        "change cannot be rolled back", task_id[:8])
            return None
        try:
            return change_contract.rollback_failed_change(
                company_id, task_id, str(getattr(sub, "id", "") or ""),
                reason, tasks=store)
        except Exception:  # noqa: BLE001
            log.exception("stall watchdog: could not roll the failed change "
                          "on %s back", task_id[:8])
            return None

    def _failed_subtasks(self, task_id: str) -> tuple[list[str], dict[str, str]]:
        """The failed subtasks of a task and the reason each one failed.

        v2.2.20. Used by the stall watchdog when a revision is owed.

        v2.2.82. THE DEFECT: this required ``last_verdict == "fail"``.
        Only the QC writes that field, and only the QC's verdict is a
        *review*. A piece can also fail by the deterministic check, by
        the model-time budget, or by the COO itself -- and those
        failures left ``last_verdict`` empty.

        The live cost: the watchdog DETECTED the stalled Verdem job
        (83f44f0f) and logged "re-asking COO" -- and then this method
        returned nothing, so the recovery returned SILENTLY. The COO
        was never asked. The job hung for ever with a failed piece and
        nobody owing a revision.

        The rule is the same one the watchdog uses to DETECT the stall
        (v2.2.80): **a failed subtask owes a revision, whatever failed
        it.**
        """
        ids: list[str] = []
        feedback: dict[str, str] = {}
        store = getattr(self, "_task_store", None)
        if store is None:
            return ids, feedback
        try:
            subs = store.all_subtasks(parent_id=task_id)
        except Exception:  # noqa: BLE001
            return ids, feedback
        for s in subs:
            state = getattr(s, "state", None)
            state = getattr(state, "value", state)
            if str(state) != "failed":
                continue
            ids.append(s.id)
            feedback[s.id] = _failure_reason(s)
        return ids, feedback

    async def _publish_a_revision_request(self, task_id: str) -> bool:
        """Ask the COO to re-plan a job that owes a revision.

        v2.2.290. ONE REQUEST, TWO CALLERS.

        The stall watchdog has always asked the COO this question. The
        auto-deliver gate asks it too now -- because the gate is the
        thing that KNOWS a job cannot ship while a piece is FAILED, and
        it knows it every fifteen seconds.

        Live proof -- the customer's LumiGreet job (8d350c8a), measured
        on the v2.2.289 build. The gate logged "auto-deliver: task
        8d350c8a has FAILED subtask; skipping" NINETY-ONE times, and
        the kernel said four times that it was "failing the piece so the
        COO can re-plan". The COO was never asked. Not once, in nine
        hours: the company log holds 416,606 lines and the job never
        moved.

        The request says exactly what to do and carries the plan items
        ready to be copied into the next submit_plan call, so the COO is
        not left to work out which file a replacement has to write.
        """
        from .message import Message, MessageKind

        task = None
        getter = getattr(self, "_task_lookup_fn", None)
        if getter is not None:
            try:
                task = getter(task_id)
            except Exception:  # noqa: BLE001
                task = None
        if task is None:
            return False
        spec = task.spec if isinstance(task.spec, dict) else {"text": str(task.spec or "")}
        failed, feedback = self._failed_subtasks(task_id)
        if not failed:
            # The watchdog DETECTED the stall and the recovery found no
            # failed piece to replace. That is a contradiction, and it
            # must be visible: the silent return here is exactly what
            # let the Verdem job hang while the log said "re-asking
            # COO".
            log.warning(
                "stall watchdog: task %s owes a revision but no "
                "failed subtask was found; nobody was re-asked",
                task_id[:8])
            return False
        body = {
            "text": ("Revision needed. A piece of this job failed "
                     "-- the notes for each failed subtask say "
                     "why. Call submit_plan ONCE with a "
                     "replacement subtask per failed subtask: same "
                     "role, same output_path, "
                     "spec.revision_of=<old subtask_id>, "
                     "spec.qc_feedback=<the failure notes "
                     "verbatim>."),
            "task_id": task_id,
            "title": getattr(task, "title", ""),
            "failed_subtask_ids": failed,
            "qc_feedback": feedback,
            "brief": brief_contract.brief_text(spec),
            "shared_brief": spec.get("shared_brief", ""),
            "limits": spec.get("limits", {}),
            "is_revision": True,
            "stall_recovery": True,
        }
        # v2.2.159: NAME THE FILE, and hand over the replacement payload.
        #
        # The request above says "same output_path" and never says WHICH
        # path. The live Tico Coffee brew calculator (job db281b55)
        # proved what that costs: the COO reported it could not work out
        # the path ("there is no edit path to an existing subtask, so
        # deliverable_path cannot be set"), gave up, and the job sat in
        # qc_review with a failed deliverable until the eval gave up on
        # it.
        #
        # The kernel KNOWS the path -- it is the piece's own file, read
        # by the one reader -- so the request says it, and it carries the
        # plan items ready to be copied into the next submit_plan call.
        store = getattr(self, "_task_store", None)
        replacements = failed_piece_replacements(
            store, task_id, hash_reader=self._hash_reader(task_id),
            company_id=str(getattr(self, "_company_id", "") or ""))
        if replacements:
            paths_by_id = {
                r["subtask_id"]: r["output_path"] for r in replacements
            }
            named = "; ".join(
                "%s -> %s" % (sid[:8], p or "(no path declared)")
                for sid, p in paths_by_id.items())
            body["text"] += (
                " The output_path each replacement MUST reuse is: "
                + named + ".")
            body["output_paths"] = paths_by_id
            body["replacements"] = replacements
            body["subtasks"] = replacement_plan_payload(replacements)
        await self.publish(Message.new(
            from_role="HARNESS", to_role="COO", kind=MessageKind.REQUEST,
            body=body, task_id=task_id,
            company_id=self._company_id_for(task_id) or "",
        ))
        return True

    async def _request_a_replan_for_failed_pieces(self, task_id: str) -> bool:
        """Ask the COO to re-plan a job whose piece failed, ONCE.

        v2.2.290. THE KERNEL PROMISES, AND NOW IT ASKS.

        The kernel fails a piece "so the COO can re-plan it". That
        sentence is a PROMISE, and for nine hours the customer's job was
        kept on the strength of it -- while nothing asked the COO
        anything at all.

        So the gate that finds the job blocked asks. It asks ONCE per
        job per window, it counts the asks DURABLY (the bus is
        recreated, and a cap that resets on a restart is not a cap), and
        at the cap it ends in a STATE: the job FAILS with the truth in a
        note, because a job that cannot ship must not spin for ever.

        Returns whether a request was published.
        """
        if not task_id:
            return False
        asked = int(self._replan_asked.get(task_id, 0))
        max_asks = _max_replan_asks()
        if asked > max_asks:
            # The job has already been failed. Asking again is the loop.
            #
            # v2.2.388. A SPENT COUNTER MUST NOT MAKE A LIVE JOB MUTE.
            #
            # That sentence is true of the job the cap failed -- and
            # FALSE of a job that was brought back to life afterwards
            # with the counter still spent. Such a job asks NOTHING (the
            # count is past the cap) and fails NOTHING (the job is not
            # the one the cap failed), so it sits there alive, owing a
            # piece it cannot get, for ever.
            #
            # Live proof -- the operator's own Northwind Labs job
            # (48f3ba8f), round 3, measured on the deployed v2.2.387
            # build, 2026-12-01: the gate asked the COO to re-plan three
            # times ("ask 1 of 3" at 09:51:58, "ask 2 of 3" at 09:57:00,
            # "ask 3 of 3" at 10:02:02), the cap ended in a STATE and the
            # job FAILED -- and a change request brought the job back to
            # life with the count still spent. The NEXT failure produced
            # NO ask at all: the job was alive and mute.
            #
            # So the branch asks the ONE question that matters: is this
            # job still ALIVE? If it is, the cap ends it NOW, with the
            # truth. If it is not, the job is already in a state and there
            # is nothing to do.
            #
            # And it ends it ONCE: the give-up has a marker of its own
            # (v2.2.388), because the cap ends a job once (v2.2.290) and
            # a job that HAS been given up on must not be given up on
            # for ever.
            if (not self._replan_give_up.get(task_id, False)
                    and self._a_live_job_that_owes_a_failed_piece(task_id)):
                self._replan_give_up[task_id] = True
                await self._fail_a_job_that_cannot_be_replanned(task_id)
                self._replan_asked[task_id] = asked + 1
                self._save_state()
            return False
        if asked >= max_asks:
            # v2.2.290. THE CAP ENDS IN A STATE.
            #
            # The COO was asked and did not re-plan. Asking again is the
            # loop. The job cannot ship while a piece is FAILED, so the
            # job FAILS -- with the truth, so the customer is not left
            # waiting for a delivery that is never coming.
            #
            # v2.2.388. The give-up is MARKED, so the job is not given up
            # on twice in one attempt (v2.2.290: the cap ends the job,
            # not ask again).
            self._replan_give_up[task_id] = True
            await self._fail_a_job_that_cannot_be_replanned(task_id)
            # One past the cap: the job is failed and must not be failed
            # again on the next tick.
            self._replan_asked[task_id] = asked + 1
            self._save_state()
            return False
        backoff = _replan_backoff_seconds()
        last = float(self._replan_asked_at.get(task_id, 0.0) or 0.0)
        now = time.time()
        if last and (now - last) < backoff:
            return False
        # v2.2.313. A JOB THAT IS STILL WORKING IS NOT ASKED TO RE-PLAN.
        #
        # The ask is not harmless. The plan the COO writes REPLACES the
        # pieces it names, so an ask fired while twenty workers were
        # writing files ended those twenty turns and threw the work
        # away. A job with one failed piece and twenty pieces in flight
        # is not a job that needs a new plan -- it is a job that needs
        # its workers to finish.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), measured
        # on the v2.2.312 build, 2026-11-22: the gate asked at 01:51:38,
        # the plan superseded twenty RUNNING pieces at 01:52:12, and
        # every one of those workers was told "your subtask is
        # superseded; there is nothing left to do on it". The job's file
        # count did not move for fifteen minutes.
        #
        # So the ask waits for the job to be QUIET. The failed piece is
        # still owed and the job still cannot ship -- but the plan is
        # asked for when there is nothing in flight to throw away.
        # v2.2.388. ONE reader of "still working" -- the ask and the
        # giving-up have to agree on what it means, so both read the
        # SAME method.
        _working = self._the_pieces_still_working(task_id)
        if _working:
            log.info(
                "auto-deliver: task %s has %d piece(s) still working; the "
                "re-plan ask waits for them", str(task_id)[:8], len(_working))
            return False
        published = False
        try:
            published = await self._publish_a_revision_request(task_id)
        except Exception:  # noqa: BLE001
            log.exception("auto-deliver: could not ask the COO to re-plan %s",
                          task_id[:8])
        if published:
            self._replan_asked[task_id] = asked + 1
            self._replan_asked_at[task_id] = now
            self._save_state()
            try:
                self.crutch_counters["replan_requested_for_failed_piece"] = (
                    self.crutch_counters.get(
                        "replan_requested_for_failed_piece", 0) + 1)
            except Exception:  # noqa: BLE001
                pass
            log.info(
                "auto-deliver: task %s has a FAILED piece; asked the COO to "
                "re-plan it (ask %d of %d)",
                task_id[:8], asked + 1, max_asks,
            )
        return published

    def _the_pieces_still_working(self, task_id: str) -> list[Any]:
        """The pieces of a job that are still being worked on.

        v2.2.388. ONE reader of "still working", so the ask and the
        giving-up agree on what it means.

        A piece in ``running`` is a worker writing a file. A piece in
        ``in_qc`` is a review that is owed -- and a review that has been
        owed for longer than the stall window is LOST: the reviewer is
        not coming (v2.2.352). A piece that owns a FOLDER is a check no
        worker can do, so it never counts as work in progress (v2.2.350).
        """
        try:
            from .budgets import default_stall_seconds as _stall_seconds
            _lost_after = float(_stall_seconds())
        except Exception:  # noqa: BLE001
            _lost_after = 420.0
        _now = time.time()
        _working: list[Any] = []
        try:
            for s in (self._task_store.all_subtasks(parent_id=task_id)
                      if self._task_store is not None else []):
                _state = str(getattr(getattr(s, "state", None), "value",
                               getattr(s, "state", "")) or "")
                if _state not in ("running", "in_qc"):
                    continue
                if _piece_owns_a_folder(
                        s, str(getattr(self, "_company_id", "") or ""),
                        str(task_id or "")):
                    continue
                if _state == "in_qc":
                    try:
                        _since = float(getattr(s, "updated_at", 0) or 0) or \
                            float(getattr(s, "created_at", 0) or 0)
                    except (TypeError, ValueError):
                        _since = 0.0
                    if _since and (_now - _since) >= _lost_after:
                        continue
                _working.append(s)
        except Exception:  # noqa: BLE001
            log.exception("could not read the pieces of %s", str(task_id)[:8])
            _working = []
        return _working

    def _a_live_job_that_owes_a_failed_piece(self, task_id: str) -> bool:
        """True when the job is ALIVE and still owes a failed piece.

        v2.2.388. A SPENT COUNTER MUST NOT MAKE A LIVE JOB MUTE.

        The question has three parts, and all three must be true:

        1. THE JOB IS ALIVE. A job that is already in a state (delivered,
           failed, declined, retired) needs nothing.
        2. IT OWES A FAILED PIECE. A job with nothing failed is working.
        3. NOTHING IS IN FLIGHT. The ask waits for the job to be QUIET
           (v2.2.313), and so does the giving-up: a job whose workers are
           still writing is not a job to be given up on.
        """
        from .task import TaskState
        try:
            store = getattr(self, "_task_store", None)
            if store is None:
                return False
            task = store.get(str(task_id or ""))
        except Exception:  # noqa: BLE001
            return False
        if task is None:
            return False
        try:
            if getattr(task, "state", None) in TaskState.terminal():
                return False
        except Exception:  # noqa: BLE001
            return False
        try:
            failed, _feedback = self._failed_subtasks(task_id)
        except Exception:  # noqa: BLE001
            return False
        if not failed:
            return False
        try:
            working = self._the_pieces_still_working(task_id)
        except Exception:  # noqa: BLE001
            return False
        return not working

    async def _fail_a_job_that_cannot_be_replanned(self, task_id: str) -> None:
        """End a job whose piece failed and whose plan nobody would fix.

        v2.2.290. A job that cannot ship must not spin for ever.

        There is ONE place that ends a job -- ``_fail_stalled_task`` --
        and it closes the open pieces, records the reason and tells the
        owner. This method is the caller that knows WHY, so it passes the
        reason and lets that place do the work.
        """
        try:
            failed, feedback = self._failed_subtasks(task_id)
        except Exception:  # noqa: BLE001
            failed, feedback = [], {}
        names = ", ".join(f[:8] for f in failed) or "(none)"
        reason = (
            "the job could not be completed: %d piece(s) of it failed and "
            "the plan was never replaced after %d request(s) to the COO, "
            "so the deliverable is still owed for: %s"
            % (len(failed), int(self._replan_asked.get(task_id, 0)), names)
        )
        if feedback:
            first = sorted(feedback.items())[:2]
            reason += " -- " + "; ".join(
                "%s: %s" % (sid[:8], str(note)[:200]) for sid, note in first)
        # v2.2.349. THE CAP ENDS IN A STATE THAT STICKS. The job that
        # spent its re-plan cap is FAILED and stays failed: the kernel
        # does not resume it in place, because the resume resets the
        # counter and the cap could then be spent for ever.
        #
        # The flag is set for the duration of the call and no longer: the
        # job's own state carries the rest of it, and a job that is
        # FAILED is not revived by anything.
        try:
            _failures = getattr(self, "_terminal_failures", None)
            if _failures is None:
                _failures = set()
                self._terminal_failures = _failures
            _failures.add(str(task_id))
        except Exception:  # noqa: BLE001
            _failures = None
        try:
            await self._fail_stalled_task(
                task_id, "COO", int(self._replan_asked.get(task_id, 0)),
                because=reason)
        except Exception:  # noqa: BLE001
            log.exception("auto-deliver: could not fail the un-replannable "
                          "job %s", task_id[:8])
        finally:
            try:
                if _failures is not None:
                    _failures.discard(str(task_id))
            except Exception:  # noqa: BLE001
                pass

    def _blocked_by_dead_dependency(self, task_id: str) -> list[tuple[str, str]]:
        """The pieces that are blocked on a dependency that cannot pass.

        v2.2.83. Returns ``[(subtask_id, dead_dependency_id), ...]``.
        A dependency that is FAILED or SUPERSEDED will never PASS, and
        a dependency that is not in the table never existed.
        """
        out: list[tuple[str, str]] = []
        store = getattr(self, "_task_store", None)
        if store is None:
            return out
        try:
            subs = store.all_subtasks(parent_id=task_id)
        except Exception:  # noqa: BLE001
            return out
        by_id = {str(getattr(s, "id", "")): s for s in subs}
        for s in subs:
            state = getattr(s, "state", None)
            state = getattr(state, "value", state)
            if str(state) != "blocked":
                continue
            for dep_id in (getattr(s, "depends_on", None) or []):
                dep = by_id.get(str(dep_id))
                if dep is None:
                    out.append((s.id, str(dep_id)))
                    break
                dep_state = getattr(dep, "state", None)
                dep_state = getattr(dep_state, "value", dep_state)
                if str(dep_state) in ("failed", "superseded"):
                    out.append((s.id, str(dep_id)))
                    break
        return out

    async def request_incomplete_set(self, task_id: str, subtask: Any,
                                     missing: list[str],
                                     round_id: str | None = None) -> bool:
        """Tell the worker its deliverable SET is not finished.

        v2.2.59. The kernel refuses to hand a half-written set to the
        reviewer, and it tells the worker what is missing. The worker
        reads that and ends its turn anyway.

        Live symptom: the Tico Coffee landing page (59861840). The
        Programmer wrote ``index.html``, was told "still missing
        styles.css, app.js", and ended the turn. The job then sat for
        the full stall threshold (18 minutes) before the watchdog
        re-asked it -- and the watchdog only asks for a HAND-OVER, not
        for the missing files.

        So the kernel asks itself, as soon as it knows the set is
        incomplete. The message goes into the worker's inbox and starts
        a turn when the current one ends: the worker knows the file
        names, the paths, and that the set -- not the file -- is the
        deliverable.

        Bounded: at most ``MAX_SET_ASKS`` per subtask, so a worker that
        cannot write the missing files does not spin forever.

        v2.2.104. The files are named BY PATH ("jobs/<id>/app.js"): a
        bare name is not something a worker can write, and the path it
        has to write is the path it must be told. The bare names stay
        in ``missing_files`` -- the key other parts of the kernel read.

        v2.2.147. This is the ONE publisher of the "which file is owed"
        ask, and it is bounded by the cap in ``set_nudges``: three asks
        per FILE, counted in ROUNDS, on the JOB. The agent's
        force-progress gate delegates here instead of publishing its own
        copy, so there is one instruction, one counter, and one cap --
        and the cap survives the bus being recreated, which the old
        in-memory ``MAX_SET_ASKS`` did not.
        """
        from .message import Message, MessageKind

        if not missing or subtask is None:
            return False
        sub_id = str(getattr(subtask, "id", "") or "")
        if not sub_id:
            return False
        role = str(getattr(subtask, "assigned_to", "") or "")
        if not role:
            return False
        # v2.2.147. THE CAP IS JOB-SCOPED, PER FILE, AND COUNTED IN ROUNDS.
        #
        # This ask is the one that REACHES THE WORKER, and until v2.2.147
        # the only bound on it was ``MAX_SET_ASKS`` -- a per-subtask
        # counter held IN MEMORY on this bus instance. The bus is
        # recreated, so the counter reset, and the live job (task
        # ``1ae2a1bb``) was asked **1,311** times for a file whose name
        # was a SENTENCE. ``MAX_SET_ASKS`` is 5: the counter reset 262
        # times and the runaway was never bounded.
        #
        # v2.2.146 added a cap to the AGENT's copy of this same message,
        # so the product had two publishers of one instruction and one
        # cap on one of them. That is how a "capped" ask still looped
        # 1,311 times: the capped publisher was not the one looping.
        #
        # Now there is ONE publisher (the agent's force-progress gate
        # delegates here) and ONE counter, on the JOB, so it survives
        # the bus being recreated.
        company_id = (self._company_id_for(task_id)
                      or getattr(self, "_company_id", "") or "")
        state: dict[str, Any] = {}
        state_read = False
        try:
            from .tools import _declared_set_for_subtask
            state = _declared_set_for_subtask(
                company_id, str(task_id or ""), subtask, self._task_store)
            state_read = True
        except Exception:  # noqa: BLE001
            log.exception("could not read the set of %s",
                          str(task_id or "")[:8])
            state = {}
        task = None
        try:
            if self._task_store is not None:
                task = self._task_store.get(str(task_id or ""))
        except Exception:  # noqa: BLE001
            task = None
        # v2.2.309. AN ORPHAN PIECE IS NEVER ASKED FOR A FILE.
        #
        # The ask's cap is stored ON THE JOB (``set_nudges.counts``), so
        # for a piece whose job is not in the store the cap can never be
        # written -- ``record()`` refuses to count a job it cannot find
        # -- and the ask repeats for ever. The worker is woken again
        # and again for work that can never land.
        #
        # So the ask asks the ONE reader first: is this piece still the
        # work of a job that is still open? A guard that fails open is
        # how a dead job's work keeps burning the customer's money.
        try:
            parent_live = bool(
                self._task_store.parent_job_is_live(task_id)
                if self._task_store is not None else False)
        except Exception:  # noqa: BLE001
            parent_live = False
        if not parent_live:
            log.warning(
                "set ask: %s is not asked for %s -- its job %s is not in the "
                "store, so the piece is an orphan",
                str(sub_id)[:8], ", ".join(str(m) for m in (missing or [])[:3]),
                str(task_id or "")[:12])
            return False
        names: list[str] = []
        paths: list[str] = []
        for raw in missing:
            entry = str(raw or "").strip()
            if not entry:
                continue
            if "/" in entry:
                paths.append(entry)
                names.append(entry.rsplit("/", 1)[-1])
            else:
                names.append(entry)
                try:
                    from .tools import _declared_file_path
                    path = _declared_file_path(str(task_id or ""), entry)
                except Exception:  # noqa: BLE001
                    path = ""
                if path:
                    paths.append(path)
        # The declared set is read from the DISK, so it is what is TRUE.
        # The argument is what the caller believes -- and a caller that
        # believes wrong must not make the kernel ask for a file that
        # is already there. So the state wins whenever it could be
        # read, INCLUDING when it says that nothing is missing.
        declared_paths = [str(p) for p in (state.get("missing_paths") or [])]
        if state_read:
            paths = declared_paths
            # The names are the paths' names: the body must not carry one
            # list from the argument and another from the state.
            names = [p.rsplit("/", 1)[-1] for p in paths]
        if not paths:
            # Nothing to name. An ask without a file is a turn spent for
            # nothing, so there is no ask.
            return False
        counts = set_nudges.counts(task)
        plan = set_nudges.plan({"missing_paths": paths}, counts)
        capped = plan["capped"]
        remaining = plan["remaining"]
        if not remaining:
            # Every file the set is missing has been asked for too often.
            # Asking again is the loop; the kernel stops.
            log.warning(
                "set ask: %s has been asked for %s too often -- not asking "
                "again (the piece is failed by the agent's force-progress "
                "gate)", sub_id[:8], ", ".join(capped),
            )
            return False
        if round_id and round_id in set_nudges.rounds_for(task, remaining[0]):
            # The SECOND publisher in this round. The worker already has
            # this ask; sending it again would charge the worker twice
            # for one piece of information.
            return False
        # v2.2.105. The wording is the ONE builder's.
        #
        # This ask is what the worker reads on the next wake-up, and it
        # used to say "Write EVERY missing file" -- which is TWO actions
        # at once. The live job (c2dc804d) shows what a model does with
        # that: it picked the file it already had, wrote it again, and
        # the set was never finished.
        #
        # So the ask says ONE thing now: the FIRST file that does not
        # exist yet, by path. It is the SAME string the write refusal
        # produces, because both are the ONE builder.
        text = ""
        try:
            from .tools import _one_thing_to_do
            # The capped files are dropped from the ASK: they are still
            # missing, but the kernel has stopped naming them, and the
            # ask must never call a file "on disk" that is not.
            _ask_state = dict(state or {})
            _ask_state["missing_paths"] = list(remaining)
            text = _one_thing_to_do(_ask_state)
        except Exception:  # noqa: BLE001
            log.exception("could not build the set ask for %s",
                          str(task_id or "")[:8])
            text = ""
        if not text:
            # The set could not be read. The ask still has to say what
            # to write, so it falls back to the files it was given.
            text = (
                "Your deliverable is a SET of files and it is not finished. "
                f"Still missing: {', '.join(paths or names)}. Write EVERY missing "
                "file (one write_file call per file, into the job folder), "
                "then hand the set over to the QC. The set is the "
                "deliverable: a page that references a stylesheet or script "
                "you did not write is not finished."
            )
        body: dict[str, Any] = {
            "subtask_id": sub_id,
            "task_id": task_id,
            "title": getattr(subtask, "title", ""),
            "spec": getattr(subtask, "spec", None),
            "redispatch": True,
            "text": text,
            "missing_files": list(names),
            "missing_paths": list(paths),
        }
        if round_id:
            body["round"] = str(round_id)
        try:
            await self.publish(Message.new(
                from_role="HARNESS", to_role=role,
                kind=MessageKind.REQUEST, body=body, task_id=task_id,
                company_id=self._company_id_for(task_id) or "",
            ))
        except Exception:  # noqa: BLE001
            log.exception("could not ask %s to finish its deliverable set",
                          role)
            return False
        # v2.2.147: the ask is COUNTED, here, where it is published. One
        # publisher, one counter, on the JOB -- so the count survives the
        # bus being recreated.
        set_nudges.record(self._task_store, str(task_id or ""),
                          str(remaining[0]), role, round_id or None)
        log.info("asked %s to finish the deliverable set for %s -- missing: %s",
                 role, sub_id[:8], ", ".join(remaining))
        return True

    async def request_consistency_fix(self, task_id: str, subtask: Any,
                                       problems: list[str],
                                       round_id: str | None = None) -> bool:
        """Tell the worker its deliverable's files do not hang together.

        v2.2.68. The same shape as ``request_incomplete_set``, and for the
        same reason: a deliverable that is not ready is not a FAILED
        deliverable. The worker is told exactly what disagrees and gets
        to fix it.

        Live symptom: the Tico Coffee landing page (fd52ea79) was built
        by one Programmer in one turn and the three files disagreed about
        class names -- the page used ``.container`` where the stylesheet
        had ``.wrap``. The QC found it and failed it, and the revision
        turn then burned 16 model iterations re-deriving the mismatch by
        hand, because the worker had no cheap way to know that its own
        deliverable did not hang together.

        Bounded: at most ``MAX_SET_ASKS`` per subtask, the same bound as
        the incomplete-set asks -- every ask starts a turn, so this has to
        be finite.

        v2.2.104. AN INCOMPLETE SET IS NEVER THIS MESSAGE.

        "The files do not hang together" is a statement about files
        that ARE there. A set that is missing a file has nothing to
        disagree with, and the checker does not say "a file is
        missing" -- it says the missing file "is not part of the
        deliverable", which is a DEFECT statement about a set that is
        merely UNFINISHED.

        Live proof: the Verdem Coffee landing page (task ``dc1c9104``).
        The worker wrote ``index.html``; the set was missing
        ``app.js``; the checker called ``app.js`` "not part of the
        deliverable" and told the worker to "write the file again". The
        worker rewrote ``index.html`` four times, never wrote
        ``app.js``, and the job shipped nothing.

        So this method asks the ONE decision first, and an incomplete
        set is answered by ``request_incomplete_set`` -- the ask that
        says "write the missing files" -- and NEVER by this one.
        """
        from .message import Message, MessageKind

        if not problems or subtask is None:
            return False
        sub_id = str(getattr(subtask, "id", "") or "")
        if not sub_id:
            return False
        action, items = self.deliverable_set_action(task_id, subtask)
        if action == "missing":
            log.info("the deliverable set of %s is not finished -- asking "
                     "for the missing files, not for a consistency fix",
                     sub_id[:8])
            return await self.request_incomplete_set(task_id, subtask, items,
                                                    round_id=round_id)
        asks = getattr(self, "_consistency_asks", None)
        if asks is None:
            asks = {}
            self._consistency_asks = asks
        if asks.get(sub_id, 0) >= MAX_SET_ASKS:
            return False
        asks[sub_id] = asks.get(sub_id, 0) + 1
        role = str(getattr(subtask, "assigned_to", "") or "")
        if not role:
            return False
        listed = "; ".join(str(p) for p in problems[:10])
        body: dict[str, Any] = {
            "subtask_id": sub_id,
            "task_id": task_id,
            "title": getattr(subtask, "title", ""),
            "spec": getattr(subtask, "spec", None),
            "redispatch": True,
            "text": (
                "Your deliverable is a SET of files and the files do not "
                "hang together. Fix this and write the file again: "
                f"{listed}. Every class the page uses must have a rule in "
                "the stylesheet, every selector the script queries must "
                "exist in the page, and the page must load only files "
                "that are part of the deliverable. Use ONE vocabulary "
                "across the HTML, the CSS and the JS."
            ),
            "problems": [str(p) for p in problems[:10]],
        }
        try:
            await self.publish(Message.new(
                from_role="HARNESS", to_role=role,
                kind=MessageKind.REQUEST, body=body, task_id=task_id,
                company_id=self._company_id_for(task_id) or "",
            ))
        except Exception:  # noqa: BLE001
            log.exception("could not ask %s to fix its deliverable", role)
            return False
        log.info("asked %s to fix its deliverable for %s -- %s",
                 role, sub_id[:8], listed[:200])
        return True

    def _file_on_disk(self, task_id: str, path: str) -> bool:
        """True when the deliverable really is on disk.

        v2.2.51. The hand-off asks a worker to send a file to the QC, so
        the file has to be there. Asking for a hand-off of a file that
        was never written starts a turn that cannot end -- which is how
        a job sits in qc_review forever.

        The resolution is the SAME one ``write_file`` used, so the
        kernel looks where the worker actually wrote.
        """
        if not path:
            return False
        try:
            from .tools import _resolve_workspace_file
            p = _resolve_workspace_file(self._company_id or "", path, task_id)
            return bool(p is not None and p.exists())
        except Exception:  # noqa: BLE001
            return False

    def _revision_target_unchanged(self, task_id: str,
                                   spec: dict[str, Any]) -> bool:
        """Has the file the customer asked about changed since the version
        they asked to change?

        v2.2.105. A revision piece records the path of the ENTRY file --
        that is the file it produces -- so a revision that changed the
        WRONG file looks like progress to every rule that looks at that
        path.

        Live proof: the Tico Coffee job (``fd52ea79``). The customer
        asked for a change in ``styles.css``. The revision worker
        rewrote ``index.html`` four times and never touched
        ``styles.css``. The stall watchdog saw the entry file change,
        said "it is working", and never re-asked it -- so the job could
        neither ship nor fail, the customer could not ask for anything
        else, and the job sat there for hours.

        The test is the file the change was asked ABOUT, against the
        BASE VERSION the customer had: if that file still says what the
        base version said, the change has not been made.

        The target comes from the piece's own spec: ``target_file`` when
        the piece was created with it (v2.2.105), and otherwise from the
        CUSTOMER'S OWN WORDS, which the piece carries as
        ``qc_feedback`` -- so a revision created before this rule existed
        is still judged by the file it was about.
        """
        name = str(spec.get("target_file") or "").strip()
        if not name:
            try:
                from .changes import _named_target_file
                declared = ((spec.get("deliverable_spec") or {})
                            .get("required_files") or [])
                name = _named_target_file(
                    str(spec.get("qc_feedback") or ""), declared)
            except Exception:  # noqa: BLE001
                name = ""
        if not name:
            return False
        company_id = (self._company_id_for(task_id)
                      or getattr(self, "_company_id", "") or "")
        try:
            from .changes import base_version_of
            base = base_version_of(company_id, task_id, spec)
        except Exception:  # noqa: BLE001
            try:
                base = int(spec.get("base_version") or 0)
            except (TypeError, ValueError):
                base = 0
        if base <= 0:
            return False
        try:
            from .changes import version_files
            before = version_files(company_id, task_id, base)
        except Exception:  # noqa: BLE001
            return False
        # v2.2.374: THE PATH OF THE FILE, not its name.
        #
        # The BEFORE is keyed by the path inside the snapshot folder, and
        # the AFTER is at the path inside the job folder. A file in a
        # SUBFOLDER is at neither of the two paths the name alone builds,
        # so the BEFORE came back empty -- and a revision that had done
        # the work was judged as work not done, because a file that is
        # not there reads as "unchanged".
        target_rel = ""
        try:
            from .changes import the_target_path
            target_rel = the_target_path(spec, str(task_id or ""))
        except Exception:  # noqa: BLE001
            target_rel = ""
        key = target_rel or str(name).split("/")[-1]
        old = before.get(key)
        if old is None:
            return False
        try:
            from .tools import _resolve_workspace_file
            rel = "jobs/%s/%s" % (task_id, key)
            p = _resolve_workspace_file(company_id, rel, task_id)
            if p is None or not p.exists():
                return True
            current = p.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            return False
        return current == old

    def _unchanged_revision_items(self, tasks: list[dict[str, Any]],
                                  subs: list[dict[str, Any]],
                                  now: float,
                                  stall_seconds: float) -> list[dict[str, Any]]:
        """The running revisions whose file is still the QC's version.

        v2.2.86. A revision piece is created with the path of the file
        it replaces, so the watchdog sees "a worker with a file" and
        says "it is working". But the file on disk is the version the
        QC already ruled on: **the work has not been redone**.

        Live proof: the Tico Coffee job (fd52ea79). The revision piece
        (e94f366c) was re-dispatched at 00:39:37 and the Programmer's
        turn was interrupted by a deploy. The piece stayed ``running``
        with the OLD file at its path -- and every watchdog rule said
        "a worker with a file is working", so nobody asked it again.
        The job sat there with no version 2, and the change request
        stayed "working" for ever.

        This is the ONE case the watchdog has to look at the file for,
        because the record cannot tell the two versions apart: the
        piece records the PATH, not what is at it.

        The test is the hash, for the same reason the QC's verdict is
        tied to a hash: a verdict is about a piece of content, and
        "did the work change?" is a question about content.
        """
        out: list[dict[str, Any]] = []
        by_parent: dict[str, list[dict[str, Any]]] = {}
        for s in subs or []:
            by_parent.setdefault(str(s.get("parent_id") or ""), []).append(s)
        for t in tasks or []:
            if str(t.get("state") or "") != "in_progress":
                continue
            task_id = str(t.get("id") or "")
            for s in by_parent.get(task_id, []):
                if str(s.get("state")) != "running":
                    continue
                spec = s.get("spec") if isinstance(s.get("spec"), dict) else {}
                if not str(spec.get("revision_of") or ""):
                    continue
                reason = "the revision was not redone"
                if str(spec.get("change_request") or ""):
                    # v2.2.105: a CUSTOMER change is judged on the file
                    # the customer asked about, not on the entry file.
                    #
                    # The entry file is the file the piece produces, so a
                    # revision that changed the WRONG file looks exactly
                    # like a revision that did the work. The Tico Coffee
                    # job sat in in_progress for hours because of it.
                    if not self._revision_target_unchanged(task_id, spec):
                        continue
                    reason = ("the file the customer asked about was not "
                              "changed")
                else:
                    path = str(s.get("deliverable_path") or "")
                    if not path:
                        continue
                    # The rule reads the piece from the store: the hash
                    # test needs the piece's OWN record (its qc_content_hash
                    # and the piece it revises), not the flat table row.
                    #
                    # v2.2.121: this piece's spec says WHICH piece it
                    # revises; the spec of THAT piece says what the
                    # deliverable is (a set of files, or one document),
                    # and the fingerprint has to be computed with it --
                    # the stored hash was computed with it.
                    try:
                        sub = self._task_store.get_subtask(
                            str(s.get("id") or ""))
                    except Exception:  # noqa: BLE001
                        sub = None
                    if sub is None:
                        continue
                    if self._revision_still_unchanged(task_id, sub, path) is None:
                        # The file HAS changed: the worker redid the work
                        # and the hand-off is all that is left.
                        continue
                try:
                    since = float(s.get("updated_at") or 0.0)
                except (TypeError, ValueError):
                    since = 0.0
                waited = (now - since) if since else 0.0
                if not since or waited < stall_seconds:
                    # The worker may simply be mid-turn. A piece that
                    # has not been running long enough is not a stall.
                    continue
                out.append({
                    "task_id": task_id,
                    "phase": "in_progress",
                    "role": str(s.get("assigned_to") or "") or "Programmer",
                    "reason": reason,
                    "waited": waited,
                    "redispatch_subtask": True,
                    "redispatch_with_file": True,
                })
        return out

    def _settle_an_orphan_piece(self, task_id: str, sub: Any) -> bool:
        """Drop a piece the plan does not own and nobody is working on.

        v2.2.347. A piece in ``running`` that the current plan does not
        name, and that has produced no hand-over, is an orphan with
        nobody on it. The watchdog found it -- that is why it is here --
        and the plan filter will not let the recovery re-ask it. So the
        kernel drops it, the way the reconciler drops the pieces a plan
        dropped: the piece is superseded, with the reason on its
        history.

        The job is then free to ship what it has, or to fail, and the
        delivery gate stops refusing it for a piece that nobody is
        working on.
        """
        try:
            from .task import SubtaskState
            state = str(getattr(sub.state, "value", sub.state) or "")
            if state != "running":
                return False
            was = state
            sub.state = SubtaskState.SUPERSEDED
            sub.updated_at = time.time()
            history = getattr(sub, "history", None)
            if isinstance(history, list):
                history.append({
                    "at": time.time(), "from": was, "to": "superseded",
                    "by": "kernel",
                    "note": ("dropped by the current plan: the worker "
                             "produced no file and the plan does not own "
                             "this piece, so nobody is working on it"),
                })
            store = getattr(self, "_task_store", None)
            if store is not None:
                store.save_subtask(sub)
            log.warning(
                "stall watchdog: the piece %s is running, the plan does not "
                "name it and the worker produced no file -- dropping it so "
                "the job is not waiting for a worker that is not there",
                str(getattr(sub, "id", ""))[:8])
            self._stall_settled[task_id] = (
                int(self._stall_settled.get(task_id, 0) or 0) + 1)
            return True
        except Exception:  # noqa: BLE001
            log.exception("stall watchdog: could not drop the orphan piece %s",
                          str(getattr(sub, "id", ""))[:8])
            return False

    async def _publish_stall_recovery(self, task_id: str, role: str,
                                       reason: str = "",
                                       redispatch: bool = False,
                                       with_file: bool = False,
                                       include_ready: bool = False) -> bool:
        """Ask ``role`` to pick ``task_id`` up again.

        v2.2.84. Returns whether a message was ACTUALLY published.

        The watchdog's budget counts the re-asks that HAPPENED. A
        recovery that finds nothing to act on did not re-ask anybody,
        so it must not be charged -- and the log must say so.

        Live proof: the Verdem job (83f44f0f). The recovery required a
        QC verdict, so it found no failed piece and returned silently
        (v2.2.82). The watchdog had already charged the job for those
        phantom re-asks, so when the recovery started working the job
        was already over its cap and the kernel gave up on it.
        """
        from .message import Message, MessageKind

        task = None
        getter = getattr(self, "_task_lookup_fn", None)
        if getter is not None:
            try:
                task = getter(task_id)
            except Exception:  # noqa: BLE001
                task = None
        if task is None:
            return False
        spec = task.spec if isinstance(task.spec, dict) else {"text": str(task.spec or "")}

        if redispatch:
            # v2.2.28: the worker never produced a file. Send the
            # assignment again so the role can pick it up.
            #
            # v2.2.48: ``with_file`` is the OTHER case -- the worker
            # DID write the file and never handed it over. The QC
            # cannot review what it was never told about, so the
            # subtask goes back to the worker with the path, and the
            # only thing left to do is the hand-off.
            #
            # v2.2.66: the pieces the LOCKED PLAN names are the pieces
            # that are the job's work. See the filter below.
            #
            # v2.2.81: the SAME rule the reconciler uses -- "the plan
            # does not name it" only makes a piece an ORPHAN if it is
            # OLDER than the plan. A piece created AFTER the plan was
            # submitted was added on purpose.
            #
            # Live proof: the Tico Coffee job (fd52ea79). A customer
            # change request created a revision subtask AFTER the plan
            # was locked -- the kernel creates it, on purpose. The
            # watchdog's filter dropped it (the plan does not name it),
            # so the revision sat READY for ever and the job -- which
            # the change request had re-opened -- could neither finish
            # nor fail. The reconciler already had the right rule
            # (``plan_created_at``); the watchdog had a different one.
            # One rule, one module.
            plan_ids: set[str] | None = None
            plan_cutoff = 0.0
            all_subs = (self._task_store.all_subtasks(parent_id=task_id)
                        if self._task_store is not None else [])
            try:
                from . import plan_reconcile as plan_reconcile
            except Exception:  # noqa: BLE001
                log.exception("stall watchdog: could not load the "
                              "reconciler")
                plan_reconcile = None  # type: ignore[assignment]
            plan = self._existing_plans.get(task_id)
            if plan and plan_reconcile is not None:
                try:
                    plan_ids = plan_reconcile.plan_subtask_ids(plan)
                    plan_cutoff = plan_reconcile.plan_created_at(
                        plan, all_subs)
                except Exception:  # noqa: BLE001
                    log.exception("stall watchdog: could not read the plan "
                                  "for %s", task_id[:8])
                    plan_ids = None
                    plan_cutoff = 0.0
            # v2.2.191. A PIECE WITH A REVIEWER THAT WAS NEVER TOLD.
            #
            # A piece can reach "in_qc" without the reviewer ever being
            # told: the worker called update_task(status="delivered") and
            # ended its turn. The piece then sat in in_qc for ever -- the
            # ship gate waits for a verdict nobody is going to give, and
            # the job can neither ship nor fail.
            #
            # The evidence is on the piece: a piece that was REALLY handed
            # over has its deliverable_path recorded, because the kernel
            # sets it when the hand-over is made. A piece in in_qc with
            # NO deliverable_path was never handed over.
            #
            # Live proof -- the Neuragreet web-app job (13f6a6c9),
            # deployed 2026-10-27: the Programmer wrote the new app.js at
            # 16:14:31 and the piece went to in_qc; the QC's inbox stayed
            # empty and the job sat there.
            for s in all_subs:
                if str(getattr(s.state, "value", s.state)) != "in_qc":
                    continue
                if str(getattr(s, "deliverable_path", "") or ""):
                    continue
                try:
                    handed = await self._hand_the_piece_to_the_reviewer(
                        task_id, s)
                except Exception:  # noqa: BLE001
                    log.exception("stall watchdog: could not put %s with "
                                  "the reviewer", str(s.id)[:8])
                    continue
                if handed:
                    log.warning(
                        "stall watchdog: piece %s was with a reviewer that "
                        "was never told -- handing it over now",
                        str(s.id)[:8])
            published = False
            for s in all_subs:
                # v2.2.81: a READY subtask can be re-dispatched too.
                #
                # The dispatch was lost (a deploy interrupted the
                # worker's turn, or the message was swallowed), so the
                # subtask never started and nobody is working on it. The
                # worker gets the assignment again, and the subtask
                # moves to RUNNING so the state is honest.
                _sstate = str(s.state.value)
                if _sstate != "running" and not (
                        include_ready and _sstate == "ready"):
                    continue
                # v2.2.66: the locked plan is the plan, and the watchdog
                # must not work against it.
                #
                # The live failure: a job whose plan names a piece that
                # has since been superseded kept a SECOND, running piece
                # that no plan names. The watchdog re-dispatched that
                # orphan every 18 minutes -- and because the company's
                # workers are a shared pool, it pulled the Programmer
                # away from the job the customer was actually waiting
                # for. The other job's file was never written, and both
                # jobs stalled.
                #
                # So: when the task has a locked plan, the watchdog only
                # re-dispatches the pieces that plan names. A job with
                # NO plan is unchanged -- there is nothing else to
                # enforce.
                #
                # v2.2.81: with ONE exception -- a piece that the plan
                # does not name, that was created AFTER the plan was
                # submitted, and that is in a state the reconciler
                # would have superseded if it were older. That piece
                # was ADDED ON PURPOSE (the kernel creates a revision
                # subtask for a customer change request), so the
                # watchdog must not drop it.
                #
                # The state matters: a RUNNING piece is not the
                # reconciler's business, and the watchdog must not
                # steal a worker from one (v2.2.66). Without a cutoff
                # we cannot tell "left over" from "added on purpose",
                # so we keep the strict rule -- exactly as the
                # reconciler does.
                if plan_ids is not None and str(s.id) not in plan_ids:
                    # v2.2.347. A PIECE THE PLAN DOES NOT OWN, THAT
                    # NOBODY IS WORKING ON, IS AN ORPHAN -- AND IT IS
                    # SETTLED HERE.
                    #
                    # The plan filter below exists to stop the watchdog
                    # working against the locked plan: a piece the plan
                    # does not name is left over, and re-asking it steals
                    # a worker from the job that is actually waiting.
                    #
                    # But a RUNNING piece that has produced no file and
                    # that the plan does not own is a different animal:
                    # nobody is working on it (the watchdog is here
                    # because of it), it has been stuck for the stall
                    # window, and a piece in `running` blocks the
                    # delivery gate ("a piece QC has not ruled on") for
                    # ever. So the job can neither ship nor fail -- and
                    # the recovery cannot re-ask it, because the plan
                    # filter says no.
                    #
                    # Live proof -- the Beacon & Form eval job
                    # (aaac9fdc), measured on the build that ships,
                    # 2026-11-25: the Programmer's piece d6801308 was
                    # running with no hand-over, the plan did not name
                    # it, so the recovery published nothing -- and it
                    # published nothing again every thirty seconds for
                    # the last thirteen minutes of the job's hour. The
                    # job sat in in_progress with every declared file on
                    # disk until the runner gave up on it.
                    #
                    # So the piece is SETTLED: it is dropped, the way the
                    # reconciler drops the pieces a plan dropped. The
                    # file it may have written stays where it is; what
                    # matters is that the job is no longer waiting for a
                    # worker that is not there.
                    if (_sstate == "running"
                            and plan_cutoff
                            and not str(getattr(s, "deliverable_path", "")
                                       or "")):
                        # v2.2.347. A SETTLE IS NOT A RE-ASK.
                        #
                        # The budget counts the re-asks that HAPPENED
                        # (v2.2.84), and a settle asks nobody anything, so
                        # the recovery still reports "nothing was
                        # published" and the job is not charged. What it
                        # DID do is change the state of the stuck thing,
                        # and the watchdog is told that separately -- the
                        # two facts have different consequences, so they
                        # are two facts.
                        self._settle_an_orphan_piece(task_id, s)
                        continue
                    orphanable = (getattr(plan_reconcile, "ORPHANABLE", ())
                                  if plan_reconcile is not None else ())
                    if not plan_cutoff or _sstate not in orphanable:
                        continue
                    try:
                        _created = float(getattr(s, "created_at", 0.0) or 0.0)
                    except (TypeError, ValueError):
                        _created = 0.0
                    if _created < plan_cutoff:
                        continue
                # v2.2.81: a READY piece is EXEMPT from the
                # "already has a deliverable" skip.
                #
                # The skip exists for a RUNNING piece that produced a
                # file: there is nothing to re-do, only a hand-off. A
                # READY piece has not been worked on at all -- and its
                # ``deliverable_path`` is either empty or the path of
                # the PREVIOUS version, because a customer change
                # request points the new piece at the file it
                # replaces.
                #
                # Without this exemption the Tico Coffee revision
                # (fd52ea79) would have been dropped by the very rule
                # that was meant to protect finished work.
                if _sstate != "ready" and s.deliverable_path and not with_file:
                    continue
                spec = s.spec if isinstance(s.spec, dict) else {}
                # v2.2.51: the path the worker DECLARED is the path the
                # kernel must use. A worker that wrote the file and
                # never reported it leaves ``deliverable_path`` empty --
                # and that is precisely the failure this hand-off exists
                # to fix. Asking for a hand-off without the path asks
                # the worker to start over on a file it already wrote.
                # v2.2.153: the ONE reader for a piece's file. The plan
                # may have put the path in spec.requirements.output_path,
                # and a blind reader here asked the worker to start over
                # on a file it had already written under another name.
                path = str(s.deliverable_path or "") or piece_output_path(spec)
                # v2.2.106. A REVISION that is re-asked gets a FRESH
                # assignment.
                #
                # The assignment a revision worker reads is DERIVED from
                # the contract (the customer's words, the file set, the
                # base version). The CONTRACT does not change, but the
                # RENDERING does -- and a piece carries the rendering it
                # was created with.
                #
                # Live proof: the Tico Coffee job (fd52ea79). The
                # revision piece 0c62cfaa was created before v2.2.105,
                # so its assignment said "WRITE TO THIS ONE PATH:
                # index.html" while the customer had asked for a change
                # in styles.css. The re-dispatch republished the STORED
                # spec, so the worker was told the wrong thing again on
                # every re-ask: the job could neither ship nor fail.
                #
                # So the re-dispatch re-renders it. The customer's words
                # and the file set are untouched -- only the wording
                # comes up to date.
                _spec = spec
                if str(spec.get("revision_of") or ""):
                    # v2.2.108. A revision changes THE DELIVERED
                    # VERSION, so the folder must hold it.
                    #
                    # The assignment says "the others are already on
                    # disk -- do NOT rewrite them". If a failed attempt
                    # left a rewrite of another file in the folder, that
                    # sentence is a lie: the revision would "leave it
                    # exactly as it is" and ship the broken attempt as
                    # the customer's next version.
                    #
                    # So the baseline is restored BEFORE the worker is
                    # told anything -- except the file the change is
                    # ABOUT, which is the worker's job.
                    _cid = (self._company_id_for(task_id)
                            or getattr(self, "_company_id", "") or "")
                    try:
                        from .changes import restore_revision_baseline
                        _restored = restore_revision_baseline(
                            _cid, str(task_id or ""), spec)
                        if _restored:
                            log.warning(
                                "stall watchdog: restored the delivered "
                                "baseline of %s before re-asking (%d files)",
                                str(task_id or "")[:8], len(_restored))
                    except Exception:  # noqa: BLE001
                        log.exception("could not restore the baseline of "
                                      "%s", str(task_id or "")[:8])
                    try:
                        from .changes import refresh_revision_spec
                        _spec = refresh_revision_spec(
                            spec,
                            company_id=_cid,
                            task_id=str(task_id or ""),
                            store=self._task_store)
                    except Exception:  # noqa: BLE001
                        log.exception("could not re-render the assignment "
                                      "of %s", str(task_id or "")[:8])
                        _spec = spec
                    if _spec is not spec and self._task_store is not None:
                        # The state file must say what the worker was
                        # told: the piece now carries the fresh
                        # assignment, so the next reader sees the same
                        # thing the worker did.
                        try:
                            s.spec = _spec
                            self._task_store.save_subtask(s)
                        except Exception:  # noqa: BLE001
                            log.exception("could not save the fresh "
                                          "assignment of %s",
                                          str(task_id or "")[:8])
                body: dict[str, Any] = {
                    "subtask_id": s.id,
                    "task_id": s.parent_id,
                    "title": s.title,
                    "spec": _spec,
                    "redispatch": True,
                }
                if _sstate == "ready":
                    # The piece was never picked up, so the worker is
                    # told to DO THE WORK -- not to hand a file over.
                    # The spec carries the assignment (and, for a
                    # customer change request, the change note).
                    body["note"] = (
                        "This assignment was never picked up. Do the "
                        "work now: write the file and hand it to the QC."
                    )
                if with_file:
                    # The hand-off is only worth asking for if the file
                    # is really there. Asking a worker to hand over a
                    # file that was never written starts a turn that
                    # cannot end.
                    if not path or not self._file_on_disk(task_id, path):
                        continue
                    # v2.2.69: a REVISION's file on disk is the version
                    # the QC REJECTED.
                    #
                    # The live failure: the Tico Coffee landing page
                    # (fd52ea79) had a revision piece that the worker
                    # never finished. The watchdog kept telling it
                    # "your file is already written at that path, send
                    # it to the QC now" -- but the file at that path was
                    # the version the QC had already failed. The worker
                    # went into verification mode, found the old
                    # defects, and ended its turn without writing.
                    # The revision could never complete: the kernel was
                    # telling the worker to hand over the very file it
                    # had been asked to replace.
                    #
                    # The verdict is tied to the artifact it judged
                    # (subtask.qc_content_hash), so the test is the same
                    # one: has the file CHANGED since the QC ruled on it?
                    # Unchanged -> the work was not redone. Changed ->
                    # the worker wrote a new version and the only thing
                    # left is the hand-off.
                    #
                    # v2.2.108. For a CUSTOMER CHANGE the test is the
                    # file the change was asked ABOUT.
                    #
                    # The piece records the path of the ENTRY file -- the
                    # file it produces -- so testing that path says
                    # nothing about the change the customer asked for.
                    # The live Tico Coffee job (fd52ea79) is the proof:
                    # the customer asked for a change in styles.css, the
                    # entry file was index.html, and the re-ask asked the
                    # worker to redo index.html -- the wrong file, for the
                    # fourth time.
                    _revision_note = None
                    if str(spec.get("change_request") or ""):
                        if self._revision_target_unchanged(task_id, spec):
                            _revision_note = (
                                "This is a REVISION of the delivered version. "
                                "The file the customer asked about has NOT "
                                "changed since they asked, so the change has "
                                "not been made yet. Make the change in that "
                                "ONE file, write it back to the same path, "
                                "and only then send it to the QC. Do not "
                                "hand over the file that is already there.")
                    else:
                        _revision_note = self._revision_still_unchanged(
                            task_id, s, path)
                    if _revision_note is not None:
                        body["note"] = _revision_note
                        body["needs_rewrite"] = True
                    else:
                        # v2.2.104. THE SET IS ASKED FIRST.
                        #
                        # An INCOMPLETE set is not "a file that does not
                        # hang together": it is a set that is not
                        # finished. The checker does not say that -- it
                        # says the missing file "is not part of the
                        # deliverable", which is a DEFECT statement
                        # about a set that is merely UNFINISHED.
                        #
                        # Live proof: the Verdem Coffee landing page
                        # (task dc1c9104). The worker wrote index.html
                        # and stopped; this path told it "your file is
                        # written, but it does not hang together... fix
                        # this and write the file again", and the worker
                        # rewrote index.html four times, never wrote
                        # app.js, and the job shipped nothing.
                        #
                        # So the missing files are named BY PATH and
                        # there is ONE action: write those files.
                        action, items = self.deliverable_set_action(
                            task_id, s)
                        if action == "missing":
                            body["note"] = (
                                "Your deliverable is a SET of files and it "
                                f"is NOT finished. Still missing: "
                                f"{', '.join(items)}. Write these files now "
                                "(one write_file call per file), then hand "
                                "the set over to the QC."
                            )
                            body["needs_rewrite"] = True
                            body["missing_paths"] = list(items)
                        else:
                            problems = self.deliverable_problems(task_id, s)
                            if problems:
                                # v2.2.70: the deliverable is on disk but it
                                # does not hang together. Tell the worker
                                # WHAT is wrong, in the message it is already
                                # reading.
                                #
                                # The live symptom: the Programmer was told
                                # "your file is already written, send it to
                                # the QC now" and then spent its whole turn
                                # re-deriving the same facts with run_python
                                # -- grepping class names out of both files
                                # by hand, 25 iterations in, still not
                                # writing. It had called check_deliverable
                                # once and got the right answer, and then
                                # ignored it because the message it was
                                # holding said the work was done.
                                #
                                # So the message now says the work is NOT
                                # done and names the defect. The worker
                                # does not have to find it; it has to fix
                                # it.
                                body["note"] = (
                                    "Your file is written, but it does not "
                                    "hang together. Fix this and write the file "
                                    f"again: {problems}. Every class the page "
                                    "uses must have a rule in the stylesheet, "
                                    "every selector the script queries must "
                                    "exist in the page, and the page must load "
                                    "only files that are part of the "
                                    "deliverable."
                                )
                                body["needs_rewrite"] = True
                                body["problems"] = [problems]
                            else:
                                body["deliverable_path"] = path
                                body["note"] = (
                                    "Your file is already written at that path. "
                                    "The QC was never told about it. Send it to "
                                    "the QC now."
                                )
                await self.publish(Message.new(
                    from_role="HARNESS", to_role=s.assigned_to,
                    kind=MessageKind.REQUEST,
                    body=body,
                    task_id=s.parent_id,
                    company_id=self._company_id_for(s.parent_id) or "",
                ))
                published = True
                # v2.2.81: a re-dispatched READY subtask moves to
                # RUNNING, so the state says what is true. Otherwise the
                # job has a subtask that is "ready" and a worker working
                # on it, and the next watchdog pass sees a contradiction.
                if _sstate == "ready":
                    try:
                        from .task import SubtaskState
                        s.transition(SubtaskState.RUNNING, by="harness",
                                     note="re-dispatched: the assignment "
                                          "was never picked up")
                        self._task_store.save_subtask(s)
                    except Exception:  # noqa: BLE001
                        log.exception("stall watchdog: could not move the "
                                      "re-dispatched subtask %s to running",
                                      s.id[:8])
                log.warning(
                    "stall watchdog: re-dispatched subtask %s to %s (%s)",
                    s.id[:8], s.assigned_to,
                    "the assignment was never picked up" if _sstate == "ready"
                    else ("the file was never handed to the QC" if with_file
                          else "the worker never produced a file"),
                )
            # v2.2.84: the caller charges its budget on this. A
            # recovery that found nothing to re-dispatch did not re-ask
            # anybody.
            return published

        if role == "COO":
            if reason == "revision needed":
                # v2.2.20: the failed subtask owes a revision. Give the
                # COO exactly what its prompt asks for on a REVISION
                # request: the failed subtask ids and the notes
                # verbatim.
                #
                # v2.2.82: the text must not claim the QC rejected the
                # deliverable when the QC did not. A piece can fail by
                # the deterministic check, by the model-time budget or
                # by the COO itself -- and the COO is the one reading
                # this. A request that misstates why would have the COO
                # look for a QC verdict that does not exist.
                # v2.2.290. THE REQUEST IS BUILT IN ONE PLACE.
                #
                # The auto-deliver gate asks the same question for the
                # same reason -- a job whose piece failed cannot ship --
                # and the two requests must not drift apart. So both ask
                # through this one builder.
                return await self._publish_a_revision_request(task_id)
            body = self._build_coo_delegation_body(
                task_id=task_id,
                barrier_id="",
                reason="stall recovery (no plan after the wait)",
                received=[],
                reply_summary=[],
            )
            if reason == "the plan is blocked":
                # v2.2.83: the piece is not broken -- it is orphaned by
                # a plan that is gone. So the COO needs a NEW PLAN, and
                # it needs to know WHICH piece is stranded and WHY.
                blocked = self._blocked_by_dead_dependency(task_id)
                body["text"] = (
                    "The plan for this job cannot run: a piece is blocked "
                    "on a dependency that can never pass (it was failed or "
                    "replaced). Call submit_plan ONCE with a new plan for "
                    "the whole job. Keep every output_path that still "
                    "exists; do not depend on the piece that is stranded."
                )
                body["blocked_subtask_ids"] = [b for b, _ in blocked]
                body["dead_dependencies"] = {
                    b: d for b, d in blocked}
                body["is_replan"] = True
            body["stall_recovery"] = True
            await self.publish(Message.new(
                from_role="HARNESS", to_role="COO", kind=MessageKind.REQUEST,
                body=body, task_id=task_id,
                company_id=self._company_id_for(task_id) or "",
            ))
            return True

        if role == "QC":
            # Re-notify the QC about the deliverable that is waiting.
            path = ""
            sub_id = ""
            try:
                for s in self._task_store.all_subtasks(parent_id=task_id):
                    if str(s.state.value) == "in_qc" and s.deliverable_path:
                        path = s.deliverable_path
                        sub_id = s.id
                        break
            except Exception:  # noqa: BLE001
                pass
            if not path:
                return False
            body = {
                "text": (f"Deliverable ready for review: {getattr(task, 'title', '')}"),
                "deliverable_path": path,
                "subtask_id": sub_id,
                "brief": brief_contract.brief_text(spec),
                "stall_recovery": True,
            }
            if spec.get("requirements"):
                body["requirements"] = spec["requirements"]
            # v2.2.149: the reviewer's view is built in ONE place, so this
            # path shows the reviewer what every other path shows it.
            #
            # Live proof: the drip-arcade job on the v2.2.148 build. The
            # auto hand-over sent the manifest and all three files; then
            # THIS path sent a second request with the entry point and
            # nothing else, so the reviewer judged a third of a
            # three-file deliverable -- and it failed the piece over a
            # stale archive, and told the worker to rebuild one.
            #
            # Rebuilding the archive is the KERNEL's job (it does it again
            # when the job ships), so the reviewer is told so too.
            try:
                from .tools import _ReviewCtx, attach_review_input
                sub = self._task_store.get_subtask(sub_id) if sub_id else None
                if sub is not None:
                    ctx = _ReviewCtx(self._company_id or "", task_id,
                                     sub_id, self, self._task_store)
                    body = attach_review_input(
                        ctx, body, sub, str(getattr(sub, "parent_id", "")
                                            or task_id or ""))
            except Exception:  # noqa: BLE001
                log.exception("could not attach the deliverable for the review")
            if not body.get("deliverable_content"):
                try:
                    from .tools import _resolve_workspace_file
                    p = _resolve_workspace_file(self._company_id or "", path, task_id)
                    if p is not None and p.exists():
                        body["deliverable_content"] = p.read_text(
                            encoding="utf-8", errors="replace")[:16000]
                except Exception:  # noqa: BLE001
                    pass
            await self.publish(Message.new(
                from_role="HARNESS", to_role="QC", kind=MessageKind.REQUEST,
                body=body, task_id=task_id,
                company_id=self._company_id_for(task_id) or "",
            ))
            return True

        # CEO
        await self.publish(Message.new(
            from_role="HARNESS", to_role="CEO", kind=MessageKind.REQUEST,
            body={
                "title": getattr(task, "title", ""),
                "spec": spec,
                "task_id": task_id,
                "title_short": getattr(task, "title", ""),
                "stall_recovery": True,
            },
            task_id=task_id,
            company_id=self._company_id_for(task_id) or "",
        ))
        return True

    def start_watchdog(self, company_id: str) -> None:
        """Start the auto-deliver watchdog. Call once at company startup."""
        import asyncio
        import logging
        log = logging.getLogger("agentkernel")
        self._company_id = company_id
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            try:
                loop = asyncio.get_event_loop()
            except RuntimeError:
                log.warning("start_watchdog: no event loop, skipping")
                return
        if not loop.is_running():
            log.warning("start_watchdog: loop not running, skipping")
            return
        if loop.is_closed():
            log.warning("start_watchdog: loop closed, skipping")
            return
        try:
            task = loop.create_task(self._auto_deliver_watchdog())
            log.info("start_watchdog: started auto-deliver watchdog (company=%s)", company_id[:8])
            # v0.8.18.2: also start the periodic deadline watchdog. Runs
            # alongside auto-deliver but on a different tick (60s vs 15s).
            # Without this, tasks sit past their deadline forever if
            # the CEO never wakes up to notice.
            loop.create_task(self._deadline_watchdog())
            log.info("start_watchdog: started deadline watchdog (company=%s)", company_id[:8])
            # v2.2.18: the stall watchdog. A task waiting for a role
            # that stopped working (a dead model call, a lost event)
            # is re-asked instead of sitting there forever.
            loop.create_task(self._stall_watchdog())
            log.info("start_watchdog: started stall watchdog (company=%s)", company_id[:8])
            log.info("start_watchdog: started deadline watchdog (company=%s)", company_id[:8])
        except Exception as e:
            log.warning("start_watchdog: failed to create task: %s", e)

    def __init__(self, log_path: Path):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_fp = open(self.log_path, "a", buffering=1, encoding="utf-8")  # line-buffered
        # v2.2.4: message-log rotation. The bus appends every message to
        # messages.jsonl forever. On the long-running company that file
        # reached 1.59 GB, which made every full-file read (the agent
        # loop's bus.replay() on EVERY model turn, and the dashboard's
        # /live poll) take ~19 s or time out entirely. Rotate once the
        # file passes the cap, keeping one previous generation.
        self._log_max_bytes = int(os.environ.get("AGENT_LOG_MAX_BYTES", "67108864"))  # 64 MB
        # v2.2.62: the RETAINED generation is bounded too, and it is
        # trimmed at STARTUP. The live company was sitting on a 1.59 GB
        # messages.jsonl.1 -- the pre-cap history, kept "for debugging"
        # with no disk budget -- and the company directory was 1.8 GB for
        # ~250 jobs. A deploy that trims it reclaims the space at once,
        # rather than waiting for the next rotation.
        prev_gen = self.log_path.with_name(self.log_path.name + ".1")
        if prev_gen.exists():
            try:
                _trim_log_file(prev_gen, self._log_max_bytes)
            except Exception:  # noqa: BLE001
                log.warning("could not trim the retained message log")
        self._log_writes_since_check = 0
        self._closed = False
        self._subscribers: dict[str, list[asyncio.Queue[Message]]] = defaultdict(list)
        self._lock = asyncio.Lock()
        # v3: barriers for fan-in
        self._barriers: dict[str, Barrier] = {}
        # wake-up queue: per-agent, so a CEO's barrier event only
        # wakes the CEO. Other agents' loops don't accidentally pop
        # the CEO's wake-up.
        self._wakeup_queues: dict[str, asyncio.Queue[dict[str, Any]]] = defaultdict(asyncio.Queue)
        # v3: per-task CEO phase tracker. After the first barrier_complete
        # for a task, the CEO is in 'delegated' phase and MUST send to
        # COO before fanning out again. This forces the v3 model to
        # follow the prompt's step-4 (send to COO) instruction.
        self._task_ceo_phase: dict[str, str] = {}
        # v3: per-task auto-delegation flag. The first time a CEO's
        # fan-out barrier completes, the kernel itself publishes a
        # delegation message to COO (the model won't reliably do it).
        # This flag ensures we only auto-delegate once per task.
        self._auto_delegated: dict[str, bool] = {}
        # v3.7: per-task barrier-timeout counter. When the CEO fans
        # out and a worker (typically the COO) keeps failing to
        # respond, the barrier times out repeatedly. Without a cap
        # this becomes an infinite loop: CEO → fan-out → barrier
        # timeout (60s) → auto-delegate → COO crash → fan-out again.
        # The cap marks the task FAILED and stops re-delegating
        # after N consecutive timeouts. Configurable via
        # `AGENT_BARRIER_TIMEOUT_CAP` (default 3).
        self._barrier_timeout_count: dict[str, int] = {}
        # v3.7: per-task "task abandoned" flag. Once set, no further
        # barrier ops for that task. The flag survives state reload
        # because it gets persisted in `_save_state`/`_load_state`.
        self._task_abandoned: dict[str, bool] = {}
        # v2.2.63: guidance messages an orchestrator has sent to a
        # worker about a subtask. Keyed by task|sender|recipient|
        # subtask. Persisted, so a restart does not hand the model a
        # fresh allowance mid-loop.
        self._worker_guidance: dict[str, int] = {}
        # v3: crutch counters — log how often the kernel has to
        # cover for the model. High counts mean the prompts are
        # not carrying their share. See tests/test_eval_set.py
        # for the eval set that reads these.
        self.crutch_counters: CrutchCounters = CrutchCounters({
            "auto_delegate": 0,           # kernel auto-sent CEO→COO
            "planning_dedupe_block": 0,   # kernel blocked a second delegation
            # v2.2.152: the kernel let a delegation THROUGH because the
            # locked plan held a failed piece -- the plan was dead and the
            # job needed a new one.
            "planning_dedupe_dead_plan": 0,
            "sales_red_decline": 0,       # kernel auto-declined on Sales red
            # v2.2.357: the kernel OVERRODE a Sales red verdict because the
            # company's policy forbids declining a job. The job went on to
            # the COO; nothing was lost.
            "sales_red_overridden": 0,
            # v2.2.357: the kernel REFUSED a model's update_task(declined)
            # because the company's policy forbids declining a job. The job
            # is still open, so the model has to carry on working.
            "decline_refused": 0,
            "deterministic_qc_fail": 0,   # auto-fail before LLM QC
            "deterministic_qc_check": 0,  # total deterministic checks run
            "max_tool_calls_cap": 0,      # model hit 8 tool calls per turn
            "turn_stopped_forced": 0,     # kernel forced _turn_stopped
            "revision_cap_escalation": 0, # subtask hit 2 failures, ping OWNER
            "parent_id_normalized": 0,    # COO used a subtask id as parent, coerced
            # v2.2.309: a piece whose job is not in the store was NOT
            # dispatched -- it is an orphan, and no worker can finish work
            # that can never ship.
            "orphan_piece_not_dispatched": 0,
            "auto_delivered_slow_ceo": 0, # CEO didn't update_task in 30s after all_final_passed
            "stall_detection_force_stop": 0, # model returned same idempotent result 2x; turn stopped
            "task_abandoned_barrier_cap": 0,  # task abandoned after N barrier timeouts
            "repeat_prone_guard": 0,         # same read tool called 3x in a row; turn stopped
            "duplicate_fanout_blocked": 0,    # CEO re-asked an advisor that already replied
            # v2.2.209: the plan handed a piece to an ORCHESTRATOR -- the
            # reviewer. That is a deadlock (the piece waits for a verdict
            # on itself), so the plan is refused. Live: the LumiGreet job
            # 8205de8f, whose QC piece killed the job.
            "orchestrator_assignment_refused": 0,
            # v2.2.213: the plan handed ONE piece four of the job's
            # files. A piece that owns that much cannot be finished
            # inside a turn, and the job dies with nothing to show.
            # Live: the LumiGreet job 6c9ecc95, twice.
            "piece_too_broad_refused": 0,
            # v2.2.290. THE KERNEL ASKED THE COO TO RE-PLAN. It is an
            # INTERVENTION, so it counts against the quality budget: the
            # kernel had to step in because a piece failed and the job
            # could not ship.
            "replan_requested_for_failed_piece": 0,
            "ceo_fanout_turn_end": 0,        # CEO turn ended after asking Sales+CFO
            # v2.2.125: the kernel watched the declared deliverable and
            # counted the times the worker replaced it.
            "deliverable_replaced": 0,
            # v2.2.129: the hand-over was refused because the file on
            # disk was still the version the QC REJECTED. The kernel
            # compared the content hash, caught it, and told the worker
            # to redo the work. It is a STATISTIC (it is in
            # STATISTIC_COUNTERS): the kernel caught it before the
            # reviewer did, so the job was never at risk.
            "revision_handoff_refused": 0,
            # v2.2.389: the WRITE was refused because the content says the
            # same thing as the bytes already on disk -- and those bytes
            # are the ones the QC REJECTED. REGISTERED here: an
            # unregistered counter is dropped on every restart, so the
            # count would silently reset. It is a STATISTIC (it is in
            # STATISTIC_COUNTERS): the kernel caught it at the WRITE,
            # before the reviewer could rule on the same bytes, so the
            # job was never at risk.
            "no_op_write_refused": 0,
            # v2.2.286: the refusal was the PROVIDER's, not the worker's.
            # The provider refused the turn, so the worker never got the
            # chance to rewrite the file. The refusal is recorded (it
            # happened) and counted SEPARATELY, because a counter that
            # charges the worker for the provider's rate limit charges
            # the customer for it too.
            "revision_handoff_refused_by_provider": 0,
            # v2.2.283: a reply that arrived AFTER its barrier window
            # closed was forwarded to the planner, so the plan is not
            # built without a verdict the CEO asked for. The same shape
            # as "revision_handoff_refused": the kernel caught a gap
            # before the work went out without it.
            "late_barrier_reply_forwarded": 0,
            # v2.2.279: a PASS on the bytes the QC had already rejected
            # was refused. The kernel caught it before the piece could be
            # marked passed, so the job never shipped the rejected work:
            # the same shape as "revision_handoff_refused" -- a statistic,
            # not a rescue.
            "rejected_bytes_pass_refused": 0,
            # v2.2.280: a PASS whose notes named nothing that was checked
            # was refused ("placeholder", "ok", "n/a"...). The kernel
            # caught it before the piece could be marked passed, so the
            # job never shipped a rubber-stamped piece: the same shape
            # as "revision_handoff_refused".
            "pass_without_a_reason_refused": 0,
            # v2.2.312: a FAIL whose notes named NO DEFECT in the
            # deliverable was refused. The piece was not failed, the
            # worker was not sent back with nothing to fix, and the
            # reviewer was asked again with the brief and the file
            # attached. REGISTERED here: an unregistered counter is
            # dropped by the loader and its count resets on every
            # restart.
            "fail_without_a_defect_refused": 0,
            # v2.2.312: the CAP on asking the reviewer again was reached,
            # and the piece failed with the truth. REGISTERED here for
            # the same reason: an unregistered counter is dropped by the
            # loader and its count resets on every restart.
            "fail_without_a_defect_capped": 0,
            # v2.2.380: a FAIL that said the deliverable DOES NOT START,
            # when the kernel's own import gate says the file imports
            # cleanly. The verdict contradicted a fact the kernel had
            # measured, so it was refused: the piece was not failed, the
            # worker was not sent back with nothing to fix, and the
            # reviewer was asked again with the fact attached. REGISTERED
            # here for the same reason: an unregistered counter is
            # dropped by the loader and its count resets on every
            # restart.
            "fail_contradicting_the_import_check": 0,
            # v2.2.380: the CAP on asking the reviewer again was reached,
            # and the piece failed with the truth. REGISTERED here for
            # the same reason.
            "fail_contradicting_the_import_check_capped": 0,
            # v2.2.336: a PASS whose notes said the review did not happen
            # was refused -- the piece was not passed, the worker was not
            # sent back, and the reviewer was asked again with the brief
            # and the file attached. REGISTERED here for the same reason:
            # an unregistered counter is dropped by the loader and its count
            # resets on every restart.
            "pass_without_a_review_refused": 0,
            # v2.2.313: a plan that tried to take a file that a worker
            # was writing had that item DROPPED, and the working piece
            # kept its file. REGISTERED here: an unregistered counter is
            # dropped by the loader and its count resets on every
            # restart.
            "plan_dropped_for_live_work": 0,
            # v2.2.325: a plan that tried to REVIVE a file whose refusal cap
            # was spent had that item DROPPED. REGISTERED here for the same
            # reason: an unregistered counter is dropped by the loader and
            # its count resets on every restart.
            "plan_dropped_for_exhausted_file": 0,
            # v2.2.337: a plan that tried to plan work for a file that OWES
            # NO WORK had that item DROPPED. REGISTERED here for the same
            # reason: an unregistered counter is dropped by the loader and
            # its count resets on every restart.
            "plan_dropped_for_a_file_that_is_not_owed": 0,
            # v2.2.349: a plan that claimed a file this brief does not
            # DECLARE had that item DROPPED -- the COO renamed three of the
            # six declared files and every later fix landed on the renamed
            # file. REGISTERED here for the same reason: an unregistered
            # counter is dropped by the loader and its count resets on
            # every restart.
            "undeclared_file_dropped": 0,
            # v2.2.353: a plan that said it was a REVISION but named a
            # piece that does not exist ("null", ": null", "False", {}).
            # The name was not a piece, so the plan was not a revision.
            # REGISTERED here for the same reason: an unregistered counter
            # is dropped by the loader and its count resets on every
            # restart.
            "plan_revision_of_a_name_that_is_not_a_piece": 0,
            # v2.2.354: a DOCUMENT JOB HAS ONE OWNER. A plan that split a
            # one-file document into side files had those pieces DROPPED.
            # REGISTERED here for the same reason: an unregistered counter
            # is dropped by the loader and its count resets on every
            # restart.
            "document_piece_dropped": 0,
            # v2.2.358: a plan gave a worker a FOLDER as its file. No
            # worker can produce a folder, so the plan was refused and
            # nothing started. REGISTERED here for the same reason: an
            # unregistered counter is dropped by the loader and its count
            # resets on every restart.
            "folder_shaped_piece_refused": 0,
            # v2.2.339: a verdict that arrived on a piece that had ALREADY
            # been replaced. It is recorded, and the piece stays replaced.
            "verdict_on_a_dead_branch": 0,
            # v2.2.314: a QC verdict that failed a piece while the rest of
            # the job was still WORKING did not ask for a re-plan -- the
            # ask waits for the job to be quiet, or it throws the work in
            # flight away. REGISTERED here: an unregistered counter is
            # dropped by the loader and its count resets on every
            # restart.
            "qc_fail_deferred_until_quiet": 0,
            # v2.2.133: a worker answered with prose and produced no
            # file. The kernel corrected it in-turn ("piece_correction_
            # given"), re-dispatched the piece ("piece_redispatched"),
            # and -- when the cap was reached -- failed the piece
            # ("piece_failed_no_work"). All three are REGISTERED here:
            # an unregistered counter is dropped by the loader and its
            # count resets on every restart.
            "piece_correction_given": 0,
            "piece_redispatched": 0,
            # v2.2.246: a tool call that left the piece's file exactly
            # as it was. The kernel said so in the tool result and the
            # turn no longer counted as progress. REGISTERED here: an
            # unregistered counter is dropped by the loader and its count
            # resets on every restart.
            "piece_file_missing": 0,
            # v2.2.247: a script refused because the piece's file was
            # still not on disk.
            "explore_instead_of_write": 0,
            "piece_failed_no_work": 0,
            # v2.2.345: a turn that ended (the model budget ran out) left
            # its piece RUNNING, and a piece in "running" is a zombie: the
            # delivery gate refuses to ship the job and the stall watchdog
            # sees nothing to do. The kernel failed it so the COO can
            # re-plan it. REGISTERED here: an unregistered counter is
            # dropped by the loader and its count resets on every restart.
            "piece_failed_no_handover": 0,
            # v2.2.173: the hand-over of the file the QC rejected was
            # refused three times and the worker never redid the work, so
            # the piece was failed and the COO was told to re-plan it. It
            # is the SAME shape as "piece_failed_no_work": the kernel
            # stopped a loop, the job's plan changed, and the job needed
            # a rescue. It is an INTERVENTION, so it is registered here
            # rather than invented at the call site -- an unregistered
            # counter is dropped by the loader and its count resets on
            # every restart.
            "revision_handoff_refusal_capped": 0,
            # v2.2.146: a piece was failed because the deliverable is a
            # SET and the missing files could not be produced. The
            # kernel stopped asking (the ask is capped per file) and
            # said so, instead of asking for ever.
            "piece_failed_set_incomplete": 0,
            "role_turn_end_on_send": 0,      # turn ended after the role sent its contribution
            # v2.2.76: ONE counter for the ONE behaviour "the kernel said
            # stop and wait". It covers the open BARRIER and the
            # worker-GUIDANCE cap -- two refusals, one meaning.
            "stop_and_wait_turn_end": 0,
            # v2.2.77: a file lookup was about to read ANOTHER job's
            # file. The kernel refused. It is a model-behaviour
            # intervention (the model pointed at a file it had no
            # business reading), and NOT a deliverable-risk counter: the
            # refusal IS the rescue.
            "cross_job_file_refused": 0,
            "subtask_settled_turn_end": 0,   # a worker's own subtask was ruled on; the turn ended
            "ceo_task_id_corrected": 0,      # CEO sent a stale task id; corrected to the current task
            # v2.2.360: the CEO named ANOTHER task and that task is the one
            # that changed. It is an INTERVENTION (the model named a job
            # other than the one it was woken for) and NOT a
            # deliverable-risk counter: the call landed on the job it
            # named, which is the rescue.
            "ceo_task_id_named_another": 0,  # the call changed the task it named
            # v2.2.360: the CEO named a task that does not exist. The kernel
            # refused rather than changing a job the model did not name.
            "unknown_task_refused": 0,       # a call named a task that is not there
            "duplicate_write_blocked": 0,    # worker tried to re-draft a file it already wrote this turn
            # v2.2.103: the worker tried to RE-DRAFT a file while the
            # set it belongs to was still incomplete. It is an
            # INTERVENTION (the kernel refused a write the model
            # wanted) and NOT a deliverable-risk event: the refusal IS
            # the rescue, so it is registered here rather than invented
            # at the call site -- an unregistered counter is dropped by
            # the loader and its count resets on every restart.
            "redraft_while_set_incomplete": 0,
            # v2.2.142: the worker wrote a file that is NOT one of the
            # deliverable's files. It is an INTERVENTION (the kernel
            # refused a write the model wanted) and NOT a
            # deliverable-risk event: the refusal IS the rescue.
            # It counts separately from the re-draft refusal because
            # they are different mistakes -- a re-draft is the worker
            # rewriting a file it has, an out-of-set write is the worker
            # writing a file the deliverable does not contain.
            "out_of_set_write_refused": 0,
            # v2.2.162. The COO called submit_plan with NO task id. The
            # kernel knows which job the role is planning for, so the id
            # was filled in -- and this counts how often that happened,
            # because a model that keeps forgetting the id is a model that
            # needs a better prompt, not a better kernel.
            "submit_plan_task_id_filled_in": 0,
            "backward_phase_blocked": 0,     # model tried to drag a task back down the phase ladder
            "phase_write_refused": 0,        # a model tried to set a kernel-owned phase
            # v2.2.390: a model tried to PARK a job for a person to decide.
            # The CEO is the decider and nobody waits for a human, so the
            # park is refused and the decider is told the outcomes it may
            # set instead. REGISTERED here: an unregistered counter is
            # dropped on every restart, so the count would silently reset.
            "parked_for_a_human": 0,
            "stall_recovery_gave_up": 0,     # the watchdog gave up on a job with no progress
            "stale_task_id_corrected": 0,    # a non-CEO role named a finished task instead of the current one
            "duplicate_qc_verdict_blocked": 0,  # QC re-ruled on an unchanged deliverable
            "stall_recovery_redelegate": 0,  # the stall watchdog re-asked a role that stopped working
            "terminal_subtask_backward_blocked": 0,  # a late worker call tried to un-ship a ruled subtask
            "deliverable_path_corrected": 0,  # the model reported a path that does not exist
            "all_final_passed_duplicate_blocked": 0,  # two QC instances tried to wake the CEO for one task
            "draft_kept_best": 0,             # a worse draft was refused; the better one was kept
            # v2.2.54: these five were USED but never REGISTERED, so the
            # loader dropped them on every restart and their counts silently
            # reset. That matters most for "model_response_truncated", which
            # is a deliverable-risk counter: a restart zeroed the risk count
            # of a job whose document had been cut off, and the gate would
            # have let it ship unattended.
            "model_response_truncated": 0,    # the provider cut the response off mid-write
            # v2.2.361: the answer did not fit the room, and the kernel
            # gave the room back by giving up the teaching. These are
            # INTERVENTIONS and NOT deliverable-risk events: the job is
            # not lost, the room grew, and the work went on.
            "room_given_back_for_the_reasoning": 0,
            "room_given_back_for_the_tool_teaching": 0,
            "room_given_back_for_the_prompt_teaching": 0,
            # v2.2.156: the provider cut the response off, but the answer
            # carried a COMPLETE call. The kernel ran that call before
            # asking for the rest of the answer. It is an INTERVENTION
            # (the kernel rescued a call the agent used to throw away)
            # and NOT a deliverable-risk event: the rescue IS the work.
            "cut_off_action_executed": 0,
            "force_progress_takeover": 0,     # the kernel took over an agent that stopped working
            # The force-progress gate fired FOREVER on a worker whose
            # subtask was already SETTLED: the kernel kept taking over a
            # job that was done. The gate now carries a hard cap on
            # takeovers per job, and this counts the jobs that hit it --
            # the kernel ran out of rescues and stopped taking over.
            "force_progress_cap_reached": 0,   # the kernel hit the job's takeover cap and stopped taking over
            # v2.2.139: a planner called submit_plan and it FAILED, so the
            # job was left with no pieces. The kernel now rescues that job
            # with the default plan; this counts the plans that did not go
            # through.
            "submit_plan_failed": 0,          # a submit_plan call returned an error
            # v2.2.141: a provider refused the API KEY (401/403, out of
            # quota, out of credit). The kernel stopped calling that
            # provider instead of retrying it -- a retry against a dead
            # key cannot succeed, it can only spend the customer's money.
            # This counts the outages.
            "provider_dead_key": 0,          # a provider refused the credential
            # v2.2.145: the provider's ACCOUNT is out of quota for now
            # (HTTP 402, "the Token Plan usage limit has been reached").
            # The kernel stopped calling that provider instead of
            # retrying it -- a request inside the window cannot succeed
            # -- and the owner has been told once. This counts those
            # outages. The limit is PERIODIC, so the job behind it is
            # parked and resumes by itself when the window resets.
            "provider_periodic_limit": 0,   # a provider is out of quota for now
            # v2.2.154: the provider does not serve one of the models in
            # the chain ("unknown model"). The kernel skipped that link
            # instead of asking it again, and told the owner once. The
            # credential is untouched and the job carries on with the
            # next link -- so this is a statistic about the chain, not
            # about the job.
            "provider_dead_model_link": 0,  # a model in the chain is not served
            # v2.2.144: the JOB was failed because the provider refused the
            # credential -- the same event as "provider_dead_key" seen from
            # the job's side. It is an INTERVENTION and NOT a
            # deliverable-risk counter: charging it to the risk set would
            # count one outage twice, and the dead key has already been
            # counted there.
            "job_failed_dead_provider": 0,  # a job died on a refused credential
            # v2.2.145: the JOB was PARKED because the provider's window
            # was exhausted -- the same event as
            # "provider_periodic_limit" seen from the job's side. It is an
            # INTERVENTION and NOT a deliverable-risk counter: the
            # outage is already counted there, and the job is not lost --
            # it resumes when the provider answers again.
            "job_parked_periodic_limit": 0,  # a job parked on a provider limit
            # v2.2.359: the JOB was PARKED because the provider's window
            # could not take the request even after the prompt was
            # trimmed to fit. It is an INTERVENTION and NOT a
            # deliverable-risk counter: the job is not lost, and the
            # operator can raise the window. The job is counted, not
            # the window -- the window is the operator's business.
            "job_parked_window_too_small": 0,  # a job parked on a window too small
            "budget_auto_extend": 0,          # the kernel granted the role extra budget
            "premature_delivery_blocked": 0,  # a model tried to deliver before the QC ruled
            "v3_phase_recovery": 0,           # the kernel recovered a role stuck in the wrong phase
            "draft_replaced": 0,              # a candidate took the pinned deliverable path
            "assignment_refused": 0,          # a subtask was assigned to a role with no agent
            "draft_rejected": 0,              # a candidate was parked in a sidecar
            "model_time_budget_exhausted": 0,  # a turn used its whole model-time budget
            "crutch_budget_exceeded": 0,      # a job used more kernel interventions than its budget allows
            "delivery_blocked_by_budget": 0,  # a delivery was refused because of the quality budget
            # v2.2.44: the deliverable contract's own guards. A counter
            # that is never read is a log line, not a control, so these
            # are registered rather than invented at the call site.
            "stale_subtask_pin_refused": 0,   # a pin named a subtask of another task
            "terminal_subtask_pin_refused": 0,  # a pin named a subtask the QC had ruled
            "cross_job_write_refused": 0,     # a write aimed at another job's folder
            "settled_write_refused": 0,       # a write aimed at a shipped deliverable
            # v2.2.63: the orchestrator tried to interrupt a working
            # subordinate again, past the guidance cap. It is an
            # INTERVENTION (a model behaviour the kernel had to stop),
            # but it is NOT a deliverable-risk counter: the cap is the
            # rescue, so charging it to the risk set would park a job
            # the kernel is already fixing.
            "worker_guidance_cap_blocked": 0,
            # v2.2.58: the worker tried to hand over a deliverable whose
            # SET was not on disk yet. It is a statistic, not a rescue:
            # the kernel refused politely and named the missing files.
            "deliverable_incomplete_blocked": 0,
            # v2.2.68: the deliverable's files did not hang together. A
            # statistic, like the incomplete-set refusal above: the
            # kernel named the mismatches and the worker fixed them.
            "deliverable_inconsistent": 0,
            # v2.2.90: the worker aimed a file at a path the kernel does
            # not read -- an ABSOLUTE path outside the job folder, or
            # (for a read) outside the company. Both are statistics, not
            # rescues: the kernel refused and named the one path that
            # works, and the worker wrote there instead. The refusal IS
            # the fix, so this is NOT a deliverable-risk counter.
            "absolute_path_refused": 0,
            "absolute_read_refused": 0,
        })
        # v2.2.34: the tasks whose ``all_final_passed`` event has already
        # been emitted, mapped to the final-subtask ids that were passed
        # at the time.
        #
        # With a QC POOL, two QC instances can pass the last two finals
        # at the same time. ``_record_qc_verdict`` saves the subtask and
        # THEN awaits ``_release_dependents`` before it checks whether
        # every final has passed -- so both instances can reach the check
        # after both saves, and both would wake the CEO for the same
        # task: a double hand-off, a double auto-deliver schedule, and a
        # CEO that believes the job is twice as far along as it is.
        #
        # The record is the SET OF FINAL SUBTASK IDS, not a bare flag, so
        # a genuine re-emit still works: after a revision the old subtask
        # is superseded and the new one is not, so the set changes and
        # the event fires again.
        self._all_final_passed_emitted: dict[str, list[str]] = {}
        # v2.2.54: the jobs whose quality-budget breach has ALREADY been
        # escalated. The breach is counted, parked and pinged once per job;
        # every later attempt is refused silently.
        self._quality_budget_escalated: set[str] = set()
        # v3: keep strong references to the auto-delegate publish
        # futures so they're not garbage-collected before they run.
        self._auto_delegate_futures: dict[str, Any] = {}
        # v3: per-task plan state. Once a COO calls submit_plan for a
        # task, the plan is locked and any subsequent submit_plan
        # returns the existing plan. Prevents the model from
        # re-planning on every wakeup.
        self._plan_locked: dict[str, bool] = {}
        # v3: per-task existing plan. Maps task_id → list of
        # {"subtask_id": ..., "title": ..., "assigned_to": ...}.
        self._existing_plans: dict[str, list[dict[str, Any]]] = {}
        # v3.7: persistence — load existing plan/phase/auto-delegated
        # state from disk on startup so a crash/restart doesn't lose
        # the plan. The state file lives next to messages.jsonl, with
        # a name based on the log path so multiple buses in the same
        # parent dir don't collide.
        self._state_path = self.log_path.with_name(
            self.log_path.stem + ".kernel_state.json"
        )
        # v2.2.19: _load_state() runs at the END of __init__, not here.
        #
        # It used to run HERE, right after _state_path was set -- but
        # several of the dictionaries it restores were still created
        # further down (notably _planning_active). The restore raised
        # AttributeError ("'MessageBus' object has no attribute
        # '_planning_active'"), the whole load was aborted, and EVERY
        # restart lost the kernel's memory: plan_locked, existing_plans,
        # task_ceo_phase, auto_delegated, planning_active,
        # task_abandoned, barrier_timeout_count and the crutch counters.
        # The bus then re-delegated to the COO, re-planned and re-fanned
        # out for tasks it had already handled.
        #
        # Live proof: the company log showed the warning on every boot.
        # v3: per-task planning-active flag. Set when the first
        # planning request is published to COO. Used to dedupe the
        # kernel's auto-delegate and the CEO's own delegation: only
        # the first one wins.
        self._planning_active: dict[str, bool] = {}
        # Optional company_id resolver. Set by the company image so the
        # kernel can stamp the company_id on auto-generated messages.
        self._company_id_resolver: callable = None  # type: ignore[assignment]
        # pending reply-to mapping: when a message is published with
        # `in_reply_to=<barrier_id>`, we look it up here and complete
        # the barrier if this was the last missing reply.
        self._pending_replies: dict[str, str] = {}  # msg_id -> barrier_id
        # Per-CEO-turn fan-out accumulator: when the CEO publishes a
        # request, we record (task_id, recipient) here. When the turn
        # ends, we open a barrier for the accumulated recipients.
        self._fan_out_acc: dict[tuple[str, str], set[str]] = {}  # (role, task_id) -> recipients
        self._active_fan_out_role: str | None = None
        self._active_fan_out_task: str | None = None
        # v2.2.5: per-task record of which advisor roles have ALREADY
        # replied. task_id -> {role: reply_text}.
        #
        # Why this exists: the CEO's fan-out barrier has a timeout. If a
        # slow Sales/CFO replies AFTER the barrier timed out, the reply
        # matched no open barrier, so the CEO was never told. The CEO then
        # re-fanned out, got a SECOND (and third) verdict for the same
        # task, and the conflicting verdicts raced each other into the
        # COO delegation. Live trace on task 1cbfccba: Sales returned
        # YELLOW, then GREEN, then YELLOW again for one brief.
        #
        # Recording every reply — matched or not — lets the kernel refuse
        # a duplicate request and hand the CEO the reply it already has.
        self._task_responders: dict[str, dict[str, str]] = {}
        # v2.2.11: per-task record of the advisor verdicts seen so far.
        # task_id -> verdict string ("green" / "yellow" / "red"). Used
        # to move the task into the sales-review phase.
        self._task_verdicts: dict[str, str] = {}
        # v2.2.11: optional TaskStore. The bus does not own the task
        # table, but it observes workflow events (an advisor replied,
        # the barrier completed) and those events move the task along
        # its lifecycle. Injected by the company image so the bus can
        # advance the phase. Without it the bus simply does not touch
        # task state (the tools still do).
        self._task_store: Any = None

        # v2.2.22: when the stall watchdog last re-asked about a task,
        # so it can back off instead of asking every tick.
        self._stall_reasked: dict[str, float] = {}

        # v2.2.42: how many times the stall watchdog has re-asked about
        # a task. The watchdog had no cap, so a worker that could not
        # produce its file was re-asked forever and the job hung.
        self._stall_reask_count: dict[str, int] = {}

        # v2.2.347. HOW MANY TIMES THE WATCHDOG DETECTED A STALL IT COULD
        # NOT ACT ON.
        #
        # The re-ask budget counts the re-asks that HAPPENED, so a
        # recovery that published nothing was never counted -- and the
        # watchdog detected the same stall every thirty seconds for the
        # rest of the job's life without ever reaching the cap. This
        # counter is the cap for THAT case, and it is durable for the
        # same reason the others are: a cap that resets on a restart is
        # not a cap.
        self._stall_noop_count: dict[str, int] = {}

        # v2.2.347. HOW MANY TIMES A RECOVERY CHANGED THE STATE OF A
        # STUCK PIECE WITHOUT ASKING ANYBODY ANYTHING.
        #
        # Two facts, two consequences: the BUDGET counts the re-asks
        # that happened (v2.2.84), and a settle is not one; the
        # DETECTION CAP counts the times the kernel looked and found
        # nothing it could do, and a settle is something it could do.
        # So the counter is separate, and the watchdog reads it.
        self._stall_settled: dict[str, int] = {}

        # v2.2.290. HOW MANY TIMES THE KERNEL HAS ASKED THE COO TO
        # RE-PLAN A JOB.
        #
        # A job whose piece failed is a job the COO must re-plan, and the
        # kernel has to ASK. The count is per job and it is DURABLE: the
        # bus is recreated, and a cap that resets on a restart is not a
        # cap.
        self._replan_asked: dict[str, int] = {}

        # v2.2.290. WHEN the kernel last asked, so the asks are spaced
        # out instead of arriving every fifteen seconds.
        self._replan_asked_at: dict[str, float] = {}

        # v2.2.388. HAS THE KERNEL ALREADY GIVEN UP ON THIS JOB IN THIS
        # ATTEMPT?
        #
        # The cap ends a job ONCE (v2.2.290: "the cap must end the job,
        # not ask again"). So the give-up needs a marker of its own: a
        # job that is alive and quiet with a spent count must not be
        # given up on for ever, and a job that HAS been given up on must
        # not be given up on again.
        #
        # It belongs to the ATTEMPT (v2.2.299), so a new attempt -- the
        # customer's resume, or a change request (v2.2.388) -- clears
        # it, and the customer gets to try again.
        self._replan_give_up: dict[str, bool] = {}

        # v2.2.19: restore the persisted kernel state LAST, so every
        # dictionary it writes into already exists. See the note at
        # _state_path above.
        self._load_state()

    # ---- subscription ----

    def subscribe(self, role: str) -> asyncio.Queue[Message]:
        q: asyncio.Queue[Message] = asyncio.Queue()
        self._subscribers[role].append(q)
        return q

    def unsubscribe(self, role: str, q: asyncio.Queue[Message]) -> None:
        if q in self._subscribers.get(role, []):
            self._subscribers[role].remove(q)

    def live_roles(self) -> list[str]:
        """The roles that currently have an agent.

        This is the truth about who can receive work. The bus delivers
        a message to the queues of a role's CURRENT subscribers, so a
        message published to a role with no subscriber is written to
        the log and dropped -- it is not an error, it is silence. That
        silence is what killed the live BlueWave job: the COO assigned
        a subtask to "Report Writer", a role the company never
        staffed, and the assignment went nowhere until the stall
        watchdog gave up on it.

        Pseudo-roles ("DASHBOARD", the UI feed) are not agents and are
        left out. A role whose queues have all been closed is not
        live either.
        """
        from .roster import NON_ASSIGNABLE_ROLES
        return sorted(
            role for role, queues in self._subscribers.items()
            if queues and role not in NON_ASSIGNABLE_ROLES
        )

    def advisor_roles(self) -> list[str]:
        """The advisors this company can actually ask for a quote.

        v2.2.125. The canonical list is
        ``agentkernel.roster.ADVISOR_ROLES``; the truth is the bus's
        subscribers, because a message published to a role with no
        subscriber is written to the log and dropped -- it is not an
        error, it is silence.

        The live Marigold Press cover job died of that silence. The
        kernel opened a barrier expecting ``{"Sales", "CFO"}`` for a
        company that staffs no Sales agent; the CFO replied; the
        barrier never completed because the ghost never did, and the
        job sat in ``quoting`` until the CEO's turn hit its cap.

        So every place that waited for "Sales and CFO" asks this
        method instead. One method, one truth.
        """
        from . import roster as role_roster
        try:
            live = self.live_roles()
        except Exception:  # noqa: BLE001
            live = []
        return role_roster.advisor_roles(live)
    # ---- publish ----

    def _maybe_rotate_log(self) -> None:
        """Rotate messages.jsonl if it grew past the cap.

        v2.2.4: the log grew to 1.59 GB on the long-running company.
        Every reader that slurped the whole file (the agent loop's
        ``replay()`` on each model turn, the dashboard's ``/live`` poll)
        became unusably slow. Keep one previous generation so the
        recent history is still available for debugging.

        v2.2.62: the retained generation is BOUNDED too.

        "Keep one previous generation" is not a disk budget. The live
        company was sitting on a 1.59 GB ``messages.jsonl.1`` -- the
        pre-cap history, kept for debugging, growing to whatever it
        happened to be when the cap arrived. The company directory was
        1.8 GB for ~250 jobs, and a customer running a few hundred jobs
        would fill the disk.

        So the retained generation is trimmed to the same cap, keeping
        the TAIL: the recent history is what a debugger wants, and the
        head of a 1.59 GB log is from a job nobody is looking at any
        more. The current log is the live one and is never touched.

        This method must NEVER raise and must NEVER leave the bus
        without a writable file handle: a failed rotation would
        otherwise silently drop every subsequent message.
        """
        try:
            if not self.log_path.exists():
                return
            try:
                size = self.log_path.stat().st_size
            except OSError:
                return
            if size < self._log_max_bytes:
                return
            prev = self.log_path.with_name(self.log_path.name + ".1")
            old_fp = self._log_fp
            # Close first: on Windows an open file cannot be renamed.
            try:
                old_fp.close()
            except Exception:
                pass
            try:
                if prev.exists():
                    prev.unlink()
                os.replace(self.log_path, prev)
            except Exception as e:
                log.warning("log rotation rename failed: %s", e)
                self._reopen_log(self.log_path, fallback=old_fp)
                return
            self._reopen_log(self.log_path, fallback=prev)
            # v2.2.62: the generation we just kept must be bounded too.
            _trim_log_file(prev, self._log_max_bytes)
            log.info("rotated message log at %s (size=%d cap=%d)",
                     self.log_path, size, self._log_max_bytes)
        except Exception as e:
            # Last-resort guard. A rotation failure must not abort the
            # publish() that triggered it.
            try:
                log.warning("log rotation failed: %s", e)
            except Exception:
                pass

    def _reopen_log(self, path, fallback=None) -> None:
        """Reopen the audit log, never leaving ``self._log_fp`` unusable."""
        try:
            self._log_fp = open(path, "a", buffering=1, encoding="utf-8")
            return
        except Exception as e:
            log.error("could not reopen message log at %s: %s", path, e)
        if fallback is not None:
            try:
                self._log_fp = fallback
                return
            except Exception:
                pass
        # Nothing usable: keep a handle that raises a clear error rather
        # than an AttributeError on None.
        self._log_fp = None  # type: ignore[assignment]

    def _write_job_conversation(self, msg: Message) -> None:
        """Write this message into the JOB's own conversation file.

        v2.2.275. The company's message log rotates, and a rotated-away
        conversation is a conversation the customer can never read. The
        job's folder does not rotate: it IS the job's record, and the
        README (v2.2.167) already lives there. So the conversation lives
        there too -- one JSON line per message, the same shape the log
        uses, so the reader has ONE format to understand.

        It never blocks the bus: a failure here is a missing line in a
        record, never a failed publish.
        """
        task_id = str(getattr(msg, "task_id", "") or "").strip()
        if not task_id:
            return
        company_id = (str(getattr(msg, "company_id", "") or "").strip()
                      or self._company_id_for(task_id)
                      or str(getattr(self, "_company_id", "") or "").strip())
        if not company_id:
            return
        try:
            from .paths import job_dir
            folder = job_dir(company_id, task_id)
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / JOB_CONVERSATION_NAME
            try:
                if path.exists() and path.stat().st_size >= JOB_CONVERSATION_MAX_BYTES:
                    # The conversation is cut, and the reader is told so
                    # (the endpoint compares the size with the cap). A
                    # cut that is named is honest; a file that quietly
                    # stops is not.
                    return
            except OSError:
                pass
            with path.open("a", encoding="utf-8") as fh:
                fh.write(msg.to_jsonl() + "\n")
        except Exception:  # noqa: BLE001
            log.warning("could not write the conversation of task %s",
                        task_id[:8])

    async def publish(self, msg: Message) -> None:
        # v2.2.4: a publish that lands after close() must not raise.
        # The bus schedules follow-up publishes with asyncio.ensure_future
        # (barrier auto-delegation), so close() can race a pending task.
        if getattr(self, "_closed", False):
            return
        # 1) audit log (sync, append-only)
        try:
            self._log_fp.write(msg.to_jsonl() + "\n")
        except ValueError:
            # The fp was closed underneath us (close() raced this call).
            self._closed = True
            return
        except (OSError, AttributeError) as e:
            # The handle went bad (rotation raced us, or a disk error).
            # Reopen once and retry rather than dropping the message.
            log.warning("audit write failed (%s); reopening log", e)
            self._reopen_log(self.log_path)
            try:
                if self._log_fp is not None:
                    self._log_fp.write(msg.to_jsonl() + "\n")
            except Exception:
                log.error("audit write still failing; message not logged")
        # v2.2.4: rotate the message log so it can't grow without bound.
        # v2.2.62: checked on EVERY write, not every 50.
        #
        # The 50-write interval was an optimisation that made the bound
        # FUZZY: the log could overshoot the cap by 50 messages, and the
        # overshoot scales with the message size rather than with the
        # cap. A stat() on an open file is about a microsecond, and the
        # company writes tens of messages a minute -- so the cost is
        # noise, and the bound is exact instead of approximate.
        self._log_writes_since_check += 1
        self._maybe_rotate_log()
        # v2.2.275: THE CONVERSATION BELONGS TO THE JOB.
        #
        # The company's message log is a ROTATING log: it is capped, and
        # when it is full the oldest generation is overwritten. The
        # customer then opens a finished job and the conversation is
        # GONE -- and the panel says "Nothing has been said on this job
        # yet", which is a lie: the job said plenty.
        #
        # Live proof on the deployed product. The company's
        # messages.jsonl is 37 MB and its previous generation 65 MB, and
        # BOTH of them hold one job's messages (cf48e821, 4581 lines).
        # The rotation had already eaten every other job: the endpoint
        # scanned 1172 lines and matched NONE of them, so 358 of 359
        # jobs read as "nothing has been said". The endpoint's own
        # docstring promised "the response says so rather than
        # pretending" -- and it did not: the response carried no note
        # at all.
        #
        # So the job keeps its OWN conversation, next to its
        # deliverable, where nothing rotates it away. One line per
        # message, in the job's folder.
        self._write_job_conversation(msg)
        # 2) barrier fan-in: if this message is a reply to a barrier,
        # record it and emit a wake-up event if the barrier is now complete.
        suppressed_for_barrier = self._record_barrier_reply(msg)
        # 3) fan out
        targets: list[asyncio.Queue[Message]] = []
        if suppressed_for_barrier:
            # v3: the message is a reply into an OPEN barrier. The
            # CEO is waiting for ALL replies, so we don't deliver this
            # one to the CEO's inbox individually — that would make the
            # CEO process each reply as a separate wake-up instead of
            # the single barrier_complete. The CEO will be woken by the
            # barrier_complete event with all replies attached.
            pass
        elif msg.to_role == "*":
            for queues in self._subscribers.values():
                targets.extend(queues)
        else:
            queues = list(self._subscribers.get(msg.to_role, []))
            # v2.2.216. THE ROLE IS SPELLED THE WAY THE ROSTER SPELLS IT.
            #
            # A subscription is keyed by the EXACT role name, so a
            # message addressed to "designer" finds no subscriber and is
            # dropped -- the piece it was for sits in READY with nobody
            # working on it. Live proof: the LumiGreet job (69d124c5),
            # 2026-10-27, where three pieces were assigned to
            # "designer"/"programmer" and were never picked up.
            #
            # So when the name has no subscriber but the company HAS the
            # role under another spelling, the message goes to the role
            # that exists. The correction is logged, so a mismatch stays
            # visible instead of being silently swallowed.
            if not queues and msg.to_role and msg.to_role != "*":
                want = str(msg.to_role).strip().lower()
                for name, subs in list(self._subscribers.items()):
                    if subs and str(name).strip().lower() == want:
                        queues = list(subs)
                        log.info(
                            "put: role '%s' is staffed as '%s' -- the "
                            "message goes to the role that exists",
                            msg.to_role, name)
                        break
            if msg.to_role == OWNER:
                # OWNER's inbox always gets a copy (tests subscribe
                # directly; in production the WS server registers a
                # queue under OWNER for the dashboard).
                targets = queues
            elif not queues:
                pass
            elif len(queues) == 1:
                # v3: single subscriber gets the message
                targets = queues
            else:
                # v3: pool dispatch. If a role has multiple subscribers
                # (e.g. 3 Copywriter instances in a pool), pick the
                # first one whose queue is empty. If all are busy,
                # fall back to broadcasting to all (the next idle
                # instance that finishes its current work will pick
                # it up). This way, a Copywriter pool with N
                # instances can run N subtasks truly in parallel —
                # each instance gets its own message.
                idle = [q for q in queues if q.qsize() == 0]
                if idle:
                    targets = [idle[0]]
                else:
                    # all busy: broadcast so the next idle instance picks it up
                    targets = queues
        for q in targets:
            import logging
            logging.getLogger("agentkernel").info(
                "put: msg.id=%s to=%s q.id=%d qsize_before=%d",
                msg.id[:8], msg.to_role, id(q), q.qsize(),
            )
            await q.put(msg)
            logging.getLogger("agentkernel").info(
                "put-ok: msg.id=%s to=%s q.id=%d qsize_after=%d",
                msg.id[:8], msg.to_role, id(q), q.qsize(),
            )

    # ---- v3: barrier (fan-in) for parallel CEO requests ----

    def open_barrier(self, task_id: str, expected: set[str], timeout_s: float = 120.0) -> str:
        """Start a new barrier. Returns the barrier id.

        The harness should call this when the CEO fires a fan-out turn
        with N parallel requests. When all N replies land (or the
        timeout fires), the bus pushes a wake-up event onto the CEO's
        wake-up queue.

        v2.2.125: a barrier NEVER waits for a role that does not
        exist. The expected set is filtered down to the roles that
        actually have an agent, because a barrier that waits for a
        ghost is a barrier that never completes -- and the live
        Marigold Press cover job sat in "quoting" for exactly that
        reason: the kernel expected Sales and CFO, the company staffs
        no Sales agent, and the CFO's reply could not complete a
        barrier that was also waiting on nobody.

        When NOTHING is left to wait for (the company staffs neither
        advisor) the barrier completes at once, so the CEO is woken and
        told, instead of hanging until the timeout.
        """
        bid = str(uuid.uuid4())
        expected = set(expected)
        # v2.2.125: a barrier must outlive the model call it is waiting
        # for. The floor comes from the same budget the agent uses for
        # one call, so the two can never disagree again.
        from .budgets import barrier_timeout_floor
        timeout_s = max(float(timeout_s), barrier_timeout_floor())
        try:
            live = self.live_roles()
        except Exception:  # noqa: BLE001
            live = []
        if live:
            # A barrier must never wait for an advisor that does not
            # exist. The roster is only trusted when it NAMES an
            # advisor: a roster that names none (a company booting, a
            # partial view) is not evidence, and the expected set is
            # left alone -- exactly as it was before.
            from . import roster as role_roster
            advisors = role_roster.advisor_roles(live)
            if advisors and advisors != list(role_roster.ADVISOR_ROLES):
                present = {a.lower() for a in advisors}
                expected = {
                    r for r in expected
                    if (str(r).strip().lower() not in
                        {a.lower() for a in role_roster.ADVISOR_ROLES}
                        or str(r).strip().lower() in present)
                }
        self._barriers[bid] = Barrier(
            barrier_id=bid,
            task_id=task_id,
            expected=set(expected),
            created_at=time.time(),
            timeout_s=timeout_s,
        )
        # Mark the CEO's phase as fanning_out; it transitions to
        # 'delegated' when the barrier completes, and to 'free' when
        # the CEO sends to COO (or any non-watchdog role).
        self._task_ceo_phase[task_id] = "fanning_out"
        if not expected:
            # Nobody to wait for. Complete it now with an empty
            # reply set so the CEO wakes and can decide what to do.
            self._force_complete_barrier(bid, reason="no advisor is available")
            return bid
        # v3: schedule a watchdog timer. If the barrier doesn't
        # complete by timeout, fire barrier_complete anyway with
        # the replies we have. This is critical when the model
        # gets stuck in a re-fan-out loop and never gives the
        # workers a chance to reply.
        try:
            loop = asyncio.get_running_loop()
            loop.call_later(
                timeout_s,
                lambda b=bid: self._force_complete_barrier(b, reason="timeout"),
            )
        except RuntimeError:
            pass
        return bid

    def _force_complete_barrier(self, barrier_id: str, reason: str = "timeout") -> None:
        """Force-complete a barrier with whatever replies we have.
        Used by the watchdog timer when the workers don't reply in time.
        Marks the barrier as completed/timed_out and pushes a wake-up."""
        b = self._barriers.get(barrier_id)
        if b is None or b.completed:
            return
        # Mark each missing expected sender as timed out
        for sender in b.expected:
            if sender not in b.by_sender:
                fake = Message.new(
                    from_role="HARNESS",
                    to_role="CEO",
                    kind=MessageKind.RESPONSE,
                    body={
                        # v2.2.283. THE WINDOW CLOSED -- NOT "they never
                        # answered". A role that answers late is a role
                        # that answered, and the planner is told so (the
                        # late answer is forwarded to it).
                        "text": f"({sender} did not answer within the window — auto-failing the barrier)",
                        "verdict": "fail",
                        "timed_out": True,
                    },
                    task_id=b.task_id,
                )
                b.by_sender[sender] = fake
                b.received.append(fake)
        b.timed_out = True
        # Mark complete and push wake-up
        b.completed = True
        self._task_ceo_phase[b.task_id] = "delegated"
        event = {
            "event": "barrier_complete",
            "barrier_id": b.barrier_id,
            "task_id": b.task_id,
            "task_status": self._peek_task_status(b.task_id),
            "replies": [m.to_dict() for m in b.received],
            "timed_out": True,
            "reason": reason,
        }
        try:
            self._wakeup_queues["CEO"].put_nowait(event)
        except Exception:
            pass
        # v3.7: Sales red check. If Sales replied with verdict='red',
        # the job is declined before the COO is ever invoked. The
        # task is transitioned to DECLINED and the OWNER is notified.
        # This is a kernel-level gate — no model call needed.
        sales_red = False
        for r in b.received:
            if r.from_role == "Sales":
                v = (r.body or {}).get("verdict", "") if isinstance(r.body, dict) else ""
                if v == "red":
                    sales_red = True
                    break
        if sales_red:
            # v2.2.357. A COMPANY THAT NEVER DECLINES. The red verdict is
            # kept as a RISK and the job goes on to the COO. Without this
            # the kernel would refuse the job behind the model's back --
            # the same refusal, in a different coat.
            if self.company_never_declines(b.task_id):
                self.count_crutch("sales_red_overridden", b.task_id)
                log.warning(
                    "kernel: Sales red on task %s -- the company's policy "
                    "forbids declining, so the job continues to the COO",
                    str(b.task_id)[:8],
                )
            else:
                self._decline_on_sales_red(b.task_id, b.received, reason)
                return  # Don't auto-delegate to COO

        # v3.7: per-task barrier-timeout cap. If the CEO has already
        # hit AGENT_BARRIER_TIMEOUT_CAP (default 3) consecutive
        # barrier timeouts on this task, give up auto-delegating.
        # The task is marked abandoned so any further CEO tool calls
        # are refused (see is_task_abandoned below). This breaks the
        # "CEO infinite retry loop" that happens when a downstream
        # agent (most commonly the COO) crashes every time it tries
        # to process the message.
        cap = int(os.environ.get("AGENT_BARRIER_TIMEOUT_CAP", "3"))
        if reason == "timeout" and not sales_red:
            self._barrier_timeout_count[b.task_id] = (
                self._barrier_timeout_count.get(b.task_id, 0) + 1
            )
            self._save_state()
            if self._barrier_timeout_count[b.task_id] >= cap:
                self._abandon_task_due_to_barrier_cap(b, reason=reason)
                return  # Do NOT auto-delegate again
        # Reset the cap counter when force-complete fires for a
        # different reason (e.g. all_expected_replied early). The
        # next timeout will start counting from zero again.
        elif reason != "timeout":
            self._barrier_timeout_count[b.task_id] = 0

        # v3: auto-delegate to COO on force-complete (treats the
        # timed-out senders as 'fail' for the planning step). Skip
        # if planning is already active (e.g. the CEO delegated on
        # its own before the barrier timed out) or if the plan is
        # already locked (e.g. COO already submitted a plan).
        if (not self._auto_delegated.get(b.task_id)
                and not self.is_planning_active(b.task_id)
                and not self.is_plan_locked(b.task_id)):
            self._auto_delegated[b.task_id] = True
            self._task_ceo_phase[b.task_id] = "free"
            self.mark_planning_active(b.task_id)
            self.count_crutch("auto_delegate", b.task_id)
            self._save_state()
            reply_summary = []
            for r in b.received:
                txt = (r.body or {}).get("text", "") if isinstance(r.body, dict) else str(r.body)
                reply_summary.append({
                    "from": r.from_role,
                    "verdict": (r.body or {}).get("verdict", "") if isinstance(r.body, dict) else "",
                    "text": txt[:600],
                })
            delegation = Message.new(
                from_role="HARNESS",
                to_role="COO",
                kind=MessageKind.REQUEST,
                body=self._build_coo_delegation_body(
                    task_id=b.task_id,
                    barrier_id=b.barrier_id,
                    reason=reason,
                    received=b.received,
                    reply_summary=reply_summary,
                ),
                task_id=b.task_id,
                company_id=self._company_id_for(b.task_id) or "",
            )
            try:
                loop = asyncio.get_running_loop()
                fut = asyncio.ensure_future(self.publish(delegation))
                self._auto_delegate_futures[b.task_id] = fut
            except RuntimeError as e:
                import logging
                logging.getLogger("agentkernel").warning(
                    "force_complete: no running loop: %s", e,
                )
                pass

    def _record_barrier_reply(self, msg: Message) -> bool:
        """If a message is a RESPONSE addressed to the CEO and matches
        an open barrier's expected sender, record it. If the barrier
        is now complete, push a wake-up event onto the CEO's queue.

        Returns True if the message was consumed by a barrier (and
        therefore should NOT be delivered to the CEO's inbox
        individually). Returns False otherwise.
        """
        if msg.kind.value != "response":
            return False
        if msg.to_role != "CEO":
            return False
        # v2.2.5: record the responder BEFORE the barrier lookup. A reply
        # that arrives after its barrier already timed out matches no open
        # barrier, but the CEO still needs to know the role has answered —
        # otherwise it re-asks and collects a second, conflicting verdict.
        if msg.task_id:
            slot = self._task_responders.setdefault(msg.task_id, {})
            body = msg.body if isinstance(msg.body, dict) else {}
            text = body.get("text") or body.get("summary") or ""
            slot[msg.from_role] = str(text)[:2000]
            # v2.2.11: remember the verdict. The FIRST one wins — the
            # duplicate-responder guard (v2.2.5) stops a second verdict
            # from reaching this point, so this is the authoritative one.
            verdict = body.get("verdict")
            if verdict:
                self._task_verdicts.setdefault(msg.task_id, str(verdict).strip().lower())
            # v2.2.11: move the task along its lifecycle.
            self._advance_phase_on_reply(msg)
        # Find an open barrier expecting this sender, with the same task_id
        target_b = None
        for b in self._barriers.values():
            if b.completed:
                continue
            if b.task_id != msg.task_id:
                continue
            if msg.from_role in b.expected:
                target_b = b
                break
        if target_b is None:
            # v2.2.283. A LATE ANSWER IS AN ANSWER.
            #
            # The barrier's window closed before this reply landed, so no
            # OPEN barrier wanted it -- and it was on its way to being
            # dropped on the floor, with the planner already working
            # without the verdict the CEO asked for. (Live: the Neuragreet
            # job, 2026-11-11 -- the CEO had to forward the recovered
            # Sales and CFO verdicts by hand, twenty seconds later.)
            self._record_late_barrier_reply(msg)
            return False
        # Consume this message into the barrier; the CEO will only be
        # woken once via barrier_complete.
        if target_b.add_reply(msg):
            # Barrier complete: CEO must now delegate to COO (or take
            # some other action) before fanning out again.
            self._task_ceo_phase[target_b.task_id] = "delegated"
            event = {
                "event": "barrier_complete",
                "barrier_id": target_b.barrier_id,
                "task_id": target_b.task_id,
                "task_status": self._peek_task_status(target_b.task_id),
                "replies": [m.to_dict() for m in target_b.received],
            }
            # Route the wake-up to the CEO's per-agent queue.
            try:
                self._wakeup_queues["CEO"].put_nowait(event)
            except Exception:
                pass
            # v3: auto-delegate to COO. The MiniMax-M3 model has shown
            # it won't reliably send to COO on its own after a
            # barrier_complete. So when the CEO's first fan-out
            # barrier completes, the kernel itself publishes a
            # delegation request to COO with the Sales/CFO replies
            # attached. The CEO's phase resets to 'free' so the
            # model can continue the loop.
            if (not self._auto_delegated.get(target_b.task_id)
                    and not self.is_planning_active(target_b.task_id)
                    and not self.is_plan_locked(target_b.task_id)):
                self._auto_delegated[target_b.task_id] = True
                # Reset phase to free so the model isn't blocked from
                # any follow-up action (e.g. shipping the final).
                self._task_ceo_phase[target_b.task_id] = "free"
                self._save_state()
                # Mark planning-active so the CEO's own delegation
                # (if it tries) is rejected.
                self.mark_planning_active(target_b.task_id)
                # v2.2.11: the plan is the COO's job now.
                task_flow.on_coo_delegation(self._task_store, target_b.task_id,
                                            by="kernel")
                # Build a delegation message to COO.
                reply_summary = []
                for r in target_b.received:
                    txt = (r.body or {}).get("text", "") if isinstance(r.body, dict) else str(r.body)
                    reply_summary.append({
                        "from": r.from_role,
                        "verdict": (r.body or {}).get("verdict", "") if isinstance(r.body, dict) else "",
                        "text": txt[:600],
                    })
                delegation = Message.new(
                    from_role="HARNESS",
                    to_role="COO",
                    kind=MessageKind.REQUEST,
                    body=self._build_coo_delegation_body(
                        task_id=target_b.task_id,
                        barrier_id=target_b.barrier_id,
                        reason="barrier_complete",
                        received=target_b.received,
                        reply_summary=reply_summary,
                    ),
                    task_id=target_b.task_id,
                    company_id=self._company_id_for(target_b.task_id) or "",
                )
                # Publish directly (bypasses the CEO inbox; COO gets it).
                # Note: this is fire-and-forget from a sync context; we
                # schedule it as a task and keep a strong reference.
                try:
                    loop = asyncio.get_running_loop()
                    fut = asyncio.ensure_future(self.publish(delegation))
                    self._auto_delegate_futures[target_b.task_id] = fut
                except RuntimeError as e:
                    # No running loop — fall back to a sync log entry.
                    import logging
                    logging.getLogger("agentkernel").warning(
                        "auto-delegate: no running loop: %s", e,
                    )
                    pass
        return True

    def _record_late_barrier_reply(self, msg: Message) -> None:
        """A reply that arrives after its barrier's window closed.

        v2.2.283. A LATE ANSWER IS AN ANSWER.

        The barrier collects the replies of the roles the CEO fanned out
        to, and its window is bounded so the job cannot wait for ever.
        But a role that answers AFTER the window closed has still
        answered -- and the answer was being thrown away, with the
        planner already working without the verdict the CEO asked for.

        Live proof -- the Neuragreet job, 2026-11-11. The CEO fanned out
        to Sales and CFO; the window closed at +480 s; the kernel
        auto-delegated to the COO with "Sales did not respond in time /
        CFO did not respond in time", which was not true. Both answers
        landed in the next seconds, and the CEO had to notice the gap
        and forward them by hand, twenty seconds later.

        So:
          * the barrier's record is corrected -- the synthesized timeout
            is replaced by the reply that actually arrived, so the
            summary of the barrier tells the truth;
          * and the PLANNER is told, because it is already planning and
            must not plan without a verdict the CEO asked for.

        A reply that arrived INSIDE the window is never touched here: it
        is part of the delegation already.
        """
        if not msg.task_id:
            return
        for b in self._barriers.values():
            if not b.completed or b.task_id != msg.task_id:
                continue
            if msg.from_role not in b.expected:
                continue
            recorded = b.by_sender.get(msg.from_role)
            if recorded is None:
                continue
            rbody = recorded.body if isinstance(recorded.body, dict) else {}
            if not rbody.get("timed_out"):
                # The real reply was already recorded: this is a second
                # answer, and the first one wins (v2.2.11).
                continue
            # 1. the record becomes honest.
            b.by_sender[msg.from_role] = msg
            try:
                b.received[b.received.index(recorded)] = msg
            except ValueError:
                b.received.append(msg)
            # 2. the planner is told.
            self._forward_late_reply_to_planner(msg, b)
            return

    def _forward_late_reply_to_planner(self, msg: Message, b: Any) -> None:
        """Tell the planner about a reply that arrived after the window.

        v2.2.283. The COO is already planning (the kernel auto-delegated
        to it when the window closed), so it is told directly -- the
        same thing the CEO had to do by hand on the live job.

        If the kernel did NOT auto-delegate, the CEO has the reply in its
        inbox and can forward it itself; the kernel does not talk over
        the CEO.
        """
        if not self._auto_delegated.get(b.task_id):
            return
        body = msg.body if isinstance(msg.body, dict) else {}
        text = str(body.get("text") or body.get("summary") or "")[:2000]
        verdict = str(body.get("verdict") or "")
        addendum = Message.new(
            from_role="HARNESS",
            to_role="COO",
            kind=MessageKind.REQUEST,
            body={
                "text": (
                    "PLAN INPUT ADDENDUM (not a new brief) -- a reply from "
                    f"{msg.from_role} arrived AFTER the barrier window "
                    "closed, so the delegation you received could not "
                    "include it. Fold it into the plan: "
                    + (f"verdict {verdict}. " if verdict else "")
                    + text),
                "verdict": verdict,
                "late_reply": True,
                "late_reply_from": msg.from_role,
                "barrier_id": b.barrier_id,
            },
            task_id=b.task_id,
            company_id=self._company_id_for(b.task_id) or "",
        )
        self.count_crutch("late_barrier_reply_forwarded", b.task_id)
        try:
            loop = asyncio.get_running_loop()
            fut = asyncio.ensure_future(self.publish(addendum))
            self._auto_delegate_futures[b.task_id] = fut
        except RuntimeError as e:
            import logging
            logging.getLogger("agentkernel").warning(
                "late barrier reply: no running loop: %s", e,
            )

    def _peek_task_status(self, task_id: str) -> str:
        """Read task state. The bus doesn't own the task table, so
        callers can inject a `task_status_fn` to look it up. Defaults
        to empty string."""
        fn = getattr(self, "_task_status_fn", None)
        if fn:
            try:
                return fn(task_id)
            except Exception:
                return ""
        return ""

    def set_task_status_lookup(self, fn) -> None:
        """Install a function the bus uses to peek at task state when
        emitting wake-up events. The function takes a task_id and
        returns the current state string."""
        self._task_status_fn = fn

    def get_task_responders(self, task_id: str) -> dict[str, str]:
        """Return {role: reply_text} for advisors that already replied
        to this task.

        v2.2.5: the CEO uses this to avoid asking the same advisor the
        same question twice (which produced conflicting verdicts).
        """
        return dict(self._task_responders.get(task_id, {}))

    def _build_coo_delegation_body(
        self,
        task_id: str,
        barrier_id: str,
        reason: str,
        received: list[Any],
        reply_summary: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Build the request body the kernel publishes to COO when
        auto-delegating. The COO prompt (prompts.py:269) explicitly
        expects fields like `brief`, `sales_verdict`, `sales_risks`,
        `cfo_quote`, and `limits` — without them the COO refuses to
        invent a deliverable. Older revisions of this code only sent a
        prose `text` summary, which is why the COO kept coming back
        with "no brief, refusing to plan" errors.
        """
        # Pull the original brief from the TaskStore if wired; fall
        # back to whatever we can salvage from the barrier summary.
        task = self._lookup_task(task_id) if task_id else None
        brief, spec = self._extract_brief(task)

        # Surface Sales & CFO structured fields the COO prompt expects.
        sales_verdict = ""
        sales_risks: list[str] = []
        cfo_quote: dict[str, Any] = {}
        limits: dict[str, Any] = {}
        for r in received or []:
            body = r.body if isinstance(r.body, dict) else {}
            if r.from_role == "Sales":
                sales_verdict = body.get("verdict") or sales_verdict
                risks = body.get("risks") or body.get("sales_risks") or []
                if isinstance(risks, list):
                    sales_risks.extend(str(x) for x in risks if x)
            elif r.from_role == "CFO":
                cfo_quote = {
                    "summary": body.get("summary") or body.get("text") or "",
                    "budget": body.get("budget"),
                    "pricing": body.get("pricing"),
                    **({k: v for k, v in body.items() if k not in {
                        "text", "verdict", "tool", "_is_wakeup",
                    }}),
                } or cfo_quote
        # Sales risks that the COO might find in spec:
        if not sales_risks and isinstance(spec, dict):
            spec_risks = spec.get("risks") or []
            if isinstance(spec_risks, list):
                sales_risks.extend(str(x) for x in spec_risks if x)
        # Limits from spec:
        if isinstance(spec, dict) and isinstance(spec.get("limits"), dict):
            limits = spec["limits"]

        # Mark which senders timed out (COO should plan without them).
        timed_out = sorted({
            r.from_role for r in (received or [])
            if isinstance(r.body, dict) and r.body.get("timed_out")
        })

        text = (
            f"Kernel auto-delegation (barrier {barrier_id} {reason}).\n"
            f"Replies from {sorted(set(r.from_role for r in (received or [])))}.\n\n"
            + "\n\n---\n\n".join(
                f"**{s['from']}** ({s['verdict']}): {s['text']}"
                for s in reply_summary
            )
            + "\n\nThe original brief is included below in the `brief` field. "
            "Call `submit_plan(task_id, subtasks=[...])` with the pieces. "
            "Mark only the shippable subtask(s) `final: true`. Use "
            "`assigned_to` from your ROSTER. Note: any role marked "
            "'timed_out' did not respond in time — proceed without them."
            "\n\nv2.2.304. DO NOT COPY THE BRIEF INTO EVERY SUBTASK. The job "
            "already carries the brief — the kernel gives every piece the "
            "job's own brief — so each piece's spec needs only its "
            "assignment, requirements, risks, inputs and output_path. Write "
            "the `shared_brief` ONCE, in your first subtask; the kernel "
            "copies it into every piece. A brief that names many files, "
            "copied into every subtask, is a tool call too big for the "
            "provider to deliver: it comes back with NO ARGUMENTS and the "
            "job never starts."
            "\n\nAND YOU MAY PLAN IN BATCHES. If the brief names more files "
            "than one call can carry, call `submit_plan` with the first "
            "batch and then call it AGAIN with the next batch: a call that "
            "adds files the brief still owes is accepted, and the plan is "
            "locked only when it covers the brief. The shippable piece "
            "(`final: true`) comes in your LAST batch."
            "\n\nDo NOT call read_file or read_messages first. Do NOT iterate. "
            "submit_plan is the only tool you need; call it on your first "
            "iteration."
        )
        if timed_out:
            text += f"\n\nTimed out: {timed_out}"

        # v2.2.5: propagate the required deliverable filename. The spec
        # field `deliverable_filename` was previously written by the
        # dispatcher but read by NOTHING, so workers invented their own
        # file name and the promised deliverable never appeared. Put it
        # in the body AND in the prose so the COO can pin it in the
        # subtask brief.
        deliverable_filename = ""
        if isinstance(spec, dict):
            deliverable_filename = str(spec.get("deliverable_filename") or "")
        if deliverable_filename:
            text += (
                f"\n\nREQUIRED deliverable filename: {deliverable_filename} "
                f"— the worker MUST write it to "
                f"jobs/{task_id}/{deliverable_filename} and report that "
                f"exact path to QC."
            )
        # v2.2.55: the FILE contract. A landing page, a web app, a game
        # and an image set are SEVERAL files, and the COO is the one who
        # decides how the work is split, so the COO has to know that the
        # deliverable is a set and not a document.
        try:
            from . import brief as brief_contract
            contract = brief_contract.contract_for(spec)
        except Exception:  # noqa: BLE001
            contract = {}
        files = contract.get("required_files") or []
        if files:
            entry = str(contract.get("entry") or "")
            # v2.2.353. A JOB THAT DECLARES ONE FILE IS A DOCUMENT.
            #
            # The kernel used to call EVERY file-bearing job a SET, and
            # the COO believed it: the plan split a one-file document
            # into three pieces on three files the brief never asked for,
            # the reviewer judged those side files against the one-file
            # contract and failed them, and the job made eleven pieces for
            # one file.
            #
            # The reader that already answers "is this job a package?" is
            # ``tools.job_declares_a_package`` -- an entry point, or more
            # than one file. This delegation had its OWN, weaker answer
            # ("any file at all"), and two answers to one contract is how
            # the two readers drifted.
            #
            # Live proof -- the Tico Coffee eval job (5ba89a57), measured
            # on the v2.2.352 build, 2026-11-25: the delegation the COO
            # read said "REQUIRED deliverable files: tico-logo.md. The
            # deliverable is a SET OF FILES, not one document ... and
            # report the folder."
            try:
                from .tools import job_declares_a_package as _a_package
            except Exception:  # noqa: BLE001 -- a reader must never crash
                _a_package = None
            is_package = bool(entry) or len(files) > 1
            if _a_package is not None:
                try:
                    is_package = bool(_a_package(spec))
                except Exception:  # noqa: BLE001
                    pass
            if is_package:
                text += (
                    "\n\nREQUIRED deliverable files: " + ", ".join(map(str, files))
                    + ". The deliverable is a SET OF FILES, not one document: "
                    "the worker must write every one of them, into "
                    f"jobs/{task_id}/, and report the folder."
                    + (f" The entry point is {entry}." if entry else "")
                )
            else:
                text += (
                    "\n\nREQUIRED deliverable file: " + ", ".join(map(str, files))
                    + ". The deliverable is ONE document, not a set of "
                    "files: the worker writes it to "
                    f"jobs/{task_id}/{files[0]} and reports that exact path "
                    "to QC. Do NOT plan side files, drafts or intermediate "
                    "documents: they are not part of the deliverable, and "
                    "nothing asked for them."
                )
            if contract.get("package_format"):
                text += (
                    f" The kernel will pack them into one "
                    f"{contract['package_format']} archive."
                )
        # v2.2.276: THE QUALITY BAR. The score this job's work has to
        # reach, chosen by the customer before the job was dispatched.
        #
        # The customer asked for it: "the quality score of a job should
        # default to 0.90 and be changeable by the user before the job
        # is submitted. A (0.60 / 1.00) for a finished job should only be
        # acceptable if that is what is defined at the outset."
        #
        # So the bar is a PROMISE, and the COO is the one who turns a
        # promise into work: it goes into the delegation so it ends up in
        # the brief every piece is measured against.
        quality_bar = None
        if isinstance(spec, dict):
            try:
                quality_bar = float(spec.get("quality_bar"))
            except (TypeError, ValueError):
                quality_bar = None
        if quality_bar is not None:
            text += (
                f"\n\nQUALITY BAR: {quality_bar:.2f}. The customer set this "
                f"before the job started, and the work is judged against it: "
                f"aim for a deliverable that would score at least "
                f"{quality_bar:.2f} out of 1.00, and put the bar in the brief "
                f"of every piece that contributes to the deliverable."
            )

        return {
            "text": text,
            "brief": brief,
            "title": getattr(task, "title", "") if task is not None else "",
            "task_id": task_id,
            "sales_verdict": sales_verdict,
            "sales_risks": sales_risks,
            "cfo_quote": cfo_quote,
            "limits": limits,
            "deliverable_filename": deliverable_filename,
            "quality_bar": quality_bar,
            "barrier_id": barrier_id,
            "reason": reason,
            "auto_delegated": True,
            "timed_out": timed_out,
        }

    def set_task_lookup(self, fn) -> None:
        """Install a function the bus uses to read the Task object
        when auto-delegating to the COO. The function takes a
        task_id and returns the Task (with title + spec) or None.

        Without this hook the bus can only include the barrier-failure
        summary in the COO delegation message — the COO then has no
        idea what the user actually asked for and refuses to plan.
        The legacy runtime wires this up in company-image/app/main.py
        right after TaskStore is created.
        """
        self._task_lookup_fn = fn

    def _lookup_task(self, task_id: str) -> Any:
        fn = getattr(self, "_task_lookup_fn", None)
        if not fn:
            return None
        try:
            return fn(task_id)
        except Exception:
            return None

    # ---- v2.2.11: task phase driving ----

    def set_task_store(self, store) -> None:
        """Install the TaskStore so the bus can move a task along its
        lifecycle when it observes a workflow event.

        The bus sees two events the tools cannot see as cleanly: an
        advisor reply landing in the barrier, and the kernel's own
        auto-delegation to the COO. The company image wires this up
        right after the TaskStore is created. Without it the bus does
        not touch task state at all.
        """
        self._task_store = store

    def has_open_barrier(self, task_id: str) -> bool:
        """True if a fan-in barrier for this task is still open.

        Used by the submitted-wakeup watchdog: a task with an open
        barrier is in flight (the CEO already asked and is waiting),
        so it must NOT be nudged or the CEO asks a second time.
        """
        for b in self._barriers.values():
            if b.task_id == task_id and not b.completed and not b.timed_out:
                return True
        return False

    def get_task_verdict(self, task_id: str) -> str:
        """The advisor verdict recorded for this task ("" if none)."""
        return self._task_verdicts.get(task_id, "")

    def is_task_in_flight(self, task_id: str) -> bool:
        """True when the task is already running and must not be re-nudged.

        Three independent signals, because each covers a case the others
        miss:

        * an open fan-in barrier  -> the CEO asked and is waiting,
        * planning active/locked  -> the COO already has the plan,
        * a recorded advisor reply -> Sales and/or CFO already answered.

        Used by the company image's submitted-wakeup watchdog. Before
        v2.2.11 that watchdog only checked the task state, and the state
        never left "submitted", so it re-nudged the CEO for jobs that
        were already mid-flight. The CEO woke, found it had already
        asked Sales and CFO, asked again, and the kernel refused the
        duplicate -- the job never advanced and the log filled with
        "you already sent to Sales in this turn".
        """
        if not task_id:
            return False
        if self.has_open_barrier(task_id):
            return True
        try:
            if self.is_planning_active(task_id) or self.is_plan_locked(task_id):
                return True
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.get_task_responders(task_id):
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def _advance_phase_on_reply(self, msg: Message) -> None:
        """An advisor reply moves the task along its lifecycle.

        One advisor answering means the quoting phase started. Every
        advisor THIS COMPANY STAFFS answering means the quote is in
        (``quoted``). Once Sales has ruled, the CEO is weighing the
        verdict (``sales_review``).

        v2.2.125: this used to require Sales AND CFO, no matter who
        the company staffed. The live Marigold Press cover job proved
        what that costs: the CFO quoted, the barrier kept waiting for
        a Sales agent the company does not have, and the job sat in
        ``quoting`` until the CEO's turn hit its cap and the customer
        got nothing.
        """
        store = self._task_store
        if store is None or not msg.task_id:
            return
        try:
            responders = self.get_task_responders(msg.task_id)
        except Exception:  # noqa: BLE001
            return
        expected = {r.lower(): r for r in self.advisor_roles()}
        if not expected:
            # The roster could not be read. Fall back to the canonical
            # advisors so the phase still moves.
            from . import roster as role_roster
            expected = {r.lower(): r for r in role_roster.ADVISOR_ROLES}
        replied = {str(k or "").strip().lower() for k in responders}
        if replied & set(expected):
            task_flow.on_advisory_request(store, msg.task_id, by=msg.from_role)
        if not (set(expected) and set(expected) <= replied):
            return
        has_verdict = bool(self._task_verdicts.get(msg.task_id))
        task_flow.on_advisors_replied(
            store, msg.task_id, by=msg.from_role,
            quote_complete=True, has_verdict=has_verdict,
            advisors=", ".join(sorted(expected.values())),
        )

    def _extract_brief(self, task: Any) -> tuple[str, dict]:
        """Pull (brief_text, full_spec_dict) out of a Task. The task
        spec format varies (legacy kernel uses {text: ...}, v2 dispatch
        passes {brief, requirements, limits}, and free-form dicts are
        also possible). We do our best to surface something readable.

        v2.2.50: the brief is read by the ONE reader in
        ``agentkernel.brief``, so this method and the revision path
        can never disagree about what a task's brief is.
        """
        if task is None:
            return "", {}
        title = ""
        spec: dict = {}
        try:
            title = getattr(task, "title", "") or ""
            raw = getattr(task, "spec", None) or {}
            if isinstance(raw, dict):
                spec = raw
        except Exception:
            return title or "", {}
        text = brief_contract.brief_text(spec)
        if text:
            return text, spec
        if title:
            return title, spec
        return "", spec

    def barrier_summary(self, barrier_id: str) -> dict[str, Any] | None:
        b = self._barriers.get(barrier_id)
        return b.summary() if b else None

    def get_wakeup_queue(self, role: str | None = None) -> asyncio.Queue[dict[str, Any]]:
        """Per-agent wake-up queue. Defaults to the CEO's queue if no
        role is given (most wake-up events are CEO-targeted)."""
        target = role or "CEO"
        return self._wakeup_queues[target]

    def get_ceo_phase(self, task_id: str) -> str:
        """Return the current CEO phase for a task ('free' /
        'fanning_out' / 'delegated' / 'shipping'). Used by the kernel
        to enforce the v3 prompt's step-4 transition."""
        return self._task_ceo_phase.get(task_id, "free")

    def set_ceo_phase(self, task_id: str, phase: str) -> None:
        """Set the CEO phase. Called when the CEO sends to COO
        (delegated → free) or when the kernel advances the flow."""
        self._task_ceo_phase[task_id] = phase

    def note_worker_guidance(self, task_id: str, sender: str, recipient: str,
                             subtask_id: str) -> int:
        """Count one guidance message an orchestrator sent to a worker.

        v2.2.63. Returns how many have been sent for this
        (task, sender, recipient, subtask) so far, INCLUDING this one.

        The count is per SUBTASK, not per task: a job legitimately has
        several subtasks, and each one gets its own brief. What must not
        happen is one subtask collecting an unbounded stream of
        "corrections" from the orchestrator while the worker is trying
        to finish it.
        """
        key = f"{task_id}|{sender}|{recipient}|{subtask_id}"
        n = self._worker_guidance.get(key, 0) + 1
        self._worker_guidance[key] = n
        self._save_state()
        return n

    def worker_guidance_count(self, task_id: str, sender: str, recipient: str,
                              subtask_id: str) -> int:
        """How many guidance messages have been sent, without counting one."""
        key = f"{task_id}|{sender}|{recipient}|{subtask_id}"
        return self._worker_guidance.get(key, 0)

    def set_company_id_resolver(self, fn) -> None:
        """Inject a callable that maps task_id → company_id. Used by
        the auto-delegate path when constructing COO messages."""
        self._company_id_resolver = fn

    def _company_id_for(self, task_id: str) -> str | None:
        if self._company_id_resolver is None:
            return None
        try:
            return self._company_id_resolver(task_id)
        except Exception:
            return None

    def company_never_declines(self, task_id: str | None = None) -> bool:
        """v2.2.357. Does this company's policy forbid declining a job?

        The bus belongs to ONE company, so the answer is that company's
        policy -- read from its own ``company.json``, the same file the
        control plane writes when the operator flips the switch. One
        reader, one answer, no second copy to drift.
        """
        cid = (getattr(self, "_company_id", "")
               or self._company_id_for(task_id or "") or "")
        if not cid:
            return False
        return company_policy.company_never_declines(cid)

    def lock_plan(self, task_id: str, plan: list[dict[str, Any]]) -> None:
        """Record that a plan was submitted for this task. Subsequent
        submit_plan calls return the existing plan."""
        self._plan_locked[task_id] = True
        self._existing_plans[task_id] = plan
        # Once the plan is locked, the "planning in progress" flag is
        # no longer needed — the plan is committed.
        self._planning_active[task_id] = False
        self._save_state()

    def is_plan_locked(self, task_id: str) -> bool:
        return self._plan_locked.get(task_id, False)

    def get_existing_plan(self, task_id: str) -> list[dict[str, Any]] | None:
        return self._existing_plans.get(task_id)

    def is_planning_active(self, task_id: str) -> bool:
        """True if a planning request has been published for this task
        but the plan has not yet been submitted. Used to dedupe
        auto-delegate and CEO-delegate requests."""
        return self._planning_active.get(task_id, False)

    def mark_planning_active(self, task_id: str) -> None:
        self._planning_active[task_id] = True
        self._save_state()

    def clear_planning_active(self, task_id: str) -> None:
        self._planning_active[task_id] = False
        self._save_state()

    def has_open_barriers(self, task_id: str) -> bool:
        return any(b.task_id == task_id and not b.completed
                   for b in self._barriers.values())

    # ---- v3.7: task abandonment cap (CEO infinite-loop break) ----

    def is_task_abandoned(self, task_id: str) -> bool:
        """True if the kernel has given up on this task because a
        downstream agent (typically the COO) repeatedly failed to
        respond within the barrier timeout. Once True, the CEO's
        tool calls return an explicit 'task abandoned' error and
        the v2 dashboard sees the thread as failed."""
        return self._task_abandoned.get(task_id, False)

    def barrier_timeout_count(self, task_id: str) -> int:
        """How many barrier timeouts have fired on this task so far.
        Used by callers (and tests) to surface kernel health."""
        return self._barrier_timeout_count.get(task_id, 0)

    def _abandon_task_due_to_barrier_cap(self, b: "Barrier", reason: str) -> None:
        """Mark a task abandoned and notify OWNER that the runtime
        has given up. Triggered by the per-task barrier-timeout cap
        in _force_complete_barrier. This is the v3.7 'no infinite
        loop' safety net: if the CEO keeps fanning out and the
        worker keeps not responding, the runtime eventually stops
        retrying instead of looping forever.

        Implementation note: we don't transition the legacy task's
        state here (the legacy runtime owns that file). We do push
        a STATUS to OWNER + DASHBOARD so the user can see the task
        is stuck and the v2 dashboard's poll_thread will pick up the
        FAILED state from the legacy tasks.json anyway.
        """
        import logging
        log = logging.getLogger("agentkernel")
        self._task_abandoned[b.task_id] = True
        self.count_crutch("task_abandoned_barrier_cap", b.task_id)
        self._save_state()
        log.warning(
            "v3.7 task abandoned: task=%s barrier=%s timeouts=%d >= cap; "
            "stopping auto-delegation. User must re-submit or escalate.",
            b.task_id, b.barrier_id, self._barrier_timeout_count.get(b.task_id, 0),
        )
        # Notify OWNER via a STATUS message on the bus. The dashboard
        # subscribes to the bus so the message appears in the live
        # log + marks the task as failed in the legacy tasks.json.
        try:
            abandon_msg = Message.new(
                from_role="HARNESS",
                to_role="OWNER",
                kind=MessageKind.STATUS,
                body={
                    "text": (
                        f"Task {b.task_id[:8]} abandoned: {len(b.expected)} "
                        f"agent(s) failed to respond after "
                        f"{self._barrier_timeout_count.get(b.task_id, 0)} "
                        f"consecutive barrier timeouts. The runtime has "
                        f"stopped retrying. Re-submit the brief or "
                        f"escalate to support."
                    ),
                    "verdict": "fail",
                    "abandoned": True,
                    "task_id": b.task_id,
                    "barrier_id": b.barrier_id,
                    "reason": reason,
                },
                task_id=b.task_id,
            )
            loop = asyncio.get_running_loop()
            asyncio.ensure_future(self.publish(abandon_msg))
        except RuntimeError:
            # No running loop (e.g. tests); best-effort skip.
            pass

    # ---- v3.7: kernel state persistence ----

    def _load_state(self) -> None:
        """Load plan, phase, and auto-delegated state from disk so
        a restart resumes the in-flight plan instead of re-planning.
        Missing keys in old state files are handled gracefully."""
        if not self._state_path.exists():
            return
        try:
            import json
            with open(self._state_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            # Use .get with empty dict default so older state files
            # (saved before a field was added) don't break loading.
            for k, v in (state.get("plan_locked") or {}).items():
                self._plan_locked[k] = v
            for k, v in (state.get("existing_plans") or {}).items():
                self._existing_plans[k] = v
            for k, v in (state.get("task_ceo_phase") or {}).items():
                self._task_ceo_phase[k] = v
            for k, v in (state.get("auto_delegated") or {}).items():
                self._auto_delegated[k] = v
            for k, v in (state.get("planning_active") or {}).items():
                self._planning_active[k] = v
            for k, v in (state.get("crutch_counters") or {}).items():
                # Only restore known counters; new counters stay at default
                if k in self.crutch_counters:
                    self.crutch_counters[k] = v
            for k, v in (state.get("task_abandoned") or {}).items():
                self._task_abandoned[k] = v
            for k, v in (state.get("barrier_timeout_count") or {}).items():
                self._barrier_timeout_count[k] = v
            for k, v in (state.get("all_final_passed_emitted") or {}).items():
                self._all_final_passed_emitted[k] = list(v or [])
            # v2.2.63: the guidance count survives a restart, so a
            # restart cannot hand the model a fresh allowance in the
            # middle of a correction loop.
            for k, v in (state.get("worker_guidance") or {}).items():
                try:
                    self._worker_guidance[str(k)] = int(v)
                except (TypeError, ValueError):
                    continue
            # v2.2.54: the escalated-quality-budget set survives a restart,
            # so a job that was already parked and pinged is not pinged
            # again when the runtime comes back up.
            self._quality_budget_escalated = {
                str(t) for t in (state.get("quality_budget_escalated") or [])
            }
            # v2.2.35: the per-job intervention breakdown. Restoring it
            # must not look like an intervention, so it is loaded in bulk
            # mode (no attribution).
            with self.crutch_counters.bulk():
                for task_id, counts in (state.get("crutch_per_task") or {}).items():
                    self.crutch_counters.per_task[str(task_id)] = dict(counts or {})
            # v2.2.69: the stall watchdog's re-ask count survives a
            # restart, so the cap is really a cap. A count that a
            # restart resets lets a job that cannot finish be re-asked
            # forever -- and because the workers are a shared pool, it
            # starves the jobs that CAN finish.
            for task_id, tries in (state.get("stall_reask_count") or {}).items():
                try:
                    self._stall_reask_count[str(task_id)] = int(tries)
                except (TypeError, ValueError):
                    continue
            # v2.2.347. The no-op detections survive a restart too.
            for task_id, tries in (state.get("stall_noop_count") or {}).items():
                try:
                    self._stall_noop_count[str(task_id)] = int(tries)
                except (TypeError, ValueError):
                    continue
            # v2.2.290. The re-plan asks are durable for the same
            # reason the stall re-asks are: a cap that resets on a
            # restart is not a cap.
            for task_id, tries in (state.get("replan_asked") or {}).items():
                try:
                    self._replan_asked[str(task_id)] = int(tries)
                except (TypeError, ValueError):
                    continue
            for task_id, when in (state.get("replan_asked_at") or {}).items():
                try:
                    self._replan_asked_at[str(task_id)] = float(when)
                except (TypeError, ValueError):
                    continue
            # v2.2.388. The give-up is durable for the same reason: a
            # marker that resets on a restart is not a marker.
            for task_id, gave_up in (state.get("replan_give_up") or {}).items():
                self._replan_give_up[str(task_id)] = bool(gave_up)
        except Exception as e:
            import logging
            logging.getLogger("agentkernel").warning(
                "_load_state: failed to load %s: %s", self._state_path, e,
            )

    def _save_state(self) -> None:
        """Persist plan, phase, and auto-delegated state to disk.
        Called after every state mutation."""
        try:
            import json
            state = {
                "plan_locked": self._plan_locked,
                "existing_plans": self._existing_plans,
                "task_ceo_phase": self._task_ceo_phase,
                "auto_delegated": self._auto_delegated,
                "planning_active": self._planning_active,
                "crutch_counters": self.crutch_counters,
                "task_abandoned": self._task_abandoned,
                "barrier_timeout_count": self._barrier_timeout_count,
                # v2.2.290. How many times the COO was asked to re-plan
                # each job. Durable: the bus is recreated, and a cap that
                # resets on a restart is not a cap.
                "replan_asked": self._replan_asked,
                "replan_asked_at": self._replan_asked_at,
                # v2.2.388. Whether the kernel has already given up on
                # this job in this attempt. Durable, like the count.
                "replan_give_up": self._replan_give_up,
                "all_final_passed_emitted": self._all_final_passed_emitted,
                "quality_budget_escalated": sorted(self._quality_budget_escalated),
                "crutch_per_task": self.crutch_counters.per_task,
                "worker_guidance": self._worker_guidance,
                # v2.2.69: the stall watchdog's re-ask count survives a
                # restart.
                #
                # It was in memory, so every restart reset it -- and a
                # job that cannot finish was re-asked FOREVER. The live
                # proof: the old Tico landing-page job (690829a3) was
                # re-dispatched at 20:04 and again at 20:07, and because
                # the company's workers are a shared pool it pulled the
                # Programmer off the job the customer was waiting for --
                # the Programmer burned 25 iterations and its whole tool
                # cap on the zombie while the live job waited.
                #
                # A cap that a restart resets is not a cap.
                "stall_reask_count": self._stall_reask_count,
                # v2.2.347. The no-op detections are durable for the same
                # reason the re-asks are: a cap that resets on a restart
                # is not a cap.
                "stall_noop_count": self._stall_noop_count,
            }
            tmp = self._state_path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, default=str)
            tmp.replace(self._state_path)
        except Exception as e:
            import logging
            logging.getLogger("agentkernel").warning(
                "_save_state: failed to save %s: %s", self._state_path, e,
            )

    # ---- v2.2.35: the per-job quality budget ----

    def crutch_scope(self, task_id: str | None):
        """Charge every counter that moves inside the block to ``task_id``."""
        return self.crutch_counters.scope(task_id)

    def count_crutch(self, name: str, task_id: str | None = None,
                     amount: int = 1) -> int:
        """Increment a counter, attributing it to a task when we know it."""
        return self.crutch_counters.record(name, task_id=task_id, amount=amount)

    def crutch_budget(self) -> int:
        """How many DELIVERABLE-RISK events one job may accumulate.

        Calibrated against the measurement, not guessed.

        v2.2.35 calibrated sixteen against the live system's intervention
        count -- a number that turned out not to predict the deliverable
        (see ``DELIVERABLE_RISK_COUNTERS``), so it parked six jobs that
        scored 1.000 and missed the one that scored 0.800.

        v2.2.54 recalibrates against the same 20 live jobs, counting only
        the events where the kernel could not rescue the artifact:

        * 19 of the 20 jobs scored 1.000 and had at most 2 risk events, so
          they ship unattended;
        * the ONE job that genuinely needed an operator -- the press kit
          that was parked in ``awaiting_user`` and released by hand -- had
          8, so it is still parked and still found;
        * the one job that failed the rubric had 1, so no counter-based
          tripwire can catch it. That is what the QC gate and the eval
          rubric are for, and it is stated here rather than papered over.

        Four is the threshold that produces exactly that outcome. The old
        measure parked six jobs out of twenty -- all of them 1.000 -- and
        missed the one that failed. ``AGENT_CRUTCH_BUDGET`` can tighten it.
        """
        try:
            return max(0, int(os.environ.get("AGENT_CRUTCH_BUDGET", "4")))
        except (TypeError, ValueError):
            return 4

    def crutch_total_for(self, task_id: str) -> int:
        """The diagnostic intervention total for this job."""
        return self.crutch_counters.total_for(task_id)

    def crutch_risk_total_for(self, task_id: str) -> int:
        """How many times the kernel could not put this job right."""
        return self.crutch_counters.deliverable_risk_for(task_id)

    def crutch_budget_exceeded(self, task_id: str) -> tuple[bool, str]:
        """Is this job over its deliverable-risk budget?

        Returns ``(over, detail)``. The detail names the budget and the
        top counters, so the message is actionable rather than a number.
        """
        total = self.crutch_risk_total_for(task_id)
        budget = self.crutch_budget()
        if total <= budget:
            return False, ""
        breakdown = sorted(
            ((name, n) for name, n in self.crutch_counters.by_name(task_id).items()
             if name in DELIVERABLE_RISK_COUNTERS),
            key=lambda kv: (-kv[1], kv[0]))
        top = ", ".join(f"{name}={count}" for name, count in breakdown[:3])
        return True, (f"{total} deliverable-risk events (budget {budget}"
                      + (f": {top}" if top else "") + ")")

    def escalate_quality_budget(self, task_id: str) -> bool:
        """Escalate this job's quality-budget breach -- ONCE.

        v2.2.54. The breach used to be counted and the owner pinged EVERY
        time the delivery was attempted. The CEO retries, and the watchdog
        ticks every 15 seconds, so one parked job produced 284 counts and
        284 owner pings -- and those counts were charged to the very
        budget they were measuring, so the gate inflated the number the
        gate read. One job's own gate accounted for 568 of the 660
        interventions the live system recorded against it.

        Returns True for the FIRST breach of a job -- that is the call
        that counts it, parks it and tells the owner. Every later attempt
        returns False: the delivery is still refused, but silently, because
        the owner has already been told.
        """
        key = str(task_id or "")
        if not key:
            return True
        if key in self._quality_budget_escalated:
            return False
        self._quality_budget_escalated.add(key)
        self._save_state()
        return True

    # ---- v2.2.34: the all_final_passed event fires once per task ----

    def all_final_passed_already_emitted(self, task_id: str,
                                         finals: list[str]) -> bool:
        """True when this exact set of finals has already been announced.

        The set of final subtask ids is the key, not a bare flag: after a
        revision the superseded subtask leaves the set and the new one
        joins it, so the event fires again -- as it must.
        """
        prev = self._all_final_passed_emitted.get(task_id)
        if not prev:
            return False
        return list(prev) == list(finals)

    def mark_all_final_passed_emitted(self, task_id: str,
                                      finals: list[str]) -> None:
        """Record that this set of finals has been announced."""
        self._all_final_passed_emitted[task_id] = list(finals)
        self._save_state()

    # ---- v3.7: kernel-level decline + missing-reply defaults ----

    def _decline_on_sales_red(self, task_id: str, received: list, reason: str) -> None:
        """Sales returned verdict='red'. Decline the task at the
        kernel level — no model call needed. Transition the task
        to DECLINED, notify the CEO via wake-up, and push a status
        to OWNER."""
        from .task import TaskState
        import logging
        log = logging.getLogger("agentkernel")
        self.count_crutch("sales_red_decline", task_id)
        log.warning("kernel-decline: Sales red on task %s — declining before COO", task_id)
        # Build a decline summary from the Sales reply
        sales_msg = next((r for r in received if r.from_role == "Sales"), None)
        reason_text = ""
        if sales_msg and isinstance(sales_msg.body, dict):
            reason_text = (
                f"Sales verdict=red: "
                f"{sales_msg.body.get('reasoning', sales_msg.body.get('text', 'no reason given'))}"
            )
            risks = sales_msg.body.get("risks", [])
            if risks:
                reason_text += f" Risks: {'; '.join(risks[:3])}"
        # Notify OWNER
        try:
            decline_msg = Message.new(
                from_role="harness",
                to_role="OWNER",
                kind=MessageKind.PING_USER,
                body={
                    "action": "task_declined",
                    "task_id": task_id,
                    "reason": reason_text or "Sales declined the brief",
                    "by": "kernel",
                },
                task_id=task_id,
                company_id=self._company_id_for(task_id) or "",
            )
            loop = asyncio.get_running_loop()
            asyncio.ensure_future(self.publish(decline_msg))
        except RuntimeError:
            pass
        # Wake the CEO so it can record the decline on the task
        try:
            wakeup = {
                "event": "task_declined_by_kernel",
                "task_id": task_id,
                "reason": reason_text,
                "barrier_id": reason,
            }
            self._wakeup_queues["CEO"].put_nowait(wakeup)
        except Exception:
            pass

    def get_missing_replies(self, task_id: str) -> set[str]:
        """Return the set of expected role names that have NOT
        replied to the open barrier for this task. Used to apply
        default verdicts for timed-out advisors."""
        missing = set()
        for b in self._barriers.values():
            if b.task_id != task_id or b.completed:
                continue
            received_roles = {r.from_role for r in b.received}
            missing = b.expected - received_roles
        return missing

    # ---- replay (used by the dashboard's log view) ----

    def replay(self, limit: int = 200, task_id: str | None = None) -> list[Message]:
        """Return recent messages, newest last.

        v2.2.12: ``task_id`` scopes the replay to ONE task.

        The agent loop rebuilds its context from this on EVERY model
        turn. Without a task filter the window filled with whatever
        traffic happened to be last on the bus -- including other
        jobs' briefs. Live failure on the six-job verification run:
        the CEO woke for the FlowSync brief (50d7dde7) and, because the
        log tail still held the PREVIOUS batch's messages, asked Sales
        and CFO to price "BRIEF A - Tico Coffee Roasters" and "BRIEF B
        - Bolt Bicycle Co." instead. The advisors answered the wrong
        brief, the barrier opened on the wrong content, and the job went
        nowhere.

        An agent working on task X must only ever see task X's
        messages. Messages with no task id are company-wide and are
        kept; STATUS messages are dropped because every role emits
        them on every tool call and they are pure noise.
        """
        if not self.log_path.exists() and not self.log_path.with_name(
                self.log_path.name + ".1").exists():
            return []
        # v2.2.4: read the TAIL only. The log can reach hundreds of MB,
        # and this is called on EVERY model turn to rebuild the agent's
        # cross-agent context. Reading the whole file made each turn
        # take ~19 s.
        # v2.2.12: when scoping to a task, read a wider window so the
        # task's own earlier messages (its brief, the advisor replies)
        # are still in range even when other jobs are interleaved.
        # v2.2.62: read the RETAINED generation too. A rotation boundary
        # used to hide up to a cap's worth of messages -- including an
        # agent's own brief -- from the context rebuild.
        read_lines = limit if not task_id else max(limit, 1200)
        lines = _read_log_generations(self.log_path, max_lines=read_lines,
                                      max_bytes=4_000_000)
        msgs: list[Message] = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                m = Message.from_jsonl(line)
            except Exception:
                continue
            # STATUS messages are per-tool-call noise from every role.
            if m.kind == MessageKind.STATUS:
                continue
            if task_id and (m.task_id or "") not in ("", task_id):
                continue
            msgs.append(m)
        if task_id:
            return msgs[-limit:]
        # v2.2.62: the limit is a limit on the MESSAGES returned, not
        # on the lines read. Reading two generations can produce twice
        # the lines, and the caller asked for `limit` messages.
        return msgs[-limit:]

    def close(self) -> None:
        # v2.2.4: mark the bus closed so an in-flight publish that lands
        # after close() does not raise "I/O operation on closed file".
        # The bus schedules follow-up publishes (the barrier auto-delegation)
        # with asyncio.ensure_future, so a close() can race a pending task.
        self._closed = True
        try:
            self._log_fp.close()
        except Exception:
            pass
