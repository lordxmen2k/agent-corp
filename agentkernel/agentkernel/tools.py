"""Tool registry for the agent kernel.

Built-in tools are available to every agent. Capability tools (text_gen,
image_gen, etc.) are registered per-agent based on what the company has
access to.

A Tool is just (name, description, parameters schema, async callable).
"""
from __future__ import annotations

import inspect
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from .budgets import (EXT_LIMIT, EXT_MAX, HARD_CAP, MAX_REVIEW_EVENT_CHARS,
                      MAX_REVIEW_FILE_CHARS, add_task_extra, role_budget)
from .bus import MAX_WORKER_GUIDANCE
from .message import Message, MessageKind
from .paths import (REVISION_REFUSAL_RULE, failed_piece_replacements,
                    file_owes_work, is_an_archive_file, job_abs_path,
                    job_relative_name,
                    piece_claimed_files, piece_is_exhausted,
                    piece_is_not_over, piece_output_path,
                    piece_output_path_names_a_folder, piece_output_paths,
                    piece_owns_a_folder, piece_spec,
                    replacement_plan_payload, reviewer_notes_only)
from .task import SubtaskState, Task, TaskState
from . import brief as brief_contract
from . import drafts
from . import roster as role_roster
from . import task_flow
# v2.2.316. THE READER OF "DO THESE NOTES NAME A DEFECT". It lives in
# ``verdicts`` so that the tool path, the plan path and the message path
# cannot disagree about whether a verdict is worth handing to a worker.
from .verdicts import (actionable_notes, fail_names_no_defect,
                       pass_says_the_review_did_not_happen)

log = logging.getLogger("agentkernel")


def _live_roles(ctx: "ToolContext") -> list[str]:
    """The roles that actually have an agent right now.

    The bus is the only honest source: it holds the queues of the
    agents that are running. Returns ``[]`` when the bus cannot tell
    (an offline test, a company that has not finished booting), and
    the callers must then refuse nothing.
    """
    bus = getattr(ctx, "bus", None)
    if bus is None:
        return []
    try:
        live = bus.live_roles()
    except Exception:  # noqa: BLE001
        return []
    try:
        return [str(r) for r in (live or [])]
    except Exception:  # noqa: BLE001
        return []


def _assignment_refusal(ctx: "ToolContext", assigned_to: str) -> dict[str, Any] | None:
    """Refuse an assignment to a role that has no agent.

    An assignment to a role nobody holds can never finish: the bus
    publishes it to a role with no subscriber, so the message is
    written to the log and dropped. The subtask then sits in READY
    until the stall watchdog re-asks it three times and fails the
    whole job -- which is exactly what happened to the live BlueWave
    job, where the COO assigned a revision to "Report Writer", a role
    the company never staffed.

    So the kernel refuses the assignment and names the roles that DO
    exist. A refusal that says "no" starts another turn; a refusal
    that says "no, use one of THESE" lets the model fix it in the same
    turn. That is why the legal roles are in the message.

    Returns ``None`` when the assignment is fine, or when the roster
    is unknown (never refuse on a guess).
    """
    live = _live_roles(ctx)
    if not live:
        # Unknown roster: do not refuse. Refusing on a guess would
        # break every headless run that has no bus subscribers.
        return None
    if role_roster.role_exists(assigned_to, live):
        return None
    legal = role_roster.assignable_roles(live)
    try:
        ctx.bus.crutch_counters["assignment_refused"] += 1
    except Exception:  # noqa: BLE001
        pass
    return {
        "error": (
            f"assigned_to '{assigned_to}' has no agent in this company, so "
            f"that work could never start. Assign one of: "
            f"{', '.join(legal) if legal else '(none)'}. Do not invent a "
            f"role name."
        ),
        "assigned_to": assigned_to,
        "assignable_roles": legal,
    }


def writable_role_for(live_roles: list[str] | None,
                      preferred: str = "") -> str:
    """A role that can WRITE, for a piece that owns a file.

    v2.2.286. The role a piece is given must be able to write the file
    the piece owns.

    The preferred role wins when it can write. When it cannot -- the
    live LumiGreet job had pieces assigned to QC, the REVIEWER -- the
    role is replaced by one this company staffs AND that can write.

    ONE reader for the question (``prompts.role_can_write``) and ONE
    place that picks the replacement, so the plan gate, the piece gate
    and the change-request path cannot disagree.
    """
    from .prompts import role_can_write
    wanted = str(preferred or "").strip()
    if wanted and role_can_write(wanted):
        return wanted
    try:
        candidates = role_roster.assignable_roles(live_roles or [])
    except Exception:  # noqa: BLE001
        candidates = []
    for role in candidates:
        if role_can_write(role):
            return role
    if wanted:
        return wanted
    return ""


def _write_capability_refusal(assigned_to: str, spec: Any,
                               deliverable_path: str = "") -> dict[str, Any] | None:
    """Refuse a piece that owns a FILE to a role that cannot WRITE.

    v2.2.286. ONE QUESTION, ONE ANSWER: can this role write a file?

    The answer lives in ``prompts.ROLE_TOOL_ALLOWLIST`` -- the same table
    that hands the tools to the role -- so the gate and the grant cannot
    disagree.

    The gate fires only when the piece OWNS A FILE. A piece with no
    output path has nothing to write, so it is not gated: the reviewer
    ruling on work is a real job with no file to produce.

    Live proof -- the LumiGreet job (8d350c8a): eight pieces were
    assigned to QC (the REVIEWER), which has no ``write_file``. A
    revision owned by such a role can never change the file it owns, so
    the hand-over gate refuses it, the COO re-plans it as a fresh piece
    to the same role, and the job goes round for ever.

    The refusal names the roles that CAN write, so it is a CORRECTION
    the COO can act on in this turn.
    """
    role = str(assigned_to or "").strip()
    if not role:
        return None
    from .prompts import role_can_write, writable_roles
    if role_can_write(role):
        return None
    owns_file = False
    try:
        from .paths import piece_output_path, piece_spec
        # The spec may arrive as a dict (a plan item) or as an object
        # (a piece). ``piece_spec`` reads the object case; a dict is
        # already the spec.
        spec_map = spec if isinstance(spec, dict) else piece_spec(spec)
        if str(piece_output_path(spec_map, str(deliverable_path or "")) or ""):
            owns_file = True
    except Exception:  # noqa: BLE001
        owns_file = False
    if not owns_file and str(deliverable_path or "").strip():
        owns_file = True
    if not owns_file:
        # The piece owns no file: there is nothing it cannot write.
        return None
    legal = writable_roles()
    return {
        "error": (
            f"assigned_to '{role}' cannot write files, and this piece owns "
            f"a file -- so the piece could never produce it, and the job "
            f"would spin on it for ever. Assign a role that writes: "
            f"{', '.join(legal) if legal else '(none)'}. If the piece owns "
            f"no file, drop its output_path and keep the role."
        ),
        "assigned_to": role,
        "writable_roles": legal,
        "write_capability_refused": True,
    }


def _reject_unresolvable_plan(ctx: Any, created: list[tuple[Any, dict]],
                              sub: Any, dep: Any,
                              candidates: list[tuple[str, str, str]]
                              ) -> dict[str, Any]:
    """Roll a plan back whole and tell the COO what it may call the pieces.

    v2.2.56. A plan is atomic: one call creates every subtask. When a
    dependency could not be resolved, the old code failed ONE subtask
    and returned -- leaving the others created and never dispatched, so
    the job had pieces nobody was working on and the watchdog had
    nothing to wake. The job stranded.

    So the plan is rolled back: the subtasks this call created are
    marked superseded, and the COO is told which names it can use. The
    previous state of the job is intact, and the COO can re-plan in one
    more turn.
    """
    from .task import SubtaskState as _SS
    rolled = 0
    for other, _item in created:
        try:
            if other.state in (_SS.PASSED, _SS.SUPERSEDED):
                continue
            was = other.state.value
            other.state = _SS.SUPERSEDED
            other.updated_at = time.time()
            other.history.append({
                "at": time.time(), "from": was, "to": _SS.SUPERSEDED.value,
                "by": "kernel",
                "note": "the plan was rolled back: a dependency could not "
                        "be resolved",
            })
            ctx.tasks.save_subtask(other)
            rolled += 1
        except Exception:  # noqa: BLE001
            log.exception("could not roll back a subtask of a bad plan")
    log.warning(
        "submit_plan: rolled back %d subtask(s) -- dependency %r could not "
        "be resolved", rolled, dep)
    return {
        "error": (
            f"the dependency {str(dep)!r} does not match any piece in this "
            f"plan, so the plan was rolled back and NOTHING was started. "
            f"Call a dependency by the sibling's output file name without "
            f"its extension, or by its exact title. The names you can use "
            f"are: {_dependency_names(candidates)}. Re-plan with those."
        ),
        "unresolvable_dependency": str(dep),
        "dependency_names": _dependency_names(candidates),
        "rolled_back": rolled,
    }


def _norm_dep(text: Any) -> str:
    """A dependency name reduced to what it actually identifies.
    "Design system", "design-system", "design_system" and "DesignSystem"
    are the same piece of work. The kernel used to compare dependency
    names literally, so a COO that named its pieces the way a human
    writes them produced a plan the kernel could not resolve.
    """
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


# v2.2.57: the words that make two titles look alike WITHOUT saying
# anything about the work.
#
# The plan dedupe compares two titles by the fraction of their words
# they share. "Build the page" and "the Programmer piece" share exactly
# one word -- "the" -- and that was enough to score 0.33 and make the
# kernel reuse the FAILED piece instead of creating its replacement.
# The revision then did nothing at all, in silence.
#
# So the overlap is measured over the words that carry meaning.
_DEDUPE_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "into", "that", "this", "your",
    "our", "its", "are", "was", "were", "will", "not", "but", "you", "all",
    "any", "can", "has", "have", "his", "her", "him", "them", "they",
    "who", "how", "what", "when", "where", "which", "one", "two", "new",
    "add", "adds", "added", "make", "makes", "made", "update", "updates",
    "using", "use", "via", "per", "out", "over", "under", "after", "before",
})


def _resolve_dependency(dep: Any,
                        candidates: list[tuple[str, str, str]]) -> str | None:
    """Resolve one dependency reference to a subtask id.

    ``candidates`` are ``(id, title, output_path)`` triples.

    v2.2.56. The live symptom: the COO planned a landing page as three
    pieces -- a design system, the page copy and the page -- and wrote
    the dependencies the way a human would: ``["design-system",
    "page-copy"]``. The kernel matched an id exactly, an output_path
    basename WITH its extension, or a title that literally CONTAINED
    the dependency text, so "design-system" matched neither the file
    "design-system.md" nor the title "Design system". The plan was
    rejected, the subtask was marked failed, the other two subtasks were
    created but NEVER dispatched, and the job sat there forever.

    So the matching is now: the id, the output file name with or
    without its extension, and the title compared with punctuation and
    spacing collapsed.
    """
    want = _norm_dep(dep)
    if not want:
        return None
    raw = str(dep or "").strip()
    for cid, _title, _out in candidates:
        if cid == raw:
            return cid
    for cid, _title, out in candidates:
        if not out:
            continue
        base = out.split("/")[-1]
        stem = base.rsplit(".", 1)[0] if "." in base else base
        if _norm_dep(base) == want or _norm_dep(stem) == want:
            return cid
    for cid, title, _out in candidates:
        if _norm_dep(title) == want:
            return cid
    for cid, title, _out in candidates:
        norm = _norm_dep(title)
        if norm and (want in norm or norm in want):
            return cid
    return None


def _dependency_names(candidates: list[tuple[str, str, str]]) -> str:
    """The names a plan may use, for an actionable error message."""
    names = []
    for _cid, title, out in candidates:
        stem = ""
        if out:
            base = out.split("/")[-1]
            stem = base.rsplit(".", 1)[0] if "." in base else base
        label = stem or title
        if label:
            names.append(f"'{label}'")
    return ", ".join(names) if names else "(none)"


def declared_deliverable_name(spec: Any) -> str:
    """The FILE NAME the job declared, or "" when it declared none.

    v2.2.125. ONE reader of the contract: ``brief.contract_for``. The
    kernel used to invent ``deliverable.md`` in three places -- the
    force-progress fallback, the COO's default plan, and the
    write_file rewrite -- so a job that asked for
    ``kestrel-scope-proposal.md`` produced a file nobody asked for, the
    reviewer refused the wrong path, and the job looped.

    The declared name is, in order:
      * the contract's ENTRY file (a set's entry point);
      * the single file of a one-file contract;
      * ``deliverable_filename`` -- the structured field the customer
        filled in, which is not a contract parse.

    "" means the job declared no file, and the caller keeps its own
    default.
    """
    if not isinstance(spec, dict):
        return ""
    contract = brief_contract.contract_for(spec) or {}
    name = str(contract.get("entry") or "").strip()
    if not name:
        required = contract.get("required_files") or []
        if isinstance(required, (list, tuple)) and len(required) == 1:
            name = str(required[0] or "").strip()
    if not name:
        name = str(spec.get("deliverable_filename") or "").strip()
    if not name:
        return ""
    # Only the file name: a declared name may not walk out of the job
    # folder, and the path is built from the task id below.
    base = name.replace("\\", "/").strip().split("/")[-1].strip()
    if not base or base in (".", ".."):
        return ""
    return base


def declared_output_path(spec: Any, task_id: str) -> str:
    """The PATH of the deliverable the job declared, under the job folder.

    v2.2.125. The plan, the force-progress fallback and the write_file
    rewrite must all name the SAME file, or the reviewer refuses a file
    the job never asked for. This is that one place.
    """
    base = declared_deliverable_name(spec)
    if not base:
        return ""
    task = str(task_id or "").strip()
    if not task:
        return base
    return f"jobs/{task}/{base}"


def declared_deliverable_files(spec: Any) -> list[str]:
    """The FILE NAMES the job declared. THE reader of the SET.

    v2.2.308. A job's contract is either ONE deliverable or a PACKAGE
    of files with an entry point, and the two have DIFFERENT OWNERS:

      * a PACKAGE's entry belongs to the piece that WRITES it
        (v2.2.302), so no other piece may write it -- and the kernel's
        force-progress fallback is "another piece";
      * a job that declares ONE file has no set and no other owner, so
        that file is the piece that delivers the job (v2.2.125).

    The reader is ``brief.contract_for`` -- the same reader the plan,
    the owed-files accounting and the reviewer use -- so "what the job
    declared" has ONE answer and not one answer per reader.

    Live proof -- the customer's LumiGreet job (44c4247c): it declares
    28 files with ``entry: compose.yaml``. The Integrator piece owned
    no file, so the fallback reached for the job's declared file -- the
    ENTRY -- and wrote a markdown draft into ``compose.yaml``.
    """
    if not isinstance(spec, dict):
        return []
    contract = brief_contract.contract_for(spec) or {}
    names: list[str] = []

    def _add(raw: Any) -> None:
        if not isinstance(raw, str):
            return
        base = raw.replace("\\", "/").strip().split("/")[-1].strip()
        if not base or base in (".", ".."):
            return
        if base not in names:
            names.append(base)

    required = contract.get("required_files")
    if isinstance(required, str):
        required = [required]
    if isinstance(required, (list, tuple)):
        for item in required:
            _add(item)
    if not names:
        _add(spec.get("deliverable_filename"))
    _add(contract.get("entry"))
    return names


def job_declares_a_package(spec: Any) -> bool:
    """True when the job declared a SET of files rather than ONE deliverable.

    v2.2.308. THE OWNER OF A FILE DEPENDS ON THE SHAPE OF THE JOB.

    A job that declares ONE file and no entry point is a single
    deliverable: there is no set and no other owner, so that file is
    the piece that delivers the job, and the kernel's fallback may
    write it (v2.2.125).

    A job that declares an ENTRY, or more than one file, is a PACKAGE:
    the entry belongs to the piece that WRITES it (v2.2.302), so the
    kernel's fallback must not write it -- and a file with two owners
    is a file that ships twice, or a file that is written over.
    """
    contract = brief_contract.contract_for(spec) or {}
    if str(contract.get("entry") or "").strip():
        return True
    return len(declared_deliverable_files(spec)) > 1


def job_is_a_document(spec: Any) -> bool:
    """True when the job owes ONE document -- one file, and no entry point.

    v2.2.354. THE ONE READER OF "IS THIS A DOCUMENT".

    v2.2.353 told the COO the truth -- "the deliverable is ONE document,
    not a set of files" -- but only ASKED it to plan that way. The kernel
    still took the first plan at its word, and the first plan of a job is
    the one plan the file-set rule never touched. So the split survived
    the fix that was meant to end it.

    Live proof -- the Neuragreet eval job (34094845), measured on the
    v2.2.352 build, 2026-11-25. The brief declares ONE file
    (neuragreet-system-spec.md) and the first plan split it into three
    side files (part-a-concept-philosophy.md, part-b-economics-security.md,
    part-c-stack-vision-roadmap.md) plus a merge piece. The job made nine
    pieces for one document, the reviewer judged side files against the
    one-file contract, the Writer's piece froze with nobody on it, and the
    merge piece sat blocked for half an hour.

    So the kernel now ENFORCES what the delegation says, and the question
    is asked HERE, once. This reader agrees with ``job_declares_a_package``
    -- the reader the delegation uses -- by asking it, so the kernel has
    ONE answer to "is this job a set?".
    """
    contract = brief_contract.contract_for(spec) or {}
    files = [str(n).strip() for n in (contract.get("required_files") or [])
             if str(n or "").strip()]
    if len(files) != 1:
        return False
    if str(contract.get("entry") or "").strip():
        return False
    return not job_declares_a_package(spec)


def _pin_deliverable_filename(spec: dict[str, Any], parent_task: Any,
                              parent_id: str, final: bool) -> dict[str, Any]:
    """Pin the task's declared deliverable file name onto a final subtask.

    v2.2.9: the task spec can declare ``deliverable_filename``
    (e.g. "tico-logo.md"). The kernel tells the COO about it, but the
    COO was inconsistent: on live task 5441bfc7 it used
    "flowsync-landing-page.md", on 195759d4 it fell back to
    "deliverable.md". The user asked for a specific deliverable, so the
    kernel pins it rather than trusting the plan.

    Only the FINAL subtask is pinned -- the intermediate pieces
    (copy, design) keep their own output paths.
    """
    if not final or parent_task is None:
        return spec
    tspec = getattr(parent_task, "spec", None)
    if not isinstance(tspec, dict):
        return spec
    # v2.2.55: pin the FILE contract too, not just the file name. A job
    # that must produce index.html + styles.css + app.js has to say so
    # where the worker and the QC will both see it, or the reviewer
    # checks a landing page against a paragraph rubric.
    contract = brief_contract.contract_for(tspec)
    if contract:
        spec = dict(spec)
        spec["deliverable_spec"] = contract
        if contract.get("package_format"):
            spec["package_format"] = str(contract["package_format"])
    want = declared_deliverable_name(tspec)
    if not want:
        return spec
    wanted_path = f"jobs/{parent_id}/{want}"
    current = str(spec.get("output_path") or "")
    if current == wanted_path:
        return spec
    # v2.2.302. THE SHIPPER OF A PACKAGED JOB DOES NOT OWN THE ENTRY.
    #
    # A piece that delivers the PACKAGE -- the archive, the manifest, a
    # package report -- owns no file of the set the customer asked for,
    # and THE KERNEL BUILDS THE PACKAGE at delivery. So the entry
    # belongs to the piece that WRITES it.
    #
    # The pin gave it the entry anyway, so the packaging piece was told
    # "you own compose.yaml" and "do not rewrite another piece's source
    # file" in the same breath. The kernel asked it for that file three
    # times, the piece failed, and the job could not ship.
    #
    # Live proof -- the customer's LumiGreet job (8d350c8a): 27 of the
    # 28 declared files were on disk and correct, and the 28th -- the
    # entry -- was owned by the one piece in the job that was forbidden
    # to write it.
    #
    # So a packaging piece owns the JOB FOLDER (v2.2.182): it is a
    # check, not a file, and the set it ships is the set the other
    # pieces wrote.
    try:
        from .paths import piece_is_a_packaging_piece
        declared_now = list((contract or {}).get("required_files") or [])
        if declared_now and piece_is_a_packaging_piece(spec, declared_now):
            spec = dict(spec)
            spec["output_path"] = f"jobs/{parent_id}/"
            return spec
    except Exception:  # noqa: BLE001
        log.exception("could not tell whether the final piece is a "
                      "packaging piece")
    # v2.2.352. THE PIN DOES NOT MOVE A PIECE OFF ITS OWN FILE.
    #
    # The pin exists for a piece that owns NOTHING the job declared: the
    # COO invented a name ("flowsync-landing-page.md") or wrote
    # "deliverable.md" instead of the name the customer asked for. Two
    # kinds of piece own something real and must keep it:
    #
    #  * a piece that owns a FILE OF THE JOB'S OWN SET, and
    #  * a REVISION, whose file is the file of the piece it revises.
    #
    # Live proof -- the NimbusDesk eval job (f7ae2aff), measured on the
    # v2.2.351 build, 2026-11-25. The CSS piece failed, the plan made a
    # revision of it and marked the revision final, and the pin moved
    # that revision onto the job's ENTRY file: "Revise NimbusDesk
    # stylesheet" was handed the HTML, the CSS was never fixed, and the
    # job made three revisions of a file nobody was working on.
    declared_set: set[str] = set()
    for _n in (contract or {}).get("required_files") or []:
        _b = str(_n).replace("\\", "/").strip().split("/")[-1].strip()
        if _b:
            declared_set.add(_b)
    if str(spec.get("revision_of") or ""):
        # A revision rewrites the file of the piece it revises. The
        # inheritance (v2.2.345) has already put that path here.
        return spec
    if current:
        _base = current.replace("\\", "/").rstrip("/").split("/")[-1].strip()
        if _base and _base in declared_set:
            return spec
    spec = dict(spec)
    spec["output_path"] = wanted_path
    return spec


def _merge_plan_spec(existing: dict[str, Any],
                     incoming: dict[str, Any]) -> dict[str, Any]:
    """Merge a plan item's spec over the spec of a REUSED piece.

    v2.2.128. The dedupe reuses a piece that is already there, and the
    reused piece's OWN spec is what gets dispatched -- so the newest QC
    verdict was thrown away.

    Live symptom: task cbc59594. The third dispatch carried the FIRST
    reviewer's 1,668 characters of notes instead of the SECOND
    reviewer's 2,433 characters. The worker was told to fix the wrong
    thing.

    Only the keys the new item ACTUALLY provides are taken. An empty
    value is not a value: a plan item that names no output_path must
    not erase the piece's output_path, and one that names no
    revision_of must not erase the piece's revision_of.
    """
    merged = dict(existing) if isinstance(existing, dict) else {}
    if not isinstance(incoming, dict):
        return merged
    for key, value in incoming.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, (dict, list, tuple)) and not value:
            continue
        merged[key] = value
    return merged


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]   # JSON-schema-like
    fn: Callable[..., Awaitable[Any]]


def tool(name: str, description: str, parameters: dict[str, Any]):
    """Decorator for registering a tool function."""

    def wrap(fn: Callable[..., Awaitable[Any]]) -> Tool:
        return Tool(name=name, description=description, parameters=parameters, fn=fn)

    return wrap


# A ToolContext is passed into every tool fn. It's the agent's
# handle back to the bus, the task store, the meter, and the
# user-facing ping channel.
#: v2.2.360. THE STATUS THAT MEANS "THE JOB I AM WORKING ON".
#:
#: A ship is the CEO's own final step: it delivers the job the CEO was
#: woken for. It is the ONE outcome where the task the call names and
#: the task the CEO is working on are supposed to be the same job -- and
#: so it is the one outcome where v2.2.6's correction still applies.
_SHIP_STATUSES = ("delivered",)


def _status_is_a_ship(status: Any) -> bool:
    """True when this status is the ship."""
    return str(status or "").strip().lower() in _SHIP_STATUSES


@dataclass
class ToolContext:
    role: str
    company_id: str
    bus: Any              # MessageBus
    tasks: Any            # TaskStore
    state: Any            # per-agent state dict
    meter: Any
    on_ping_user: Callable[[str, str], Awaitable[None]] | None = None
    on_request_credits: Callable[[float, str], Awaitable[None]] | None = None
    model_client: Any = None  # ModelClient (for capability tools)
    # v0.8.18.2: the task the agent is currently planning for. Set by
    # the Agent's _execute_tool from self.current_task_id. Tools that
    # mutate per-task state (submit_plan, create_subtask, update_task)
    # use this to refuse calls targeting a different task — the live
    # v0.8.18 bug had the COO submit_plan targeting 6151f6b2 when the
    # HARNESS had asked it to plan for 18e69e9b, silently redirecting
    # all subsequent work to the wrong task.
    current_task_id: str | None = None
    # v2.2.13: the subtask the agent is currently working on. A worker
    # is dispatched with the PARENT task id in the message and its own
    # subtask id in the body. The kernel needs the subtask id to
    # enforce the deliverable contract: write to the pinned output
    # path, hand the file to QC, and update the right task.
    current_subtask_id: str | None = None
    # v2.2.9: files this agent has already written in the CURRENT turn.
    # The Agent owns the set and resets it when a turn starts, so a
    # revision (a new turn with spec.qc_feedback) can rewrite the file
    # while a same-turn re-draft cannot.
    turn_written_paths: set[str] | None = None
    # v2.2.32: how many times the agent has drafted each path in THIS turn,
    # and which paths were rejected by keep-the-best. A second write to the
    # same path is refused UNLESS the previous candidate was rejected and
    # the model was told what was wrong -- that is a fix-your-draft loop
    # with feedback, not the blind re-draft hole v2.2.9 closed.
    turn_draft_attempts: dict[str, int] | None = None
    turn_draft_rejected: set[str] | None = None
    # v2.2.147: the ROUND this tool call belongs to -- one id per turn of
    # the agent. The "which file is owed" ask is published once per round,
    # and the cap counts rounds, so the two publishers of that message
    # cannot charge the worker twice for one ask.
    round_id: str | None = None
    # v2.2.286. DID THE PROVIDER REFUSE THIS TURN?
    #
    # A turn whose model call was refused by the provider is a turn the
    # worker never really got: it had no chance to rewrite the file. So
    # when the hand-over gate refuses the hand-over, the refusal must
    # not be charged to the worker -- the worker did not refuse to do
    # anything.
    #
    # The Agent owns the flag (it is the thing that talks to the
    # provider) and hands it down through the context, so the MESSAGE
    # path and the AUTO hand-off path read the SAME fact.
    turn_provider_refused: bool = False
    # v2.2.304. THE ARGUMENTS OF THE CALL IN FLIGHT, AS THEY ARRIVED.
    #
    # The Agent sets this before every tool call. It is the raw text the
    # provider sent, and it is what lets a refusal say "your call carried
    # nothing" apart from "your call carried something the kernel could
    # not read" -- two facts that used to be the same empty dict.
    raw_tool_arguments: str = ""


# ---- ONE company root ------------------------------------------------------
#
# v2.2.137. This file used to answer "where does this company live" on
# its own, from AGENT_CORP_DATA -- and the reader answered it a SECOND
# time, from a hard-coded ``/tmp/agent-corp-data/<company_id>`` that
# does not exist in the deployed product. Two answers, and the second
# one was the one the model was TOLD about, so it probed inside a
# folder that holds nothing until the stuck-on-errors guard ended the
# turn.
#
# There is now ONE answer: ``agentkernel.paths.resolve_company_root``.
# Every reader, writer, job folder and workspace root below goes
# through it, so they cannot disagree -- and a miss is reported
# against a path that is really there.


def _company_root(company_id: str) -> "Path":
    """The folder that holds this company's files.

    ONE answer, from ``agentkernel.paths``. The resolver picks the
    layout that HOLDS company files -- not the one that merely exists
    -- and falls back to the preferred layout for a company that has
    not written anything yet.
    """
    from . import paths as job_paths
    return job_paths.resolve_company_root(str(company_id or ""))


# ---- built-in tools (every agent gets these) ----

def _is_finished_task(tasks: Any, task_id: str | None) -> bool:
    """True when ``task_id`` names a task that has already finished.

    Used to spot a STALE task id: a model that names a task which is
    retired, delivered, declined or failed is quoting an old brief, not
    the one it was woken for. The check is deliberately conservative --
    an unknown id, or a store that cannot answer, is NOT treated as
    stale.
    """
    if not task_id:
        return False
    getter = getattr(tasks, "get", None)
    if getter is None:
        return False
    try:
        t = getter(task_id)
    except Exception:  # noqa: BLE001
        return False
    if t is None:
        return False
    state = getattr(t, "state", None)
    try:
        return state in TaskState.terminal()
    except Exception:  # noqa: BLE001
        return False


def _delivery_is_allowed(tasks: Any, task_id: str) -> tuple[bool, str]:
    """May this task be shipped?

    v2.2.13: only after QC has ruled on every final subtask.

    A task with no subtasks at all is allowed: there is nothing for QC
    to rule on (the "Sales yellow + COO wrote the file directly" path).
    """
    try:
        subs = tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        return True, ""
    if not subs:
        return True, ""
    from .task import SubtaskState
    live = [s for s in subs if s.state != SubtaskState.SUPERSEDED]
    finals = [s for s in live if s.final]
    if not finals:
        # The COO marked no subtask final. Fall back to all live
        # subtasks: the deliverable is still whatever they produced.
        finals = live
    if not finals:
        return True, ""
    pending = [s for s in finals if s.state != SubtaskState.PASSED]
    if pending:
        names = ", ".join(
            f"{getattr(s, 'assigned_to', '?')} ({s.state.value})"
            for s in pending[:4]
        )
        return False, (
            f"{len(pending)} of {len(finals)} final subtask(s) have not "
            f"passed QC: {names}"
        )
    return True, ""


def _revision_baseline_files(ctx: Any, parent_id: str,
                             spec: dict[str, Any]) -> dict[str, str]:
    """The DELIVERED version a revision was asked to change.

    v2.2.101. The kernel snapshots the customer's version the moment a
    change request opens, so the baseline is READ, not remembered.

    Returns ``{}`` when this is not a revision, when the spec carries no
    ``base_version``, or when the snapshot cannot be read -- and a
    missing baseline simply means "judge the whole set", which is the
    behaviour of a first delivery.
    """
    if not isinstance(spec, dict):
        return {}
    base_version = spec.get("base_version")
    if not base_version:
        return {}
    try:
        version = int(base_version)
    except (TypeError, ValueError):
        return {}
    if version < 1:
        return {}
    company_id = str(getattr(ctx, "company_id", "") or "")
    if not company_id or not parent_id:
        return {}
    try:
        from . import changes as change_contract
        return change_contract.version_files(company_id, parent_id, version)
    except Exception:  # noqa: BLE001
        log.exception("could not read the base version of %s",
                      str(parent_id)[:8])
        return {}


def _job_brief_text(ctx: Any, parent_id: str) -> str:
    """The JOB's own brief text -- the words the production bar reads.

    v2.2.223. The brief is the customer's text, and the production check
    reads it the way the reviewer reads it: the parent job's spec, through
    the ONE brief reader (``brief.brief_text``), so the gate and the
    reviewer cannot disagree about what the job asked for.
    """
    try:
        from . import brief as brief_contract
        tasks = getattr(ctx, "tasks", None)
        if tasks is None:
            return ""
        parent = tasks.get(str(parent_id or ""))
        parent_spec = getattr(parent, "spec", None)
        if isinstance(parent_spec, dict):
            return brief_contract.brief_text(parent_spec)
    except Exception:  # noqa: BLE001
        log.exception("could not read the brief of %s", str(parent_id)[:8])
    return ""


def _job_contract(ctx: Any, parent_id: str,
                  spec: dict[str, Any]) -> dict[str, Any]:
    """The contract of this job: the files it must ship.

    v2.2.271. The same reader ``_declared_set_files`` uses, so the
    package and the checks always agree about what the customer asked
    for.
    """
    from . import brief as brief_contract
    try:
        contract = brief_contract.contract_for(spec)
        if not contract:
            parent_spec = getattr(ctx.tasks.get(parent_id), "spec", None)
            contract = brief_contract.contract_for(parent_spec)
        return contract or {}
    except Exception:  # noqa: BLE001
        log.exception("could not read the contract of %s",
                      str(parent_id)[:8])
        return {}


def _shipped_file_names(ctx: Any, parent_id: str) -> set[str]:
    """The names of the files the customer's PACKAGE carries.

    v2.2.268. ONE reader: ``package.list_files`` -- the same reader the
    packaging uses -- so the check and the archive always agree about
    what is in the deliverable.

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the icons
    the page links to are in the job folder and in the archive, and the
    check called them missing because it only knew the brief's 30
    files. The worker rewrote the manifest 705 times and the job never
    shipped.
    """
    try:
        from . import package
        contract = _job_contract(ctx, parent_id, {})
        return set(package.list_files(
            _job_folder(ctx, parent_id),
            declared=package.declared_names(contract)))
    except Exception:  # noqa: BLE001
        log.exception("could not read the shipped files of %s",
                      str(parent_id)[:8])
        return set()


def _deliverable_consistency(ctx: Any, parent_id: str,
                             spec: dict[str, Any]) -> tuple[list[Any],
                                                            list[str], bool]:
    """The consistency findings, and the problems that block a hand-off.

    v2.2.101. ONE deciding place.

    A REVISION is judged against the version it was asked to change. A
    problem that was ALREADY in that version belongs to the DELIVERED
    version, not to the revision -- and a revision's scope is the
    customer's change and nothing else.

    Live proof: the Tico Coffee job's delivered landing page styles
    eight classes the page never uses (``.btn``, ``.wordmark-name``,
    ``.hero-cta``, ...) and leaves twenty-nine of the page's own
    classes unstyled. The customer asked for one small edit. The gate
    refused the revision's hand-off over those PRE-EXISTING problems
    and told the worker to fix every one of them; the worker then spent
    thirty tool calls rewriting the stylesheet, hit the tool cap, and
    the revision could not ship. The customer could not change their
    own job at all.

    The third value says whether a baseline was applied, so the caller
    can tell the worker whether the problems it is shown are the ones
    THIS change introduced.

    v2.2.104. AN INCOMPLETE SET IS NOT JUDGED AT ALL.

    A set that is missing a file cannot be judged for consistency: the
    CSS and the JS are not there to agree with the HTML. And the
    checker does not say "this file is missing" -- it says "the page
    loads 'app.js' with <script> but that file is not part of the
    deliverable", which is a DEFECT statement about a set that is
    merely UNFINISHED. Every caller of this function then repeats
    that defect as a work order.

    Live proof: the Verdem Coffee landing page (task ``dc1c9104``).
    The worker wrote ``index.html`` and handed the set over; this
    check called ``app.js`` "not part of the deliverable" and told
    the worker to "write the file again". The worker rewrote
    ``index.html`` four times, never wrote ``app.js``, and the job
    shipped nothing.

    So an incomplete set produces NO findings here. The missing files
    are named by the ONE decision (``set_completion_action``), and the
    consistency question is asked only of a set that is complete.
    """
    from . import static_check
    try:
        baseline = _revision_baseline_files(ctx, parent_id, spec)
        missing = _missing_declared_files(
            ctx, parent_id, _effective_set_spec(ctx, parent_id, spec))
        if missing:
            return [], [], bool(baseline)
        files = _declared_set_files(ctx, parent_id, spec)
        if not files:
            return [], [], False
        # v2.2.268. THE DELIVERABLE IS WHAT SHIPS.
        #
        # The check asks "does the browser get a 404?". The answer has
        # to be read off the DELIVERABLE -- the job folder the archive
        # is built from -- and not off the brief's list of files, which
        # is a SUBSET of it.
        #
        # Live proof -- the LumiGreet job (8d350c8a), 2026-10-29. The
        # brief named 30 files; the archive ships 63. The PWA icons
        # (icon.svg, icon-192.png, icon-512.png, icon-maskable-512.png)
        # are in the folder and in the archive, and the manifest and the
        # page link to them. The check called them "not part of the
        # deliverable, so the browser gets a 404" -- a 404 that cannot
        # happen -- and the Programmer rewrote the manifest and the page
        # over and over: 705 superseded pieces in one job, and the job
        # never reached delivered.
        shipped = _shipped_file_names(ctx, parent_id)
        findings = static_check.new_findings(
            files, baseline or None, extra_names=shipped)
        # v2.2.223, v2.2.234. THE PRODUCTION BAR.
        #
        # The brief says what the product is made of; this says whether the
        # FILES are made of it. A set of static files for a product the
        # brief says has a server is a picture of the product, not the
        # product.
        #
        # v2.2.234. It speaks when the set is COMPLETE. The set is built
        # one file at a time, so grading it at every step refuses the
        # hand-off of a file that is perfectly good for a reason that is
        # only true while the rest of the product is still being written.
        if _declared_set_is_complete(ctx, parent_id, spec, files):
            # v2.2.273. The proof can be a file the DELIVERABLE ships:
            # the Dockerfile of the LumiGreet job (8d350c8a) was on disk
            # and in the archive, and the bar said there was no proof of
            # a container build.
            findings = findings + static_check.production_findings(
                files, _job_brief_text(ctx, parent_id), extra_names=shipped)
        problems = [f.detail for f in findings if f.severity == "error"]
        return findings, problems, bool(baseline)
    except Exception:  # noqa: BLE001
        log.exception("could not check the deliverable of %s",
                      str(parent_id)[:8])
        return [], [], False


def _declared_file_names(ctx: Any, parent_id: str, spec: Any) -> list[str]:
    """The names of the files the JOB declared.

    v2.2.174. ONE reader for the declared set, so the reader that says
    "which files does this piece own" and the reader that says "what is
    wrong with the set" cannot disagree about what the job owes.
    """
    try:
        files = _declared_set_files(ctx, parent_id, spec)
    except Exception:  # noqa: BLE001
        return []
    return [str(name) for name in files]


def piece_owned_files(ctx: Any, parent_id: str, spec: Any,
                       sub: Any = None) -> set[str]:
    """The files this PIECE owns.

    v2.2.174. "YOUR DELIVERABLE DOES NOT HANG TOGETHER" MUST BE ABOUT
    THIS PIECE'S FILES.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. The deliverable is a SET of six files and the plan splits
    it into pieces, one per file. The kernel checks the whole SET for
    consistency, so it finds problems in files this piece does not own --
    and then it tells the worker of ONE piece about the problems in ALL of
    them. At 05:31:36, and every five seconds after it, the deployed
    company logged::

        force-progress: the code deliverable for 13f6a6c9 does not hang
        together -- telling the worker instead of handing it over

    said to the COPYWRITER, whose piece is README.md, about TWENTY-SIX
    dead rules in styles.css. The Copywriter rewrote README.md
    thirty-one times, hit the tool cap, and the job shipped nothing.

    So the kernel must know which files a piece owns, and it must answer
    only about those. The sources, in order of authority:

    1. the piece's own output path (the ONE reader, v2.2.153). A piece
       whose path is the JOB FOLDER owns the whole set: that is the
       Integrator's packaging piece, and it is the piece that has to make
       the set agree.
    2. the DECLARED path of every file the piece's brief asks it to
       write -- "Write ONE file: jobs/<task>/README.md".

    (2) is read from the brief because that is where a piece that owns two
    files says so. A bare file NAME is not enough: the final-assembly
    piece NAMES every file of the set ("the folder contains exactly the
    six required files: index.html, app.js, ...") while owning none of
    them, and reading that as ownership would put the whole set's
    problems back on one worker.
    """
    owned: set[str] = set()
    spec = spec if isinstance(spec, dict) else {}
    declared = _declared_file_names(ctx, parent_id, spec)
    # v2.2.186. THE PIECE THAT SHIPS THE SET OWNS THE SET.
    #
    # The set is judged as a whole, so somebody has to be answerable for
    # the whole of it, and that somebody is the piece that SHIPS it.
    #
    # This is not a new rule: ``_piece_ownable_files`` (v2.2.148) already
    # says it -- "if the piece delivers the whole set, it owns the whole
    # declared set" -- and the two readers disagreed. The ownership
    # reader did not have the rule, so a job whose plan has ONE piece
    # that writes the whole set had nobody answerable for the files it
    # under-declared: the stylesheet's dead rules were reported to
    # nobody and the job could not be fixed.
    #
    # Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    # 2026-10-27: v2.2.185 turned the scoping on for the first time and
    # the kernel's own tests caught the gap the same day.
    try:
        if _delivers_the_whole_set(ctx, sub, parent_id, list(declared)):
            owned.update(declared)
    except Exception:  # noqa: BLE001
        log.exception("could not decide who ships the set of %s",
                      str(parent_id)[:8])
    own_path = piece_output_path(
        spec, str(getattr(sub, "deliverable_path", "") or ""))
    name = job_relative_name(own_path, parent_id) if own_path else ""
    if not own_path:
        # v2.2.345. A PIECE THE KERNEL CANNOT READ OWNS NOTHING.
        #
        # The old rule gave the WHOLE declared set to a piece whose path
        # the kernel could not read, on the grounds that guessing is the
        # lesser risk. The live Beacon & Form job (``c7bee7d6``) proved
        # it is the GREATER risk: the Designer's piece had no output
        # path, so it owned all three declared files, so the banned-word
        # scan found "placeholder" in the PROGRAMMER's HTML and failed
        # the DESIGNER for it. The Designer redid the stylesheet three
        # times for a defect it did not own, and the job's piece count
        # went from three to thirteen.
        #
        # A finding that names a file is that file's problem, and the
        # piece that SHIPS the set owns the set (v2.2.186). A piece that
        # owns nothing is told about nothing -- which is true, and is
        # what stops the revision loop.
        pass
    elif own_path.endswith("/") or (name and "." not in name):
        # The piece owns the FOLDER: it owns the whole set.
        owned.update(declared)
    elif name:
        # v2.2.242. The owned set holds DECLARED names, so the file this
        # piece owns is named the way the contract names it --
        # "backend/src/config.ts", not "config.ts".
        for candidate in declared:
            if job_relative_name(candidate, parent_id) == name:
                owned.add(candidate)
        if name not in owned:
            # A file the job does not declare is still the piece's own
            # file: a finding that names it is the piece's problem.
            owned.add(name)
            owned.add(name.rsplit("/", 1)[-1])
    brief = str(spec.get("brief") or "")
    if brief:
        for candidate in declared:
            if re.search(r"[/\\]" + re.escape(candidate) + r"(?![A-Za-z0-9_])",
                         brief):
                owned.add(candidate)
    return owned


def problems_for_owned_files(findings: list[Any], owned: set[str],
                              declared: list[str]) -> list[str]:
    """The problems in the files THIS PIECE owns.

    v2.2.174. A finding that names a file is that file's problem. A finding
    that names NO file is a problem with the SET as a whole, and only a
    piece that owns the whole set can fix it.

    So the Copywriter of the README is told about the README, the Designer
    is told about the stylesheet, and the Integrator -- who owns the folder
    -- is told about the whole set. That is the same rule the QC applies
    when it rules: a verdict is about a piece of content, and a piece owns
    its files.
    """
    if not owned:
        return []
    errors = [f for f in findings
              if str(getattr(f, "severity", "") or "") == "error"]
    owns_everything = bool(declared) and set(declared).issubset(owned)
    out: list[str] = []
    for f in errors:
        where = str(getattr(f, "file", "") or "")
        detail = str(getattr(f, "detail", "") or "")
        if not where:
            if owns_everything:
                out.append(detail)
            continue
        if where in owned:
            out.append(detail)
    return out


def _qc_handoff_problems(ctx: Any, body: dict[str, Any]) -> list[str]:
    """The problems that make a hand-off to the reviewer premature.

    v2.2.91. One implementation, one deciding place: the same check the
    kernel's auto hand-off runs, asked here so that the worker's own
    ``send_message(to="QC")`` cannot bypass it.

    v2.2.101. On a REVISION the check is made against the version the
    change was asked to change, so a problem that was already there
    cannot refuse the hand-off for ever.

    It answers with the problems and nothing else. An empty list means
    the set may be handed over -- and a set that is not a web set, or a
    subtask that is not in scope, produces an empty list, because the
    check never invents a contract the brief did not ask for.

    v2.2.104. The answer comes from the ONE decision
    (``set_completion_action``), so the gate cannot say one thing here
    and another thing there. An INCOMPLETE set has no problems: it has
    missing files, and the missing files are named by the decision that
    says so.
    """
    action, items = _current_set_action(ctx)
    if action != "inconsistent":
        return []
    return [str(p) for p in items]


#: v2.2.150: room left in the reviewer's window for the markers that
#: say a file was cut, and for the JSON escaping of the text itself.
_REVIEW_MARK_ROOM = 4000

#: v2.2.248: how much of the reviewer's window is kept for the OTHER files
#: of a set deliverable, when the file under review takes the rest.
#:
#: The file under review is the one the reviewer has to judge, and it
#: cannot be read any other way -- so it takes what the window has. The
#: other files are context: the reviewer needs enough of them to know the
#: file belongs to its set, not all of them to judge it.
_REVIEW_OTHERS_FLOOR = 20000


def _mark_fragment(text: str, shown: int, total: int, name: str) -> str:
    """Say, INSIDE the text, that this is a fragment of a file.

    v2.2.150. The drip-arcade review on the v2.2.148 build: the review
    body was 25,924 chars and the window cut it at 24,000. The cut
    landed 1,924 chars into the end of ``styles.css``, in the middle of
    the ``.overlay`` rule, with nothing to say so -- and the reviewer's
    own words were "my copy of styles.css is truncated from the
    ``.overlay {`` rule onward". It knew, because it read the cut as a
    cut. A reviewer that DOES NOT notice would read a fragment as the
    file and rule "there is no such rule in the stylesheet" about a
    rule that is there.

    So a cut file says so, in its own text, with the size the file
    really is.
    """
    return (
        text[:shown]
        + f"\n\n[... CUT BY THE KERNEL: this is {shown} of {total} "
          f"characters of {name}. The rest of the file is NOT in this "
          f"request. Judge what is here as a FRAGMENT of the file, or "
          f"ask the worker for the rest of it.]"
    )


def _name_the_file_in_a_review_request(ctx: Any,
                                       body: dict[str, Any]) -> dict[str, Any]:
    """Name the file a review request is about -- IN PLACE.

    v2.2.274. A REQUEST THAT NAMES THE FILE GETS THE FILE.

    The worker hands the reviewer its own BRIEF -- the piece's spec --
    and the spec calls the file "output_path". The kernel looked for
    "deliverable_path", found nothing, attached no content, and the
    reviewer was asked to judge a file it cannot read::

        "NO deliverable_content in this request: the body carries only
         brief/output_path/qc_feedback -- QC cannot read the disk, so
         the full byte-exact text of <path> must be pasted into the
         re-filed request."

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the
    manifest failed twice and .env.example failed once for exactly this,
    and the reviewer's notes said the same omission had already failed
    the manifest job twice.

    So the file the request NAMES is the file the reviewer gets, and the
    piece's own pinned path is the fallback when the request names none.
    The body is filled IN PLACE: the message that carries it was built
    before this ran and holds THIS dict.
    """
    if not isinstance(body, dict) or body.get("deliverable_path"):
        return body
    named = str(body.get("output_path") or "")
    if not named:
        sub_id = str(body.get("subtask_id") or "")
        if sub_id:
            try:
                sub = ctx.tasks.get_subtask(sub_id)
            except Exception:  # noqa: BLE001
                sub = None
            if sub is not None:
                named = str(getattr(sub, "deliverable_path", "") or "")
                if not named:
                    # v2.2.328. THE PIECE'S OWN PINNED PATH.
                    #
                    # The comment above says "the piece's own pinned path
                    # is the fallback when the request names none" -- and
                    # the code read ``deliverable_path``, which is NOT the
                    # pinned path. The pinned path is
                    # ``spec["output_path"]``, and it is almost never
                    # copied onto the subtask: only a change request sets
                    # ``deliverable_path`` (changes.py).
                    #
                    # Live proof -- the customer's LumiGreet job
                    # (44c4247c), the deployed v2.2.327 build, 2026-11-22:
                    # the pieces the COO re-planned named their file in
                    # ``spec.output_path`` while their
                    # ``deliverable_path`` was EMPTY, so ``deliv`` was
                    # empty, so ``attach_review_input`` was SKIPPED and
                    # the reviewer was asked to judge a file it was never
                    # shown. It said so in its verdict: "in this QC
                    # session I cannot open the file (no read access in
                    # this lane), so I will not certify content I have
                    # not seen".
                    #
                    # So the pinned path is read through the ONE reader
                    # that validates it (v2.2.44: a pin from another job
                    # is not a contract anybody may write to).
                    named = _pinned_output_path(ctx, sub)
    if named:
        body["deliverable_path"] = named
        body["deliverable_path_named_by"] = (
            "this request named the file it is about, so the kernel "
            "attached that file to it")
    return body


def _attach_deliverable_content(body: dict[str, Any], ctx: Any) -> dict[str, Any]:
    """Put the deliverable's text into a QC request.

    v2.2.15: the QC has no read_file any more (it looped on it), so
    the kernel hands it the content it has to judge. The file is read
    once, here, by code that cannot loop.

    v2.2.92: and an IMAGE deliverable is handed over as an IMAGE.
    The reviewer could not see a poster before -- the kernel put the
    path in the request and the reviewer had to imagine the picture.
    The bytes are now attached as an image part, so the reviewing
    model looks at the deliverable the way the customer will.
    """
    path = body.get("deliverable_path")
    if body.get("deliverable_content"):
        return body
    if not path:
        # v2.2.328. A REQUEST THAT NAMES NO FILE GETS THE FILE.
        #
        # The QC has no read_file (v2.2.15): the kernel hands it the
        # bytes to judge, and a request that names no file gave the
        # reviewer nothing at all. The reviewer said so in its verdict:
        #
        #   "in this QC session I cannot open the file (no read access
        #    in this lane), so I will not certify content I have not
        #    seen"
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), the
        # deployed v2.2.327 build, 2026-11-22: the pieces the COO
        # re-planned named their file in ``spec.output_path`` while their
        # ``deliverable_path`` was EMPTY, so the reviewer was asked to
        # judge a file it was never shown -- and it failed the piece for
        # saying so.
        #
        # So a request that names no file falls back to the path the
        # CONTRACT pins -- the same reader the path-that-does-not-
        # resolve fallback already uses (v2.2.135) -- and the request is
        # rewritten to name it, so the verdict records the path the file
        # really is at.
        pinned = _pinned_output_path(ctx)
        if not pinned:
            return body
        path = str(pinned)
        body = dict(body)
        body["deliverable_path"] = pinned
        body["deliverable_path_corrected"] = (
            "this request named no file, so the deliverable attached here "
            f"is the one the contract pins: {pinned}")
    try:
        p = _resolve_workspace_file(ctx.company_id, str(path),
                                    ctx.current_task_id,
                                    extra_job_ids=_scope_job_ids(ctx, body),
                                    bus=ctx.bus)
    except Exception:  # noqa: BLE001
        p = None
    if p is None or not p.exists():
        # v2.2.135: THE DECLARED PATH IS THE CONTRACT, AND THE REVIEWER
        # GETS THE FILE.
        #
        # The QC has no read_file any more -- the kernel hands it the
        # content to judge, so that the reviewer cannot loop on a file
        # it cannot read. But the content is only attached if the path
        # the WORKER reported resolves to a file.
        #
        # When it does not -- the worker wrote "UNKNOWN -- not supplied
        # in the QC request body", or a path with a typo, or a path from
        # another job -- the QC is handed NOTHING and can only rule
        # "there is nothing here to review". The file IS on disk: the
        # contract pinned it.
        #
        # So the kernel falls back to the DECLARED path of the piece
        # and rewrites the request to name it. The reviewer then judges
        # the file the contract asked for, and the verdict records the
        # path the file really is at.
        #
        # Live measurement: 11 of 185 pieces failed with "no
        # deliverable_content was supplied", and two of them had no
        # usable path at all.
        pinned = _pinned_output_path(ctx)
        if pinned and str(pinned) != str(path):
            try:
                p2 = _resolve_workspace_file(
                    ctx.company_id, str(pinned), ctx.current_task_id,
                    extra_job_ids=_scope_job_ids(ctx, body),
                    bus=ctx.bus)
            except Exception:  # noqa: BLE001
                p2 = None
            if p2 is not None and p2.exists():
                p = p2
                body = dict(body)
                body["deliverable_path"] = pinned
                body["deliverable_path_corrected"] = (
                    "the path in this request did not name a file in this "
                    "job, so the deliverable attached here is the one the "
                    f"contract pins: {pinned}")
    if p is None or not p.exists():
        return body
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return body
    out = dict(body)
    # v2.2.150: THE ATTACHMENT FITS THE REVIEWER'S WINDOW.
    #
    # The kernel attached up to 16,000 + 24,000 = 40,000 characters of
    # deliverable text into a window that cuts at 24,000. The tail of
    # the last file went missing with nothing to say so.
    #
    # The window and the attachment are sized against each other now:
    # the room left is the window minus everything else in the body.
    window = MAX_REVIEW_EVENT_CHARS
    overhead = len(json.dumps(body))
    budget = max(0, window - overhead - _REVIEW_MARK_ROOM)
    entry_name = str(body.get("deliverable_path") or "the deliverable")
    entry_name = entry_name.split("/")[-1]
    # v2.2.248. THE WINDOW DECIDES HOW MUCH OF THE FILE THE REVIEWER SEES.
    #
    # The per-file cap (a third of the window) cut a 53 KB file to 40 KB
    # and marked it a fragment -- while the window had room for the whole
    # thing. The reviewer has no read_file: the kernel puts the file's
    # text in the request, so a file that arrives cut is a file the
    # reviewer CANNOT judge. And the reviewer says exactly that:
    #
    #   "the review request for this subtask carried no deliverable_
    #    content ... I will not pass code I have not seen and I will not
    #    guess at its contents."
    #
    # Live proof -- the LumiGreet job (8d350c8a): the reviewer's notes on
    # frontend/src/App.tsx (52,987 bytes on disk, attached as 40,201
    # chars, marked as a fragment).
    #
    # So the file under review takes what the window has left, keeping a
    # floor for the other files.
    show = max(MAX_REVIEW_FILE_CHARS, budget - _REVIEW_OTHERS_FLOOR)
    show = max(0, min(len(text), show, budget))
    if show < len(text):
        out["deliverable_content"] = _mark_fragment(text, show, len(text),
                                                    entry_name)
    else:
        out["deliverable_content"] = text
    budget -= show
    # v2.2.55: for a SET deliverable the reviewer gets the OTHER files
    # too, bounded. A landing page's entry point says "Shop the Roast";
    # its stylesheet says whether the button is visible and its script
    # says whether the form works. A reviewer that sees only the HTML is
    # reviewing a third of the deliverable.
    manifest = body.get("deliverable_manifest") or {}
    files = manifest.get("files") or []
    if len(files) > 1:
        extra: dict[str, str] = {}
        parent_id = str(getattr(ctx, "current_task_id", "") or "")
        primary_path = str(body.get("deliverable_path") or "")
        primary = primary_path.split("/")[-1]
        # v2.2.369. THE FILE UNDER REVIEW IS ATTACHED ONCE.
        #
        # The skip below compared the manifest's JOB-RELATIVE path
        # ("data/fetcher.py") with the primary's BASE NAME ("fetcher.py"),
        # so it never matched -- and the file under review was attached a
        # SECOND time, among the other files of the set.
        #
        # Live proof -- the operator's own job (48f3ba8f), measured on the
        # deployed v2.2.368 build, 2026-11-30: every review request the
        # company sent carried the file under review TWICE. The bodies ran
        # 50,083 to 79,796 characters against a provider whose whole prompt
        # budget is 32,768 (16,384 tokens at 2.0 chars per token), and the
        # duplicate was up to 18,704 characters of it.
        #
        # The key is the PATH inside the job folder -- ONE reader
        # (``paths.job_relative_name``) -- so the file under review is
        # skipped by the same key every other reader uses.
        try:
            primary_rel = job_relative_name(primary_path, parent_id) or ""
        except Exception:  # noqa: BLE001
            primary_rel = ""
        # The SMALLER files first, by their real size on disk: if the
        # set does not fit, the reviewer gets as many WHOLE files as
        # possible rather than one whole file and a row of fragments.
        others: list[tuple[int, str]] = []
        for entry in files:
            rel = str(entry.get("path") or "")
            if not rel:
                continue
            if rel == primary or (primary_rel and rel == primary_rel):
                continue
            try:
                other = _job_folder(ctx, parent_id) / rel
                if not other.is_file():
                    continue
                others.append((other.stat().st_size, rel))
            except Exception:  # noqa: BLE001
                continue
        others.sort()
        for _size, rel in others:
            if budget <= 0:
                break
            try:
                other = _job_folder(ctx, parent_id) / rel
                chunk = other.read_text(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                continue
            take = min(len(chunk), MAX_REVIEW_FILE_CHARS, budget)
            if take < len(chunk):
                extra[rel] = _mark_fragment(chunk, take, len(chunk), rel)
            else:
                extra[rel] = chunk
            budget -= take
        if extra:
            out["deliverable_files_content"] = extra
    # v2.2.92: the reviewer SEES an image deliverable.
    #
    # An image is not text. The kernel used to put the PATH in the
    # request, so the reviewer judged a poster it had never looked at --
    # it could check that the file existed and nothing else.
    #
    # The bytes go in as an image part now (the same shape the model
    # APIs accept for a picture), so the reviewing model looks at the
    # deliverable the way the customer will. The MiniMax M3 model reads
    # these parts: verified against the live API with a solid red PNG,
    # which it named correctly.
    images = _attach_deliverable_images(body, ctx)
    if images:
        out["deliverable_images"] = images
    # v2.2.98: for a REVISION, the reviewer sees the version the change
    # was asked against.
    #
    # A reviewer that only has the NEW file has to guess what changed.
    # Live proof: the Tico Coffee revision rewrote the page instead of
    # editing it, and the reviewer's verdict -- "the requested change is
    # not implemented and the page was rewritten instead of edited" --
    # was right, but it had to be inferred from the new file alone.
    #
    # The change request already snapshotted what the customer received,
    # so the before-state is on disk. The reviewer now gets BOTH sides
    # and can judge the CHANGE, which is what a revision is.
    previous = _attach_previous_version(ctx)
    if previous:
        out["deliverable_previous_content"] = previous
    return out


class _ReviewCtx:
    """What the review builder needs from a context.

    v2.2.149. The bus asks for a review on one path of its own (the stall
    recovery), and it has no agent context to lend. These are the five
    attributes the review builder touches.
    """

    def __init__(self, company_id: str, task_id: str, sub_id: str,
                 bus: Any, tasks: Any = None) -> None:
        self.company_id = company_id
        self.current_task_id = task_id
        self.current_subtask_id = sub_id
        self.bus = bus
        self.tasks = tasks


def attach_review_input(ctx: Any, body: dict[str, Any], sub: Any,
                         parent_id: str) -> dict[str, Any]:
    """What the REVIEWER is shown about the deliverable.

    v2.2.149. ONE place builds the reviewer's view, so every path that asks
    for a review shows the SAME thing.

    Live proof: the drip-arcade job on the v2.2.148 build. The piece was
    handed over TWICE.

    * The auto hand-over sent the manifest, the package and all three
      files. Then the STALL RECOVERY sent a second request with the entry
      point and nothing else -- no file list, no other files -- so the
      reviewer was judging a third of a three-file deliverable.
    * The manifest it did get described the package as it was when the
      worker handed over, which was nine minutes before the worker's last
      write. The reviewer saw a file list that did not describe the files
      it was judging, and it failed the piece over a STALE ARCHIVE -- and
      told the worker to rebuild it. Rebuilding the archive is the
      KERNEL's job (it does it again when the job ships), and a worker
      told to do it burns its budget looking for a job that does not
      exist.

    So the reviewer's view is built HERE, once:

    * the package is rebuilt NOW, so the file list describes the files as
      they are at the moment of the review;
    * every file's TEXT is read NOW and goes with the list, because a
      file list alone is a third of a set deliverable -- and because a
      copy of a file taken before its last write is the wrong file; and
    * the reviewer is told what the archive is -- the kernel's, and not
      part of what the customer judges.

    One trap worth naming: the attach helper returns the REQUEST ITSELF
    when it could not read the file (the file is missing, the reported
    path is not a file). So the request is only replaced when the helper
    really read something -- otherwise clearing the request before
    updating it from itself empties the request, and the reviewer gets
    no text, no path and no file list at all.
    """
    archive = ""
    manifest: dict[str, Any] = {}
    problems: list[str] = []
    try:
        archive, manifest, problems = _package_job(
            ctx, sub, parent_id, getattr(sub, "spec", None) or {})
    except Exception:  # noqa: BLE001
        log.exception("could not package the deliverable for the review")
    if manifest:
        body["deliverable_manifest"] = manifest
        body["deliverable_package"] = archive
        body["package_problems"] = problems
    # v2.2.376. THE REVIEWER IS TOLD WHETHER THE SET IS COMPLETE.
    #
    # The deliverable is built ONE PIECE AT A TIME, and the reviewer's
    # prompt asks it to judge the WHOLE set. So a piece that was handed
    # over while its siblings were still being written was failed for a
    # file ANOTHER piece owns -- and then rewritten from scratch, in full,
    # to be failed for exactly the same reason again.
    #
    # Live proof -- the operator's own Northwind Labs job (0e411279),
    # round 4, 2026-12-01. Two pieces were failed for the set being
    # unfinished, and the reviewer's own words about the file it was
    # shown were "The server itself satisfies its own requirements".
    #
    # The kernel is the only thing that knows, so it says: the set is
    # complete, or it is not, and which files are still owed. The reader
    # is the SAME one the delivery gate asks -- so the reviewer and the
    # gate cannot disagree about what is missing.
    try:
        _set_spec = _effective_set_spec(ctx, parent_id,
                                         getattr(sub, "spec", None) or {})
        _missing = _missing_declared_files(ctx, parent_id, _set_spec)
    except Exception:  # noqa: BLE001 -- a check must never crash
        log.exception("could not read the declared set of %s",
                      str(parent_id)[:8])
        _missing = []
    body["set_state"] = "complete" if not _missing else "incomplete"
    body["set_missing"] = [str(m) for m in _missing]
    # v2.2.380. THE REVIEWER IS TOLD WHAT THE KERNEL FOUND.
    #
    # The reviewer reads bytes; it cannot RUN them, and it used to guess:
    # on the operator's own round-3 job the reviewer rejected a file that
    # imports cleanly because it believed the file "does not start" --
    # and the kernel accepted the invention, failed the piece, and rolled
    # the customer's change back.
    #
    # So the kernel's own import check -- the ONE reader, which RUNS the
    # file the way the customer does -- travels with the request. It is a
    # FACT about the file, not an instruction.
    _fact = _the_import_check_fact(ctx, parent_id, body.get("deliverable_path"))
    if _fact:
        body["deliverable_import_check"] = _fact
    # v2.2.378. THE REVIEWER GETS THE CUSTOMER'S CHANGE, NOT THE WORKER'S
    # ASSIGNMENT.
    #
    # The brief in a review request WAS the piece's own brief -- and for a
    # revision that brief is the WORK ORDER: "WRITE TO THIS ONE PATH",
    # "the delivered text is in this message as `previous_draft`". The
    # review request carries no `previous_draft` (the before-state
    # travels as `deliverable_previous_content`), so the reviewer was
    # sent looking for a field that is not there -- and the work orders
    # ate the window the reviewer needed for the file it had to judge.
    #
    # Live proof -- the operator's own Northwind Labs job (48f3ba8f),
    # round 3, 2026-12-01. The reviewer refused to rule: "Cannot judge
    # the revision: this request does not contain `previous_draft` (it is
    # empty) ... the visible content ends mid-line in the body of
    # `fetch_quotes_batch`, so the tail of the file could not be
    # inspected."
    #
    # So the reviewer's brief is the CUSTOMER'S CHANGE plus the job's
    # ORIGINAL brief -- the contract the change must keep -- read by the
    # ONE reader (changes.the_review_brief). This is the ONE place the
    # reviewer's view is built, so every path that asks for a review
    # shows it the same thing.
    try:
        from . import changes as change_contract
        body["brief"] = change_contract.the_review_brief(
            getattr(sub, "spec", None) or {})
    except Exception:  # noqa: BLE001 -- a brief must never crash a review
        log.exception("could not read the brief the reviewer is shown")
    # The content is attached AGAIN when the file list says there is more
    # than one file: the first attachment happened BEFORE the manifest
    # existed, so it carried the entry point and none of the other
    # files -- and a copy taken before the worker's last write is the
    # wrong file. So the text is read again, NOW, and the list and the
    # text are ONE snapshot.
    listed = (manifest or {}).get("files") or []
    # v2.2.328. THE REQUEST GETS THE FILE EVEN WHEN THE SET IS ONE FILE.
    #
    # The re-attach below exists because "the first attachment happened
    # BEFORE the manifest existed, so it carried the entry point and none
    # of the other files". That FIRST attachment happens on the worker's
    # own hand-over path -- and not on the paths that never had one.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), the deployed
    # v2.2.327 build, 2026-11-22: the bus hand-over told the reviewer
    # WHERE the file was and gave it nothing to read, and the reviewer
    # said so in its verdict -- "in this QC session I cannot open the
    # file (no read access in this lane), so I will not certify content
    # I have not seen" -- and the piece was failed for it.
    #
    # So the content is attached whenever the request does not carry it.
    if len(listed) > 1 or not body.get("deliverable_content"):
        keep = body.pop("deliverable_content", None)
        body.pop("deliverable_files_content", None)
        try:
            attached = _attach_deliverable_content(body, ctx)
        except Exception:  # noqa: BLE001
            log.exception("could not attach the deliverable to the review")
            attached = None
        if attached is not None and attached is not body:
            # The body is filled IN PLACE. The message that carries it was
            # built before this ran and holds THIS dict, so a new dict
            # would never reach the reviewer.
            #
            # ``attached is not body`` is the guard that matters: the
            # attach helper returns the SAME dict on its early-return
            # paths (the file is missing, the path is not a file), and
            # clearing the body before updating it from itself would
            # EMPTY THE REQUEST -- the reviewer would get no text, no
            # path and no file list at all. The body is only replaced
            # when the helper really read the file.
            body.clear()
            body.update(attached)
        if not body.get("deliverable_content") and keep is not None:
            body["deliverable_content"] = keep
    body["package_note"] = (
        "The package is the KERNEL's: it is rebuilt from the job folder when "
        "the job ships, so the archive is a snapshot of this moment and is "
        "not part of what the customer judges. Judge the FILES listed above. "
        "Do not ask for the package to be rebuilt -- that is the kernel's "
        "work, not the worker's.")
    # v2.2.352. THE VERDICT IS ABOUT THE BYTES THE REVIEWER WAS SHOWN.
    #
    # The kernel records, on the verdict, the hash of the file the
    # reviewer judged. It used to record the hash of a LATER read of the
    # same file -- so the record could describe bytes the reviewer never
    # saw, and the hand-over gate compared the file with itself.
    #
    # Live proof -- the Bolt brand-voice eval job (18b30851), measured on
    # the v2.2.349 build, 2026-11-25: the piece's verdict said the
    # deliverable was "byte-identical to the version QC already rejected"
    # (7,039 bytes) while the hash the SAME verdict recorded was the
    # 12,513-byte file on disk. The gate then compared the file with
    # itself, called every rewrite a no-op, and told the worker it had
    # changed nothing -- three times, until the job died.
    #
    # So the bytes the reviewer is shown are hashed HERE, and the verdict
    # records THAT.
    try:
        _path = str(body.get("deliverable_path") or "")
        if not _path:
            _path = piece_output_path(getattr(sub, "spec", None) or {}) or ""
        if _path:
            _file_hash = _qc_judged_file_hash(ctx, sub, _path)
            _set_hash = _qc_judged_fingerprint(ctx, sub, _path)
            if _file_hash or _set_hash:
                sub.qc_judged_file_hash = _file_hash
                sub.qc_judged_content_hash = _set_hash
                ctx.tasks.save_subtask(sub)
    except Exception:  # noqa: BLE001
        log.exception("could not record the bytes the reviewer was shown")
    return body


#: v2.2.377: the files of a version snapshot that are NOT the deliverable.
#:
#: A version snapshot is the whole job folder as the customer received it:
#: the deliverable, the job's chat log, the archive the kernel built, the
#: draft sidecars the workers left behind, and the byte-code the
#: interpreter wrote while the files were being tested. Only the
#: deliverable is what a reviewer compares a change against.
_NOT_THE_DELIVERABLE = ("conversation.jsonl", "deliverable.zip",
                         "deliverable.zip.manifest.json")


def _is_not_the_deliverable(rel: str) -> bool:
    """Is this file of a version snapshot something nobody ever receives?"""
    name = str(rel or "").replace("\\", "/").strip("/")
    if not name:
        return True
    low = name.lower()
    if low in _NOT_THE_DELIVERABLE:
        return True
    parts = low.split("/")
    if any(p == "__pycache__" for p in parts):
        return True
    if any(p.startswith(".") for p in parts[:-1]):
        return True
    return low.endswith((".pyc", ".pyo", ".zip", ".tmp", ".swp"))


def _the_deliverable_files_of_a_version(prev: Path) -> list[str]:
    """The files a version snapshot holds AS THE DELIVERABLE.

    The snapshot's own manifest is that version's contract: it names the
    files the customer received. When there is no manifest -- an older
    snapshot -- every file that is not a chat log, an archive or a draft
    sidecar is taken to be the deliverable.
    """
    names: list[str] = []
    binary: set[str] = set()
    try:
        data = json.loads(
            (prev / "deliverable.zip.manifest.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 -- a reader must never crash
        data = {}
    if isinstance(data, dict):
        contract = data.get("contract") or {}
        if isinstance(contract, dict):
            for f in (contract.get("required_files") or []):
                if str(f):
                    names.append(str(f))
        for entry in (data.get("files") or []):
            if not isinstance(entry, dict):
                continue
            p = str(entry.get("path") or "")
            if not p:
                continue
            names.append(p)
            if str(entry.get("kind") or "") == "binary":
                binary.add(p)
    if not names:
        try:
            for f in sorted(prev.rglob("*")):
                if not f.is_file():
                    continue
                rel = f.relative_to(prev).as_posix()
                if not _is_not_the_deliverable(rel):
                    names.append(rel)
        except OSError:
            return []
    out: list[str] = []
    seen: set[str] = set()
    for n in names:
        if n in seen or n in binary:
            continue
        seen.add(n)
        out.append(n)
    return out


def _the_target_rel(names: list[str], target: str) -> str:
    """Which of a version's files is THE FILE UNDER REVIEW.

    The exact path first, then the file with the same NAME in another
    folder -- the customer says "main.py" and the deliverable holds
    "server/main.py". Empty when the target names no file of the set.
    """
    wanted = str(target or "").replace("\\", "/").strip("/")
    if not wanted:
        return ""
    for n in names:
        if n == wanted:
            return n
    base = wanted.split("/")[-1]
    if not base:
        return ""
    for n in names:
        if n.split("/")[-1] == base:
            return n
    return ""


def _previous_version_files(prev: Path, target: str = "") -> dict[str, str]:
    """THE BEFORE OF A REVISION IS THE DELIVERABLE'S FILES.

    v2.2.377. ONE reader of that question, so the map the reviewer is
    shown is the same map every time.

    The map used to be built by walking the version snapshot in sorted
    order, and ``conversation.jsonl`` sorts FIRST -- so the map held
    8,213 characters of the job's CHAT LOG and 8,231 characters of a
    draft sidecar, and the previous version of the file the reviewer had
    to compare against was not in it at all.

    Live proof -- the operator's own round-3 job (``48f3ba8f``), the
    deployed v2.2.375 build, 2026-12-01: the reviewer was asked "is the
    requested change actually made?" and given a map that held no
    version of the file the change was about.

    So the map is the DELIVERABLE's files -- the snapshot's own manifest
    names them -- and the file under review's own previous version comes
    FIRST, so it is never crowded out by the rest of the set.
    """
    try:
        prev = Path(prev)
        if not prev.is_dir():
            return {}
    except Exception:  # noqa: BLE001 -- a reader must never crash
        return {}
    names = [n for n in _the_deliverable_files_of_a_version(prev)
             if not _is_not_the_deliverable(n)]
    # THE FILE UNDER REVIEW FIRST.
    first = _the_target_rel(names, target)
    ordered = ([first] + [n for n in names if n != first] if first
               else sorted(names))
    out: dict[str, str] = {}
    for rel in ordered:
        f = prev / rel
        try:
            if not f.is_file():
                continue
            out[rel] = f.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
    return out


def _attach_previous_version(ctx: Any) -> dict[str, str]:
    """The version the change was asked against, file by file.

    v2.2.98. Empty when this is not a revision -- there is no before-state
    for work that was done once.

    v2.2.377. The map is the DELIVERABLE's files (see
    ``_previous_version_files``), and the file under review's own previous
    version comes first.
    """
    from . import changes as change_contract
    sub_id = getattr(ctx, "current_subtask_id", None)
    company_id = str(getattr(ctx, "company_id", "") or "")
    task_id = str(getattr(ctx, "current_task_id", "") or "")
    if not sub_id or not company_id or not task_id:
        return {}
    try:
        sub = ctx.tasks.get_subtask(sub_id)
    except Exception:  # noqa: BLE001
        return {}
    spec = getattr(sub, "spec", None) or {}
    if not isinstance(spec, dict):
        return {}
    cr_id = str(spec.get("change_request") or "")
    if not cr_id:
        return {}
    try:
        cr = change_contract.store_for(company_id).get(cr_id)
    except Exception:  # noqa: BLE001
        return {}
    if cr is None:
        return {}
    version = max(1, int(cr.version or 1) - 1)
    try:
        prev = change_contract.version_dir(company_id, task_id, version)
    except Exception:  # noqa: BLE001
        return {}
    if not prev.is_dir():
        return {}
    target = ""
    try:
        target = change_contract.the_target_path(spec, task_id)
    except Exception:  # noqa: BLE001
        target = ""
    out: dict[str, str] = {}
    budget = 16000
    files = _previous_version_files(prev, target)
    # v2.2.378. THE FILE UNDER REVIEW'S OWN PREVIOUS VERSION IS NOT CUT
    # BY A CAP.
    #
    # The map used to cap EVERY file at 8,000 characters, so the previous
    # version of the file the revision is about arrived at 83% -- and the
    # reviewer said the truth about what it could see: "the visible
    # content ends mid-line in the body of `fetch_quotes_batch`, so the
    # tail of the file could not be inspected".
    #
    # The WINDOW is the one limit, and it says what it cut (see
    # ``agent._trim_the_turn_input`` and ``_mark_fragment``). A second,
    # smaller cap does not get to: it cuts without saying anything, and
    # it cuts the ONE file the revision is about -- which is the file the
    # reviewer has to compare the new one against.
    #
    # So the file under review's before-state gets the SAME bound the file
    # under review itself gets (``MAX_REVIEW_FILE_CHARS``), and the other
    # files of the set stay context: they give way.
    target_rel = _the_target_rel(list(files.keys()), target)
    for rel, text in files.items():
        if target_rel and rel == target_rel:
            take = min(len(text), MAX_REVIEW_FILE_CHARS)
            if take < len(text):
                out[rel] = _mark_fragment(text, take, len(text), rel)
            else:
                out[rel] = text
            budget -= take
            continue
        if budget <= 0:
            break
        take = min(len(text), 8000)
        if take < len(text):
            out[rel] = _mark_fragment(text, take, len(text), rel)
        else:
            out[rel] = text
        budget -= take
    return out


#: The raster formats a vision model can actually look at. SVG is text,
#: so it travels as text, not as a picture.
_VISION_SUFFIXES = {".png": "image/png", ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg", ".gif": "image/gif",
                    ".webp": "image/webp"}

#: An inline image is base64 in the request. Five megabytes of pixels is
#: plenty for a poster and small enough not to blow the request up.
_MAX_IMAGE_BYTES = 5 * 1024 * 1024

#: Three pictures is enough to review a deliverable set.
_MAX_IMAGES = 3


def _attach_deliverable_images(body: dict[str, Any],
                               ctx: Any) -> list[dict[str, str]]:
    """The image files of the deliverable, so the reviewer can SEE them.

    Returns a list of ``{"name", "abs_path", "mime", "description"}``. It
    never raises: a missing file, an unreadable file or a file that is
    not an image is simply not in the list.

    The list carries the PATH, never the bytes. The message body is
    written to the company's message log, and a base64 picture in every
    message would make that log enormous -- the QC would be storing
    megabytes of picture into a text journal. The bytes are read at
    prompt time, where they belong.
    """
    from pathlib import Path
    out: list[dict[str, str]] = []
    try:
        from . import imagecheck
    except Exception:  # noqa: BLE001
        return out
    candidates: list[str] = []
    primary = str(body.get("deliverable_path") or "")
    if primary:
        candidates.append(primary)
    manifest = body.get("deliverable_manifest") or {}
    for entry in manifest.get("files") or []:
        rel = str(entry.get("path") or "")
        if rel:
            candidates.append(rel)
    parent_id = str(getattr(ctx, "current_task_id", "") or "")
    for rel in candidates:
        if len(out) >= _MAX_IMAGES:
            break
        suffix = ("." + rel.rsplit(".", 1)[-1].lower()) if "." in rel else ""
        mime = _VISION_SUFFIXES.get(suffix)
        if not mime:
            continue
        try:
            p = _job_folder(ctx, parent_id) / rel.split("/")[-1]
            if not p.is_file():
                p = _resolve_workspace_file(ctx.company_id, rel,
                                            ctx.current_task_id, bus=ctx.bus)
            if p is None or not Path(p).is_file():
                continue
            if p.stat().st_size > _MAX_IMAGE_BYTES:
                continue
            info = imagecheck.read_image(p)
            if info is None:
                continue
            # The MIME type comes from the BYTES, not from the extension:
            # a file named .png whose bytes are a JPEG is a JPEG, and the
            # reviewer has to be shown the truth.
            mime = {"png": "image/png", "jpeg": "image/jpeg",
                    "gif": "image/gif", "webp": "image/webp"}.get(info.fmt)
            if not mime:
                continue
            out.append({
                "name": rel.split("/")[-1],
                "abs_path": str(Path(p).resolve()),
                "mime": mime,
                "description": imagecheck.describe_image(p),
            })
        except Exception:  # noqa: BLE001
            continue
    return out


def _qc_judged_fingerprint(ctx: Any, sub: Any, path: str) -> str:
    """The fingerprint of the content a QC judged for THIS piece.

    v2.2.172. ONE implementation, TWO callers.

    A verdict is about a piece of content, so the piece carries the
    fingerprint of the content it was judged on (``qc_content_hash``).
    Two different QCs judge the same kind of thing -- the MODEL QC and
    the DETERMINISTIC check -- and the reader that compares the two
    ("did the worker actually redo the work?", v2.2.129) must be able to
    compare what BOTH of them wrote.

    Live proof that it could not: the deterministic check auto-failed a
    piece and wrote NO hash, so the reader had nothing to compare and
    the hand-over gate handed the REJECTED bytes straight back to the
    QC. The revision never rewrote the file, the same check failed on
    the same bytes, and the piece burned every revision it had.

    The live job: ``020b839b`` (the Tico Coffee brew calculator). The
    Designer's visual spec was auto-failed at 13:20:18 with
    "contains banned phrase: 'placeholder'; missing required section:
    'dimensions'; missing required section: 'on-asset text'". Its
    ``qc_content_hash`` was EMPTY -- while the piece that the MODEL QC
    had passed in the same job carried a hash. The revision was
    dispatched at 13:22:52 and the rejected file was handed to the QC
    at 13:23:07, unchanged, 23972 bytes, mtime still 13:20:18. The
    second revision was dispatched at 13:27:26 and handed the SAME
    bytes at 13:27:37.

    So the writer and the reader must be the SAME function. The
    arguments are the model's QC arguments, unchanged: the same
    fingerprint for the same file, so the hashes already on disk stay
    comparable with the ones written from now on.
    """
    path = str(path or "")
    if not path:
        return ""
    try:
        return _deliverable_fingerprint(
            ctx.company_id, str(ctx.current_task_id or ""), path,
            effective_deliverable_spec(
                ctx.company_id,
                str(getattr(sub, "parent_id", "") or "")
                or str(ctx.current_task_id or ""),
                getattr(sub, "spec", None),
                getattr(ctx, "tasks", None)),
            extra_job_ids=_scope_job_ids(ctx), bus=ctx.bus)
    except Exception:  # noqa: BLE001
        log.exception("could not fingerprint the deliverable of %s",
                      str(getattr(sub, "id", "") or "")[:8])
        return ""


def rejected_version_hash(old: Any, current_file_hash: str,
                          current_set_hash: str = "") -> str:
    """The rejected hash, when what is on disk IS the version that failed.

    v2.2.174. ONE deciding place for "is this the version the QC
    rejected?".

    The FILE is the content a piece owns, so the file's hash is the
    answer. The set hash is the fallback for the pieces judged before the
    file hash existed -- and it is a weaker answer, because it asks "did
    the SET change?" and a DIFFERENT file of the set moving is enough to
    change it.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. The QC rejected the Designer's styles.css; the rejected
    hash was the hash of the whole SET. The worker never touched
    styles.css again, but README.md appeared, so the set hash moved and
    the reader said "the content changed" -- and handed the REJECTED
    styles.css back to the QC byte for byte.
    """
    rejected_file = str(getattr(old, "qc_file_hash", "") or "")
    if rejected_file and current_file_hash:
        if current_file_hash != rejected_file:
            return ""
        # The FILE is the rejected version. The hash REPORTED is the
        # piece's own record of what the QC judged, so the reader and the
        # record speak the same language.
        return str(getattr(old, "qc_content_hash", "") or "") or rejected_file
    rejected = str(getattr(old, "qc_content_hash", "") or "")
    if rejected and current_set_hash and rejected == current_set_hash:
        return rejected
    return ""


# ---------------------------------------------------------------------------
# v2.2.279. THE HAND-OVER GATE, AND THE READERS IT STANDS ON.
# ---------------------------------------------------------------------------
#
# The gate asks ONE question: "is the file on disk the version the QC
# rejected?". It has to be asked the same way wherever a hand-over
# happens -- and there are TWO hand-over paths:
#
#   1. the AUTO hand-off (agent.py::_hand_off_code_deliverable), which
#      asks it when the worker's turn ends;
#   2. the EXPLICIT hand-over (tools.py::_send_message), where the
#      worker calls send_message(to="QC") itself.
#
# Live proof -- the Drip Dash job (49fcbc7e-b916-45ab-812c-48ac93543ea9),
# 2026-11-11, on the build that ships. The QC rejected the Designer's
# visual design specification (seven contrast ratios with the WCAG
# formula and their true values, and the geometry of the Start-game
# button band). The revision piece was dispatched to redo the work, and
# the job's own transcript says what happened next:
#
#     1794329119.087  HARNESS  -> Designer  request
#       "This is a REVISION. The file at ... is still the version the QC
#        REJECTED -- it has not changed since the QC ruled on it. Redo
#        the work: ..."
#     1794329119.088  Designer -> QC       request
#       "Deliverable ready for review."
#
# The worker was told to redo the work and handed the file over in the
# same millisecond. The file was never rewritten (mtime 1794328562,
# 33,077 bytes, still carrying "1.50:1" and "1.44:1"), the QC passed it
# with the notes "placeholder", and the job shipped a specification the
# QC had already refused.
#
# So the gate now stands on ONE reader, and the MESSAGE path asks it
# too. The constants live here because this is where the hand-over is.

REVISION_REFUSAL_WINDOW = 30.0
REVISION_HANDOFF_REFUSAL_MAX = 3


def revision_refusal_count(piece: Any) -> int:
    """How many times the hand-over of the REJECTED file was refused.

    v2.2.173. The count lives on the PIECE (in its notes), because the
    piece is the thing that is being asked again -- the agent is
    recreated per turn, the piece is not. A cap that resets each turn is
    not a cap.

    v2.2.226. A BURST OF REFUSALS IS ONE REFUSAL.

    Live proof -- the LumiGreet job (69d124c5), measured on the
    v2.2.223 build. The Programmer role has a POOL: three instances of
    it were live, and each one that picked the piece up found the file
    on disk unchanged and refused the hand-over. THREE REFUSALS LANDED
    INSIDE SEVENTEEN SECONDS and the cap of three fired, so the piece
    failed -- not because the worker had refused three times over three
    attempts, but because three instances of the same worker had refused
    at once.

    So a refusal only counts when the LAST COUNTED refusal is at least
    ``REVISION_REFUSAL_WINDOW`` seconds old. A burst is one refusal; a
    worker that really is stuck is counted once per window, which still
    ends the piece -- and ends it on evidence rather than on a
    coincidence.

    v2.2.279. ONE counter for BOTH hand-over paths, so a refusal on the
    message path and a refusal on the auto hand-off path are the same
    refusal as far as the cap is concerned.
    """
    if piece is None:
        return 0
    notes = getattr(piece, "notes", None)
    if not isinstance(notes, list):
        return 0
    ats: list[float] = []
    for n in notes:
        if not (isinstance(n, dict)
                and n.get("kind") == "revision_handoff_refused"):
            continue
        # v2.2.325. Only a refusal made under the CURRENT rule counts.
        if str(n.get("rule") or "") != REVISION_REFUSAL_RULE:
            continue
        try:
            ats.append(float(n.get("at") or 0.0))
        except (TypeError, ValueError):
            continue
    if not ats:
        return 0
    ats.sort()
    counted = 1
    last = ats[0]
    for at in ats[1:]:
        if at - last >= REVISION_REFUSAL_WINDOW:
            counted += 1
            last = at
    return counted


def job_file_refusal_count(tasks: Any, task_id: str, sub: Any,
                           path: str) -> int:
    """How many times THIS JOB has been refused the same FILE.

    v2.2.286. THE CAP IS PER FILE AND IT SPANS THE WHOLE JOB.

    The old counter (``revision_refusal_count``) counts the refusals
    written on ONE piece. The piece is re-created every round -- the
    COO re-plans the failed file as a fresh piece -- so a fresh piece
    starts at zero and the cap never bounds anything at the JOB level.

    Live proof -- the LumiGreet job (``8d350c8a``), 2026-11-12: 2440
    pieces, 792 of them SUPERSEDED, 1844 carrying a ``supersedes``
    link. The company's own log shows the loop, once per round::

        hand-off on disk REFUSED for 8d350c8a: piece a27ed84e is a
        revision and the worker wrote nothing this turn
        hand-off on disk REFUSED and CAPPED for 8d350c8a: the worker
        did not redo the work the QC asked for after 3 refusals
        plan-reconcile: task 8d350c8a -- superseded 1 orphan piece(s)

    Three refusals fail a piece, the COO re-plans the SAME FILE as a
    new piece, the new piece is refused three more times, and the job
    spins for ever. ALL 28 of the job's declared files were on disk
    and none was empty: the work was DONE and the job could not close.

    So the count is now read across the WHOLE JOB for the SAME FILE:
    every piece that owns that file, whatever round it came from. The
    pieces that share a file are found by the file they own -- the
    deliverable path -- and by the ``supersedes`` chain, so a piece
    that inherited the file through a re-plan counts too.

    The count is per FILE and not per job on purpose: a job with
    thirty files and one stubborn file must not give up on the other
    twenty-nine.
    """
    if tasks is None or sub is None:
        return 0
    try:
        want = (_file_key(path, task_id)
                or _file_key(_piece_file_of(sub), task_id))
    except Exception:  # noqa: BLE001
        want = ""
    if not want:
        # The file cannot be named: fall back to the piece's own
        # count, which is the old behaviour and is never worse.
        return revision_refusal_count(sub)
    try:
        parent_id = str(getattr(sub, "parent_id", "") or "")
        pieces = list(tasks.all_subtasks(parent_id=parent_id) or [])
    except Exception:  # noqa: BLE001
        try:
            pieces = list(tasks.all_subtasks() or [])
        except Exception:  # noqa: BLE001
            pieces = [sub]
    # The chain of pieces that own this file: the piece itself, the
    # pieces it supersedes, and the pieces that supersede it.
    ids = {str(getattr(sub, "id", "") or "")}
    changed = True
    while changed:
        changed = False
        for other in pieces:
            oid = str(getattr(other, "id", "") or "")
            if not oid or oid in ids:
                continue
            rev = str(piece_spec(other).get("revision_of") or "")
            if rev and rev in ids and oid not in ids:
                ids.add(oid)
                changed = True
                continue
            if _file_key(_piece_file_of(other), task_id) == want:
                ids.add(oid)
                changed = True
    # The refusals on every piece of that file, with the burst window
    # applied across ALL of them -- a burst is one refusal.
    ats: list[float] = []
    for other in pieces:
        oid = str(getattr(other, "id", "") or "")
        if oid not in ids:
            continue
        for n in (getattr(other, "notes", None) or []):
            if not (isinstance(n, dict)
                    and n.get("kind") == "revision_handoff_refused"):
                continue
            # v2.2.325. ONLY A REFUSAL MADE UNDER THE CURRENT RULE COUNTS.
            #
            # A refusal counts what the worker did not do, and what the
            # worker does depends on what the kernel told it to do. The
            # refusals on the customer's LumiGreet job (44c4247c) were
            # all made under guidance that told the worker to write a
            # 96 KB file "in ONE call" -- an instruction no model can
            # follow -- and every file of that job was left sitting at
            # the cap, so every new piece was born capped and died on
            # its first refusal.
            #
            # So a refusal carries the rule that produced it, and the
            # count only counts refusals made under the CURRENT rule. A
            # refusal recorded under an older rule is history, not debt.
            if str(n.get("rule") or "") != REVISION_REFUSAL_RULE:
                continue
            # v2.2.286. A refusal the PROVIDER caused is not the
            # worker's refusal. The worker never got a turn, so it
            # never had the chance to rewrite the file; counting it
            # charges the worker for the provider's rate limit.
            if n.get("provider_refused"):
                continue
            try:
                ats.append(float(n.get("at") or 0.0))
            except (TypeError, ValueError):
                continue
    if not ats:
        return 0
    ats.sort()
    counted = 1
    last = ats[0]
    for at in ats[1:]:
        if at - last >= REVISION_REFUSAL_WINDOW:
            counted += 1
            last = at
    return counted


def _piece_file_of(sub: Any) -> str:
    """The file a piece owns. ONE reader."""
    from .paths import piece_output_path, piece_spec
    spec = piece_spec(sub)
    return str(piece_output_path(
        spec, str(getattr(sub, "deliverable_path", "") or "")) or "")


def _file_key(path: str, task_id: str = "") -> str:
    """The key for "the same file", as the JOB sees it.

    v2.2.289. ONE KEY FOR THE SAME FILE.

    This used to be the file's NAME, and the house had ALREADY been
    burned by that: [10.242] (v2.2.242) is the same job -- LumiGreet
    (8d350c8a) -- and the same mistake. The kernel compared the paths by
    BASENAME, so ``backend/src/config.ts`` was never the same file as
    ``config.ts``, and a piece that wrote one of them owned NOTHING. The
    reader that fixed it is ``paths.job_relative_name`` (v2.2.242): the
    key is the path INSIDE the job folder.

    So the cap uses it, and the cap answers one question the same way
    the rest of the kernel does.

    The live spellings this must cover (read off the customer's own job
    on 2026-11-12): 805 pieces spell their file
    ``jobs/<task_id>/<rel>``, 65 spell it the same way in
    ``deliverable_path``, and 4 spell it as the bare job-relative path
    ``<rel>``. All three read as the SAME key.

    And the point of the whole thing: ``frontend/index.html`` and
    ``public/index.html`` are TWO files, and a job that has both must
    not give up on one because the other was refused.
    """
    from .paths import job_relative_name
    text = str(path or "").replace("\\", "/").strip()
    if not text:
        return ""
    try:
        key = job_relative_name(text, str(task_id or ""))
    except Exception:  # noqa: BLE001
        key = ""
    if key:
        return key
    # The reader could not name it (a path that belongs to another
    # job's folder reads as nothing). Fall back to the name, which is
    # what the reader would have answered for a bare file name.
    return text.rstrip("/").rsplit("/", 1)[-1]


def rejected_bytes_on_disk(tasks: Any, company_id: str, task_id: str,
                            sub: Any, path: str) -> str:
    """The rejected content hash, when this file IS the rejected version.

    v2.2.279. ONE reader, so the gate on the AUTO hand-over path and the
    gate on the MESSAGE path cannot disagree about what "the rejected
    bytes" are.

    The chain of facts:

    1. a revision piece's spec carries ``revision_of``: the id of the
       piece it replaces;
    2. the rejected piece carries ``qc_file_hash``: the hash of the ONE
       file the QC judged (v2.2.174);
    3. so "did the worker redo the work?" is answered by comparing the
       CURRENT hash of the file with the hash the QC recorded.

    The chain is walked up: a revision replaces a revision, and only the
    piece the reviewer actually ruled on carries a hash (v2.2.197).

    When the piece is not a revision, or the QC never recorded a hash,
    or the file cannot be read, the answer is ``""``: do not guess. A
    false "unchanged" would block a legitimate hand-over.

    v2.2.335. AND A REVISION WITH NOTHING TO ANSWER IS NOT OWED A REWORK,
    SO THE REJECTED BYTES DO NOT HOLD ANY GATE.

    This reader is asked by FOUR consumers: the auto hand-over gate, the
    message hand-over gate, the QC's refusal to pass the rejected bytes,
    and the keep-the-best rule. They all want the same answer -- "are
    these bytes a reason to refuse?" -- so the answer carries the reason
    with it.

    The reason is the reviewer's notes. A revision whose reviewer named
    no defect -- or named a defect in ANOTHER file -- has no rework to
    do, so the file on disk is the deliverable and no gate may refuse it.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.334 build, 2026-11-23. FIVE pieces were exhausted by
    the hand-over gate refusing to hand over files nobody had asked to be
    redone: README.md, the maskable icon, the Caddyfile,
    compose.production.yaml and the Dockerfile. The log said "the piece
    e0560f67 is a revision and the worker wrote nothing this turn, so the
    file at .../Dockerfile is the old one" -- and not one of the five
    carried a reviewer's note to answer. The job reached 1,314 pieces.
    """
    spec = getattr(sub, "spec", None)
    spec = spec if isinstance(spec, dict) else {}
    if not str(spec.get("revision_of") or ""):
        return ""
    # v2.2.335. THE ONE QUESTION THE GATES ASK.
    try:
        from .paths import job_relative_name as _job_relative_name
        from .paths import piece_has_work_to_answer as _has_work
        _name = _job_relative_name(str(path or ""), str(task_id or ""))
        if not _has_work(sub, tasks, str(task_id or ""), _name):
            # Nothing to answer -> nothing is owed -> these bytes are the
            # deliverable, and refusing them would be a treadmill.
            return ""
    except Exception:  # noqa: BLE001 -- a reader must never crash
        log.exception("could not read what the worker has to answer")
    try:
        old = tasks.get_subtask(str(spec.get("revision_of") or ""))
    except Exception:  # noqa: BLE001
        return ""
    if old is None:
        return ""
    current_file = _file_content_hash(
        str(company_id or ""), str(task_id or ""), str(path or ""))
    if current_file:
        cursor: Any = old
        seen: set[str] = set()
        while cursor is not None:
            cursor_id = str(getattr(cursor, "id", "") or "")
            if cursor_id in seen:
                break
            seen.add(cursor_id)
            if str(getattr(cursor, "qc_file_hash", "") or ""):
                answer = rejected_version_hash(cursor, current_file)
                if answer:
                    return answer
            # v2.2.285. ONE reader: a spec that is not a dict is an
            # empty spec. A bare ``.get`` here raised on the live
            # string-spec piece and killed the chain walk.
            rev = str(piece_spec(cursor).get("revision_of") or "")
            if not rev:
                break
            try:
                cursor = tasks.get_subtask(rev)
            except Exception:  # noqa: BLE001
                cursor = None
    rejected_file = str(getattr(old, "qc_file_hash", "") or "")
    if rejected_file and current_file:
        return rejected_version_hash(old, current_file)
    rejected = str(getattr(old, "qc_content_hash", "") or "")
    if not rejected:
        # The QC never recorded a hash for the piece this revises, so
        # there is nothing to compare against. Do NOT guess.
        return ""
    try:
        effective = effective_deliverable_spec(
            str(company_id or ""), str(task_id or ""),
            getattr(old, "spec", None) or {}, tasks)
        current = _deliverable_fingerprint(
            str(company_id or ""), str(task_id or ""),
            str(path or ""), effective)
    except Exception:  # noqa: BLE001
        log.exception("could not fingerprint the deliverable of %s",
                      str(task_id or "")[:8])
        return ""
    if not current or current != rejected:
        # The content changed (or cannot be read): the worker wrote a
        # new version.
        return ""
    return rejected_version_hash(old, "", current)


async def fail_unchanged_revision(bus: Any, tasks: Any, task_id: str,
                                  company_id: str, piece: Any,
                                  reason: str) -> bool:
    """Fail a revision piece the worker refuses to redo.

    v2.2.173. The refusal is right; refusing for ever is not. When the
    cap is reached the piece fails, so the COO re-plans it, and the job
    can move on. A failure is a plan somebody can see.

    v2.2.279. ONE implementation, so the cap ends in the same STATE
    whichever hand-over path reached it.

    v2.2.325. AND THE CAP ENDS THE FILE'S REWORK -- NOT ONLY THE PIECE.

    Live proof -- the customer's LumiGreet job (``44c4247c``), measured
    on the deployed v2.2.324 build, 2026-11-22. The company log holds
    203 lines of::

        hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did
        not redo the work the QC asked for after 3 refusals ... -- failing
        the piece so the COO can re-plan it

    and every file of the job sat at the cap. The count is read across
    the whole job for the same file, and the piece the COO re-plans is
    BORN at the cap -- so it dies on its FIRST refusal, the COO is asked
    to re-plan it, and the round repeats.
    ``tests/e2e/flows.spec.ts`` was re-planned thirty-three times in
    eighteen hours and 859 pieces were made.

    So the cap ends in a STATE. The piece is marked EXHAUSTED, the
    replacement planner does not plan that file again, and the message
    the COO gets says the file is finished instead of asking for another
    plan. The job then ends with the file named.
    """
    from .task import SubtaskState

    if piece is None:
        return False
    # v2.2.325. THE MARK, BEFORE THE TRANSITION.
    #
    # The mark lives on the piece, and the piece is APPENDED to, so a
    # concurrent write of the job cannot lose it. It is written before
    # the transition so that the transition's own note cannot overwrite
    # the list it is added to.
    try:
        notes = getattr(piece, "notes", None)
        if not isinstance(notes, list):
            notes = []
            piece.notes = notes
        notes.append({
            "kind": "revision_exhausted",
            "at": time.time(),
            "by": "harness",
            "reason": reason,
            "rule": REVISION_REFUSAL_RULE,
        })
    except Exception:  # noqa: BLE001
        log.exception("could not mark the piece %s as exhausted",
                      str(getattr(piece, "id", ""))[:8])
    try:
        piece.transition(SubtaskState.FAILED, by="harness", note=reason)
        tasks.save_subtask(piece)
    except Exception:  # noqa: BLE001
        log.exception("could not fail the unchanged revision piece %s",
                      str(getattr(piece, "id", ""))[:8])
        return False
    try:
        bus.crutch_counters["revision_handoff_refusal_capped"] = (
            bus.crutch_counters.get(
                "revision_handoff_refusal_capped", 0) + 1)
    except Exception:  # noqa: BLE001
        pass
    log.warning(
        "hand-off on disk REFUSED and CAPPED for %s: %s -- failing the "
        "piece and ENDING this file's rework: it is not planned again",
        str(task_id or "")[:8], reason,
    )
    try:
        await bus.publish(Message.new(
            from_role="HARNESS",
            to_role="COO",
            kind=MessageKind.REQUEST,
            body={
                "text": (
                    f"PIECE FAILED -- and this file is now FINISHED being "
                    f"worked on, for task {task_id}. The piece "
                    f"\"{getattr(piece, 'title', '')}\" was a revision "
                    f"of work the QC rejected, and the worker never "
                    f"redid it: {reason}. Do NOT plan it again: the "
                    f"refusal cap is spent, and the job will be reported "
                    f"with this file named if it cannot be produced."),
                "task_id": task_id,
                "subtask_id": str(getattr(piece, "id", "")),
                "failed_piece": True,
                "file_exhausted": True,
            },
            task_id=task_id,
            company_id=company_id,
        ))
    except Exception:  # noqa: BLE001
        log.exception("could not tell the COO that the piece failed")
    return True


async def refuse_rejected_handoff(bus: Any, tasks: Any, task_id: str,
                                  company_id: str, role: str, piece: Any,
                                  path: str, rejected_hash: str,
                                  provider_refused: bool = False) -> dict:
    """Record a refused hand-over of the REJECTED bytes, and end it in a
    STATE when the cap is reached.

    v2.2.279. The refusal is written on the PIECE, so the cap (v2.2.173)
    counts it -- and the cap is the same cap the AUTO hand-off uses,
    because the counter is ONE counter.

    v2.2.286. TWO changes, and both of them are about the JOB rather
    than the piece.

    1. THE CAP IS THE JOB'S, PER FILE. The count is read across every
       piece of the job that owns the same file
       (``job_file_refusal_count``), because a re-planned piece is a
       FRESH piece and a fresh piece started at zero -- which is how
       one job ended up with 792 superseded pieces and a deliverable
       that was already finished. The cap now ends the job's work on
       that file instead of the piece's work on it.

    2. A PROVIDER REFUSAL IS NOT THE WORKER'S FAULT. When the
       provider refused the request, the worker never got a turn: it
       never had the chance to write the file. Counting that as "the
       worker did not redo the work" charges the worker -- and the
       customer -- for the provider's rate limit, and the cap then
       fails a piece that nobody refused to do anything. Such a
       refusal is recorded (it happened, and the log should say so)
       but it does NOT count toward the cap.

    Returns the refusal the caller hands back to the model.
    """
    refusals = job_file_refusal_count(tasks, task_id, piece, path)
    if refusals >= REVISION_HANDOFF_REFUSAL_MAX:
        # The file has had its chances. Fail it so the job can move on:
        # a failed piece is a piece the COO re-plans.
        reason = (
            f"the worker did not redo the work the QC asked for after "
            f"{refusals} refusals (the file on disk is still the version "
            f"the QC rejected)"
        )
        await fail_unchanged_revision(bus, tasks, task_id, company_id,
                                       piece, reason)
        return {
            "refused": "revision_handoff_refused",
            "capped": True,
            "piece_failed": True,
            "error": reason,
            "note": reason,
            "message": reason,
        }
    try:
        notes = getattr(piece, "notes", None)
        if not isinstance(notes, list):
            notes = []
            piece.notes = notes
        notes.append({
            "kind": "revision_handoff_refused",
            "at": time.time(),
            "by": role,
            "attempt": refusals + 1,
            "content_hash": rejected_hash,
            # v2.2.325. THE RULE THIS REFUSAL WAS MADE UNDER. The count
            # only counts refusals made under the CURRENT rule: a refusal
            # is a count of what the worker did not do, and what the
            # worker does depends on what the kernel told it to do.
            "rule": REVISION_REFUSAL_RULE,
            # v2.2.286. THE PROVIDER REFUSED, NOT THE WORKER. The
            # refusal is kept (it happened) but it is marked, so the
            # count can skip it.
            "provider_refused": bool(provider_refused),
        })
        tasks.save_subtask(piece)
    except Exception:  # noqa: BLE001
        log.exception("could not record the refused hand-over of piece %s",
                      str(getattr(piece, "id", ""))[:8])
    try:
        bus.crutch_counters["revision_handoff_refused"] = (
            bus.crutch_counters.get("revision_handoff_refused", 0) + 1)
        if provider_refused:
            bus.crutch_counters["revision_handoff_refused_by_provider"] = (
                bus.crutch_counters.get(
                    "revision_handoff_refused_by_provider", 0) + 1)
    except Exception:  # noqa: BLE001
        pass
    if provider_refused:
        # v2.2.286. Say the TRUE thing to the worker: the provider
        # refused the request, so the file was never rewritten. Telling
        # the worker it "wrote nothing" is telling it a lie about its
        # own turn, and the model cannot act on a correction it cannot
        # understand.
        note = (
            f"the hand-over was NOT made: the PROVIDER refused the "
            f"request for this turn, so the file at {path} was never "
            f"rewritten (it is still the version the QC rejected, "
            f"content hash {rejected_hash}). This is not your doing. The "
            f"request will be made again."
        )
    else:
        note = (
            f"the hand-over was REFUSED: the file at {path} is byte for byte "
            f"the version the QC REJECTED (content hash {rejected_hash}), so "
            f"there is nothing new to review. Redo the work the QC asked for "
            f"and WRITE THE FILE AGAIN -- write_file(path=\"{path}\") -- and "
            f"only then hand it over. The QC will not be asked to rule on the "
            f"bytes it has already refused."
        )
    return {
        "refused": "revision_handoff_refused",
        "capped": False,
        "attempt": refusals + 1,
        "content_hash": rejected_hash,
        "provider_refused": bool(provider_refused),
        "error": note,
        "note": note,
        "message": note,
    }


async def _refuse_rejected_handoff(ctx: Any, body: dict,
                                    sub_id: str | None) -> dict | None:
    """The hand-over gate, on the MESSAGE path.

    v2.2.279. The worker may hand the piece over itself -- one
    ``send_message(to="QC")`` -- instead of letting the kernel hand it
    over at the end of its turn. THAT path had no gate, so a revision
    whose file had never been rewritten went to the reviewer byte for
    byte.

    Returns the refusal, or None when the hand-over may go ahead.
    """
    if not sub_id:
        return None
    try:
        sub = ctx.tasks.get_subtask(str(sub_id))
    except Exception:  # noqa: BLE001
        sub = None
    if sub is None:
        return None
    spec = getattr(sub, "spec", None)
    spec = spec if isinstance(spec, dict) else {}
    if not str(spec.get("revision_of") or ""):
        # Not a revision: there is no rejected version to hand over.
        return None
    path = _resolve_deliverable_path(
        ctx, sub, str(body.get("deliverable_path")
                     or getattr(sub, "deliverable_path", "") or ""))
    if not path:
        return None
    task_id = str(getattr(ctx, "current_task_id", "") or "")
    company_id = str(getattr(ctx, "company_id", "") or "")
    rejected = rejected_bytes_on_disk(ctx.tasks, company_id, task_id,
                                       sub, path)
    if not rejected:
        return None
    log.warning(
        "qc hand-over REFUSED for %s: the file at %s is the version the QC "
        "REJECTED (content hash %s). The reviewer will not be asked to "
        "rule on bytes it has already refused.",
        task_id[:8], path, rejected,
    )
    return await refuse_rejected_handoff(
        ctx.bus, ctx.tasks, task_id, company_id,
        str(getattr(ctx, "role", "") or ""), sub, path, rejected,
        provider_refused=bool(getattr(ctx, "turn_provider_refused", False)))


# ---------------------------------------------------------------------------
# v2.2.280. A PASS MUST CARRY A REASON.
# ---------------------------------------------------------------------------
#
# "placeholder" is not a reason. It is the word a document leaves behind
# when the author did not write it -- and it is ALSO the word the kernel
# bans from a deliverable (every role card bans it in the files a piece
# owns). So a pass whose notes are "placeholder" is a claim with nothing
# in it, and the kernel cannot tell it apart from a rubber stamp.
#
# Live proof -- the Drip Dash job (49fcbc7e), 2026-11-11: the QC's own
# verdict was ``verdict: pass, notes: placeholder`` on a revision whose
# file had never been rewritten. The job shipped a specification whose
# contrast ratios the QC had already refused.
#
# A FAIL is left alone: a rejection needs no reason to stand, and
# refusing one would strand the piece in in_qc with nobody able to move
# it. A rejection is the safe direction.

_PASS_NOTES_THAT_SAY_NOTHING = frozenset({
    "", "-", "--", "...", "n/a", "na", "n.a.", "none", "nil", "nothing",
    "placeholder", "todo", "tbd", "fixme", "xxx", "ok", "okay", "k",
    "fine", "good", "yes", "y", "no", "n", "pass", "passed", "lgtm",
    "approved", "approve", "ok!", "asdf", "test", "testing",
    "no notes", "no comment", "no comments", "nothing to add",
    "see above", "as above", "same as above", "done", "👍", "thanks",
})


def pass_has_no_reason(notes: str) -> bool:
    """True when the notes of a pass name NOTHING that was checked.

    v2.2.280. ONE reader, so the tool path and the message path agree.
    """
    text = str(notes or "").strip().lower()
    if not text:
        return True
    if text in _PASS_NOTES_THAT_SAY_NOTHING:
        return True
    # A note that is only punctuation, or only a word with no content.
    stripped = "".join(ch for ch in text if ch.isalnum() or ch.isspace())
    return not stripped.strip()


# ---------------------------------------------------------------------------
#
# v2.2.312. A FAIL MUST NAME THE DEFECT IT FOUND.
#
# The mirror of v2.2.280. A PASS must say WHAT it checked; a FAIL must say
# WHAT IS WRONG. A verdict that names no defect is not a verdict -- it is
# a non-answer, and a non-answer cannot be sent to a worker, because the
# worker cannot fix "I no longer hold the brief".
#
# Live proof -- the customer's LumiGreet job (44c4247c), measured on the
# v2.2.311 build, 2026-11-22. Seven FAIL verdicts, and THREE of them
# named no defect at all:
#
#     "placeholder - not a real review"
#     "Not ready to submit: my working context was compacted and I no
#      longer hold the literal job brief or the verbatim README head
#      text; I am re-requesting them from the assigning agents"
#     "Not yet written -- I have not received the brief for job
#      44c4247c-b201-4c5f-aa68-6a773cb85135."
#
# Each one produced a REVISION: a new piece, a new turn, a new write of
# the same file. Seventeen of the twenty running revisions carried NO
# feedback at all, and their briefs said "The reviewer rejected the last
# version of this file" -- for a file no reviewer had ever ruled on. The
# job walked in a circle until the kernel's own cap ended it: 217
# superseded pieces, 18 of 28 files, FAILED.
#
# So a FAIL that names no defect is REFUSED: the piece is not failed,
# the worker is not sent back, and the reviewer is asked again -- with
# the brief and the deliverable attached, because the reason it had
# nothing to say was that it LOST them.

# v2.2.316. THE READER MOVED TO ``verdicts``.
#
# The lists -- the bare words, the reviewer's own trouble, the words that
# name a defect -- and the reader that uses them live in
# ``agentkernel.verdicts`` now, and they are imported at the top of this
# module. ONE list per concept, ONE reader per contract: the tool path,
# the plan path and the message path all ask the same question of the
# same notes and must get the same answer.
#
# ``tools.fail_names_no_defect`` is still this module's name for the
# reader, because that is where the v2.2.312 test finds it.


#: How many times the kernel asks the reviewer again before the piece



#: How many times the kernel asks the reviewer again before the piece
#: fails with the truth. v2.2.312.
MAX_VERDICT_REFUSALS = 3


def _ctx_hash_reader(ctx: Any) -> Any:
    """The reader that answers "are these the same bytes?" for a context.

    v2.2.237. ONE reader, ``_file_content_hash``, so the hash the reviewer
    recorded and the hash the notes are compared against are the same kind
    of hash of the same file.
    """
    company_id = str(getattr(ctx, "company_id", "") or "")
    task_id = str(getattr(ctx, "current_task_id", "") or "")

    def _reader(rel_path: str) -> str:
        if not rel_path:
            return ""
        return _file_content_hash(company_id, task_id, str(rel_path))

    return _reader


def _plan_items_for_files_a_working_piece_owns(
        items: list[dict[str, Any]], ctx: Any, task_id: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """The plan items whose file a WORKING piece owns, removed from the plan.

    Returns ``(items, dropped_revision_targets)``. The dropped targets are
    the pieces the dropped items named as the pieces they REPLACE: they
    are removed from the plan's revision set too, because a piece that is
    still working must not be superseded by a plan that no longer has an
    item for it.

    v2.2.313. A PLAN MAY NOT PLAN A FILE THAT A WORKING PIECE OWNS.

    v2.2.202 already said this -- "a file a running piece owns is not owed
    work" -- and the KERNEL'S OWN rescue plan obeys it. The MODEL's plan
    did not, and two paths that disagree about one contract is how a job
    loses its work.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the v2.2.312 build, 2026-11-22. The gate asked the COO to re-plan
    (ask 3 of 3) at 01:51:38, and at 01:52:12 the plan superseded
    twenty pieces:

        submit_plan: superseded subtask 14805134 (replaced by a revision)
        ... twenty of them ...

    Every one of those twenty was RUNNING, and a minute later every
    worker was told:

        turn complete: Programmer's subtask 087ba30b is superseded;
        ending turn.

    So the plan threw away twenty files' worth of work in flight, the
    job's file count did not move for fifteen minutes, and the round
    repeated. The plan named each running piece as the piece it
    REPLACES, and the supersession path replaced it.

    So the rule is applied to the plan itself: an item whose file is
    owned by a piece that is RUNNING or IN_QC is dropped from the plan,
    and the working piece keeps its file. An item that DEPENDS on a
    dropped item (by title) is dropped with it -- a plan that depends on
    a piece that does not exist is a plan that cannot be resolved, and
    an unresolvable plan is refused whole.

    The counter is REGISTERED, so the operator can see how often a plan
    tried to take a file that was being worked on.
    """
    try:
        subs = list(ctx.tasks.all_subtasks(parent_id=task_id))
    except Exception:  # noqa: BLE001
        log.exception("could not read the pieces of %s", str(task_id)[:8])
        return list(items or [])
    prefix = "jobs/%s/" % str(task_id or "")

    def _key(path: str) -> str:
        path = str(path or "")
        if prefix and path.startswith(prefix):
            path = path[len(prefix):]
        return path.strip().lower()

    working: dict[str, str] = {}
    working_ids: set[str] = set()
    # v2.2.325. THE PIECES WHOSE FILES ARE FINISHED.
    #
    # A piece whose file spent its refusal cap is marked EXHAUSTED, and
    # the plan may not replace it: a plan that revives it starts the
    # round again, and the round is what spent eighteen hours and 859
    # pieces on the customer's LumiGreet job.
    exhausted_ids: set[str] = set()
    for s in subs:
        if piece_is_exhausted(s):
            exhausted_ids.add(str(getattr(s, "id", "") or ""))
    for s in subs:
        state = getattr(s, "state", None)
        state = str(getattr(state, "value", state) or "")
        # v2.2.323. A PIECE THAT IS NOT OVER IS STILL WORKING.
        #
        # v2.2.313 counted only "running" and "in_qc". A piece that is READY
        # -- planned, waiting for a worker -- is not over either, and
        # superseding it is what threw the live job's work away.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), measured on
        # the deployed v2.2.322 build, 2026-11-22. The COO's plan named
        # seven pieces to replace; three of them were READY. The plan
        # superseded them, a worker picked one up a second later, and the
        # kernel ended its turn:
        #
        #     turn complete: Programmer's subtask af4dc971 is superseded;
        #     ending turn.
        #
        # The file was never written, the hand-over was refused ("the worker
        # wrote nothing this turn"), the piece failed, the file was owed
        # again -- and the round repeated. 696 pieces had been superseded by
        # then, and the job's owed list had grown from TWO files to SEVEN.
        # v2.2.337. ONE LIST: a piece that is not over still owns its file.
        if not piece_is_not_over(state):
            continue
        spec = s.spec if isinstance(getattr(s, "spec", None), dict) else {}
        path = str(spec.get("output_path")
                   or getattr(s, "deliverable_path", "") or "")
        working_ids.add(str(getattr(s, "id", "") or ""))
        key = _key(path)
        if key:
            working.setdefault(key, str(getattr(s, "id", "") or ""))
    if not working and not working_ids:
        return list(items or []), []

    kept: list[dict[str, Any]] = []
    dropped_titles: set[str] = set()
    dropped_targets: list[str] = []
    for item in items or []:
        ispec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
        rev = str(ispec.get("revision_of") or "").strip()
        title = str(item.get("title") or "")
        path = str(piece_output_path(
            ispec, str(item.get("output_path") or "")) or "")
        owner = working.get(_key(path)) if path else None
        if owner:
            dropped_titles.add(title.strip().lower())
            if rev and rev not in dropped_targets:
                dropped_targets.append(rev)
            try:
                ctx.bus.crutch_counters["plan_dropped_for_live_work"] = (
                    ctx.bus.crutch_counters.get(
                        "plan_dropped_for_live_work", 0) + 1)
            except Exception:  # noqa: BLE001
                pass
            log.info(
                "submit_plan: the plan drops %s -- the file %s is being "
                "worked on by the live piece %s", title[:48], path,
                owner[:8])
            continue
        # v2.2.323. THE PLAN MAY NOT REPLACE A PIECE THAT IS NOT OVER.
        #
        # The file check above matches on the FILE. The plan also says which
        # piece it replaces, and a piece that is READY, RUNNING, IN_QC or
        # BLOCKED is not over -- it still owns its file. Superseding it ends
        # a live worker's turn before it writes, and the file is owed again.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), measured on
        # the deployed v2.2.322 build, 2026-11-22: the plan superseded
        # af4dc971 (a READY piece) and the worker's turn ended with
        # "your subtask is superseded; there is nothing left to do on it",
        # having written nothing.
        if rev and rev in working_ids:
            dropped_titles.add(title.strip().lower())
            if rev not in dropped_targets:
                dropped_targets.append(rev)
            try:
                ctx.bus.crutch_counters["plan_dropped_for_live_work"] = (
                    ctx.bus.crutch_counters.get(
                        "plan_dropped_for_live_work", 0) + 1)
            except Exception:  # noqa: BLE001
                pass
            log.info(
                "submit_plan: the plan drops %s -- the piece it replaces (%s) "
                "is still working, so it keeps its file", title[:48], rev[:8])
            continue
        # v2.2.325. THE PLAN MAY NOT REVIVE A FILE THAT IS FINISHED.
        #
        # The piece this item replaces spent its refusal cap: the worker
        # was told to redo the file, did not, and the file is marked
        # EXHAUSTED. Planning it again starts the round the cap was
        # supposed to end.
        if rev and rev in exhausted_ids:
            dropped_titles.add(title.strip().lower())
            if rev not in dropped_targets:
                dropped_targets.append(rev)
            try:
                ctx.bus.crutch_counters["plan_dropped_for_exhausted_file"] = (
                    ctx.bus.crutch_counters.get(
                        "plan_dropped_for_exhausted_file", 0) + 1)
            except Exception:  # noqa: BLE001
                pass
            log.info(
                "submit_plan: the plan drops %s -- the piece it replaces (%s) "
                "spent its refusal cap, so that file is finished", title[:48],
                rev[:8])
            continue
        kept.append(item)

    # The items that DEPEND on a dropped item go with it.
    changed = True
    while changed and kept:
        changed = False
        rest: list[dict[str, Any]] = []
        for item in kept:
            titles = {str(t or "").strip().lower()
                      for t in (item.get("depends_on_titles") or [])}
            if titles & dropped_titles:
                dropped_titles.add(
                    str(item.get("title") or "").strip().lower())
                changed = True
                continue
            rest.append(item)
        kept = rest
    return kept, dropped_targets


def _plan_items_for_files_that_are_not_owed(
        items: list[dict[str, Any]], ctx: Any, task_id: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """The plan items whose file OWES NO WORK, removed from the plan.

    v2.2.337. A PLAN MAY NOT PLAN WORK FOR A FILE THAT IS NOT OWED.

    A file owes work when its bytes on disk are not a whole file, or when
    the reviewer has an OUTSTANDING rejection of it (``file_owes_work``,
    the ONE reader). A file that is whole on disk and that nobody has
    asked to change is DELIVERED: planning a piece for it is work nobody
    asked for, and it is what turns a job into a treadmill.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.335 build, 2026-11-23. All THIRTY declared files were
    whole on disk, no rejection was outstanding, and the job had 1,391
    pieces. The company's own log showed one plan superseding eighteen
    pieces in a single second:

        submit_plan: superseded subtask d84281c8 (replaced by a revision)
        ... eighteen of them ...

    Every one of them was a piece for a file that was already whole. The
    new pieces were told to redo files nobody had complained about, the
    workers had nothing to change, the hand-over was refused ("the worker
    wrote nothing this turn"), and the next round planned them again.

    The rule is enforced HERE, in the kernel, and not left to the model:
    the plan is where the work is created, so this is where the work that
    is not owed has to stop.

    The dropped piece is NOT superseded: the plan no longer has an item
    for it, and a piece that is still working keeps its file.
    """
    company_id = str(getattr(ctx, "company_id", "") or "")
    if not company_id:
        # The kernel cannot look at the disk, so it cannot tell: keep
        # every item. The work is never dropped on a guess.
        return list(items or []), []
    kept: list[dict[str, Any]] = []
    dropped_targets: list[str] = []
    try:
        hash_reader = _ctx_hash_reader(ctx)
    except Exception:  # noqa: BLE001
        hash_reader = None
    for item in items or []:
        ispec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
        rev = str(ispec.get("revision_of") or "").strip()
        path = str(piece_output_path(
            ispec, str(item.get("output_path") or "")) or "")
        name = job_relative_name(path, str(task_id or "")) if path else ""
        if not name:
            # The item owns no file (the packaging piece owns the job
            # folder): there is no file to judge, so the item stands.
            kept.append(item)
            continue
        try:
            owes = file_owes_work(ctx.tasks, str(task_id or ""), name,
                                  company_id=company_id,
                                  hash_reader=hash_reader)
        except Exception:  # noqa: BLE001 -- a reader must never crash
            owes = True
        if owes:
            kept.append(item)
            continue
        if rev and rev not in dropped_targets:
            dropped_targets.append(rev)
        try:
            ctx.bus.crutch_counters["plan_dropped_for_a_file_that_is_not_owed"] = (
                ctx.bus.crutch_counters.get(
                    "plan_dropped_for_a_file_that_is_not_owed", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        log.info(
            "submit_plan: the plan drops %s -- the file %s is whole on disk "
            "and nobody has asked for it to change, so it owes no work",
            str(item.get("title") or "")[:48], name)
    return kept, dropped_targets


def _same_declared_file(left: str, right: str) -> bool:
    """Do two paths name the SAME file of the deliverable?

    v2.2.241. THE DEDUPE MATCHES FILES, NOT WORDS.

    The plan lock reuses an existing piece when the plan's item is "the
    same piece". It decides that on title-word overlap, and a title that
    ends in boilerplate -- "X -- owed by the job (no owner)" -- shares
    every word of that boilerplate with every other title of the same
    shape. So the overlap was 0.8 across pieces that write COMPLETELY
    DIFFERENT files, the plan's twenty-six items all landed on one piece,
    and the plan dispatched nothing.

    Live proof -- the LumiGreet job (8d350c8a), measured on the v2.2.240
    build: the resume planned the twenty-six files the job still owed,
    and the lock refused every one of them --

        submit_plan: reused subtask e4516d9c now carries the plan's
        newest spec
        submit_plan: refused to dispatch subtask e4516d9c -- the READY
        transition was refused (state=passed). The plan does not
        dispatch it.

    -- because ``e4516d9c`` was the PASSED package.json piece, and
    twenty-six items had been stamped onto it. The job then sat with
    twenty-six files owed, four pieces, and no plan that could move.

    So a reuse needs the FILE to match. When both sides name a file and
    the files differ, they are not the same piece, whatever their titles
    have in common.
    """
    def _norm(path: str) -> str:
        raw = str(path or "").strip().replace("\\", "/")
        parts = [p for p in raw.split("/") if p]
        # A job-relative path -- "jobs/<id>/frontend/index.html" -- and a
        # workspace-relative one -- "frontend/index.html" -- name the
        # same file.
        if len(parts) > 2 and parts[0] == "jobs":
            parts = parts[2:]
        return "/".join(parts).strip().lower()

    left_norm = _norm(left)
    right_norm = _norm(right)
    if not left_norm or not right_norm:
        return True
    return left_norm == right_norm


def _absolute_workspace_file(company_id: str, path: str) -> "Path | None":
    """The file an ABSOLUTE path points at, when it is inside this company.

    v2.2.256. The workspace, not the whole disk: a file that belongs to
    another job may not be read through this door (v2.2.77).
    """
    try:
        from pathlib import Path
        candidate = Path(str(path or ""))
        if not candidate.is_absolute():
            return None
        root = Path(_workspace_root(company_id))
        try:
            inside = candidate.resolve().is_relative_to(root.resolve())
        except (OSError, ValueError):
            inside = False
        if not inside:
            return None
        if not candidate.exists() or not candidate.is_file():
            return None
        return candidate
    except Exception:  # noqa: BLE001
        return None


def _file_content_hash(company_id: str, task_id: str, rel_path: str) -> str:
    """The sha256 of a file in the job's folder, or "" when it cannot be read.

    v2.2.179. ONE reader for "is this the same bytes?", so the agent, the
    plan reconciler and the reviewer cannot disagree about what "the same
    content" means.

    v2.2.256. IT READS THE FILE IT IS POINTED AT.

    The reader resolved a RELATIVE path against the job's own workspace.
    Two of its callers held an ABSOLUTE path -- the agent's watcher
    resolves the file and gets a ``Path`` back, and the piece-file note
    holds the piece's own absolute path -- and an absolute path resolved
    to ``<workspace>/data/companies/...``, which exists in no job. So
    the reader said "" for a file that was RIGHT THERE.

    And everything that asks "is this the version the QC rejected?" is
    built on that answer, so it was told "no" -- for every file, always:
    the v2.2.174 guard that keeps a rejected file from being called
    finished, the v2.2.246 note that tells the worker its file is
    stale, and the warning that says the notes belong to an older
    version.

    Live proof -- the LumiGreet job (8d350c8a): the Programmer ran
    twenty-five scripts on a revision piece and never wrote the file,
    because nothing in the turn ever said the file was the old one.

    An absolute path is accepted only when it is inside this company's
    workspace: the rule that a file may not be judged from another job
    still holds.
    """
    rel = str(rel_path or "")
    if not rel:
        return ""
    try:
        p = _absolute_workspace_file(company_id, rel)
        if p is None:
            p = _resolve_workspace_file(company_id, rel, str(task_id or ""))
        if p is None:
            return ""
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()
    except Exception:  # noqa: BLE001
        log.exception("could not hash %s of %s", rel[:40], str(task_id)[:8])
        return ""


def _qc_judged_file_hash(ctx: Any, sub: Any, path: str) -> str:
    """The hash of the ONE file the QC judged for this piece.

    v2.2.174. THE FILE, NOT THE SET.

    A verdict is about a piece of content, and the piece's content is its
    FILE. The set hash (v2.2.121) covers every declared file, so it
    answers "did the SET change?" and not "did the file the QC rejected
    change?" -- and the reader that asks "did the worker redo the work?"
    needs the second answer.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. The QC rejected the Designer's styles.css; the rejected
    hash was b068bbdc73d2063e12362f3876221170, the hash of the WHOLE
    SET. The worker never touched styles.css again -- but README.md
    appeared a few minutes later, so the set hash became e906feb9..., the
    reader said "the content CHANGED", and the REJECTED styles.css was
    handed back to the QC byte for byte. The QC rejected it again, and the
    job looped.

    So the piece carries the hash of ITS OWN FILE as well as the hash of
    the set it was judged in, and the reader compares the file.
    """
    rel = str(path or "")
    if not rel:
        return ""
    try:
        p = _resolve_workspace_file(
            str(getattr(ctx, "company_id", "") or ""), rel,
            str(getattr(ctx, "current_task_id", "") or ""))
    except Exception:  # noqa: BLE001
        log.exception("could not resolve the judged file of %s",
                      str(getattr(sub, "id", "") or "")[:8])
        return ""
    if p is None:
        return ""
    try:
        data = Path(p).read_bytes()
    except Exception:  # noqa: BLE001
        log.exception("could not read the judged file of %s",
                      str(getattr(sub, "id", "") or "")[:8])
        return ""
    return hashlib.sha256(data).hexdigest()


async def _ask_the_reviewer_again(ctx: Any, sub: Any, notes: str,
                                  fact: str = "") -> bool:
    """Ask the reviewer to rule again -- with what it needs to rule.

    v2.2.312. A verdict that named no defect is refused, and this is
    what happens instead: the reviewer is asked again, ON THE SAME
    DELIVERABLE, with the brief and the file attached.

    The reason matters. The reviewer said it had LOST the brief ("my
    working context was compacted and I no longer hold the literal job
    brief") or had never received it ("Not yet written -- I have not
    received the brief for job ..."). So the ask carries the brief
    again, and the file's text, and the manifest -- the reviewer's view
    is built by ``attach_review_input``, the ONE builder every other
    review request uses, so this ask shows the reviewer exactly what
    every other review request shows it.

    The piece is NOT failed and the worker is NOT sent back: there is
    nothing to fix, and a worker told "your file was rejected" with no
    reason writes the same file again.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the v2.2.311 build, 2026-11-22: three of seven FAIL verdicts named
    no defect, seventeen of the twenty running revisions carried no
    feedback at all, and the job ended FAILED with 18 of 28 files.
    """
    spec = getattr(sub, "spec", None)
    if not isinstance(spec, dict):
        spec = {}
    parent_id = str(getattr(sub, "parent_id", "") or "")
    path = str(getattr(sub, "deliverable_path", "") or "")
    if not path:
        path = str(spec.get("output_path") or "")
    body: dict[str, Any] = {
        "text": (
            "Your verdict was NOT RECORDED: it named no defect in the "
            "deliverable, so there was nothing to send back to the "
            "worker and the job could not move. The deliverable is STILL "
            "with you and it has NOT changed. Rule again on it. If it is "
            "not right, say exactly WHAT is wrong -- the file, the "
            "requirement it breaks and how to fix it -- because your "
            "notes are the only thing the worker can act on. The brief "
            "and the file are attached below."),
        "deliverable_path": path,
        "subtask_id": str(getattr(sub, "id", "") or ""),
        "brief": (spec.get("brief") or spec.get("shared_brief")
                  or spec.get("assignment") or ""),
        "re_asked_after_an_empty_verdict": True,
    }
    # v2.2.380. The ask carries the FACT the kernel measured, when the
    # verdict was refused for contradicting it: the kernel RAN the file,
    # and the reviewer reads bytes.
    if fact:
        body["text"] = (
            "Your verdict was NOT RECORDED: it says the deliverable does "
            "not start, and the kernel RAN the file the way the customer "
            "does -- it imported cleanly. " + fact + " The deliverable is "
            "STILL with you and it has NOT changed. Rule again on it. If "
            "it is not right for some OTHER reason, say exactly WHAT is "
            "wrong -- the file, the requirement it breaks and how to fix "
            "it -- because your notes are the only thing the worker can "
            "act on. The brief and the file are attached below.")
        body["deliverable_import_check"] = fact
        body["re_asked_after_a_contradicting_verdict"] = True
    if spec.get("requirements"):
        body["requirements"] = spec["requirements"]
    # The reviewer's view: the package, the manifest and the files'
    # text -- built by the ONE builder, so this ask shows the reviewer
    # what every other review request shows it.
    try:
        rctx = _ReviewCtx(
            str(getattr(ctx, "company_id", "") or ""), parent_id,
            str(getattr(sub, "id", "") or ""), ctx.bus,
            getattr(ctx, "tasks", None))
        body = attach_review_input(rctx, body, sub, parent_id)
    except Exception:  # noqa: BLE001
        log.exception("could not attach the deliverable for the re-ask of %s",
                      str(getattr(sub, "id", ""))[:8])
    if not body.get("deliverable_content"):
        try:
            rctx = _ReviewCtx(
                str(getattr(ctx, "company_id", "") or ""), parent_id,
                str(getattr(sub, "id", "") or ""), ctx.bus,
                getattr(ctx, "tasks", None))
            body = _attach_deliverable_content(body, rctx)
        except Exception:  # noqa: BLE001
            log.exception("could not attach the content for the re-ask of %s",
                          str(getattr(sub, "id", ""))[:8])
    try:
        await ctx.bus.publish(Message.new(
            from_role="HARNESS",
            to_role="QC",
            kind=MessageKind.REQUEST,
            body=body,
            task_id=parent_id,
            company_id=str(getattr(ctx, "company_id", "") or ""),
        ))
    except Exception:  # noqa: BLE001
        log.exception("could not ask the reviewer again about %s",
                      str(getattr(sub, "id", ""))[:8])
        return False
    log.info("asked the reviewer again about %s (its verdict named no defect)",
             str(getattr(sub, "id", ""))[:8])
    return True


async def _record_qc_verdict(sub: Any, verdict: str, notes: str,
                              deliverable_path: str, ctx: Any) -> dict[str, Any]:
    """Record a QC verdict on a subtask and release the dependents.

    v2.2.15: extracted from the send_message path so the dedicated
    ``qc_verdict`` tool and the legacy "send_message(kind=response)"
    path do exactly the same thing.

    v2.2.18: A VERDICT IS FINAL FOR THE CONTENT IT JUDGED.

    Live symptom: on task ``5f811c3b`` (MiraTent translation) the QC
    ruled NINE times on a file nobody had changed --
    fail, passed, fail, fail, fail, fail, fail, fail, fail -- and the
    auto-deliver watchdog shipped the job in the window where the
    verdict happened to read ``pass``. The task ended up DELIVERED with
    a subtask whose final verdict was ``fail``: a false delivery.

    The rule is simple and structural: a subtask that already has a
    verdict keeps it until the deliverable's CONTENT changes. A
    revision writes a new file, so a genuine re-review is still
    allowed -- and it happens on a revision subtask anyway.
    """
    from .task import SubtaskState

    # v2.2.26: the QC reports the path it reviewed. It may misspell it
    # too. Resolve to the path the file ACTUALLY lives at before
    # hashing it and before recording it on the subtask.
    deliverable_path = _resolve_deliverable_path(ctx, sub, deliverable_path)

    # v2.2.18: hash the deliverable so we can tell a re-review of a
    # CHANGED file from a second opinion on an UNCHANGED one.
    #
    # v2.2.121: hash the WHOLE DELIVERABLE. A landing page is a SET
    # (index.html + styles.css + app.js) and the QC is handed the
    # ENTRY, so hashing the entry alone let the verdict stand while the
    # worker changed the stylesheet -- the job shipped with a file
    # nobody had looked at. The set's fingerprint covers every DECLARED
    # file; a document job (no declared set) keeps the plain content
    # hash of its file, byte for byte.
    content_hash = ""
    path = str(deliverable_path or getattr(sub, "deliverable_path", "") or "")
    if path:
        # v2.2.172: ONE fingerprint implementation, shared with the
        # deterministic check. The arguments are unchanged, so the
        # hashes already on disk stay comparable.
        content_hash = _qc_judged_fingerprint(ctx, sub, path)

    # The verdict already stands and the file has not changed: keep it.
    #
    # If the content cannot be hashed at all (the file is missing or
    # unreadable) the verdict also stands: a missing file is not
    # evidence that the reviewer was wrong.
    if (sub.state in (SubtaskState.PASSED, SubtaskState.FAILED)
            and sub.last_verdict
            and (not content_hash
                 or getattr(sub, "qc_content_hash", "") == content_hash)):
        ctx.bus.crutch_counters["duplicate_qc_verdict_blocked"] = (
            ctx.bus.crutch_counters.get("duplicate_qc_verdict_blocked", 0) + 1
        )
        log.info(
            "qc_verdict: keeping the existing %s verdict on subtask %s "
            "(the deliverable has not changed since it was judged)",
            sub.last_verdict, sub.id[:8],
        )
        return {
            "recorded": False,
            "already_ruled": True,
            "verdict": sub.last_verdict,
            "notes": sub.last_notes,
        }

    # v2.2.279. THE REVIEWER MAY NOT PASS THE REJECTED BYTES.
    #
    # The hand-over gate stops the rejected bytes from reaching the
    # reviewer. This is the SECOND door: a review request may already be
    # waiting, and the piece may be handed over by another path. Either
    # way, a pass on bytes the QC has already refused is a false pass --
    # and the job ships them.
    #
    # Live proof -- the Drip Dash job (49fcbc7e), 2026-11-11: the QC
    # passed a revision whose file had never been rewritten, and the
    # job's own notes then claimed "both round-1 must-fixes are
    # addressed" about a file that still carried 1.50:1 and 1.44:1.
    if verdict == "pass":
        _path = str(deliverable_path
                    or getattr(sub, "deliverable_path", "") or "")
        _rejected = rejected_bytes_on_disk(
            ctx.tasks, str(getattr(ctx, "company_id", "") or ""),
            str(getattr(ctx, "current_task_id", "") or ""), sub, _path)
        if _rejected:
            _note = (
                f"the verdict was REFUSED: the file at {_path} is byte for "
                f"byte the version the QC REJECTED (content hash "
                f"{_rejected}), so there is nothing new to pass. Redo the "
                f"work the QC asked for and write the file again, then "
                f"rule on the new content -- and say in your notes WHAT you "
                f"checked."
            )
            ctx.bus.crutch_counters["rejected_bytes_pass_refused"] = (
                ctx.bus.crutch_counters.get(
                    "rejected_bytes_pass_refused", 0) + 1)
            log.warning(
                "qc pass REFUSED for %s: the file at %s is the version the "
                "QC already rejected (content hash %s).",
                str(getattr(sub, "id", ""))[:8], _path, _rejected,
            )
            return {
                "recorded": False,
                "refused": "rejected_bytes_passed",
                "note": _note,
            }

    # v2.2.280. A PASS MUST CARRY A REASON.
    #
    # "placeholder" is not a reason -- it is the word a document leaves
    # behind when the author did not write it, and it is the word the
    # kernel bans from every file a piece owns. A pass whose notes name
    # nothing that was checked is a rubber stamp.
    #
    # Live proof -- the Drip Dash job (49fcbc7e), 2026-11-11: the QC's
    # own verdict was ``verdict: pass, notes: placeholder``.
    if verdict == "pass" and pass_has_no_reason(notes):
        _note = (
            "the verdict was REFUSED: a pass must say WHAT it checked. "
            f"Your notes were {notes!r}, which names nothing that was "
            "checked -- and a verdict with nothing in it cannot tell a "
            "finished piece from a rubber stamp. Rule again with notes "
            "that name what you checked against the brief (the sections "
            "you read, the numbers you recomputed, the requirements you "
            "confirmed)."
        )
        ctx.bus.crutch_counters["pass_without_a_reason_refused"] = (
            ctx.bus.crutch_counters.get(
                "pass_without_a_reason_refused", 0) + 1)
        log.warning(
            "qc pass REFUSED for %s: the notes name nothing that was "
            "checked (%r).", str(getattr(sub, "id", ""))[:8], notes,
        )
        return {
            "recorded": False,
            "refused": "pass_without_a_reason",
            "note": _note,
        }

    # v2.2.312. A FAIL MUST NAME THE DEFECT IT FOUND.
    #
    # The mirror of v2.2.280. v2.2.280 deliberately left a FAIL alone --
    # "a rejection needs no reason to stand, and refusing one would
    # strand the piece in in_qc with nobody able to move it". That was
    # right for a PASS: refusing a PASS leaves the piece with the
    # REVIEWER, who can rule again. It is WRONG for a FAIL, and the
    # wrongness is what the customer's job proved.
    #
    # A FAIL is a CORRECTION: it is sent to the worker as the thing to
    # fix. A fail that names no defect sends the worker NOTHING to fix.
    # The worker rewrites the file, the reviewer cannot say what is
    # wrong with it, and the job walks in a circle.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured on
    # the v2.2.311 build, 2026-11-22: three of seven FAIL verdicts named
    # no defect ("placeholder - not a real review", "Not ready to
    # submit: my working context was compacted and I no longer hold the
    # literal job brief", "Not yet written -- I have not received the
    # brief"). Seventeen of the twenty running revisions carried NO
    # feedback. The job ended FAILED with 18 of 28 files and 217
    # superseded pieces.
    #
    # So the fail is REFUSED: the piece is not failed, the worker is not
    # sent back, and the REVIEWER is asked again -- with the brief and
    # the deliverable attached, because the reason it had nothing to say
    # was that it had LOST them. After the cap, the piece fails with the
    # truth: the reviewer refused to say what was wrong.
    if verdict == "fail" and fail_names_no_defect(notes):
        _refusals = int(getattr(sub, "verdict_refusals", 0) or 0) + 1
        sub.verdict_refusals = _refusals
        ctx.bus.crutch_counters["fail_without_a_defect_refused"] = (
            ctx.bus.crutch_counters.get("fail_without_a_defect_refused", 0) + 1)
        log.warning(
            "qc fail REFUSED for %s: the notes name no defect in the "
            "deliverable (%r).", str(getattr(sub, "id", ""))[:8], notes[:200],
        )
        if _refusals < MAX_VERDICT_REFUSALS:
            _asked = await _ask_the_reviewer_again(ctx, sub, notes)
            try:
                ctx.tasks.save_subtask(sub)
            except Exception:  # noqa: BLE001
                log.exception("could not save the refusal count of %s",
                              str(getattr(sub, "id", ""))[:8])
            return {
                "recorded": False,
                "refused": "fail_without_a_defect",
                "note": (
                    "the verdict was REFUSED: a fail must name the DEFECT "
                    "it found -- the file, the requirement it breaks and "
                    "how to fix it -- because your notes are what the "
                    "worker uses to repair the file. Your notes said "
                    f"{notes!r}, which names nothing about the deliverable, "
                    "so there is nothing to send back. The deliverable is "
                    "still with you: rule again on it, and if it is not "
                    "right, say exactly what is wrong and how to fix it."
                ),
                "refusals": _refusals,
                "reviewer_re_asked": bool(_asked),
            }
        # The cap. The piece fails with the TRUTH, not with a rubber
        # stamp: the reviewer refused to say what was wrong.
        notes = (
            f"the reviewer rejected this piece {MAX_VERDICT_REFUSALS} "
            "times without naming a defect in the deliverable (the last "
            f"time: {notes!r}). The piece is failed on that truth: nobody "
            "was able to say what was wrong with the file."
        )
        ctx.bus.crutch_counters["fail_without_a_defect_capped"] = (
            ctx.bus.crutch_counters.get("fail_without_a_defect_capped", 0) + 1)
        log.warning(
            "the verdict cap is reached for %s: the reviewer named no "
            "defect %d times. Failing the piece with the truth.",
            str(getattr(sub, "id", ""))[:8], _refusals,
        )

    # v2.2.380. A FAIL THAT SAYS THE FILE DOES NOT START, WHEN THE
    # KERNEL RAN IT AND IT DID, IS REFUSED.
    #
    # The reviewer reads bytes; the kernel RUNS them. The kernel's own
    # gate -- ``importable.the_import_check`` -- runs the file the way
    # the customer does, BEFORE the reviewer sees it, and the answer
    # travels with the request (``deliverable_import_check``). So the
    # reviewer does not have to guess, and when it guesses WRONG the
    # kernel does not have to believe it.
    #
    # Live proof -- the operator's own Northwind Labs job (48f3ba8f),
    # round 3, 2026-12-01. The Engineer repaired the file that raised
    # on import, and the reviewer rejected it with:
    #
    #   server/main.py does not start: the route /api/quotes/{symbols}
    #   declares 'symbols' as a plain string, but FastAPI 0.115 resolves
    #   that name to a path parameter and rejects it ...
    #
    # The kernel's gate, on the VERY BYTES the reviewer judged:
    #
    #   IMPORTED OK
    #   routes: ['/', '/api/quote/{symbol}', '/api/quotes/{symbols}', ...]
    #
    # The repair was RIGHT. The verdict failed the piece anyway, the
    # change was rolled back, and the customer kept the version that
    # does not start.
    #
    # So the verdict is REFUSED -- the piece is not failed, the worker is
    # not sent back, and the REVIEWER is asked again with the fact.
    if verdict == "fail" and _the_fail_contradicts_the_import_check(
            ctx, str(path or ""), notes):
        _refusals = int(getattr(sub, "verdict_refusals", 0) or 0) + 1
        sub.verdict_refusals = _refusals
        ctx.bus.crutch_counters["fail_contradicting_the_import_check"] = (
            ctx.bus.crutch_counters.get(
                "fail_contradicting_the_import_check", 0) + 1)
        log.warning(
            "qc fail REFUSED for %s: the verdict says the file does not "
            "start, and the kernel RAN it: it imported cleanly (%r).",
            str(getattr(sub, "id", ""))[:8], notes[:200],
        )
        _fact = _the_import_check_fact(
            ctx, str(getattr(ctx, "current_task_id", "") or ""),
            str(path or ""))
        if _refusals < MAX_VERDICT_REFUSALS:
            _asked = await _ask_the_reviewer_again(ctx, sub, notes,
                                                   fact=_fact)
            try:
                ctx.tasks.save_subtask(sub)
            except Exception:  # noqa: BLE001
                log.exception("could not save the refusal count of %s",
                              str(getattr(sub, "id", ""))[:8])
            return {
                "recorded": False,
                "refused": "fail_contradicting_the_import_check",
                "note": (
                    "the verdict was REFUSED: it says the deliverable does "
                    "not start, and the kernel RAN the file the way the "
                    "customer does -- it imported cleanly. " + _fact + " "
                    "Your notes were " + repr(notes) + ". The deliverable "
                    "is still with you and it has NOT changed: rule again "
                    "on it, and if it is not right for some OTHER reason, "
                    "say exactly what is wrong with it."
                ),
                "refusals": _refusals,
                "reviewer_re_asked": bool(_asked),
            }
        # The cap. The piece fails with the TRUTH: the reviewer kept
        # saying the file does not start, and the kernel kept running it.
        notes = (
            f"the reviewer rejected this piece {MAX_VERDICT_REFUSALS} "
            "times saying the deliverable does not start, and the kernel "
            "ran the file every time: it imported cleanly. The piece is "
            f"failed on that truth (the last verdict was {notes!r})."
        )
        ctx.bus.crutch_counters["fail_contradicting_the_import_check_capped"] = (
            ctx.bus.crutch_counters.get(
                "fail_contradicting_the_import_check_capped", 0) + 1)

    # v2.2.336. A PASS THAT SAYS THE REVIEW DID NOT HAPPEN IS NOT A PASS.
    #
    # v2.2.280 asked a pass to carry a REASON, and v2.2.312 asked a fail
    # to name a DEFECT. Neither asked the other question: did a review
    # happen AT ALL?
    #
    # The markers that name the reviewer's own trouble have been read on
    # FAILS since v2.2.312. A PASS carried the same sentence and was
    # accepted -- so the file was marked certified by a reviewer that had
    # said it had not looked at it.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured on
    # the deployed v2.2.335 build, 2026-11-23. Two of the THIRTY declared
    # files were PASSED on such a verdict:
    #
    #   backend/src/domain.ts  "No deliverable received to review yet --
    #                            worker piece (backend/src/domain.ts) is
    #                            still being written; nothing to evaluate."
    #   package.json           "NOT A FINAL VERDICT - informational only,
    #                            ignore until the file is confirmed on
    #                            disk."
    #
    # The first file had been through FIFTY-SIX pieces. It ended with a
    # verdict that says nothing was evaluated, and the job called it done.
    #
    # So the pass is REFUSED, the piece is NOT passed, and the REVIEWER is
    # asked again -- with the brief and the deliverable attached, because
    # the reason it had nothing to say was that it could not see the file.
    # After the cap the piece fails with the TRUTH: nobody was able to say
    # the file was good.
    if verdict == "pass" and pass_says_the_review_did_not_happen(notes):
        _refusals = int(getattr(sub, "verdict_refusals", 0) or 0) + 1
        sub.verdict_refusals = _refusals
        ctx.bus.crutch_counters["pass_without_a_review_refused"] = (
            ctx.bus.crutch_counters.get(
                "pass_without_a_review_refused", 0) + 1)
        log.warning(
            "qc pass REFUSED for %s: the notes say the review did not "
            "happen (%r).", str(getattr(sub, "id", ""))[:8], notes[:200],
        )
        if _refusals < MAX_VERDICT_REFUSALS:
            _asked = await _ask_the_reviewer_again(ctx, sub, notes)
            try:
                ctx.tasks.save_subtask(sub)
            except Exception:  # noqa: BLE001
                log.exception("could not save the refusal count of %s",
                              str(getattr(sub, "id", ""))[:8])
            return {
                "recorded": False,
                "refused": "pass_without_a_review",
                "note": (
                    "the verdict was REFUSED: a pass says the deliverable "
                    "was CHECKED, and your notes say the opposite -- they "
                    f"say {notes!r}, which is a report that the review did "
                    "not happen, not a finding about the file. The "
                    "deliverable is still with you: rule again on it, and "
                    "say in your notes what you checked and what you found. "
                    "If you cannot see the file, say so plainly and the "
                    "kernel will send it to you again with the content "
                    "attached."
                ),
                "refusals": _refusals,
                "reviewer_re_asked": bool(_asked),
            }
        # The cap. The piece fails with the TRUTH, not with a rubber
        # stamp: nobody was able to certify the file.
        notes = (
            f"the reviewer was asked {MAX_VERDICT_REFUSALS} times to say "
            f"whether this file was good and could not: the last time it "
            f"said {notes!r}. The piece is failed on that truth: nobody was "
            "able to certify the file."
        )
        verdict = "fail"

    # v2.2.339. A VERDICT ON A DEAD BRANCH DOES NOT BRING IT BACK.
    #
    # A piece that was SUPERSEDED was replaced: it owns nothing (v2.2.57),
    # it is not work in flight, and the job is not waiting for it. A
    # verdict that arrives AFTER that -- because the reviewer was still
    # looking at the version it was given -- is a verdict on a DEAD
    # BRANCH, and the same principle as v2.2.103 applies: a dead branch
    # does not block the delivery and does not become a debt.
    #
    # The verdict is RECORDED -- the notes, the verdict and the hash of
    # the bytes that were judged -- because the reviewer did judge
    # something and the record must not be lost. What it may not do is
    # move the piece: the piece is over.
    #
    # (And whether the file is still owed is the REVIVE path's question
    # -- ``_revive_the_pieces_the_job_still_owes`` -- which is the one
    # that already answers it for a superseded piece.)
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured on
    # the deployed v2.2.338 build, 2026-11-23. Piece 4d15a40c was
    # superseded at 16:29:50 ("dropped by the current plan") and the
    # verdict arrived at 16:35:45 -- 354.9 seconds LATER. The verdict
    # moved the piece from ``superseded`` back to ``failed``, and the job
    # waited for a rework of a file that was whole on disk (16,157 bytes)
    # and had been through NINETY-TWO pieces.
    _state = str(getattr(sub.state, "value", sub.state) or "")
    if _state == SubtaskState.SUPERSEDED.value:
        ctx.bus.crutch_counters["verdict_on_a_dead_branch"] = (
            ctx.bus.crutch_counters.get("verdict_on_a_dead_branch", 0) + 1)
        log.warning(
            "qc verdict on a DEAD BRANCH for %s: the piece %s was replaced, "
            "so the verdict is recorded and the piece stays replaced.",
            str(getattr(sub, "id", ""))[:8], str(getattr(sub, "id", ""))[:8],
        )
        try:
            sub.last_verdict = verdict
            sub.last_notes = notes
            ctx.tasks.save_subtask(sub)
        except Exception:  # noqa: BLE001
            log.exception("could not record the verdict of a dead branch %s",
                          str(getattr(sub, "id", ""))[:8])
        return {
            "recorded": True,
            "refused": "verdict_on_a_dead_branch",
            "verdict": verdict,
            "notes": notes,
            "subtask_id": sub.id,
            "task_id": sub.parent_id,
            "deliverable_path": deliverable_path,
            "note": (
                "Your verdict was RECORDED, and the piece it was about has "
                "already been replaced by a later one -- so the piece stays "
                "replaced, and your verdict does not send it back for "
                "another round. The file it judged is still on disk, and "
                "the job waits for the piece that owns it now."
            ),
        }

    if verdict == "pass":
        sub.transition(SubtaskState.PASSED, by="QC", note=notes, force=True)
    else:
        sub.transition(SubtaskState.FAILED, by="QC", note=notes, force=True)
        # v3.7: increment revision counter on fail. Cap=2.
        # If exceeded, the CEO is asked instead of a person.
        sub.revision_count = (sub.revision_count or 0) + 1
        if sub.revision_count >= 3:
            ctx.bus.crutch_counters["revision_cap_escalation"] += 1
            log.warning(
                "revision cap hit: subtask %s (%s) has %d revisions; "
                "the CEO is asked to decide instead of retrying",
                sub.id[:8], sub.title, sub.revision_count,
            )
            # v2.2.244. ZERO HUMAN IN THE LOOP. THE CEO DECIDES.
            #
            # "all jobs and decisions are to be fully automated and
            # decisions made by the bots" ... "ZERO HUMAN IN THE LOOP
            # EVER" ... "the CEO is the ultimate boss ... he does not get
            # to stop the completion of the project, that is the ultimate
            # goal, to deliver a complete and working project, nothing
            # else matters more than that"
            #
            # v2.2.133 turned the revision cap into a TYPED QUESTION for
            # a human, and the job then said it was waiting for that
            # question until a person answered it. That is a human in the
            # loop, and the loop had nobody in it: the LumiGreet job
            # (8d350c8a) sat on its question while its pieces waited.
            #
            # So the question goes to the CEO, who is a bot and the boss,
            # and the DEFAULT answer is the bots' own: retry with the
            # QC's notes. The kernel's rescue plan already carries those
            # notes into the replacement, so the work carries on by
            # itself and the CEO may direct something else.
            #
            # The CEO's answer may NOT stop the completion: a complete
            # and working project outranks a tidy decision channel.
            try:
                await ctx.bus.publish(Message.new(
                    from_role="QC",
                    to_role="CEO",
                    kind=MessageKind.REQUEST,
                    body={
                        "action": "subtask_revision_cap",
                        "subtask_id": sub.id,
                        "title": sub.title,
                        "assigned_to": sub.assigned_to,
                        "revision_count": sub.revision_count,
                        "qc_notes": sub.last_notes,
                        "task_id": sub.parent_id,
                        "suggested_action": (
                            "This piece has not converged. The default is to "
                            "RETRY WITH THE QC'S NOTES -- the replacement "
                            "plan carries them and the work continues. You "
                            "are the decider: direct a fix if you "
                            "disagree, but the job is not held for you and "
                            "nothing stops the completion."
                        ),
                    },
                    task_id=sub.parent_id,
                    company_id=ctx.company_id,
                ))
            except Exception:  # noqa: BLE001
                pass
            # v2.2.244. NO QUESTION FOR A PERSON.
            #
            # The piece fails and the kernel's rescue plan replaces it
            # with the QC's notes -- the bots' own answer, and the one
            # that finishes the work. The CEO was asked above and may
            # direct something else, but nobody is waiting for a person
            # to answer a typed question, and the job is never held for
            # one.
    sub.last_verdict = verdict
    sub.last_notes = notes
    if deliverable_path:
        sub.deliverable_path = deliverable_path
    # v2.2.352. THE VERDICT RECORDS THE BYTES IT JUDGED.
    #
    # The hash on the record is the hash of the version the reviewer was
    # SHOWN -- not the hash of a later read of the same file. Two reads
    # and one verdict is how a correct deliverable was refused for ever:
    # the hand-over gate compares the file with itself, calls every
    # rewrite a no-op, and tells the worker it changed nothing.
    #
    # Live proof -- the Bolt brand-voice eval job (18b30851), 2026-11-25.
    judged_content = str(getattr(sub, "qc_judged_content_hash", "") or "")
    judged_file = str(getattr(sub, "qc_judged_file_hash", "") or "")
    if judged_content or judged_file:
        if judged_content:
            sub.qc_content_hash = judged_content
        if judged_file:
            sub.qc_file_hash = judged_file
    else:
        if content_hash:
            sub.qc_content_hash = content_hash
        # v2.2.174: the hash of the ONE file the QC judged, so the reader
        # can ask "did the worker redo THIS file?" and not "did the SET
        # change?".
        try:
            file_hash = _qc_judged_file_hash(ctx, sub,
                                             str(deliverable_path or ""))
        except Exception:  # noqa: BLE001
            log.exception("could not hash the judged file of %s",
                          str(getattr(sub, "id", "") or "")[:8])
            file_hash = ""
        if file_hash:
            sub.qc_file_hash = file_hash
    ctx.tasks.save_subtask(sub)
    # v2.2.133: CHECKPOINT THE MOMENT THE QC RULES.
    #
    # A verdict is a moment worth being able to come back to: it is the
    # point where the job's shape changed and the piece was either
    # accepted or sent back. Taking the checkpoint here means a rewind
    # can put the job back on the desk of a reviewer, instead of back
    # to a half-finished plan.
    try:
        from .rewind import take_checkpoint
        take_checkpoint(ctx.tasks, sub.parent_id, label="qc_verdict",
                        reason=f"QC ruled {verdict}",
                        company_id=ctx.company_id)
    except Exception:  # noqa: BLE001
        log.exception("could not checkpoint the QC verdict of %s",
                      str(sub.parent_id)[:8])
    if verdict == "pass":
        await _release_dependents(sub, ctx)
        # Check all_final_passed: if every final subtask is passed,
        # wake the CEO with all_final_passed.
        if ctx.tasks.all_finals_passed(sub.parent_id):
            _emit_all_final_passed(sub.parent_id, ctx)
    else:
        # v2.2.20: a fail verdict owes a revision. Emit the event the
        # CEO's prompt describes (event="qc_fail") and put the revision
        # request in front of the COO as well, so the job cannot sit in
        # qc_review forever with a failed subtask.
        await _emit_qc_failed(sub.parent_id, ctx)
        # v2.2.94: a FAILED REVISION must not strand the job.
        rolled = await _roll_back_failed_revision(sub, ctx, notes)
        if rolled:
            return {
                "recorded": True,
                "already_ruled": False,
                "verdict": verdict,
                "notes": notes,
                "rolled_back": True,
                "rolled_back_detail": rolled,
            }
    return {
        "recorded": True,
        "already_ruled": False,
        "verdict": verdict,
        "notes": notes,
    }


async def _roll_back_failed_revision(sub: Any, ctx: Any,
                                      notes: str) -> dict[str, Any] | None:
    """A revision that failed must not strand the job.

    v2.2.94. THE LIVE DEFECT: the Tico Coffee job (``fd52ea79``) had
    two change requests in flight. Both revisions failed -- and the
    reviewer was RIGHT: the page had been rewritten instead of edited,
    which is not the change the customer asked for. The job was then
    left in ``qc_review`` for ever: the customer could not ask for
    another change (the API refuses while a job is running) and the job
    was not delivered either. There was no way out, and the one thing
    the customer still had -- the version they received -- was sitting
    in the job folder overwritten by the failed attempt.

    The customer's DELIVERY stands. So the failed attempt is rolled
    back: the last approved version is restored over the job folder,
    the request is recorded as failed (so the customer can see what
    happened and ask again), and the job goes back to delivered.

    v2.2.104. THE TRIGGER WAS TOO NARROW.

    This used to find the request with ``fail_change_request``, which
    only matches a request that is still OPEN or WORKING. A request
    that was ALREADY marked failed -- which is what every path that
    records a failure does, and what the stall watchdog does -- was
    skipped ENTIRELY: no restore, no job state, no owner ping. The
    job stayed stranded with the customer's delivered version
    overwritten by the failed attempt.

    That is the live Tico Coffee job (``fd52ea79``): the request
    ``2154ab31`` is failed, its revision piece failed, and the job
    was still ``in_progress`` with nothing shipped.

    So the rollback itself is NOT here any more: it is
    ``changes.rollback_failed_change``, the ONE implementation, shared
    with the boot recovery and the stall path. This function is the
    QC-verdict path's way of calling it, and the owner ping it owes
    the customer.

    Returns the rollback detail, or None when this was an ordinary
    failed piece rather than a change-request revision.
    """
    company_id = str(getattr(ctx, "company_id", "") or "")
    task_id = str(getattr(sub, "parent_id", "") or "")
    if not company_id or not task_id:
        return None
    try:
        from . import changes as change_contract
        rolled = change_contract.rollback_failed_change(
            company_id, task_id, str(getattr(sub, "id", "") or ""), notes,
            tasks=getattr(ctx, "tasks", None))
    except Exception:  # noqa: BLE001
        log.exception("could not roll the failed change on %s back",
                      task_id[:8])
        return None
    if not rolled:
        return None
    detail = str(rolled.get("detail") or "")
    try:
        await _ask_the_ceo(ctx, task_id, "the change did not go through",
                            detail,
                            "Open the job's Changes area to see what happened, "
                            "and ask again when you are ready.")
    except Exception:  # noqa: BLE001
        pass
    log.info("a failed revision was rolled back on %s: the delivered "
             "version %d is live again (%d files restored)",
             task_id[:8], int(rolled.get("version") or 0),
             len(rolled.get("restored") or []))
    return rolled


@tool(
    name="qc_verdict",
    description=(
        "Record your verdict on the deliverable you were asked to review. "
        "This is the ONLY way to finish a QC review. The kernel records the "
        "verdict, marks the subtask passed or failed, and notifies the CEO. "
        "The deliverable's full text is in the request you received "
        "(deliverable_content) -- you do not need to read any file."
    ),
    parameters={
        "type": "object",
        "properties": {
            "verdict": {"type": "string", "enum": ["pass", "fail"]},
            "notes": {
                "type": "string",
                "description": ("One line for a pass. For a fail: every "
                                "problem and exactly what to change."),
            },
            "deliverable_path": {"type": "string"},
            "subtask_id": {"type": "string"},
        },
        "required": ["verdict", "notes"],
    },
)
async def _qc_verdict(args: dict[str, Any], ctx: Any) -> dict[str, Any]:
    """The QC's way to rule on a deliverable.

    v2.2.15: the QC used to review a deliverable with
    ``read_file`` + ``send_message(kind="response")``. On the live run
    the QC read the SAME file three times in three model iterations and
    the repeat guard ended the turn before it could rule. Five of six
    jobs sat in ``qc_review`` with a finished deliverable and no
    verdict, and the auto-deliver watchdog correctly refused to ship
    them.

    The QC now has one action: rule. The kernel does the rest, and it
    checks the deliverable file itself so the QC never has to read it.
    """
    from .task import SubtaskState

    verdict = str(args.get("verdict") or "").strip().lower()
    if verdict not in ("pass", "fail"):
        return {"error": "qc_verdict requires verdict='pass' or 'fail'"}
    notes = str(args.get("notes") or "").strip()

    # Which subtask is this verdict about?
    sub = None
    for cand in (args.get("subtask_id"),
                 getattr(ctx, "current_subtask_id", None)):
        if cand:
            try:
                sub = ctx.tasks.get_subtask(cand)
            except Exception:  # noqa: BLE001
                sub = None
            if sub is not None:
                break
    if sub is None and ctx.current_task_id:
        # Fall back to the one subtask that is waiting for QC.
        try:
            waiting = [s for s in ctx.tasks.all_subtasks(parent_id=ctx.current_task_id)
                       if s.state == SubtaskState.IN_QC]
        except Exception:  # noqa: BLE001
            waiting = []
        if len(waiting) == 1:
            sub = waiting[0]
    if sub is None:
        return {
            "error": ("no subtask to rule on. Pass subtask_id, or make sure "
                      "the subtask you are reviewing is in 'in_qc'."),
            "task_id": ctx.current_task_id,
        }

    # v2.2.64: the deliverable path of a SET is its ENTRY, and the
    # resolver is the ONE place that knows it. The QC's verdict used
    # the path it was HANDED -- so the live QC reviewed the right files
    # and recorded the wrong one ("app.js" instead of "index.html"),
    # and the brief explicitly forbids misreporting a non-entry file.
    path = _resolve_deliverable_path(
        ctx, sub, str(args.get("deliverable_path")
                     or getattr(sub, "deliverable_path", "") or ""))

    # The kernel checks the file, so the QC never has to read it.
    if path:
        try:
            p = _resolve_workspace_file(ctx.company_id, path,
                                        ctx.current_task_id,
                                        extra_job_ids=_scope_job_ids(ctx),
                                        bus=ctx.bus)
        except Exception:  # noqa: BLE001
            p = None
        if p is None or not p.exists():
            verdict = "fail"
            notes = (notes + " | the deliverable file is missing").strip(" |")
        else:
            try:
                if not p.read_text(encoding="utf-8").strip():
                    verdict = "fail"
                    notes = (notes + " | the deliverable file is empty").strip(" |")
            except Exception:  # noqa: BLE001
                pass

    # v2.2.18: the kernel decides whether this is a NEW verdict or a
    # second opinion on an unchanged deliverable. One choke point, so
    # the qc_verdict tool and the legacy send_message path cannot
    # disagree.
    recorded = await _record_qc_verdict(sub, verdict, notes, path, ctx)

    if recorded.get("refused"):
        # v2.2.279 / v2.2.280. The verdict was refused, and the QC is
        # told what to do instead. The piece keeps its state: nothing was
        # ruled, so nothing stands.
        _note = str(recorded.get("note") or "")
        return {
            "refused": recorded["refused"],
            "recorded": False,
            "verdict": None,
            "notes": _note,
            "subtask_id": sub.id,
            "task_id": sub.parent_id,
            "deliverable_path": path,
            "error": _note,
            "note": _note,
            "message": _note,
        }

    if not recorded.get("recorded"):
        # The verdict already stood and the file has not changed.
        return {
            "verdict": recorded.get("verdict", verdict),
            "notes": recorded.get("notes", notes),
            "subtask_id": sub.id,
            "task_id": sub.parent_id,
            "already_ruled": True,
            "note": ("your verdict on this deliverable already stands and the "
                     "file has not changed. End your turn; do not call any "
                     "more tools."),
        }

    # Tell the CEO. The kernel publishes it so the verdict is not lost
    # if the model forgets to.
    try:
        await ctx.bus.publish(Message.new(
            from_role="QC",
            to_role="CEO",
            kind=MessageKind.RESPONSE,
            body={
                "text": (f"QC verdict on {sub.title}: {verdict}."),
                "verdict": verdict,
                "notes": notes,
                "deliverable_path": path,
                "subtask_id": sub.id,
            },
            task_id=sub.parent_id,
            company_id=ctx.company_id,
        ))
    except Exception:  # noqa: BLE001
        log.exception("qc_verdict could not notify the CEO")

    return {
        "verdict": verdict,
        "notes": notes,
        "subtask_id": sub.id,
        "task_id": sub.parent_id,
        # v2.2.64: the path the verdict was RECORDED against. The QC
        # should be able to see it, so a wrong path is visible to the
        # model that produced it and not only to the kernel.
        "deliverable_path": path,
        "note": ("Verdict recorded and the CEO notified. End your turn -- "
                 "do not call any more tools."),
    }


def _guidance_subject(ctx: Any, task_id: str, to_norm: str,
                      body: Any) -> str:
    """Which piece of work is a guidance message about?

    v2.2.63. The bound is per SUBTASK, so this has to answer that
    question honestly:

    1. the subtask the model NAMED in the message;
    2. otherwise the RECIPIENT's open piece of work -- a message to a
       worker is about the work that worker is doing, even when the
       model does not spell out the id;
    3. otherwise "" -- a shared bucket for the pair. That is
       conservative, and deliberately so: if the kernel cannot tell
       which piece this is about, it must not hand the model an
       unbounded number of allowances.
    """
    if isinstance(body, dict):
        named = body.get("subtask_id")
        if named:
            return str(named)
    try:
        subs = ctx.tasks.all_subtasks(task_id)
    except Exception:
        subs = []
    open_for_to = [
        s for s in subs
        if (getattr(s, "assigned_to", "") or "").lower() == to_norm.lower()
        and s.state not in SubtaskState.terminal()
    ]
    if len(open_for_to) == 1:
        return str(open_for_to[0].id)
    return ""


@tool(
    name="send_message",
    description="Send a message to another agent (or to the user via OWNER).",
    parameters={
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "role name or OWNER or * for broadcast"},
            "kind": {"type": "string", "enum": [k.value for k in MessageKind]},
            "body": {"type": "object"},
            "task_id": {"type": "string"},
        },
        "required": ["to", "kind", "body"],
    },
)
async def _send_message(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    # Validate required args explicitly so a malformed tool call from
    # the model doesn't crash the agent loop with a KeyError.
    to = args.get("to")
    kind = args.get("kind")
    body = args.get("body")
    if not to:
        return {"error": "send_message requires 'to' (role name, OWNER, or * for broadcast)"}
    # v3.7: refuse to operate on abandoned tasks. Once the kernel
    # marks a task abandoned (CEO infinite-loop break), any further
    # fan-out / delegation from the CEO must error out so the
    # model stops trying. This is the user-visible safety net: the
    # dashboard will show 'failed' and the CEO's tool returns a
    # crisp 'task abandoned' message instead of looping silently.
    task_id_for_check = args.get("task_id") or ctx.current_task_id or ""
    if task_id_for_check and ctx.bus.is_task_abandoned(task_id_for_check):
        timeouts = ctx.bus.barrier_timeout_count(task_id_for_check)
        ctx.bus.crutch_counters["task_abandoned_barrier_cap"] += 1
        return {
            "error": (
                f"task {task_id_for_check[:8]} has been ABANDONED by the "
                f"kernel: a downstream agent failed to respond after "
                f"{timeouts} consecutive barrier timeouts. The runtime "
                f"has stopped retrying. Re-submit this brief as a new "
                f"thread — do NOT call send_message, submit_plan, or "
                f"create_subtask for this task."
            ),
            "abandoned": True,
            "task_id": task_id_for_check,
        }
    if not kind:
        return {"error": "send_message requires 'kind' (one of: " + ", ".join(k.value for k in MessageKind) + ")"}
    if body is None:
        return {"error": "send_message requires 'body' (object)"}
    # v2.2.13: resolve the subtask this message is about.
    #
    # The agent knows which subtask it was dispatched for
    # (ctx.current_subtask_id). A model that omits the subtask id --
    # which the live model did -- used to make the message unattributable:
    # the kernel could not mark the subtask as with-QC, and the QC's
    # verdict could not be recorded against it. The kernel knows the
    # answer, so the kernel fills it in.
    resolved_sub_id: str | None = None
    if isinstance(body, dict):
        resolved_sub_id = body.get("subtask_id") or getattr(ctx, "current_subtask_id", None)
        if resolved_sub_id and not body.get("subtask_id"):
            body = dict(body)
            body["subtask_id"] = resolved_sub_id
    # Be forgiving: real models often use "task" / "message" / etc. when
    # the schema says "request". Map common synonyms.
    KIND_ALIASES = {
        "task": "request",
        "message": "request",
        "msg": "request",
        "reply": "response",
        "answer": "response",
        "alert": "broadcast",
    }
    kind_norm = str(kind).lower()
    kind_norm = KIND_ALIASES.get(kind_norm, kind_norm)
    try:
        kind_enum = MessageKind(kind_norm)
    except ValueError:
        return {"error": f"send_message: invalid kind {kind!r}, must be one of: " + ", ".join(k.value for k in MessageKind)}
    # Normalize the recipient: real models use lowercase, but the bus
    # routes by the canonical role name (CEO, Sales, etc.). Map to the
    # canonical case so messages actually reach the agent.
    CANONICAL_ROLES = {
        "OWNER": "OWNER",
        "CEO": "CEO",
        "CFO": "CFO",
        "COO": "COO",
        "DESIGNER": "Designer",
        "COPYWRITER": "Copywriter",
        "QC": "QC",
        "SALES": "Sales",
        "DASHBOARD": "DASHBOARD",
    }
    if to == "*":
        to_norm = "*"
    else:
        to_norm = CANONICAL_ROLES.get(to.upper(), to.title())
    # v2.2.5: stamp the agent's current task when the model omits
    # task_id. A message with task_id=None cannot be matched to a
    # barrier, so the advisor's reply was dropped and the CEO
    # re-asked — which is how one brief produced three verdicts.
    effective_task_id = args.get("task_id") or ctx.current_task_id or None
    # v2.2.6: the CEO is woken for ONE task at a time, so every message
    # it sends in that turn belongs to that task. The CEO's history
    # spans every task it has ever seen, and on a fresh round the model
    # picked a STALE task id out of that history: it fanned out for a
    # retired task while working on a live one. The barrier was opened
    # on the wrong task, so the live task never got a fan-out and sat
    # in "submitted" forever while the advisors answered the wrong
    # brief. Correct it to the task the CEO was actually woken for.
    if (ctx.role == "CEO" and ctx.current_task_id
            and effective_task_id != ctx.current_task_id):
        log.warning(
            "CEO send_message task_id mismatch: model said %s, CEO is working "
            "on %s; using the current task.",
            str(effective_task_id)[:8], str(ctx.current_task_id)[:8],
        )
        ctx.bus.crutch_counters["ceo_task_id_corrected"] = (
            ctx.bus.crutch_counters.get("ceo_task_id_corrected", 0) + 1
        )
        effective_task_id = ctx.current_task_id
    # v2.2.12: the same protection for the other roles, but only when
    # the id the model named is a FINISHED task.
    #
    # Live failure on the six-job run: Sales was woken for the FlowSync
    # job (50d7dde7) but answered with task_id=3a709d48, a task from the
    # previous batch. The reply was recorded against the wrong task, so
    # the barrier for the live task never saw a Sales response and the
    # job stalled.
    #
    # The rule is narrow on purpose: a worker legitimately uses the
    # PARENT task id while its own current task is a subtask, and an
    # agent may reference another task in the message body. Only an id
    # that names an already-finished task is treated as stale.
    elif (ctx.role != "CEO" and ctx.current_task_id
            and effective_task_id
            and effective_task_id != ctx.current_task_id
            and _is_finished_task(ctx.tasks, effective_task_id)):
        log.warning(
            "%s send_message task_id mismatch: model named the finished "
            "task %s while working on %s; using the current task.",
            ctx.role, str(effective_task_id)[:8], str(ctx.current_task_id)[:8],
        )
        ctx.bus.crutch_counters["stale_task_id_corrected"] = (
            ctx.bus.crutch_counters.get("stale_task_id_corrected", 0) + 1
        )
        effective_task_id = ctx.current_task_id
    # v2.2.15: hand the QC the deliverable's text.
    #
    # The QC no longer has read_file -- it looped on it (three identical
    # reads, turn killed, no verdict) -- so the kernel puts the content
    # the QC has to judge straight into the request.
    # v2.2.104: the refusal for a deliverable SET that is not finished.
    # It is built here and returned further down, so the deterministic
    # checks in between still run (they fail the piece and wake the CEO
    # for a revision, v2.2.75).
    incomplete_refusal: dict[str, Any] | None = None
    if (to_norm == "QC" and kind_enum == MessageKind.REQUEST
            and isinstance(body, dict)):
        # v2.2.279. THE HAND-OVER GATE RUNS HERE TOO.
        #
        # The worker may hand the piece over ITSELF -- one
        # ``send_message(to="QC")`` -- instead of letting the kernel hand
        # it over at the end of its turn. That path had no gate, so a
        # revision whose file had never been rewritten went to the
        # reviewer byte for byte, and the reviewer passed it.
        #
        # Live proof -- the Drip Dash job (49fcbc7e), 2026-11-11: the
        # worker was told "this is a REVISION, the file is still the
        # version the QC REJECTED, redo the work" and handed the file
        # over in the same millisecond.
        refusal = await _refuse_rejected_handoff(ctx, body, resolved_sub_id)
        if refusal is not None:
            return refusal
        # v2.2.91: the consistency check runs where the HAND-OFF happens.
        #
        # The kernel's auto hand-off has always checked that a web
        # deliverable hangs together before the reviewer sees it (the
        # Tico Coffee page shipped three files with three different class
        # vocabularies, and the reviewer had to spend a whole cycle
        # finding out). But the worker's OWN ``send_message(to="QC")``
        # did NOT check -- so a worker that handed the file over itself
        # bypassed the rule entirely.
        #
        # Two hand-off paths, two answers to the same question, and the
        # wrong one won. The check now lives in ONE place: the place
        # that decides what the reviewer is told.
        #
        # It is a "not ready" condition, not a failure: the worker is
        # told what is wrong, fixes it, and hands it over again.
        #
        # v2.2.104. ONE decision, TWO refusals.
        #
        # The refusal the worker reads used to be built from the
        # consistency check alone -- and the consistency check, run on
        # a HALF-WRITTEN set, does not say "a file is missing". It says
        # "the page loads 'app.js' with <script> but that file is not
        # part of the deliverable", which describes a DECLARED file as
        # an OUTSIDE file, and then says "write the file again".
        #
        # Live proof: the Verdem Coffee landing page (task dc1c9104).
        # The deliverable was a SET of three files. The worker wrote
        # ``index.html`` and handed the set over, and the kernel told
        # it that ``app.js`` -- a declared file of the set -- "is not
        # part of the deliverable". The worker took "write the file
        # again" literally: it rewrote ``index.html`` four times, never
        # wrote ``app.js``, and the job shipped nothing.
        #
        # So the set is asked FIRST, and the refusal says ONE thing:
        # a set that is missing files is told to write THOSE files; a
        # set that is complete and disagrees is told to fix the
        # disagreement.
        action, items = _current_set_action(ctx)
        # v2.2.104. An incomplete set is NOT refused HERE, yet.
        #
        # Handing over a half-written set FAILS the piece (v2.2.75) and
        # wakes the CEO for a revision -- and that behaviour is not
        # changed by this. So the deterministic checks below still run.
        # What changes is the WORDING the worker reads: it is told which
        # files it still owes, instead of being told that its file "does
        # not hang together".
        if action == "missing":
            try:
                ctx.bus.crutch_counters["deliverable_incomplete_blocked"] = (
                    ctx.bus.crutch_counters.get(
                        "deliverable_incomplete_blocked", 0) + 1)
            except Exception:  # noqa: BLE001
                pass
            log.info("qc hand-off refused: the deliverable set is not "
                     "finished -- %s", "; ".join(items[:4]))
            note = (
                "the deliverable is a SET of files and it is NOT finished, "
                "so it was NOT handed to the reviewer. Still missing: "
                f"{', '.join(items)}. Write these files now (one write_file "
                "call per file), then hand the set over."
            )
            incomplete_refusal = {
                "error": note,
                "refused": "incomplete_set",
                "missing_paths": list(items),
                "note": note,
                "message": note,
            }
            # The worker may end its turn after this refusal, so the
            # NEXT turn gets the same fact in the inbox -- the same ask
            # the write path and the automatic hand-off make, and the
            # same ONE action.
            try:
                _sub = ctx.tasks.get_subtask(
                    getattr(ctx, "current_subtask_id", "") or "")
                if _sub is not None:
                    await ctx.bus.request_incomplete_set(
                        str(getattr(_sub, "parent_id", "") or ""), _sub,
                        list(items), round_id=getattr(ctx, "round_id", None))
            except Exception:  # noqa: BLE001
                log.exception("could not ask %s for the missing files",
                              str(getattr(ctx, "role", "") or "")[:16])
        problems = items if action == "inconsistent" else []
        if problems:
            try:
                ctx.bus.crutch_counters["deliverable_inconsistent"] = (
                    ctx.bus.crutch_counters.get("deliverable_inconsistent", 0) + 1)
            except Exception:  # noqa: BLE001
                pass
            log.info("qc hand-off refused: the deliverable is not "
                     "consistent yet -- %s", "; ".join(problems[:4]))
            note = (
                "the deliverable does NOT hang together yet, so it was NOT "
                "handed to the reviewer. Fix every problem below, write the "
                "file again, and then hand it over:\n"
                + "\n".join("- " + p for p in problems)
            )
            return {
                "error": note,
                "refused": "inconsistent_deliverable",
                "problems": problems,
                "note": note,
                "message": note,
            }
        body = _attach_deliverable_content(body, ctx)
    # v2.2.63: a guidance channel with a BOUND.
    #
    # The live failure: on the Tico Coffee landing page the COO sent the
    # Engineer TWENTY messages about the SAME subtask inside one turn --
    # "CORRECTION TO MY EARLIER INSTRUCTIONS", "PRIORITY CORRECTION",
    # "URGENT -- BUDGET DISCIPLINE", one every six seconds. Each one
    # corrected the previous one (the COO had quoted the subscription
    # price as EUR 21, then EUR 15, then EUR 13). The Engineer was
    # interrupted on every iteration, the job never shipped, and the
    # 40-minute live eval timed out with the job still in
    # "working:delivered".
    #
    # The worker is the one doing the work. An orchestrator briefs it,
    # and after a QC rejection it gives it ONE revision instruction. A
    # stream of corrections is not guidance -- it is the orchestrator
    # talking to itself, and it starves the worker that has to finish.
    #
    # So: at most MAX_WORKER_GUIDANCE messages per (task, sender,
    # recipient, SUBTASK). Past that the kernel refuses, and the refusal
    # names the legal options -- a refusal must never end the
    # conversation with no way forward.
    if (kind_enum == MessageKind.REQUEST
            and ctx.role in ("CEO", "COO")
            and effective_task_id
            and to_norm not in ("QC", "OWNER", "DASHBOARD", "*", ctx.role)):
        subject = _guidance_subject(ctx, effective_task_id, to_norm, body)
        sent = ctx.bus.note_worker_guidance(
            effective_task_id, ctx.role, to_norm, subject)
        if sent > MAX_WORKER_GUIDANCE:
            ctx.bus.crutch_counters["worker_guidance_cap_blocked"] = (
                ctx.bus.crutch_counters.get("worker_guidance_cap_blocked", 0) + 1)
            log.warning(
                "guidance cap reached: %s sent %d messages to %s about "
                "subtask %s; refusing.",
                ctx.role, sent, to_norm, subject[:8] or "(unnamed)",
            )
            return {
                "guidance_capped": True,
                # v2.2.76: a correction is not a failure.
                #
                # This refusal used to be an ERROR, and an error result
                # counts toward the agent's 4-consecutive-errors
                # tripwire. So an orchestrator that kept correcting its
                # worker collected four refusals and the tripwire killed
                # its turn -- and the job stalled.
                #
                # Live proof: the Verdem Coffee job. The CEO told the
                # COO to revise the copy deck, the guidance cap refused
                # (messages 7, 8, 9, 10), and the tripwire fired at
                # 22:20:16. The job never moved again.
                #
                # The refusal names the legal options (it always did) and
                # now ends the turn instead of counting as an error.
                "stop_and_wait": True,
                "waiting_on": to_norm,
                "note": (
                    f"You have already sent {sent - 1} instructions to "
                    f"{to_norm} about this piece of work, and {to_norm} "
                    f"has not reported back yet. Sending another one does "
                    f"not help: it interrupts the work that is already in "
                    f"flight. STOP sending instructions to {to_norm} for "
                    f"it and end your turn -- the kernel will wake you "
                    f"when {to_norm} reports. If the work needs "
                    f"different instructions, replace the subtask "
                    f"(submit_plan with a replacement subtask) instead of "
                    f"correcting the one in flight."
                ),
                # NOT "sent": a refusal must never look like a delivery.
                # The agent loop reads "sent" to decide whether a turn
                # is done, and a refusal that claims it was sent is a
                # lie the loop acts on.
                "guidance_sent_before_cap": sent - 1,
                "role": to_norm,
                "subtask_id": subject,
            }
    msg = Message.new(
        from_role=ctx.role,
        to_role=to_norm,
        kind=kind_enum,
        body=body,
        task_id=effective_task_id,
        company_id=ctx.company_id,
    )

    # v3: CEO fan-out barrier. When the CEO sends a `request`, the
    # kernel opens a barrier for the recipient. If the CEO sends a
    # second request in the same turn to a different recipient, the
    # barrier is widened so it only completes when BOTH reply.
    if ctx.role == "CEO" and kind_enum == MessageKind.REQUEST and to_norm not in ("OWNER", "*", "DASHBOARD"):
        # v2.2.5: fall back to the agent's current task when the model
        # omits task_id. Keying the barrier and the duplicate-responder
        # check on "" (the old behaviour) meant every task shared one
        # barrier, so the second task's fan-out looked like a duplicate
        # of the first task's.
        task_id = effective_task_id or ""
        # v3: phase enforcement. After the CEO has fanned out once and
        # gotten barrier_complete back, the v3 prompt says the CEO
        # MUST send to COO before fanning out again. If the model
        # tries to re-fan to Sales/CFO instead, refuse and tell the
        # model to send to COO.
        ceo_phase = ctx.bus.get_ceo_phase(task_id)
        if ceo_phase == "delegated" and to_norm not in ("COO", "OWNER"):
            # v3.7 (auto-delegate-recovery): instead of returning an
            # error that contributes to the agent.py 4-consecutive-error
            # tripwire, the kernel auto-delegates to COO when planning
            # hasn't started yet, and otherwise returns a non-error
            # status (no `error` key) so the model can keep iterating
            # without crashing the CEO. This unsticks the orchestrator
            # when the CEO re-fans to Sales/CFO instead of COO.
            if (not ctx.bus.is_planning_active(task_id)
                    and not ctx.bus.is_plan_locked(task_id)):
                # Edge case: barrier completed but the previous
                # auto-delegate message didn't make it through (kernel
                # restart, asyncio race). Synthesize a COO delegation
                # here from the task spec so the CEO doesn't loop.
                # NOTE: do NOT import Message/MessageKind inside this
                # block — they would shadow the module-level imports and
                # cause UnboundLocalError for callers earlier in the
                # function (line ~127).
                task = ctx.bus._lookup_task(task_id) if hasattr(ctx.bus, "_lookup_task") else None
                brief, _spec = ctx.bus._extract_brief(task) if task else ("", {})
                delegation = Message.new(
                    from_role="HARNESS",
                    to_role="COO",
                    kind=MessageKind.REQUEST,
                    body={
                        "text": (
                            "Kernel auto-delegation (v3 phase recovery): CEO "
                            "re-fanned to Sales/CFO after barrier_complete. "
                            "The original brief is in the `brief` field. Call "
                            "`submit_plan(task_id, subtasks=[...])` ONCE with the "
                            "full graph of subtasks (assigned_to from your "
                            "ROSTER, mark only shippable subtasks final: true). "
                            "Do NOT call read_file or read_messages. Do NOT "
                            "iterate. submit_plan is the only tool you need."
                        ),
                        "brief": brief,
                        "task_id": task_id,
                        "auto_delegated": True,
                        "reason": "v3_phase_recovery",
                    },
                    task_id=task_id,
                    company_id=ctx.company_id,
                )
                try:
                    loop = __import__("asyncio").get_event_loop()
                    if loop.is_running():
                        __import__("asyncio").ensure_future(ctx.bus.publish(delegation))
                    else:
                        loop.run_until_complete(ctx.bus.publish(delegation))
                except Exception:
                    try:
                        __import__("asyncio").ensure_future(ctx.bus.publish(delegation))
                    except Exception:
                        pass
                ctx.bus.set_ceo_phase(task_id, "free")
                ctx.bus.mark_planning_active(task_id)
                # v2.2.11: the kernel just handed the plan to the COO.
                task_flow.on_coo_delegation(ctx.tasks, task_id, by="kernel")
                ctx.bus.crutch_counters["v3_phase_recovery"] = (
                    ctx.bus.crutch_counters.get("v3_phase_recovery", 0) + 1
                )
            return {
                "already_delegated": True,
                "phase_recovery": True,
                "note": (
                    "planning for this task is already delegated to COO. "
                    "Reply with "
                    "{'action': 'respond', 'message': 'waiting on COO plan'} "
                    "to end your turn — the harness will wake you when "
                    "the plan completes or QC returns a verdict. "
                    f"(You attempted to re-fan to {to_norm}; the v3 workflow "
                    "requires you to wait for COO.)"
                ),
            }
        # v3.6: dedupe planning requests. The kernel's auto-delegate
        # and the CEO's own send_message(COO) can both fire for the
        # same task. The auto-delegate checks `is_planning_active`
        # before firing (see bus.py). The CEO's own send_message(COO)
        # is allowed to fire at any time — the dedupe is at the
        # kernel level, not the CEO level. The CEO can re-delegate
        # if the COO's plan doesn't look right.
        #
        # The only thing we block at the CEO level is: if the plan
        # is already LOCKED (the COO has submitted a plan), the CEO
        # should not delegate again. Otherwise the CEO is free to
        # delegate.
        if to_norm == "COO" and ctx.bus.is_plan_locked(task_id):
            plan = ctx.bus.get_existing_plan(task_id) or []
            # v2.2.152: A LOCKED PLAN ON A DEAD PIECE IS NOT A LOCK.
            #
            # The plan lock exists to stop a DUPLICATE INITIAL plan. It
            # cannot tell a duplicate from a REPLACEMENT, and a piece
            # that FAILED is a corpse: it will never run again, its file
            # is nobody's (v2.2.148), and the job needs a NEW plan.
            #
            # The live proof: the Tico Coffee brew calculator (task
            # cfc2db7b). The QC failed the Copywriter for a real content
            # defect -- the copy contradicted the app it sat next to.
            # The CEO asked the COO for a replacement piece, exactly as
            # the workflow says to, and the kernel answered:
            #
            #     plan already locked for task cfc2db7b: 2 subtasks.
            #     Do NOT delegate to COO again.
            #
            # The job sat in qc_review with a COMPLETE deliverable on
            # disk and no way forward. The revision machinery already
            # exists (v2.2.21, v2.2.24) -- a plan that carries
            # spec.revision_of, or whose output_path matches a failed
            # piece's, IS a revision -- and the CEO could not reach it.
            dead = _plan_has_a_failed_piece(ctx.tasks, task_id, plan)
            if not dead:
                ctx.bus.crutch_counters["planning_dedupe_block"] += 1
                return {
                    "sent": True,
                    "message_id": str(__import__("uuid").uuid4()),
                    "already_planned": True,
                    "subtask_ids": [p.get("subtask_id") for p in plan],
                    "note": (
                        f"plan already locked for task {task_id}: "
                        f"{len(plan)} subtasks. Do NOT delegate to COO again."
                    ),
                }
            ctx.bus.crutch_counters["planning_dedupe_dead_plan"] = (
                ctx.bus.crutch_counters.get("planning_dedupe_dead_plan", 0) + 1
            )
        # v2.2.5: refuse a DUPLICATE request to an advisor that already
        # replied to this task.
        #
        # Live bug: the CEO's fan-out barrier times out (Sales and CFO
        # each take 40-60s). A late reply then matches no open barrier,
        # so the CEO is never told, re-fans out, and collects a SECOND
        # verdict. Task 1cbfccba got YELLOW, then GREEN, then YELLOW
        # again from Sales — three conflicting answers to one brief, and
        # whichever won the race decided the job.
        #
        # The refusal hands back the reply the CEO already has, so this
        # can never deadlock the CEO into waiting for an answer it
        # already received.
        already = ctx.bus.get_task_responders(task_id)
        if to_norm in already:
            ctx.bus.crutch_counters["duplicate_fanout_blocked"] = (
                ctx.bus.crutch_counters.get("duplicate_fanout_blocked", 0) + 1
            )
            prior = already[to_norm] or ""
            return {
                "error": (
                    f"{to_norm} has ALREADY replied to task {task_id[:8]}. "
                    f"Do not ask again — use the reply below and end your turn. "
                    f"If the reply arrived but you did not see it, it is "
                    f"reproduced here verbatim."
                ),
                "already_replied": True,
                "role": to_norm,
                "reply_text": prior[:1500],
                "note": (
                    f"Reply with "
                    f"{{'action': 'respond', 'message': 'using {to_norm}'s "
                    f"reply'}} to end your turn."
                ),
            }
        # v3: limit the CEO to ONE fan-out per turn. If the CEO tries
        # to re-send to a recipient that's already in an open barrier
        # (i.e. the CEO is stuck in a loop re-asking the same role),
        # refuse the call and tell the CEO to end the turn.
        for b in ctx.bus._barriers.values():
            if b.task_id == task_id and not b.completed and not b.timed_out:
                if to_norm in b.expected:
                    # v2.2.76: an open BARRIER is a correction, not a
                    # failure.
                    #
                    # This used to be returned as an ERROR, so a CEO that
                    # re-fanned out collected four "errors" and tripped
                    # the stuck-on-errors tripwire -- which killed its turn
                    # and left the job in "quoting" for ever.
                    #
                    # Live proof: the Verdem Coffee job. The CEO fanned out
                    # to Sales and CFO at 22:08:49, fanned out again at
                    # 22:09:01, and the barrier refused both calls with
                    # "stop sending and end your turn". Four refusals
                    # later the tripwire fired at 22:09:16 and the job
                    # never moved again.
                    #
                    # So the refusal says what to do, ends the turn (the
                    # harness wakes the agent when the replies land) and
                    # does not count as an error.
                    return {
                        "barrier_open": True,
                        "waiting_on": to_norm,
                        # v2.2.76: the ONE marker for "the kernel is
                        # telling you to stop and wait". Every refusal
                        # that says "end your turn" carries it, and the
                        # agent ends the turn on it.
                        "stop_and_wait": True,
                        "note": (
                            f"you already sent to {to_norm} in this turn "
                            f"and the barrier is still open. Stop sending and "
                            f"end your turn — the harness will wake you when "
                            f"all expected replies land. Reply with "
                            f"{{'action': 'respond', 'message': 'waiting on "
                            f"{to_norm}'}}."
                        ),
                    }
                # Not in the barrier yet — widen it
                b.expected.add(to_norm)
                break
        else:
            # No open barrier — open a new one.
            # v2.2.5: the timeout was 60s. Sales and CFO each take 40-60s
            # per reply when several tasks are queued, so a 60s barrier
            # timed out mid-flight and triggered the duplicate-verdict
            # storm. 180s covers a realistic worst case without letting a
            # dead advisor block the job for long.
            ctx.bus.open_barrier(task_id, {to_norm}, timeout_s=180.0)
        # v2.2.11: drive the task phase from the workflow event. Until
        # now nothing moved a task out of "submitted", so every job
        # looked identical on the dashboard AND the submitted-wakeup
        # watchdog kept re-nudging the CEO for jobs that were already
        # mid-flight (which is how a second, duplicate fan-out happened).
        #
        # Asking an advisor for a quote IS the quoting phase; handing
        # the plan to the COO IS the coo-assigned phase.
        if to_norm == "COO":
            task_flow.on_coo_delegation(ctx.tasks, task_id, by=ctx.role)
        else:
            task_flow.on_advisory_request(ctx.tasks, task_id, by=ctx.role)
        # If the CEO is sending to COO, the phase transitions to 'free'
        # (or 'shipping' if the brief said "this is the final wrap").
        if to_norm == "COO":
            ctx.bus.set_ceo_phase(task_id, "free")

    # v3.7: deterministic QC checks. When a worker sends a REQUEST
    # to QC with a deliverable_path, run the kernel-level checks
    # BEFORE the LLM QC sees the file. If a check fails, auto-fail
    # the subtask with the check's own message — no LLM call needed.
    if (to_norm == "QC"
            and kind_enum == MessageKind.REQUEST
            and isinstance(body, dict)):
        # v2.2.13: the kernel already handed this deliverable to QC.
        # A second review of the same file is wasted work and can
        # produce two verdicts that race each other.
        if not body.get("auto_handoff"):
            sub_id = body.get("subtask_id")
            if sub_id:
                from .task import SubtaskState as _SS
                try:
                    sub0 = ctx.tasks.get_subtask(sub_id)
                except Exception:  # noqa: BLE001
                    sub0 = None
                if (sub0 is not None
                        and sub0.state == _SS.IN_QC
                        and getattr(sub0, "deliverable_path", "")):
                    return {
                        "sent": True,
                        "already_with_qc": True,
                        "note": (
                            "this deliverable is already with QC. Do not "
                            "send it again. End your turn."
                        ),
                    }
        sub_id = body.get("subtask_id")
        # v2.2.274. A REQUEST THAT NAMES THE FILE GETS THE FILE.
        #
        # The worker hands the reviewer its own BRIEF -- the piece's
        # spec -- and the spec calls the file "output_path". The kernel
        # looked for "deliverable_path", found nothing, attached no
        # content, and the reviewer was asked to judge a file it cannot
        # read:
        #
        #   "NO deliverable_content in this request: the body carries
        #    only brief/output_path/qc_feedback -- QC cannot read the
        #    disk, so the full byte-exact text of <path> must be pasted
        #    into the re-filed request."
        #
        # Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the
        # manifest failed twice and .env.example failed once for exactly
        # this, and the reviewer's notes said the same omission had
        # already failed the manifest job twice.
        #
        # So the file the request NAMES is the file the reviewer gets,
        # and the piece's own pinned path is the fallback when the
        # request names none. The body is filled IN PLACE: the message
        # that carries it was built before this ran and holds THIS dict.
        _name_the_file_in_a_review_request(ctx, body)
        deliv = body.get("deliverable_path")
        if sub_id and deliv:
            sub = ctx.tasks.get_subtask(sub_id)
            if sub is not None:
                # v2.2.55: the reviewer must see the WHOLE deliverable.
                # v2.2.149: and the SAME deliverable on every path that asks
                # for a review. The auto hand-off packages the job folder
                # and puts the manifest in the body; when the WORKER hands
                # the job over itself, the package is built here so the two
                # paths cannot disagree about what was delivered -- and it
                # is built NOW, so the file list describes the files as
                # they are at the moment of the review.
                parent_of_sub = str(getattr(sub, "parent_id", "")
                                    or ctx.current_task_id or "")
                body = attach_review_input(ctx, body, sub, parent_of_sub)
                # v2.2.26: resolve the reported path BEFORE the checks
                # run, or a misspelt name is reported as "file not
                # found" for a file that is on disk under the right
                # name.
                deliv = _resolve_deliverable_path(ctx, sub, str(deliv))
                from .role_cards import get_card, card_checks
                card = get_card(sub.assigned_to)
                # v2.2.48: the checks are coerced to a mapping here.
                # A card that lists its checks as prose used to crash
                # this call, and the crash is inside the HAND-OFF to
                # the QC: the file was written, the QC was never told,
                # and the job stranded. See role_cards.card_checks.
                checks = card_checks(card)
                # v2.2.50: the brief's contract wins where it disagrees
                # with the card. The card describes the TYPICAL
                # deliverable for a role; the brief states the contract
                # for THIS one. A brief that says "use EXACTLY these
                # headers and nothing else" cannot be satisfied by a
                # card that demands a header the brief forbids.
                checks = brief_contract.checks_for(checks, _brief_sections_for(sub, ctx))
                # v2.2.55: the FILE contract, from the brief or from the
                # spec. "Is every file there" and "does it run" are not
                # questions a paragraph can answer.
                parent_id = (getattr(sub, "parent_id", None)
                             or getattr(sub, "task_id", None)
                             or ctx.current_task_id)
                contract = brief_contract.contract_for(
                    getattr(sub, "spec", None) or {})
                if not contract:
                    parent_spec = getattr(ctx.tasks.get(parent_id), "spec", None)
                    contract = brief_contract.contract_for(parent_spec)
                # v2.2.74: the WHOLE-SET checks belong to the subtask that
                # DELIVERS the set. A plan that splits the job into
                # parts would otherwise fail its first part for missing
                # the files the other parts write.
                delivers_the_set = _delivers_the_whole_set(ctx, sub, parent_id)
                if contract and delivers_the_set:
                    checks = dict(checks or {})
                    checks.update(brief_contract.contract_checks(contract))
                # v2.2.177. THE CONTRACT'S PER-FILE CHECKS APPLY TO EVERY
                # PIECE.
                #
                # The whole-set checks above belong to the piece that
                # delivers the set ("is every file there"), so they are
                # merged only there. The checks that are about ONE file
                # ("this file must not contain the word placeholder")
                # belong to the piece that writes that file -- otherwise a
                # job split into one piece per file never has its own
                # contract enforced.
                file_checks = brief_contract.contract_file_checks(contract)
                if file_checks:
                    checks = dict(checks or {})
                    banned = file_checks.get("no_banned_phrases") or []
                    existing = checks.get("no_banned_phrases")
                    merged: list[str] = []
                    for item in (list(existing) if isinstance(
                            existing, (list, tuple)) else []):
                        if str(item) not in merged:
                            merged.append(str(item))
                    for item in banned:
                        if str(item) not in merged:
                            merged.append(str(item))
                    if merged:
                        checks["no_banned_phrases"] = merged
                if checks:
                    ctx.bus.crutch_counters["deterministic_qc_check"] += 1
                failures = _run_deterministic_checks(
                    deliv, checks,
                    company_id=ctx.company_id,
                    task_id=parent_id,
                    bus=ctx.bus,
                )
                # v2.2.183. THE BANNED-PHRASE RULE APPLIES TO EVERY FILE
                # THE PIECE OWNS.
                #
                # The checks above ran on ONE file -- the one the worker
                # handed over -- so a piece that owns more than one file
                # had only one of them judged, and a banned word in the
                # other one reached the customer with the job's own
                # contract broken.
                #
                # Live proof -- the Neuragreet web-app job (13f6a6c9),
                # deployed 2026-10-27. The Copywriter's piece wrote
                # README.md and handed over SHIP_HYGIENE.md; the QC
                # judged SHIP_HYGIENE.md, the piece PASSED, and the
                # README the customer reads first still said
                # "placeholder", which the job's deliverable_spec bans.
                failures.extend(_banned_phrases_in_owned_files(
                    ctx, parent_id, sub, getattr(sub, "spec", None) or {},
                    checks, str(deliv)))
                # v2.2.384. THE ENDPOINT THE CUSTOMER NAMED IS CALLED.
                #
                # Every other check in this hand-over looks at bytes. This
                # one RUNS the delivered files and asks the question the
                # customer asked -- and the piece that owns the file the
                # customer named with the endpoint is the piece that is
                # told when it does not answer.
                failures.extend(_the_customer_endpoint_failures(
                    ctx, parent_id, sub, str(deliv)))
                # The checks that need the WHOLE deliverable, not one
                # file: every required file present, the page served and
                # fetched, the file contents the brief named.
                if contract and delivers_the_set:
                    folder = _job_folder(ctx, parent_id)
                    manifest = {"files": [{"path": p} for p in
                                          _package_list_files(folder)]}
                    failures.extend(_run_package_checks(
                        ctx.company_id, parent_id, checks, manifest,
                        tasks=ctx.tasks))
                    failures = [f for f in failures if f]
                if failures:
                    ctx.bus.crutch_counters["deterministic_qc_fail"] += 1
                    log.warning(
                        "deterministic QC failed for %s: %s",
                        sub.id[:8], failures,
                    )
                    # Auto-fail the subtask with the check's message
                    sub.transition(
                        __import__("agentkernel.task", fromlist=["SubtaskState"]).SubtaskState.FAILED,
                        by="kernel",
                        note=f"deterministic check failed: {'; '.join(failures)}",
                    )
                    sub.last_verdict = "fail"
                    sub.last_notes = f"deterministic check failed: {'; '.join(failures)}"
                    sub.revision_count = (sub.revision_count or 0) + 1
                    # v2.2.172: THE DETERMINISTIC CHECK IS A QC TOO, SO
                    # IT RECORDS THE CONTENT IT JUDGED.
                    #
                    # The auto-fail below used to write NO hash. The
                    # reader that answers "did the worker redo the
                    # work?" (v2.2.129) compares the file on disk with
                    # the hash the QC recorded -- so with no hash it had
                    # nothing to compare, said "I cannot tell", and
                    # let the hand-over gate hand the REJECTED bytes
                    # back to the QC. The revision never rewrote the
                    # file, the same check failed on the same bytes,
                    # and the piece burned every revision it had.
                    #
                    # Live proof: the Tico Coffee job ``020b839b``. The
                    # Designer's visual spec was auto-failed at 13:20:18
                    # and its ``qc_content_hash`` was EMPTY, while the
                    # piece the MODEL QC passed in the same job carried
                    # one. The revision was dispatched at 13:22:52 and
                    # the rejected file was handed to the QC at
                    # 13:23:07 -- 23972 bytes, mtime still 13:20:18.
                    # The second revision was handed the SAME bytes at
                    # 13:27:37.
                    #
                    # The same function the model's QC uses, with the
                    # same arguments: the writer and the reader cannot
                    # disagree about what "the same content" means.
                    sub.qc_content_hash = _qc_judged_fingerprint(
                        ctx, sub, str(deliv))
                    # v2.2.174: the hash of the file itself, for the same
                    # reason the model's QC writes one: the reader asks
                    # "did the worker redo THIS file?".
                    sub.qc_file_hash = _qc_judged_file_hash(
                        ctx, sub, str(deliv))
                    ctx.tasks.save_subtask(sub)
                    # v2.2.74: a failed subtask owes a revision, HOWEVER it
                    # was failed.
                    #
                    # A QC "fail" verdict emits the qc_fail event so the
                    # CEO asks the COO for a revision. The deterministic
                    # auto-fail did NOT, so a job whose part failed the
                    # machine check sat with a failed subtask and no
                    # revision ever planned -- the job could neither
                    # finish nor fail.
                    #
                    # Live proof: the Rainshadow Coffee job. The
                    # Copywriter's copy deck was auto-failed at 21:32:24
                    # and the job never moved again: the Engineer and
                    # the Integrator stayed blocked on a part that had
                    # already failed.
                    try:
                        await _emit_qc_failed(parent_id, ctx)
                    except Exception:  # noqa: BLE001
                        log.exception(
                            "could not emit the qc_fail event for %s",
                            parent_id[:8])
                    # Don't publish the message to QC — the worker
                    # should retry, not the LLM QC.
                    if incomplete_refusal is not None:
                        # v2.2.104. The set was NOT finished, so the
                        # worker is told WHICH files it still owes. One
                        # action, and it is the same action the incomplete
                        # refusal gives -- "write these files now, then
                        # hand the set over" -- instead of "revise and
                        # resend", which says nothing about which files.
                        return {
                            "sent": True,
                            "message_id": "deterministic_failed",
                            "auto_failed": True,
                            "failures": failures,
                            "refused": "incomplete_set",
                            "missing_paths": list(
                                incomplete_refusal.get("missing_paths") or []),
                            "note": incomplete_refusal["note"],
                            "message": incomplete_refusal["note"],
                        }
                    return {
                        "sent": True,
                        "message_id": "deterministic_failed",
                        "auto_failed": True,
                        "failures": failures,
                        "note": (
                            f"deterministic check failed: {'; '.join(failures)}. "
                            f"Subtask auto-failed. Please revise and resend to QC."
                        ),
                    }

    # v2.2.104. AN INCOMPLETE SET IS REFUSED HERE.
    #
    # The deterministic checks above had their say (and failed the piece
    # if the files really were missing). Now the hand-off itself is
    # refused: the reviewer never sees a half-written set, and the
    # worker is told which files it still owes.
    #
    # This is BEFORE the "handing a deliverable to QC IS the delivered
    # step" block below, because that block moves the subtask to
    # "in_qc" -- and a set that was NOT handed over must not be marked
    # as handed over.
    if incomplete_refusal is not None:
        return incomplete_refusal

    # v3: if this is a QC verdict for a subtask, record the verdict
    # on the subtask and release dependents. The body has
    # `verdict: pass|fail` and `subtask_id`.
    if ctx.role == "QC" and kind_enum == MessageKind.RESPONSE and isinstance(body, dict):
        verdict = body.get("verdict")
        # v2.2.13: fall back to the subtask the QC is reviewing. The QC
        # was woken by the worker's request, whose body carries the
        # subtask id, so the kernel knows which subtask the verdict is
        # about even when the model omits it.
        sub_id = body.get("subtask_id") or resolved_sub_id
        if verdict in ("pass", "fail") and sub_id:
            sub = ctx.tasks.get_subtask(sub_id)
            if sub is not None:
                recorded = await _record_qc_verdict(
                    sub, verdict, str(body.get("notes", "")),
                    str(body.get("deliverable_path") or ""), ctx,
                )
                if recorded.get("refused"):
                    # v2.2.279 / v2.2.280. The verdict was refused, so it
                    # is NOT published: the CEO must never be told that a
                    # piece passed on a rubber stamp.
                    _note = str(recorded.get("note") or "")
                    return {
                        "refused": recorded["refused"],
                        "recorded": False,
                        # NOT "sent": a refusal must never look like a
                        # delivery.
                        "sent": False,
                        "subtask_id": sub.id,
                        "task_id": sub.parent_id,
                        "error": _note,
                        "note": _note,
                        "message": _note,
                    }

    # v2.2.13: handing a deliverable to QC IS the "delivered" step.
    #
    # The worker prompt asks for update_task(subtask, "delivered") AND
    # send_message(to=QC). The model often did only one of them, so the
    # subtask stayed "running" and the task could never ship. The
    # kernel knows which subtask the worker owns, so it records the
    # hand-off itself.
    if (to_norm == "QC" and kind_enum == MessageKind.REQUEST
            and resolved_sub_id and ctx.role != "QC"):
        from .task import SubtaskState as _SS2
        try:
            sub_h = ctx.tasks.get_subtask(resolved_sub_id)
        except Exception:  # noqa: BLE001
            sub_h = None
        if sub_h is not None and sub_h.state in (
                _SS2.RUNNING, _SS2.READY, _SS2.BLOCKED):
            sub_h.transition(_SS2.IN_QC, by=ctx.role,
                             note="deliverable handed to QC")
            # v2.2.26: do not trust the path the model reported. It
            # misspells file names, and a misspelt path points at a
            # file that does not exist -- so the QC is asked to review
            # nothing and the deliverable becomes unreachable.
            resolved_path = _resolve_deliverable_path(
                ctx, sub_h, str(body.get("deliverable_path") or ""))
            if resolved_path:
                sub_h.deliverable_path = resolved_path
            ctx.tasks.save_subtask(sub_h)

    # v2.2.11: a deliverable going to QC is the QC-review phase of the
    # PARENT task. This is what the dashboard shows while QC reads.
    if to_norm == "QC" and kind_enum == MessageKind.REQUEST and effective_task_id:
        task_flow.on_qc_request(ctx.tasks, effective_task_id, by=ctx.role)

    # v2.2.78: the customer's QUESTION is answered here.
    #
    # The Changes area holds questions as well as changes, and a
    # question is answered by the CEO sending a reply to the OWNER.
    # This is the ONE place that decides a message was sent, so the
    # answer is recorded here -- a reply that went out but was never
    # recorded leaves the customer waiting for an answer they already
    # got.
    if to_norm == "OWNER" and kind_enum == MessageKind.RESPONSE \
            and effective_task_id:
        try:
            from . import changes as change_requests
            text = ""
            if isinstance(body, dict):
                text = str(body.get("text") or body.get("message") or "")
            if text:
                change_requests.record_answer(
                    ctx.company_id, effective_task_id, text)
        except Exception:  # noqa: BLE001
            log.exception("could not record the answer to a change request")

    await ctx.bus.publish(msg)
    return {"sent": True, "message_id": msg.id}


@tool(
    name="read_messages",
    description="Read recent messages from the bus log.",
    parameters={
        "type": "object",
        "properties": {
            "since": {"type": "string", "description": "ISO timestamp; optional"},
            "from_role": {"type": "string"},
            "kind": {"type": "string"},
            "limit": {"type": "integer", "default": 50},
        },
    },
)
async def _read_messages(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    msgs = ctx.bus.replay(limit=int(args.get("limit", 50)))
    out: list[dict[str, Any]] = []
    for m in msgs:
        if args.get("from_role") and m.from_role != args["from_role"]:
            continue
        if args.get("kind") and m.kind.value != args["kind"]:
            continue
        out.append({
            "id": m.id,
            "timestamp": m.timestamp,
            "from": m.from_role,
            "to": m.to_role,
            "kind": m.kind.value,
            "body": m.body,
            "task_id": m.task_id,
        })
    return {"messages": out}


async def _hand_the_piece_to_the_reviewer(ctx: Any, sub: Any) -> bool:
    """Put a piece with the reviewer, when the piece says it is delivered.

    v2.2.191. "DELIVERED" MEANS THE REVIEWER HAS IT.

    The worker said "delivered"; the piece moved to in_qc. The reviewer
    was never told, so no verdict came, so the piece sat in in_qc for
    ever -- the ship gate waits for a verdict nobody is going to give,
    and the job can neither ship nor fail.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27: the Programmer wrote the new app.js at 16:14:31 and
    called update_task(status="delivered"); the piece went to in_qc, the
    QC's inbox stayed empty, and the job sat there.

    The hand-over goes through the kernel's own ``send_message``, so the
    deterministic checks run first -- exactly as they do when the worker
    hands the file over itself.
    """
    path = str(getattr(sub, "deliverable_path", "") or "")
    if not path:
        try:
            path = _pinned_output_path(ctx) or ""
        except Exception:  # noqa: BLE001
            path = ""
    if not path:
        return False
    body = {
        "text": "Deliverable ready for review.",
        "deliverable_path": path,
        "subtask_id": str(getattr(sub, "id", "") or ""),
        "role": str(getattr(ctx, "role", "") or ""),
        "is_final": bool(getattr(sub, "final", False)),
        "auto_handoff": True,
    }
    try:
        out = await _send_message.fn(
            {"to": "QC", "kind": "request", "body": body}, ctx)
    except Exception:  # noqa: BLE001
        log.exception("could not publish the review request for %s",
                      str(getattr(sub, "id", ""))[:8])
        return False
    if isinstance(out, dict) and out.get("error"):
        log.warning("the review request for %s was refused: %s",
                    str(getattr(sub, "id", ""))[:8],
                    str(out.get("error"))[:200])
        return False
    try:
        sub.deliverable_path = path
        ctx.tasks.save_subtask(sub)
    except Exception:  # noqa: BLE001
        log.exception("could not record the hand-over of %s",
                      str(getattr(sub, "id", ""))[:8])
    return True


@tool(
    name="update_task",
    description=(
        "Update a task's outcome. Set status to ONE of: "
        + ", ".join(s.value for s in task_flow.MODEL_SETTABLE_STATES)
        + ". The task's PHASE (quoting, quoted, sales_review, "
          "coo_assigned, in_progress, qc_review, customer_sim, "
          "ceo_review) is set by the KERNEL when it observes the "
          "workflow event -- do not set it by hand. To report that a "
          "worker finished its own piece, call update_task with the "
          "SUBTASK id and status \"delivered\"."
    ),
    parameters={
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "status": {
                "type": "string",
                "enum": [s.value for s in task_flow.MODEL_SETTABLE_STATES],
            },
            "note": {"type": "string"},
        },
        "required": ["task_id", "status"],
    },
)
async def _update_task(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    task_id = args.get("task_id")
    status = args.get("status")
    if not task_id:
        return {"error": "update_task requires 'task_id'"}
    if not status:
        return {"error": "update_task requires 'status' (one of: " + ", ".join(s.value for s in TaskState) + ")"}
    note = args.get("note", "")

    # v2.2.6 / v2.2.360. THE CALL CHANGES THE TASK IT NAMES.
    #
    # v2.2.6 corrected the CEO's SHIP step: a ship must mark the job the
    # CEO was woken for, not a stale id picked out of its history --
    # delivering the wrong task is worse than delivering none. That
    # correction was applied to EVERY status, and the consequence was a
    # call that named one job changing another.
    #
    # Live proof -- the owner's own company, 2026-11-30. The CEO asked to
    # park the RETIRED Tico job 5ba89a57 while it was working on the live
    # dashboard job 5804c65b, and the kernel parked the LIVE job:
    #
    #   CEO update_task task_id mismatch: model said 5ba89a57, CEO is
    #   working on 5804c65b; using the current task.
    #
    # The live job's record then carried three notes about the OTHER
    # job's QC defects -- a record that contradicts itself -- and the job
    # went on to fail with no progress.
    #
    # So the correction is kept where it was earned -- a SHIP, where "the
    # task I was woken for" IS what a ship means -- and everywhere else
    # the call changes the task it NAMES. A call that names a task that
    # does not exist is REFUSED, and the refusal names the way out.
    if (ctx.role == "CEO" and ctx.current_task_id
            and task_id != ctx.current_task_id
            and ctx.tasks.get_subtask(task_id) is None):
        if _status_is_a_ship(status):
            log.warning(
                "CEO update_task task_id mismatch: model said %s, CEO is working "
                "on %s; using the current task.",
                str(task_id)[:8], str(ctx.current_task_id)[:8],
            )
            ctx.bus.crutch_counters["ceo_task_id_corrected"] = (
                ctx.bus.crutch_counters.get("ceo_task_id_corrected", 0) + 1
            )
            task_id = ctx.current_task_id
        else:
            # v2.2.360: the outcome lands on the task the call NAMED.
            _named = ctx.tasks.get(task_id)
            if _named is None:
                ctx.bus.crutch_counters["unknown_task_refused"] = (
                    ctx.bus.crutch_counters.get("unknown_task_refused", 0) + 1
                )
                return {
                    "error": (
                        f"there is no task {str(task_id)[:8]}, so its state "
                        f"cannot be changed. You are working on "
                        f"{str(ctx.current_task_id)[:8]}: call "
                        f"update_task(task_id=\"{str(ctx.current_task_id)[:8]}\", "
                        f"status=...) for that job. The kernel will not change "
                        f"a job you did not name."
                    ),
                    "task_id": task_id,
                    "current_task_id": ctx.current_task_id,
                    "refused": "unknown_task_id",
                }
            log.warning(
                "CEO update_task names another task: %s is being changed, not "
                "the current task %s.",
                str(task_id)[:8], str(ctx.current_task_id)[:8],
            )
            ctx.bus.crutch_counters["ceo_task_id_named_another"] = (
                ctx.bus.crutch_counters.get("ceo_task_id_named_another", 0) + 1
            )

    # v3: if task_id matches a subtask id, update the subtask instead.
    # Subtasks have their own state machine (READY/RUNNING/IN_QC/PASSED/FAILED/...).
    sub = ctx.tasks.get_subtask(task_id)
    if sub is not None:
        from .task import SubtaskState
        # v2.2.8: accept "delivered" as a synonym for IN_QC.
        #
        # Every worker prompt says:
        #   "Call update_task(task_id=<subtask_id>, status="delivered")"
        # but SubtaskState has no "delivered" member -- so the call
        # returned an error and the subtask stayed in "running" forever.
        # That is not cosmetic: the auto-deliver watchdog treats a
        # non-FAILED, non-READY, non-BLOCKED subtask with its file on
        # disk as done, so the task shipped BEFORE QC ever reviewed the
        # deliverable. "delivered" means exactly IN_QC: the worker is
        # finished and the file is with QC.
        _SUBTASK_ALIASES = {
            "delivered": SubtaskState.IN_QC,
            "done": SubtaskState.IN_QC,
            "complete": SubtaskState.IN_QC,
            "completed": SubtaskState.IN_QC,
        }
        _raw = str(status).strip().lower()
        if _raw in _SUBTASK_ALIASES:
            new_state = _SUBTASK_ALIASES[_raw]
        else:
            try:
                new_state = SubtaskState(status)
            except ValueError:
                return {"error": f"update_task(subtask): invalid status {status!r}, must be one of: " + ", ".join(s.value for s in SubtaskState)}
        # v2.2.23: a terminal subtask is final. The QC can rule before
        # the worker makes its "delivered" call, and a late call must
        # not drag the subtask back to in_qc. See Subtask.transition.
        if sub.state in SubtaskState.terminal() and new_state != sub.state:
            ctx.bus.crutch_counters["terminal_subtask_backward_blocked"] = (
                ctx.bus.crutch_counters.get("terminal_subtask_backward_blocked", 0) + 1
            )
            return {
                "subtask_id": sub.id,
                "state": sub.state.value,
                "ignored": True,
                "note": (f"this subtask is already {sub.state.value}; the state "
                         "was not changed. Your file is already with QC."),
            }
        # v2.2.58: the explicit hand-off waits for the whole SET too.
        #
        # "delivered" means IN_QC: the worker is finished and the file is
        # with QC. When the deliverable is a SET of files, the worker is
        # not finished until the SET is on disk. The kernel's own
        # automatic hand-off already refuses an incomplete set; this is
        # the same rule on the route the worker takes by itself.
        #
        # The refusal names what is left, because a refusal that only
        # says "no" costs the worker another turn to learn nothing.
        if new_state == SubtaskState.IN_QC:
            _spec = getattr(sub, "spec", None) or {}
            if isinstance(_spec, dict):
                _parent = str(getattr(sub, "parent_id", "") or "")
                _missing = [str(m) for m in
                            (_piece_declared_set(ctx, _parent, sub)
                             .get("missing") or [])]
                if _missing:
                    ctx.bus.crutch_counters["deliverable_incomplete_blocked"] = (
                        ctx.bus.crutch_counters.get(
                            "deliverable_incomplete_blocked", 0) + 1
                    )
                    # v2.2.59: ask the worker for the missing files, so
                    # the refusal is not the end of the conversation.
                    try:
                        await ctx.bus.request_incomplete_set(
                            str(getattr(sub, "parent_id", "") or ""), sub,
                            _missing, round_id=getattr(ctx, "round_id", None))
                    except Exception:  # noqa: BLE001
                        log.exception("could not ask for the missing files of %s",
                                      str(getattr(sub, "id", ""))[:8])
                    return {
                        "error": (
                            "this deliverable is a SET of files and it is not "
                            f"finished: still missing {', '.join(_missing)}. "
                            "Write every missing file first (one write_file "
                            "call per file), then hand it over."
                        ),
                        "subtask_id": sub.id,
                        "missing_files": _missing,
                        "refused": "deliverable_incomplete",
                    }
        # v2.2.191. "DELIVERED" MEANS THE REVIEWER HAS IT.
        #
        # The worker said "delivered" and the piece moved to in_qc, but
        # the reviewer was never told -- so the piece sat in in_qc for
        # ever: the ship gate waits for a verdict nobody is going to
        # give, and the job can neither ship nor fail.
        #
        # Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
        # 2026-10-27: the Programmer wrote the new app.js at 16:14:31
        # and called update_task(status="delivered"); the piece went to
        # in_qc, the QC's inbox stayed empty, and the job sat there.
        #
        # A piece that was REALLY handed over has its deliverable_path
        # recorded, because the kernel sets it when the hand-over is
        # made. A piece in in_qc with no deliverable_path was never
        # handed over.
        _was_in_qc = str(getattr(
            getattr(sub, "state", None), "value", "")) == "in_qc"
        sub.transition(new_state, by=ctx.role, note=note)
        if (new_state == SubtaskState.IN_QC and not _was_in_qc
                and not str(getattr(sub, "deliverable_path", "") or "")):
            try:
                await _hand_the_piece_to_the_reviewer(ctx, sub)
            except Exception:  # noqa: BLE001
                log.exception("could not put %s with the reviewer",
                              str(getattr(sub, "id", ""))[:8])
        # v2.2.82: the reason a piece failed must live in ONE place.
        #
        # ``last_notes`` is where the QC's verdict and the deterministic
        # check record WHY a piece failed. A failure by any other route
        # -- the COO, the model-time budget -- left it empty, and the
        # stall recovery could not find the piece to replace. The job
        # hung with a failed piece and nobody owing a revision.
        #
        # The note the caller gave IS the reason. Record it.
        if new_state == SubtaskState.FAILED and note:
            if not str(getattr(sub, "last_notes", "") or "").strip():
                sub.last_notes = str(note)[:4000]
        ctx.tasks.save_subtask(sub)
        # If a subtask just became PASSED, release dependents that were BLOCKED.
        if new_state == SubtaskState.PASSED:
            await _release_dependents(sub, ctx)
        return {"subtask_id": sub.id, "state": sub.state.value}

    t: Task | None = ctx.tasks.get(task_id)
    if t is None:
        return {"error": f"task {task_id} not found"}
    try:
        new_state = TaskState(status)
    except ValueError:
        return {"error": f"update_task: invalid status {status!r}, must be one of: " + ", ".join(s.value for s in TaskState)}
    old = t.state
    # v2.2.357. A COMPANY THAT NEVER DECLINES. The policy is enforced
    # HERE, at the one tool that can end a job by refusing it -- and not
    # only in the prompt. A prompt can be ignored; this cannot.
    if new_state == TaskState.DECLINED:
        try:
            _never = bool(ctx.bus.company_never_declines(task_id))
        except AttributeError:
            _never = False
        if _never:
            try:
                ctx.bus.count_crutch("decline_refused", task_id)
            except Exception:  # noqa: BLE001
                pass
            return {
                "error": (
                    f"task {task_id[:8]} cannot be declined: this company's "
                    "standing policy is to accept every brief, so a job is "
                    "never refused. If the work looks risky, carry the risk "
                    "forward and plan it. If it really cannot be built, the "
                    "job FAILS -- it is not refused. Do NOT call update_task "
                    "again to decline it."
                ),
                "task_id": task_id,
                "state": old.value,
                "refused": "never_decline",
            }
    # v2.2.41: the PHASE is the kernel's.
    #
    # The tool no longer offers a phase as a legal status, but a model
    # can still name one -- it read a phase somewhere else, or it
    # invented it. The live run showed what that costs: the CEO slid
    # a qc_review task back to in_progress 46 times and an
    # in_progress task back to coo_assigned 36 times, and Sales tried
    # to set "quoted" on jobs that were already delivered or retired.
    # All 139 were refused transitions, and every one of them cost a
    # model turn to learn nothing.
    #
    # So the refusal names the way out: what the model MAY set, and
    # where the task actually is. A refusal that names the options
    # ends the loop; a refusal that only says "no" starts another
    # turn.
    if task_flow.is_phase(new_state):
        ctx.bus.count_crutch("phase_write_refused", task_id)
        options = ", ".join(s.value for s in task_flow.MODEL_SETTABLE_STATES)
        forwards = task_flow.forward_options(old)
        return {
            "error": (
                f"task {task_id[:8]} is {old.value}, and you cannot set a "
                f"phase. The kernel owns the phase ladder -- it advances a "
                f"task when it observes the work happen. You may set the "
                f"outcome only: {options}."
                + (f" The task can still move forward to: "
                   f"{', '.join(forwards)}." if forwards else "")
                + " Do NOT call update_task again to move the phase; "
                  "keep working and end your turn."
            ),
            "task_id": task_id,
            "state": old.value,
            "refused": "phase_write",
        }
    # v2.2.390. NO HUMAN DECIDES. THE CEO MAY NOT PARK A JOB FOR ONE.
    #
    # The tool no longer OFFERS this state -- it is out of
    # ``MODEL_SETTABLE_STATES`` -- but a model can still name one, the
    # way it can still name a phase. And before v2.2.390 it did: the
    # CEO parked both of the operator's own Northwind Labs rounds in
    # ``awaiting_user_approval``, and both sat there until a person
    # carried them on by hand. That is a human in the loop, and the
    # loop is empty.
    #
    # So the refusal names the way out, the way the phase refusal does:
    # a refusal that names the options ends the turn; a refusal that
    # only says "no" costs another one.
    if new_state == TaskState.AWAITING_USER_APPROVAL:
        ctx.bus.count_crutch("parked_for_a_human", task_id)
        options = ", ".join(s.value for s in task_flow.MODEL_SETTABLE_STATES)
        forwards = task_flow.forward_options(old)
        return {
            "error": (
                f"task {task_id[:8]} may not be parked for a person. You are "
                f"the decider: nobody waits for a human here, and nothing "
                f"stops the completion of the work. Decide it yourself -- the "
                f"outcome you may set is: {options}."
                + (f" The task can still move forward to: "
                   f"{', '.join(forwards)}." if forwards else "")
                + " If you need more time, keep working: do NOT park the "
                  "job, and do NOT call update_task again to park it."
            ),
            "task_id": task_id,
            "state": old.value,
            "refused": "parked_for_a_human",
        }
    # v2.2.13: a task may only be delivered once QC has ruled on it.
    #
    # Live failure: the worker never received its subtask id (the
    # assignment was truncated), so it called update_task on the PARENT
    # task with status="delivered". The job was marked delivered while
    # the subtask was still "running" and QC had never seen the file.
    # The auto-deliver watchdog already refuses to ship without a QC
    # pass; the same rule now applies to the model's own call.
    if new_state == TaskState.DELIVERED:
        ok, why = _delivery_is_allowed(ctx.tasks, task_id)
        if not ok:
            ctx.bus.crutch_counters["premature_delivery_blocked"] = (
                ctx.bus.crutch_counters.get("premature_delivery_blocked", 0) + 1
            )
            return {
                "error": (
                    f"task {task_id[:8]} cannot be delivered yet: {why}. "
                    "QC must rule on the deliverable first. If you are a "
                    "worker, update YOUR SUBTASK (not the parent task) with "
                    "status=\"delivered\" and report the file to QC."
                ),
                "task_id": task_id,
                "state": old.value,
            }
        # v2.2.75: QC passing every final subtask is not enough -- the
        # FILES the brief declared must be on disk.
        #
        # The QC ruled on the pieces it was given. If the plan delivered
        # a part, the job can pass QC and still not contain the landing
        # page the customer asked for.
        #
        # Live proof: the Rainshadow Coffee job was delivered at 21:59:06
        # with copy-deck.md as the whole deliverable. The brief declared
        # index.html + styles.css + app.js.
        try:
            task_obj = ctx.tasks.get(task_id)
            spec = getattr(task_obj, "spec", None) or {}
        except Exception:  # noqa: BLE001
            spec = {}
        contract_missing = missing_deliverable_files(
            ctx.company_id, task_id, spec)
        if contract_missing:
            ctx.bus.crutch_counters["premature_delivery_blocked"] = (
                ctx.bus.crutch_counters.get("premature_delivery_blocked", 0) + 1
            )
            return {
                "error": (
                    f"task {task_id[:8]} cannot be delivered yet: the "
                    f"deliverable is missing the file(s) the brief "
                    f"declared: {', '.join(contract_missing)}. Write every "
                    f"declared file before handing the job over."
                ),
                "task_id": task_id,
                "state": old.value,
            }
        # v2.2.35: the per-job QUALITY BUDGET.
        #
        # Every kernel intervention is a place where the model did not do
        # the thing the kernel had to do for it. A job that needed a lot
        # of them is a job a human should look at before it ships.
        #
        # The gate ESCALATES, it does not abandon: the job stays where it
        # is, the owner is told exactly what happened, and the operator
        # can release it explicitly.
        #
        # v2.2.54: the budget counts DELIVERABLE-RISK events -- the ones
        # where the kernel could not put the job right on its own -- not
        # every intervention. The old measure (intervention count) did not
        # predict the deliverable: it parked jobs that scored 1.000 and
        # missed the one that scored 0.800.
        #
        # The breach is escalated ONCE per job. The CEO retries, and every
        # retry used to count, ping the owner and inflate the very number
        # the gate reads -- 284 counts and 284 owner pings for one parked
        # job. The delivery is still refused every time; it is just no
        # longer counted and repeated at the owner.
        over, detail = ctx.bus.crutch_budget_exceeded(task_id)
        if over:
            first = ctx.bus.escalate_quality_budget(task_id)
            if first:
                ctx.bus.count_crutch("crutch_budget_exceeded", task_id)
                ctx.bus.count_crutch("delivery_blocked_by_budget", task_id)
                await _ping_owner_about_quality_budget(ctx, task_id, detail)
            return {
                "error": (
                    f"task {task_id[:8]} is over its quality budget: {detail}. "
                    "The kernel could not put this deliverable right on its "
                    "own, so it will NOT ship unattended. It has been "
                    "reported to the owner, who can release it. End your turn."
                ),
                "task_id": task_id,
                "state": old.value,
                "blocked_by": "quality_budget",
            }
    # v2.2.12: the phase ladder is forward-only. The kernel drives the
    # phase (see agentkernel.task_flow), but a model can also call
    # update_task with a phase name and slide the task backwards. Live
    # run: the CEO called update_task(status="quoted") while the task
    # was already "in_progress", and the dashboard went back to quoting
    # while the worker was still writing the file.
    if task_flow.is_backward(old, new_state):
        t.history.append({
            "at": time.time(),
            "from": old.value,
            "to": new_state.value,
            "by": ctx.role,
            "note": (f"REJECTED: {new_state.value} is behind {old.value}; "
                     "the lifecycle only moves forward"),
        })
        ctx.tasks.save(t)
        ctx.bus.crutch_counters["backward_phase_blocked"] = (
            ctx.bus.crutch_counters.get("backward_phase_blocked", 0) + 1
        )
        forwards = task_flow.forward_options(old)
        options = ", ".join(s.value for s in task_flow.MODEL_SETTABLE_STATES)
        return {
            "error": (
                f"task {task_id[:8]} is already {old.value}; it does not go "
                f"back to {new_state.value}. The lifecycle only moves "
                "forward. Do not set a phase by hand -- the kernel sets it. "
                + (f"It can still move forward to: {', '.join(forwards)}. "
                   if forwards else "")
                + f" You may set the outcome only: {options}."
            ),
            "task_id": task_id,
            "state": old.value,
        }
    if not t.transition(new_state, by=ctx.role, note=note):
        # v2.2.8: the task is already terminal (delivered / declined /
        # retired / failed) and does not move back. Tell the model
        # plainly so it does not keep trying.
        return {
            "error": (
                f"task {task_id[:8]} is already {old.value}; it will not move "
                f"back to {new_state.value}. Delivery is final."
            ),
            "task_id": task_id,
            "state": old.value,
        }
    if note:
        t.add_note(ctx.role, note)
    ctx.tasks.save(t)
    # v2.2.71: the package is rebuilt when the job SHIPS.
    #
    # The package was built at hand-off, and a worker may have written a
    # better draft since then. The archive the customer downloads has to
    # describe the files that are actually in the job folder at the
    # moment the job ships -- not the ones that were there when the QC
    # was called.
    if new_state == TaskState.DELIVERED:
        # v2.2.133: CHECKPOINT THE MOMENT THE JOB SHIPS.
        #
        # "Shipped" is the state a customer would want back. The
        # checkpoint is taken BEFORE the package is rebuilt, so it holds
        # the job exactly as it was the instant it went out.
        try:
            from .rewind import take_checkpoint
            take_checkpoint(ctx.tasks, task_id, label="shipped",
                            reason="the job was delivered",
                            company_id=ctx.company_id)
        except Exception:  # noqa: BLE001
            log.exception("could not checkpoint the shipped job %s",
                          str(task_id)[:8])
        _ship_package(ctx, task_id)
    # broadcast (dashboard-only, not all agents — task state changes are
    # coordination-relevant, not inbox-flood)
    await ctx.bus.publish(Message.new(
        from_role=ctx.role,
        to_role="DASHBOARD",
        kind=MessageKind.TASK_EVENT,
        body={"task_id": t.id, "from": old.value, "to": new_state.value, "by": ctx.role, "note": note},
        task_id=t.id,
        company_id=ctx.company_id,
    ))
    # v2.2.390. THERE IS NO PATH FROM HERE TO A PARKED JOB.
    #
    # v2.2.41 made parking a first-class outcome: the task moved to
    # ``awaiting_user_approval``, the owner was told what to decide, and
    # the dashboard offered the release button -- the last mile of every
    # escalated job was a person.
    #
    # v2.2.244 put the decision in the CEO, a bot. v2.2.390 removed the
    # parking itself: the CEO may not set the state -- the refusal
    # above names the four outcomes it MAY set -- so this branch is
    # unreachable. Dead code that asks a human to decide is exactly the
    # thing this release is removing.
    #
    # A job that IS in that state (an old record, or the operator's own
    # manual write) is judged like any other job: the auto-deliver
    # watchdog ships it if its deliverable is ready (see ``bus.py``).
    # Nothing waits for a person.
    return {"task_id": t.id, "state": new_state.value}


def _subtask_state_name(sub: Any) -> str:
    """The state of a piece, as a plain string."""
    raw = getattr(sub, "state", None)
    return str(getattr(raw, "value", raw) or "")


def _plan_has_a_failed_piece(tasks: Any, task_id: str,
                             plan: list[dict[str, Any]] | None) -> bool:
    """True when the CURRENT plan holds a piece that FAILED.

    v2.2.152. The plan lock stops a duplicate plan. It must not stop a
    REPLACEMENT: a plan that holds a failed piece is a plan that cannot
    complete, so the job needs a new one.

    Only the pieces the CURRENT plan names count. After a revision the
    failed piece is SUPERSEDED and drops out of the plan (see
    ``plan_reconcile.reconcile``), so the lock binds again -- which is
    the point.
    """
    ids = set()
    for item in plan or []:
        if isinstance(item, dict):
            sid = item.get("subtask_id")
            if sid:
                ids.add(str(sid))
    if not ids:
        return False
    try:
        pieces = tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        return False
    for s in pieces:
        if str(getattr(s, "id", "")) in ids and _subtask_state_name(s) == "failed":
            return True
    return False


#: v2.2.152: how many times ONE file may be handed to a new piece in
#: one job. The recovery from a failed piece is a loop -- a piece
#: fails, the job replaces it, the replacement fails, the job replaces
#: it again -- and every loop needs a cap. The cap is on the FILE,
#: because the file is what is being re-made.
MAX_REPLACEMENTS_PER_FILE = 3


def _replacements_of_this_file(tasks: Any, parent_id: str, role: str,
                               output_path: str) -> int:
    """How many times this file has already been handed to a new piece."""
    if not output_path:
        return 0
    n = 0
    try:
        for s in tasks.all_subtasks(parent_id=parent_id):
            if str(getattr(s, "assigned_to", "")).lower() != role.lower():
                continue
            spec = getattr(s, "spec", None) or {}
            if not isinstance(spec, dict):
                continue
            if str(spec.get("output_path") or "") != output_path:
                continue
            if _subtask_state_name(s) in ("failed", "superseded"):
                n += 1
    except Exception:  # noqa: BLE001
        return 0
    return n


@tool(
    name="create_subtask",
    description="Create a subtask under a parent task, assign to another agent.",
    parameters={
        "type": "object",
        "properties": {
            "parent_id": {"type": "string"},
            "assigned_to": {"type": "string"},
            "title": {"type": "string"},
            "spec": {"type": "object"},
        },
        "required": ["parent_id", "assigned_to", "title", "spec"],
    },
)
async def _create_subtask(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    title = args.get("title")
    spec = args.get("spec")
    parent_id = args.get("parent_id")
    assigned_to = args.get("assigned_to")
    if not title:
        return {"error": "create_subtask requires 'title'"}
    if spec is None:
        return {"error": "create_subtask requires 'spec' (object)"}
    if not parent_id:
        return {"error": "create_subtask requires 'parent_id'"}
    if not assigned_to:

        return {"error": "create_subtask requires 'assigned_to' (role name)"}
    # v2.2.46: refuse an assignment to a role that has no agent. The
    # message would be dropped by the bus, and the subtask would rot
    # until the stall watchdog failed the job. The refusal names the
    # roles that exist so the model can fix it in this turn.
    refusal = _assignment_refusal(ctx, str(assigned_to))
    if refusal is not None:
        return refusal
    # v2.2.286. ONLY A ROLE THAT CAN WRITE OWNS A PIECE.
    #
    # A piece that OWNS A FILE must be owned by a role that can write
    # that file. A role with no ``write_file`` can never produce the
    # file, so the piece can only fail -- and a revision that cannot
    # change the file is refused by the hand-over gate, re-planned by
    # the COO, and refused again: the job goes round for ever.
    #
    # Live proof -- the LumiGreet job (8d350c8a): eight pieces were
    # assigned to QC, the REVIEWER, which has no ``write_file``.
    #
    # A piece that owns NO file is not gated: the reviewer ruling on
    # work is a real job, and it has no file to write.
    #
    # The refusal names the roles that CAN write, so it is a
    # CORRECTION the COO can act on in this turn (v2.2.153).
    write_refusal = _write_capability_refusal(
        str(assigned_to), spec, str(args.get("deliverable_path") or ""))
    if write_refusal is not None:
        return write_refusal
    # v3.8: reject subtask-as-parent. If parent_id matches a known
    # subtask but NOT a known task, the model is creating nested
    # subtasks (an infinite recursion bug we hit on the Ledgerline
    # live run). Force the model back to the top-level task_id.
    if (ctx.tasks.get(parent_id) is None
            and ctx.tasks.get_subtask(parent_id) is not None):
        # Find the top-level task for this subtask chain
        cur = ctx.tasks.get_subtask(parent_id)
        top_task_id = cur.parent_id if cur else None
        # Walk up in case of deep nesting
        while top_task_id and ctx.tasks.get(top_task_id) is None:
            parent_sub = ctx.tasks.get_subtask(top_task_id)
            top_task_id = parent_sub.parent_id if parent_sub else None
        if top_task_id is None:
            top_task_id = cur.parent_id if cur else None
        ctx.bus.crutch_counters["parent_id_normalized"] += 1
        log.warning(
            "create_subtask: parent_id=%s is a subtask, not a task. "
            "Coercing to top-level task_id=%s. (This is a kernel "
            "fix-up; the model's prompt is not carrying its share.)",
            parent_id, top_task_id,
        )
        parent_id = top_task_id or parent_id
    depends_on = args.get("depends_on") or []
    final = bool(args.get("final", False))
    supersedes = args.get("supersedes")

    # v3.6: idempotency. If a subtask with the same (parent, role,
    # normalized title) already exists, return its id with
    # already_exists=True instead of creating a duplicate. Also dedupe
    # on high keyword overlap (>=70% shared words) to catch the
    # "model rewrote the same plan with slight wording changes"
    # failure mode.
    norm_title = (title or "").strip().lower()
    new_words = set(w for w in norm_title.split() if len(w) > 2)
    for existing in ctx.tasks.all_subtasks(parent_id=parent_id):
        if existing.assigned_to.lower() != assigned_to.lower():
            continue
        # v2.2.152: A FAILED PIECE IS A CORPSE, AND A GUARD AGAINST
        # DUPLICATES MUST NOT FIRE AGAINST ONE.
        #
        # The guard stops the COO from creating the same piece twice. It
        # cannot tell a duplicate from a REPLACEMENT -- and a piece that
        # FAILED (or was SUPERSEDED) owns nothing (v2.2.148), will never
        # run again, and leaves its file behind for somebody else to
        # write.
        #
        # The live proof: the Salt Creek teaser package (task
        # f0da31e1). The COO tried to replace the piece that owned the
        # cut sheet, and the kernel answered "already_exists" -- the
        # title of the replacement overlapped the corpse's title by 50%
        # -- and the turn ended. The job sat in qc_review with one file
        # of two.
        if _subtask_state_name(existing) in ("failed", "superseded"):
            continue
        ex_norm = (existing.title or "").strip().lower()
        # Exact match (case-insensitive, stripped)
        if ex_norm == norm_title:
            return {
                "subtask_id": existing.id,
                "state": existing.state.value,
                "already_exists": True,
                "note": (
                    f"subtask with same (parent={parent_id}, role={assigned_to}, "
                    f"title='{title}') already exists; returning existing id."
                ),
            }
        # Keyword overlap: if >=70% of the words in either title are
        # shared, treat as duplicate.
        ex_words = set(w for w in ex_norm.split() if len(w) > 2)
        if not new_words or not ex_words:
            continue
        overlap = len(new_words & ex_words)
        ratio = overlap / max(len(new_words), len(ex_words))
        if ratio >= 0.3:
            return {
                "subtask_id": existing.id,
                "state": existing.state.value,
                "already_exists": True,
                "note": (
                    f"subtask with similar title (overlap={ratio:.0%}) "
                    f"already exists: existing='{existing.title}', "
                    f"new='{title}'. Returning existing id."
                ),
            }

    # v3: create a Subtask in the task table. If it has no deps
    # (or all deps are passed), mark it READY and dispatch the
    # assigned worker immediately by publishing a REQUEST to the role.
    from .task import Subtask, SubtaskState
    # v2.2.9: pin the task's declared deliverable file name onto the
    # final subtask so the promised file name is the one produced.
    # v2.2.352. THE REPLACEMENT INHERITS THE FILE BEFORE THE PIN.
    #
    # The pin moves a final piece onto the job's declared file, and a
    # REVISION owns the file of the piece it revises. The inheritance
    # only fills an EMPTY path, so when the pin ran first it wrote the
    # ENTRY onto the revision and the revision inherited nothing.
    spec = _pin_deliverable_filename(
        _inherit_the_replaced_piece_path(ctx, parent_id, spec),
        ctx.tasks.get(parent_id), parent_id, final)
    # v2.2.152: THE REPLACEMENT LOOP IS CAPPED, ON THE FILE.
    #
    # Recovering from a failed piece is a LOOP: a piece fails, the job
    # replaces it, the replacement fails, the job replaces it again. The
    # cap is on the FILE, because the file is what is being re-made,
    # and a loop with no cap spends the customer's money and fixes
    # nothing.
    # v2.2.153: the ONE reader. The cap is on the FILE, so it has to know
    # the file -- and the plan may have put the path in
    # spec.requirements.output_path.
    pinned_output = piece_output_path(spec) if isinstance(spec, dict) else ""
    if pinned_output:
        done = _replacements_of_this_file(ctx.tasks, parent_id,
                                           assigned_to, pinned_output)
        # ``done`` counts the pieces that owned this file and are now
        # corpses, and the FIRST one was not a replacement -- it was the
        # piece that owned the file to begin with.
        replacements = max(0, done - 1)
        if replacements >= MAX_REPLACEMENTS_PER_FILE:
            return {
                "error": (
                    f"{pinned_output} has already been handed to "
                    f"{replacements} replacement pieces in this job, which "
                    f"is the cap ({MAX_REPLACEMENTS_PER_FILE}). Do not "
                    f"create another. End your turn and let the job fail "
                    f"with the reason on it -- a replacement loop spends "
                    f"the customer's money and fixes nothing."
                ),
                "replacements": replacements,
            }
    sub = Subtask.new(
        parent_id=parent_id,
        assigned_to=assigned_to,
        title=title,
        spec=spec,
        final=final,
        depends_on=depends_on,
        supersedes=supersedes,
    )
    # Validate deps exist (if named). v3.8.1: auto-resolve file-path /
    # title-string deps to a sibling subtask id, same as _submit_plan.
    #
    # v2.2.56: the resolution is the SAME one the plan uses, so a
    # dependency named the way a human writes it ("design-system" for
    # the file "design-system.md" or the title "Design system") resolves
    # here too. And an unresolvable dependency no longer FAILS the
    # subtask: a failed subtask strands the job, because the pieces
    # that depend on it never start and nothing wakes the job again.
    if depends_on:
        all_subs = {s.id: s for s in ctx.tasks.all_subtasks(parent_id=parent_id)}
        all_subs[sub.id] = sub  # include self for the just-created one
        candidates = [
            (s.id, s.title or "", piece_spec(s).get("output_path", "") or "")
            for s in all_subs.values() if s.id != sub.id
        ]
        resolved_deps = []
        for dep_id in depends_on:
            if dep_id in all_subs:
                resolved_deps.append(dep_id)
                continue
            resolved = _resolve_dependency(dep_id, candidates)
            if resolved is None:
                return {
                    "error": (
                        f"the dependency {str(dep_id)!r} does not match any "
                        f"sibling subtask of this job, so NOTHING was "
                        f"created. Call a dependency by the sibling's output "
                        f"file name without its extension, or by its exact "
                        f"title. The names you can use are: "
                        f"{_dependency_names(candidates)}."
                    ),
                    "unresolvable_dependency": str(dep_id),
                    "dependency_names": _dependency_names(candidates),
                }
            log.warning(
                "create_subtask: resolved dep '%s' to subtask %s "
                "(file/title match)", dep_id, resolved[:8],
            )
            resolved_deps.append(resolved)
        depends_on = resolved_deps
        sub.depends_on = resolved_deps
        # recompute is_ready with the new subtask in the map
        if sub.is_ready(all_subs):
            sub.transition(SubtaskState.READY, by="harness", note="no deps")
            ctx.tasks.save_subtask(sub)
        else:
            ctx.tasks.save_subtask(sub)
            return {"subtask_id": sub.id, "state": sub.state.value}
    else:
        sub.transition(SubtaskState.READY, by="harness", note="no deps")
        ctx.tasks.save_subtask(sub)

    # Dispatch the worker (in a real harness this would go through a
    # pool; for now we publish to the role's queue).
    await ctx.bus.publish(Message.new(
        from_role=ctx.role,
        to_role=assigned_to,
        kind=MessageKind.REQUEST,
        body={
            "title": sub.title,
            "spec": sub.spec,
            "subtask_id": sub.id,
            "task_id": parent_id,
        },
        task_id=parent_id,
        company_id=ctx.company_id,
    ))
    sub.transition(SubtaskState.RUNNING, by="harness", note="dispatched")
    ctx.tasks.save_subtask(sub)
    return {"subtask_id": sub.id, "state": sub.state.value}


def _plan_target_task(ctx: ToolContext, task_id: str) -> str:
    """The TOP task a plan belongs to.

    v2.2.159. A plan may name a SUBTASK -- the model does it, and the
    kernel coerces it later (``parent_id_normalized``). The pieces that
    owe a replacement belong to the TOP job, so the refusal has to
    point at the job and not at the piece.
    """
    target = str(task_id or "")
    try:
        if ctx.tasks.get(target) is None and ctx.tasks.get_subtask(target) is not None:
            parent = ctx.tasks.get_subtask(target)
            target = str(getattr(parent, "parent_id", "") or "") or target
    except Exception:  # noqa: BLE001
        pass
    return target


def _inherit_the_replaced_piece_path(ctx: Any, task_id: str,
                                     spec: dict[str, Any]) -> dict[str, Any]:
    """A REPLACEMENT PIECE INHERITS THE FILE OF THE PIECE IT REPLACES.

    v2.2.345. A PIECE WITH NO FILE IS A PIECE THE KERNEL CANNOT HANDLE.

    Live proof -- the Beacon & Form eval job (``c7bee7d6``), measured on
    the build that ships, 2026-11-24. The COO's revision plan replaced
    the piece ``26f95ac6`` and named it in ``spec.revision_of`` -- but it
    did NOT repeat the output path. The kernel took the plan at its
    word: the new piece ``bbc0e1c1`` was created with NO output path and
    NO deliverable path.

    A piece with no path is a piece that:

    * OWNS NOTHING -- so the QC's whole-set checks had no owner, and the
      piece that shipped the set had none of the set's problems;
    * CANNOT BE HANDED OVER -- there is no file to give the reviewer, so
      the worker can write the whole deliverable and the piece still
      stays ``running`` for ever;
    * IS INVISIBLE TO THE WATCHDOG -- the stall rule looks for a running
      piece that has a file or a declared path, and this piece had
      neither, so both gates said "nothing is happening" while the job
      sat in ``qc_review`` for 55 minutes;
    * BLOCKS THE SHIP -- the delivery gate refuses a job with a piece
      QC has not ruled on, and this piece was never going to be ruled on.

    So the replacement inherits the path of the piece it replaces, read
    by the ONE reader (``paths.piece_output_path``). The plan does not
    have to remember it, and the model cannot get it wrong.
    """
    if not isinstance(spec, dict):
        return spec
    # v2.2.352. A REVISION OWNS THE FILE OF THE PIECE IT REVISES.
    #
    # The old code only filled an EMPTY path, so a plan that named the
    # WRONG file for a revision kept it -- and a revision that owns the
    # job's entry file while it is told to revise the stylesheet can
    # never finish. The file of the piece it replaces is the file it
    # owns, and the plan does not get to rename it.
    #
    # Live proof -- the NimbusDesk eval job (f7ae2aff), measured on the
    # v2.2.351 build, 2026-11-25: three pieces titled "Revise NimbusDesk
    # stylesheet" each carried the job's ENTRY file
    # (nimbusdesk-app.html) and none of them carried the stylesheet.
    replaced_id = str(spec.get("revision_of") or "")
    if not replaced_id:
        return spec
    try:
        replaced = ctx.tasks.get_subtask(replaced_id)
    except Exception:  # noqa: BLE001 -- a plan must never crash
        log.exception("submit_plan: could not read the replaced piece %s",
                      replaced_id[:8])
        return spec
    if replaced is None:
        return spec
    path = piece_output_path(
        getattr(replaced, "spec", None) or {},
        str(getattr(replaced, "deliverable_path", "") or ""))
    if not path:
        return spec
    spec = dict(spec)
    spec["output_path"] = path
    spec["inherited_output_path"] = True
    log.info(
        "submit_plan: the replacement piece inherits the file of the piece "
        "it replaces (%s -> %s)", replaced_id[:8], path)
    return spec


def _drop_items_that_claim_an_undeclared_file(
        ctx: Any, task_id: str,
        items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Drop the plan items that claim a file this brief does not ask for.

    v2.2.349. THE JOB'S FILE SET IS FIXED. A REVISION REWRITES A FILE IN
    PLACE.

    WHY THIS EXISTS

    Live proof -- the NimbusDesk eval job (9a17eb2c), measured on the
    deployed v2.2.348 build, 2026-11-25. The brief declares six files::

        Deliverable contract:
          files: nimbusdesk-app.html, nimbusdesk-app.css,
                 nimbusdesk-app.js, nimbusdesk-schema.sql,
                 nimbusdesk-api.md, nimbusdesk-readme.md

    The first plan named those six files. Then the COO re-planned three
    of them under NEW names -- ``nimbusdesk-schema-r2.sql``,
    ``nimbusdesk-readme-r2.md`` and ``nimbusdesk-api-r2.md`` -- and the
    kernel took the plan at its word. Every later FIX landed on the
    RENAMED file, so the six files the brief asked for kept their broken
    content, the job's file set grew to twelve files, and the reviewer
    failed the package for "five extra files" while the files it was
    asked about were the ones that never got fixed. The job reached 31
    pieces for six files.

    So the kernel holds the line it already drew everywhere else: the
    brief's contract (ONE reader, ``brief.contract_for``) says what the
    job owes, and a plan may not add a file to a job that is already
    planned.

    WHY THE ITEM IS DROPPED AND NOT THE PLAN

    A plan is atomic -- one call creates every subtask -- and refusing
    the whole plan would throw away the items that were RIGHT with it.
    The live Beacon & Form eval job (6bd44cc9) planned a side file of
    its own (``entry-page-check.md``) alongside the three files the
    brief declared, and the plan that carried the fix for the declared
    script was the plan that carried it. So the offending ITEM is
    dropped, the rest of the plan is created, and the dropped item is
    named in the result -- a correction, not a dead end.

    WHAT IS ALLOWED

    * a file the brief DECLARES -- the contract is the authority, and a
      plan may always add a declared file it has not got yet;
    * a file the job ALREADY OWNS -- the job's own bookkeeping file (a
      handover note, a check sheet) is the job's business;
    * the FINAL piece -- the packaging piece writes its own report, and
      the kernel builds the package itself;
    * a piece that owns a FOLDER -- there is no file to be wrong about;
    * the FIRST plan of a job -- the first plan is what the job's file
      set IS.
    """
    if not items:
        return items, [], []
    try:
        parent = ctx.tasks.get(str(task_id or ""))
        parent_spec = getattr(parent, "spec", None) or {}
    except Exception:  # noqa: BLE001
        parent_spec = {}
    try:
        from . import brief as brief_contract
        contract = brief_contract.contract_for(parent_spec) or {}
    except Exception:  # noqa: BLE001
        contract = {}
    declared = [str(n).strip() for n in (contract.get("required_files") or [])
                if str(n or "").strip()]
    # v2.2.354. A DOCUMENT JOB HAS ONE OWNER.
    #
    # v2.2.353 asked the COO to plan a document as one document. The
    # kernel now ENFORCES it, and the question is asked by the ONE reader
    # (``tools.job_is_a_document``), which agrees with the reader the
    # delegation uses.
    document_job = job_is_a_document(parent_spec)
    if not declared:
        # The brief declares no file set: the kernel has no contract to
        # hold the plan to, and it does not invent one.
        return items, [], []
    try:
        subs = list(ctx.tasks.all_subtasks(parent_id=str(task_id or "")))
    except Exception:  # noqa: BLE001
        subs = []
    # v2.2.354. A DOCUMENT JOB'S FILE SET IS FIXED BY THE BRIEF.
    #
    # The first plan of a job defines that job's file set -- that is what
    # this exemption is for. But a DOCUMENT's file set is already fixed:
    # the brief names the one file. So the first plan of a document job
    # is judged like every other plan of it, and the split cannot happen.
    # v2.2.349. THE FIRST PLAN IS WHAT THE JOB'S FILE SET IS.
    #
    # The first plan of a job is exempt from the contract check: the file
    # set is what this plan says it is, and the contract is checked at the
    # ship's gate.
    #
    # v2.2.367 tried to remove this exemption -- the customer's sentence
    # names six files, and the COO's first plan named nine -- and the
    # shipped tests said NO, in the clearest words:
    #
    #     the first plan of a job defines the job's file set: the
    #     contract is checked at the ship's gate, and a kernel that
    #     refuses the first plan refuses every job whose crew keeps a
    #     note of its own
    #
    # And it is RIGHT for this job: the brief asks for "a test suite that
    # checks the fetcher against recorded fixtures", so a file of
    # recorded fixtures is part of what the customer asked for -- and a
    # customer's sentence cannot name it.
    #
    # So the exemption STANDS. What v2.2.367 fixes is the other half: a
    # file has ONE owner, so the first plan of fifteen pieces for six
    # files becomes eight.
    from .paths import job_relative_name
    # v2.2.367. A FILE HAS ONE OWNER.
    #
    # The rule a piece already lives by (v2.2.358: one piece owns one
    # file) says the same thing from the other side: a FILE has ONE
    # owner. The old code kept every item whose file the brief DECLARES
    # -- so a second item in the SAME plan that claimed the same declared
    # file was kept too.
    #
    # Live proof -- the operator's own job (17f01626), measured on the
    # deployed v2.2.366 build, 2026-11-30. The COO's first plan made
    # FIFTEEN pieces for SIX files: the six real ones, a coordination
    # note, a shipper, the file of recorded fixtures the brief asks for,
    # and SIX bare-path copies of the six files -- every copy assigned to
    # the Integrator with the same assignment ("merge all six finished
    # files into ONE coherent, runnable dashboard set and report the
    # folder"). Six of the fifteen pieces had an assignment with nothing
    # to do, and each of the six files had TWO owners: a file written
    # twice, and a QC that cannot say which one it read.
    #
    # WHO KEEPS A CONTESTED FILE
    #
    # The SHIPPER wins. A job whose final piece was dropped has nothing to
    # hand over, and the shipper is the piece the customer is given.
    # Between two ordinary pieces the FIRST one keeps it: it carries the
    # assignment the COO wrote, and the later one is a copy of it.
    #
    # A DOCUMENT job stands aside here: v2.2.354 gives it its own owner
    # rule, and a document's file is one file.
    claims: list[tuple[dict[str, Any], str, str, str]] = []
    owner_drops: list[dict[str, Any]] = []
    if not document_job:
        for item in items:
            ispec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
            out = piece_output_path(ispec, str(item.get("output_path") or ""))
            if not out:
                claims.append((item, out, "", ""))
                continue
            base = str(out).replace("\\", "/").rsplit("/", 1)[-1].strip()
            if not base or "." not in base:
                # A piece that owns a FOLDER owns no single file.
                claims.append((item, out, "", ""))
                continue
            name = job_relative_name(str(out), str(task_id or "")) or base
            claims.append((item, out, name, name.lower()))
        owner_of: dict[str, dict[str, Any]] = {}
        lost: dict[int, str] = {}
        for item, _out, name, key in claims:
            if not key:
                continue
            owner = owner_of.get(key)
            if owner is None:
                owner_of[key] = item
                continue
            if bool(item.get("final")) and not bool(owner.get("final")):
                # The SHIPPER takes the file from the piece that had it.
                owner_of[key] = item
                lost[id(owner)] = ("the shipper of the plan owns %s" % name)
            else:
                lost[id(item)] = ("%s already has an owner in this plan" % name)
        if lost:
            survivors: list[dict[str, Any]] = []
            for item, out, name, key in claims:
                why = lost.get(id(item))
                if why:
                    owner_drops.append({"title": str(item.get("title") or ""),
                                        "output_path": str(out),
                                        "reason": why})
                    continue
                survivors.append(item)
            items = survivors
            claims = [c for c in claims if id(c[0]) not in lost]
    # v2.2.369. THE PACKAGE IS NOT A PIECE'S FILE.
    #
    # The kernel builds the package -- deliverable.zip and its manifest --
    # at delivery, from the files the pieces wrote. So a piece that owns
    # an ARCHIVE is asking for work the kernel has already claimed, and
    # there is NO WAY for that piece to finish:
    #
    #   * ``write_file`` writes TEXT, and it refuses a file that claims to
    #     be an archive (v2.2.318): the bytes it would write are not the
    #     bytes the name claims to hold;
    #   * ``run_python`` is REFUSED while the piece's own file is missing
    #     ("a script cannot produce it"), because the kernel cannot verify
    #     that a script produced the file.
    #
    # So the piece can never write its file, the QC can never certify it,
    # and the job waits for a piece that cannot finish.
    #
    # Live proof -- the operator's own job (48f3ba8f), measured on the
    # deployed v2.2.368 build, 2026-11-30. The plan gave the Integrator
    # the piece "Integration - assemble stock_dashboard_release.zip". The
    # worker made NO write call at all: every ``send_message`` was refused
    # with "write the file NOW with run_python", and the worker ended by
    # BROADCASTING a claim that the archive had been written. No archive
    # was written. The piece could not have written one.
    #
    # A DECLARED archive still belongs to the customer: if the brief names
    # a .zip of its own, that file is the customer's and a piece may own
    # it. What the kernel builds is the PACKAGE, and the package is not a
    # piece's file.
    if declared:
        _declared_archives = {str(n).strip().lower() for n in declared}
        _no_archives: list[dict[str, Any]] = []
        for item in items:
            ispec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
            out = piece_output_path(ispec, str(item.get("output_path") or ""))
            if out and is_an_archive_file(str(out)):
                name = (job_relative_name(str(out), str(task_id or ""))
                        or str(out).replace("\\", "/").rsplit("/", 1)[-1])
                if name.strip().lower() not in _declared_archives:
                    owner_drops.append({
                        "title": str(item.get("title") or ""),
                        "output_path": str(out),
                        "reason": ("the kernel builds the package; %s is not a "
                                   "piece's file" % name),
                    })
                    continue
            _no_archives.append(item)
        items = _no_archives
    if not subs and not document_job:
        # The FIRST plan of a job: the file set is what this plan says it
        # is. The contract is checked at the ship's gate.
        return items, owner_drops, declared
    wanted = {n.lower() for n in declared}
    owned: set[str] = set()
    for sub in subs:
        spec = getattr(sub, "spec", None) or {}
        path = piece_output_path(
            spec, str(getattr(sub, "deliverable_path", "") or ""))
        if not path:
            continue
        name = job_relative_name(str(path), str(task_id or ""))
        if name:
            owned.add(name.lower())
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = list(owner_drops)
    # v2.2.354. A DOCUMENT JOB HAS ONE OWNER.
    #
    # A document job owes ONE file, so its plan keeps exactly one piece:
    # the one that owns that file. Every other piece is dropped WITH THE
    # REASON it was dropped, and a plan that names no owner at all is
    # REFUSED by the caller -- not started with nothing to do.
    if document_job:
        want = str(declared[0]).replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
        owner = False
        for item in items:
            ispec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
            out = piece_output_path(ispec, str(item.get("output_path") or ""))
            if not out:
                # v2.2.354. A REPLACEMENT INHERITS ITS FILE.
                #
                # A revision names the piece it replaces and may leave the
                # path out; the file it owns is the file of the piece it
                # replaces. The reader is the SAME one the plan uses.
                try:
                    eff = _inherit_the_replaced_piece_path(
                        ctx, str(task_id or ""), dict(ispec))
                    out = piece_output_path(eff, "")
                except Exception:  # noqa: BLE001 -- a plan must never crash
                    out = ""
                if not out:
                    dropped.append({
                        "title": str(item.get("title") or ""),
                        "output_path": "",
                        "reason": "a document job's piece owns the document",
                    })
                    continue
            base = str(out).replace("\\", "/").rsplit("/", 1)[-1].strip()
            name = (job_relative_name(str(out), str(task_id or "")) or base).lower()
            if name != want:
                dropped.append({
                    "title": str(item.get("title") or ""),
                    "output_path": str(out),
                    "reason": "a document job owns one file",
                })
                continue
            if owner:
                dropped.append({
                    "title": str(item.get("title") or ""),
                    "output_path": str(out),
                    "reason": "a document job has one owner",
                })
                continue
            owner = True
            kept.append(item)
        for item in dropped:
            log.warning(
                "submit_plan: dropped the piece %r -- %s (a document job owns "
                "one file: %s)", item.get("title"), item.get("reason"),
                declared[0])
        if dropped:
            try:
                ctx.bus.crutch_counters["document_piece_dropped"] = (
                    int(ctx.bus.crutch_counters.get("document_piece_dropped", 0))
                    + len(dropped))
            except Exception:  # noqa: BLE001
                pass
        return kept, dropped, declared
    for item, out, name, key in claims:
        if not out:
            kept.append(item)
            continue
        if not key:
            # A piece that owns a FOLDER owns no single file.
            kept.append(item)
            continue
        why = lost.get(id(item))
        if why:
            dropped.append({"title": str(item.get("title") or ""),
                            "output_path": str(out),
                            "reason": why})
            continue
        if key in wanted or key in owned:
            kept.append(item)
            continue
        if item.get("final") and not document_job:
            # The packaging piece writes its own report, and the kernel
            # builds the package itself.
            kept.append(item)
            continue
        if item.get("final"):
            # v2.2.353. A DOCUMENT JOB OWNS ONE FILE.
            #
            # The exemption above is for the PACKAGING piece of a SET job:
            # it writes the package's own report, which is not one of the
            # files the customer asked for. A job that declares ONE file
            # has no package -- its final piece is the OWNER of that one
            # file -- so a final piece that names a DIFFERENT file is
            # inventing a second deliverable for a job that owes one.
            #
            # Live proof -- the Tico Coffee eval job (5ba89a57), measured
            # on the v2.2.352 build, 2026-11-25: the brief declares ONE
            # file (tico-logo.md) and the plan carried a final piece for
            # "tico-logo-final.md" -- a file the brief never asked for.
            # The job reached ELEVEN pieces for one file, the deliverable
            # on disk was perfect (it scores 1.000 against the rubric),
            # and the job still could not ship.
            dropped.append({"title": str(item.get("title") or ""),
                            "output_path": str(out),
                            "reason": "a job that declares one file may not "
                                      "own another"})
            continue
        dropped.append({"title": str(item.get("title") or ""),
                        "output_path": str(out),
                        "reason": "the brief does not declare this file"})
    for item in dropped:
        # v2.2.367. THE LOG SAYS WHY, IN THE PIECE'S OWN WORDS.
        #
        # The old line said every dropped piece "claims a file this brief
        # does not declare" -- which is true of the piece that claimed a
        # file nobody asked for, and FALSE of the piece that lost a file
        # to another piece of the same plan. A log that gives the wrong
        # reason is worse than no reason: it sends the reader looking for
        # a file that was never the problem.
        log.warning(
            "submit_plan: dropped the piece %r -- it claims %s: %s",
            item.get("title"), item.get("output_path"),
            item.get("reason") or "the brief does not declare this file")
    return kept, dropped, declared


def _what_the_job_still_needs(ctx: Any, task_id: str) -> dict[str, Any]:
    """WHAT THE JOB STILL NEEDS. ONE reader.

    v2.2.345. Two facts, read in ONE place:

    * the files the brief DECLARES that are not on disk yet -- the ONE
      reader is ``paths.owed_declared_files``;
    * whether the job has a SHIPPABLE piece -- one marked ``final: true``
      that is still live.

    The second fact was not read at all, and it decides whether a job
    can be handed over. The CEO is woken by "every final piece has
    passed"; the delivery gate and the auto-deliver watchdog both ask
    for the final pieces. A plan with no shippable piece produces a job
    that can never be handed to the customer, however good the files on
    disk are.

    Live proof -- the Beacon & Form eval job (``c7bee7d6``), measured
    2026-11-24: the reconciler dropped the job's ONLY shippable piece
    ("dropped by the current plan") when the COO's revision plan
    replaced it, and no plan after that carried a replacement. All three
    declared files were on disk and all three had passed the QC -- and
    the job sat in ``qc_review`` for 55 minutes because nothing could
    ship it and nothing said why.

    So the reader answers all three questions the plan path asks:
    ``declared``, ``owed_files`` and ``has_shipper``.
    """
    out: dict[str, Any] = {
        "declared": [],
        "owed_files": [],
        "has_shipper": False,
        "shipper_title": "",
    }
    try:
        from . import brief as brief_contract
        from .paths import owed_declared_files
        parent = ctx.tasks.get(str(task_id or ""))
        contract = brief_contract.contract_for(
            getattr(parent, "spec", None) or {})
        declared = [str(x) for x in (contract.get("required_files") or [])]
        out["declared"] = declared
        if declared:
            owed = [str(o.get("file") or "") for o in owed_declared_files(
                ctx.tasks, str(task_id or ""), declared,
                str(getattr(ctx, "company_id", "") or ""))]
            out["owed_files"] = [f for f in owed if f]
    except Exception:  # noqa: BLE001 -- the answer must never crash
        log.exception("could not read what the job %s still needs",
                      str(task_id)[:8])
    try:
        for s in ctx.tasks.all_subtasks(parent_id=str(task_id or "")):
            state = str(getattr(getattr(s, "state", ""), "value",
                                getattr(s, "state", "")) or "")
            if state in ("superseded", "failed"):
                # A piece that is superseded or failed cannot ship
                # anything: it will never write another byte.
                continue
            if getattr(s, "final", False):
                out["has_shipper"] = True
                out["shipper_title"] = str(getattr(s, "title", "") or "")
                break
    except Exception:  # noqa: BLE001
        log.exception("could not read the shippable piece of %s",
                      str(task_id)[:8])
    return out


def _plan_way_out(task_id: str, ctx: ToolContext) -> str:
    """THE WAY OUT of an empty plan, in the words the COO needs.

    v2.2.304. THE KERNEL OWNS WHAT IT ALREADY KNOWS.

    Live, on the deployed v2.2.303 build: the customer's LumiGreet job
    (``3f32a037``). The COO was told to plan TWENTY-EIGHT files in ONE
    tool call, and the COO's card said to put ``"brief": <full brief>`` in
    EVERY subtask. The brief is 5,936 characters, so that one call
    carried the brief twenty-eight times -- about 240 KB of JSON. The
    provider could not deliver it: the call came back with no arguments
    at all, and the refusal the COO got said "This task has no failed
    piece, so there is no replacement to plan" -- which is not true. The
    job owed twenty-eight files.

    So the way out says three things the COO cannot guess:

    * HOW MANY files the brief declares;
    * that the brief is ALREADY in the job, so the COO must not copy it
      into every piece -- the kernel hands each piece the job's brief;
    * that the plan may be submitted in BATCHES, and the plan is locked
      only when it covers the brief.
    """
    needs = _what_the_job_still_needs(ctx, task_id)
    declared = list(needs.get("declared") or [])
    owed = list(needs.get("owed_files") or [])
    if not declared:
        return ("Call submit_plan again with the pieces the brief needs -- "
                "one piece per file, each with its own output_path. The "
                "brief is already in the job, so do NOT copy it into every "
                "piece: each piece's spec needs only assignment, "
                "requirements, risks, inputs, output_path and the "
                "shared_brief (write the shared_brief ONCE, in your first "
                "piece -- the kernel copies it into every piece).")
    # v2.2.345. THE REFUSAL MUST STATE THE TRUTH.
    #
    # The old text said "this job's brief declares N file(s) and they are
    # still owed" -- where N was the number of files the brief DECLARED,
    # not the number still owed. So a job whose three declared files were
    # all on disk, and all QC-passed, was told that three files were
    # still owed. The kernel KNOWS which files are owed (the ONE reader,
    # ``paths.owed_declared_files``), and it was saying something else.
    #
    # Live proof -- the Beacon & Form eval job (``c7bee7d6``), measured
    # 2026-11-24: the COO's closeout plan was refused with "This job's
    # brief declares 3 file(s) and they are still owed", while all three
    # files were on disk and had passed the QC. The COO could not guess
    # what was actually missing, so it planned the wrong thing.
    if owed:
        return (
            "This job's brief declares %d file(s) and %d of them are still "
            "owed: %s. One piece per owed file, each with its own "
            "output_path. The brief is ALREADY in the job, so do NOT copy "
            "it into every piece -- the kernel gives each piece the job's "
            "brief. Each piece's spec needs only: assignment, requirements, "
            "risks, inputs, output_path, and the shared_brief (write the "
            "shared_brief ONCE, in your first piece -- the kernel copies it "
            "into every piece). You may submit the plan in BATCHES: call "
            "submit_plan with the first batch, then call it again with the "
            "next batch while files are still owed. The plan is locked "
            "only when it covers the brief."
            % (len(declared), len(owed), ", ".join(owed))
        )
    if not needs.get("has_shipper"):
        return (
            "Every file this job's brief declares is already on disk: %s. The "
            "plan is NOT complete because it has no shippable piece -- the job "
            "cannot be handed over without one. Call submit_plan again with a "
            "single piece marked final: true (the Integrator's assembly piece, "
            "or the single worker's if there is no integration). That piece "
            "owns no file of the set, so it may come in a batch of its own."
            % ", ".join(declared)
        )
    # The plan covers the brief AND names a shippable piece: there is
    # nothing left to plan, and the note says so.
    return (
        "This job's plan is complete: the %d file(s) the brief declares are "
        "on disk and the plan has a shippable piece. There is nothing left "
        "to plan. End your turn." % len(declared)
    )


def _refuse_locked_plan(task_id: str, ctx: ToolContext,
                        existing: list[dict[str, Any]]) -> dict[str, Any]:
    """The answer to a SECOND plan for a job whose plan is already locked.

    v2.2.24 / v2.2.153 / v2.2.163. The refusal names the FILE the
    replacement must target (read by the ONE reader, because the plan's
    path may live in ``spec.requirements.output_path``) and says that a
    corrected plan is welcome. The agent's turn-stop rule honours the
    ``correctable`` flag; the stall rule still ends a turn that repeats
    the SAME answer.

    v2.2.304. The message also says what a BATCH is, because the plan
    lock now waits for the plan that covers the brief: a call that adds
    files the brief still owes is a batch and is accepted, and the model
    has to know that to use it.
    """
    # v2.2.24: if this task has a failed subtask, the model is
    # probably trying to plan a REVISION and simply forgot
    # spec.revision_of. Say so, instead of the bare "already
    # submitted" note that leaves the model with nothing to do.
    try:
        failed_here = [s.id for s in ctx.tasks.all_subtasks(parent_id=task_id)
                       if s.state == "failed"]
    except Exception:  # noqa: BLE001
        failed_here = []
    note = (f"plan already locked for task {task_id}: "
            f"{len(existing)} subtasks. Do NOT call submit_plan again with "
            "the same pieces.")
    correctable = False
    if failed_here:
        targets: list[str] = []
        try:
            for s in ctx.tasks.all_subtasks(parent_id=task_id):
                if s.id not in failed_here:
                    continue
                path = piece_output_path(
                    getattr(s, "spec", None) or {},
                    str(getattr(s, "deliverable_path", "") or ""))
                if path and path not in targets:
                    targets.append(path)
        except Exception:  # noqa: BLE001
            log.exception("could not name the file of the failed piece")
        note += (
            " This task has a failed subtask "
            f"({', '.join(i[:8] for i in failed_here)}). If you are "
            "planning a REVISION, each replacement subtask MUST set "
            "spec.revision_of to the failed subtask id and "
            "spec.qc_feedback to the QC notes, and MUST reuse that "
            "subtask's output_path."
        )
        if targets:
            note += (" That output_path is: " + ", ".join(targets) + ".")
        correctable = True
    else:
        # v2.2.304. The plan may still be INCOMPLETE -- the brief may
        # still owe files this plan does not name. Say so, so the model
        # can add them in a BATCH instead of giving up on the job.
        note += (" " + _plan_way_out(task_id, ctx))
        # v2.2.345. A REFUSAL THAT CARRIES A WAY OUT IS A CORRECTION.
        #
        # The agent's turn-stop rule ends the turn when a tool returns an
        # idempotent answer that is NOT correctable. So a refusal that
        # says "call submit_plan again with ..." and is marked
        # not-correctable ENDS THE TURN ON THE VERY CALL THAT CARRIES THE
        # WAY OUT: the model never gets to act on it.
        #
        # Live proof -- the Beacon & Form eval job (``c7bee7d6``),
        # measured 2026-11-24. The COO's closeout plan came back
        # ``already_submitted: true, correctable: false`` with a note
        # that said "the brief still owes 3 file(s): call submit_plan
        # again with a piece for each of them". The kernel force-stopped
        # the turn on that call, the COO never planned anything else, and
        # the job sat there with the note unread until the run timed out.
        #
        # So: if the refusal names a way out, the turn must survive it.
        # The way out exists when the job still owes files, or when the
        # plan covers the brief but has no shippable piece -- both are
        # facts the kernel reads, and both are read by the ONE reader.
        needs = _what_the_job_still_needs(ctx, task_id)
        if (needs.get("owed_files")
                or (needs.get("declared") and not needs.get("has_shipper"))):
            correctable = True
    return {
        "task_id": task_id,
        "already_submitted": True,
        "correctable": correctable,
        "subtask_ids": [p.get("subtask_id") for p in existing],
        "subtasks": existing,
        "note": note,
    }


def _batch_items_for_a_job(ctx: Any, task_id: str,
                            plan_items: Any) -> list[dict[str, Any]] | None:
    """The items of a call that ADDS to a plan the job already has.

    v2.2.304. THE PLAN LOCK WAITS FOR THE PLAN THAT COVERS THE BRIEF.

    Live, on the deployed v2.2.303 build: the customer's LumiGreet job
    (``3f32a037``) declares TWENTY-EIGHT files, and the COO was told to
    plan them in ONE tool call -- one call carrying the brief twenty-eight
    times, about 240 KB of JSON. The provider could not deliver it, and
    the job never started.

    So a plan may be submitted in BATCHES. But a batch is narrow on
    purpose:

    * the job must DECLARE files and some of them must still be OWED --
      a job that declares nothing is locked after one call, exactly as
      before (``test_submit_plan_idempotent``, ``test_turn_stop``);
    * every item must write a file the brief still OWES, so a batch can
      never give one file two owners;
    * the shippable piece (``final``) may only come in the LAST batch,
      because it delivers the package of the whole set.

    Returns the items when the call IS a batch, and None when it is not.
    """
    items = [it for it in (plan_items or []) if isinstance(it, dict)]
    if not items:
        return None
    try:
        from . import brief as brief_contract
        from .paths import job_relative_name, owed_declared_files
        parent = ctx.tasks.get(str(task_id or ""))
        contract = brief_contract.contract_for(
            getattr(parent, "spec", None) or {})
        declared = [str(x) for x in (contract.get("required_files") or [])]
    except Exception:  # noqa: BLE001 -- a batch check must never crash
        log.exception("could not read the declared files of %s",
                      str(task_id)[:8])
        return None
    # v2.2.318. THE CONTRACT IS CLOSED UNDER THE DELIVERABLE'S OWN
    # REFERENCES -- HERE TOO.
    #
    # The batch check answers "does this plan add files the brief still
    # owes?". If it reads only the customer's words, then a plan that adds
    # the icon the manifest names is refused as a duplicate of the locked
    # plan -- and the piece that would have written it is never created.
    # The check and the plan must read the SAME owed set, or the job owes
    # a file that no plan may carry.
    try:
        from .paths import closure_owed_files
        declared += closure_owed_files(
            str(getattr(ctx, "company_id", "") or ""), str(task_id or ""),
            declared)
    except Exception:  # noqa: BLE001
        log.exception("could not read the closure of %s",
                      str(task_id)[:8])
    if not declared:
        return None
    try:
        # v2.2.322. The company id: a file whose bytes on disk are not a
        # whole file is still owed, even when a piece owns it.
        owed = owed_declared_files(ctx.tasks, str(task_id or ""), declared,
                                   str(getattr(ctx, "company_id", "") or ""))
    except Exception:  # noqa: BLE001
        log.exception("could not read the owed files of %s",
                      str(task_id)[:8])
        return None
    owed_names = {job_relative_name(str(o.get("file") or ""),
                                    str(task_id or "")).lower()
                  for o in (owed or [])}
    owed_names.discard("")
    # v2.2.307. The files the BRIEF declares. A file the plan names that
    # the brief does not declare is extra work, not a second owner of
    # something -- so it cannot make a batch invalid.
    declared_names = {job_relative_name(str(d or ""),
                                        str(task_id or "")).lower()
                      for d in declared}
    declared_names.discard("")
    covered: set[str] = set()
    finals = 0
    for it in items:
        spec = it.get("spec") if isinstance(it.get("spec"), dict) else {}
        if bool(it.get("final")):
            finals += 1
            continue
        # v2.2.307. EVERY file the item names must be owed.
        #
        # An item may name SEVERAL files -- the provider writes a piece
        # that owns three as one item with three paths -- and the plan
        # lock has to see ALL of them. Reading only the first is how the
        # customer's LumiGreet job (76197000) had its SECOND batch
        # refused as a duplicate: the batch's files were still owed, but
        # the check could not see them, so it answered "this is the plan
        # you already submitted" and the job never got past eight of its
        # twenty-eight files.
        names: list[str] = []
        for out in piece_output_paths(spec, str(it.get("output_path") or "")):
            name = job_relative_name(out, str(task_id or "")).lower()
            if not name:
                # The path is not inside this job's folder, so it is not
                # this job's file.
                return None
            if name not in declared_names:
                # Extra work the plan asked for, and not part of the
                # deliverable: it is not the brief's business, so it
                # cannot make this batch invalid.
                continue
            names.append(name)
        for name in names:
            if name not in owed_names:
                # The piece writes a file the brief does not still owe, so
                # it would give one file two owners.
                return None
        covered.update(names)
    if finals > 1:
        return None
    if finals and (owed_names - covered):
        # The shippable piece delivers the package of the WHOLE set, so
        # it may only come in the last batch -- and it may come in a
        # batch of its OWN once every file is owned, because it owns no
        # file of the set.
        return None
    if not covered and not finals:
        return None
    return items


def _empty_plan_refusal(task_id: str, ctx: ToolContext,
                         raw_args: Any = None) -> dict[str, Any]:
    """An empty plan is a CORRECTION, not a dead end.

    v2.2.159. The live Tico Coffee brew calculator (job ``db281b55``)
    is the proof.

    The job's deliverable piece failed twice, so the job owed a
    REVISION. The COO is the role that plans one, and the kernel asked
    it to: "Call submit_plan ONCE with a replacement subtask per failed
    subtask". The COO called ``submit_plan`` -- and the answer was::

        submit_plan requires non-empty 'subtasks' list

    which names no piece, no role, no file and no notes. The COO's own
    report of what it tried says it concluded there was "no edit path to
    an existing subtask" and gave up. The job then sat in ``qc_review``
    with a failed deliverable and nothing moving, and the eval gave up
    on it at its 2400 s budget.

    The kernel KNEW the way out the whole time: the failed piece's
    role, the file it owns and the notes that killed it. So the
    refusal now carries that, ready to be copied into the next call.

    This is the v2.2.153 rule applied to the refusal that had been
    left behind: a refusal that says HOW TO FIX IT is a CORRECTION.

    v2.2.304. AND THE REFUSAL MUST SAY WHAT ACTUALLY HAPPENED.

    Live, on the deployed v2.2.303 build: the customer's LumiGreet job
    (``3f32a037``). The COO's call arrived with NO ARGUMENTS and the
    answer was::

        submit_plan requires a non-empty 'subtasks' list
        This task has no failed piece, so there is no replacement to plan.

    which is not true -- the job owed TWENTY-EIGHT files -- and it names
    no file, no count and no way forward. The COO read it as "there is
    nothing to do here" and went to read files instead: seven read_file
    calls, four of them errors, and the stuck detector ended the turn.
    The job never started.

    So the refusal now names WHICH of four things happened -- nothing at
    all, something unreadable, no 'subtasks' key, or an empty list -- and
    every one of them carries the way out.
    """
    raw = raw_args if isinstance(raw_args, dict) else {}
    extra = ""
    raw_text = str(getattr(ctx, "raw_tool_arguments", "") or "")
    if not raw:
        if raw_text.strip() and raw_text.strip() not in ("{}", "null", "[]"):
            refused = "unreadable_arguments"
            error = ("submit_plan was called with arguments the kernel "
                     "could not read: they did not arrive as JSON.")
            extra = (" What did arrive was %d character(s), starting: %r"
                     % (len(raw_text), raw_text[:200]))
        else:
            refused = "no_arguments"
            error = ("submit_plan was called with NO ARGUMENTS -- your tool "
                     "call carried nothing at all.")
    elif "subtasks" not in raw:
        refused = "no_subtasks"
        error = ("submit_plan was called without a 'subtasks' list -- your "
                 "call carried arguments, but not the pieces.")
    else:
        refused = "empty_subtasks"
        error = ("submit_plan requires a non-empty 'subtasks' list -- the "
                 "list you sent was empty.")

    way_out = _plan_way_out(task_id, ctx)
    replacements = failed_piece_replacements(
        ctx.tasks, _plan_target_task(ctx, task_id),
        hash_reader=_ctx_hash_reader(ctx),
        company_id=str(getattr(ctx, "company_id", "") or ""))
    if not replacements:
        # Nothing has failed, so there is no revision to plan -- but the
        # JOB still owes files, and the way out names them.
        #
        # The ``refused`` marker is what keeps this answer from counting
        # against the model: the stuck-on-errors guard reads it as "the
        # kernel refused, and the refusal says what to do" (v2.2.161).
        # That is the difference between the COO reading this and
        # planning, and the COO reading it and reading files instead --
        # which is what killed the customer's job.
        return {
            "error": error + extra,
            "refused": refused,
            "note": way_out,
        }
    payload = replacement_plan_payload(replacements)
    return {
        "error": error + extra,
        "refused": refused,
        "correctable": True,
        "failed_subtask_ids": [r["subtask_id"] for r in replacements],
        "replacements": replacements,
        "subtasks": payload,
        "note": (
            "This task has %d failed piece(s) (%s) and each one owes a "
            "replacement. Call submit_plan ONCE with the 'subtasks' "
            "list below -- copy it as it is. Each replacement keeps the "
            "same role and the same output_path, and carries "
            "spec.revision_of (the piece it replaces) and "
            "spec.qc_feedback (the notes that failed it, verbatim). "
            "A plan that carries spec.revision_of is a REVISION and is "
            "accepted even though this task's plan is already locked. "
            % (len(replacements),
               ", ".join(r["subtask_id"] for r in replacements))
        ) + " " + way_out,
    }


def _declared_files_of_a_job(ctx: Any, task_id: str) -> list[str]:
    """The files this job must deliver, as the brief declares them."""
    out: list[str] = []
    try:
        task = ctx.tasks.get(task_id) if task_id else None
        spec = (getattr(task, "spec", None) or {})
        raw = (spec.get("deliverable_spec") or {}).get("required_files") or []
    except Exception:  # noqa: BLE001
        return out
    for item in raw:
        name = str(item or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def _job_relative(raw: Any, task_id: str) -> str:
    """The name of a path INSIDE this job's folder.

    v2.2.307. A plan writes its paths as ``jobs/<job>/<name>``, but a
    provider may also write the bare name. Either way the piece's file
    is the name INSIDE the job folder, because that is the key every
    other reader uses (v2.2.242).
    """
    rel = job_relative_name(str(raw or ""), task_id)
    if rel:
        return str(rel).strip().strip("/")
    text = str(raw or "").replace("\\", "/").strip()
    if text.startswith("jobs/"):
        parts = text.split("/", 2)
        if len(parts) >= 3:
            return parts[2].strip().strip("/")
    return text.strip("/")


def _split_multi_file_items(ctx: Any, task_id: str,
                            items: list[Any]) -> list[Any]:
    """A plan item that names SEVERAL files becomes one item per file.

    v2.2.307. ONE FILE, ONE OWNER -- WHATEVER THE PROVIDER SAID.

    The kernel is built around one file per piece: the worker is told
    one path, the QC rules on one file, the hand-over gates one file,
    and the plan's own ownership rule (v2.2.196) gives every file ONE
    owner. A plan item that names three files breaks all four.

    Live proof -- the customer's LumiGreet job (76197000), measured on
    the deployed v2.2.306 build. The COO wrote a piece whose
    ``output_path`` named three files, and the kernel read the provider's
    list encoding as the dict's REPR -- ``{'item': [...]}`` -- and used
    that as the name of a file. So the worker was told to write a file
    called ``jobs/76197000-.../{'item': [...]}``, the piece could never
    finish, and the batch that carried the REST of the plan was refused
    as a duplicate -- because the plan lock could not see that those
    files were still owed. The job reached eight of its twenty-eight
    files.

    So the item is SPLIT -- here, by the kernel, and not by a second
    round trip to the model. Each child keeps the assignment, the
    requirements, the risks, the inputs, the brief, the shared brief
    and the dependencies of its parent, and names ONE file.

    The title of a child is the file it owns, because the ownership
    reader (v2.2.196) reads the TITLE: a child whose title still
    carried its parent's prose would be handed a file by that prose
    instead of the one it was split for.

    EVERY file the item names gets its own piece -- including a file the
    brief did not declare. The live plan asked for ``infra/Caddyfile``,
    which the brief does not declare (the brief declares
    ``infra/compose.production.yaml``), and that file is still work the
    plan asked for: the kernel writes it. It is simply not part of the
    deliverable, so it cannot make a batch invalid (see
    ``_batch_items_for_a_job``).

    An item that names ONE file is left exactly as it was -- this
    changes nothing for a plan that already obeys the contract.
    """
    out: list[Any] = []
    for item in (items or []):
        if not isinstance(item, dict):
            out.append(item)
            continue
        spec = item.get("spec")
        spec = spec if isinstance(spec, dict) else {}
        paths = piece_output_paths(spec, str(item.get("output_path") or ""))
        if len(paths) < 2:
            out.append(item)
            continue
        # Every file this item names, in the order it named them.
        names: list[str] = []
        for raw in paths:
            rel = _job_relative(raw, task_id)
            if rel and rel not in names:
                names.append(rel)
        if len(names) < 2:
            out.append(item)
            continue
        final = bool(item.get("final"))
        for idx, rel in enumerate(names):
            child = dict(item)
            child_spec = dict(spec)
            child_spec["output_path"] = "jobs/%s/%s" % (task_id, rel)
            child["spec"] = child_spec
            child["title"] = rel
            # ONE shippable piece. The shipper of a set is the piece that
            # delivers it, so only the LAST child of a split shipper
            # carries the flag.
            child["final"] = bool(final and idx == len(names) - 1)
            out.append(child)
        log.info(
            "submit_plan: split one piece of %s that named %d files into "
            "%d pieces, one per file: %s",
            str(task_id)[:8], len(names), len(names), ", ".join(names),
        )
    return out


def _plan_items_that_name_a_folder(items: list[Any],
                                   task_id: str = "") -> list[dict[str, Any]]:
    """The plan items whose path names a FOLDER rather than a file.

    v2.2.358. ONE reader of the SHAPE: ``paths`` answers it, and this
    walks the plan and collects EVERY offender -- a plan is atomic (one
    call creates every piece), so naming only the first would cost a
    turn per mistake.
    """
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(items or []):
        if not isinstance(item, dict):
            continue
        spec = item.get("spec")
        spec = spec if isinstance(spec, dict) else {}
        raw = str(item.get("output_path") or "")
        if not piece_output_path_names_a_folder(spec, raw, task_id):
            continue
        out.append({
            "index": idx,
            "title": str(item.get("title") or ""),
            "path": piece_output_path(spec, raw),
        })
    return out


def _refuse_a_plan_that_names_folders(ctx: Any, task_id: str,
                                      offenders: list[dict[str, Any]]) -> dict[str, Any]:
    """A plan that gives a worker a FOLDER is refused, WHOLE.

    v2.2.358. ONE PIECE OWNS ONE FILE, AND THE PLAN SAYS WHICH FILE.

    The kernel is built around one file per piece: the worker is told
    ONE path, the QC rules on ONE file, the hand-over gates ONE file. A
    plan that hands a worker a FOLDER hands it work that CANNOT be
    finished -- the worker is given a file tool and a path that is a
    directory.

    Live proof -- the Northwind Labs stock-dashboard job (``04c16867``),
    measured on the deployed v2.2.357 build, 2026-11-30. The COO's plan
    gave four of its five pieces a folder-shaped path::

        jobs/04c16867-.../server
        jobs/04c16867-.../frontend
        jobs/04c16867-.../tests
        jobs/04c16867-.../packaging

    and the kernel told each worker the truth in the worst possible way::

        Your piece is ONE FILE and it is NOT on disk yet:
        jobs/04c16867-.../packaging. Nothing you have run so far
        produced it.

    The one worker that got through wrote the page's HTML into a FILE
    named ``frontend`` -- a page that loads ``styles.css``, ``app.js``
    and ``vendor/plotly.min.js``: three files no piece owned and no
    worker would ever write. The job produced a page that cannot render.

    So the plan is refused WHOLE -- before a single piece is created --
    and the refusal names EVERY offending piece and the way out: one
    piece per file, or the files as a LIST in one piece (the kernel
    splits that into one piece per file, v2.2.307).
    """
    names = "; ".join(
        "%s -> %s" % (o["title"] or ("subtasks[%d]" % o["index"]), o["path"])
        for o in offenders)
    try:
        ctx.bus.crutch_counters["folder_shaped_piece_refused"] = (
            int(ctx.bus.crutch_counters.get("folder_shaped_piece_refused", 0))
            + 1)
    except Exception:  # noqa: BLE001 -- a counter must never crash a plan
        pass
    log.warning(
        "submit_plan: the plan of %s named %d FOLDER(s) as a piece's file: "
        "%s -- the plan is refused, one piece owns ONE file",
        str(task_id)[:8], len(offenders), names)
    return {
        "error": (
            "the plan was refused: %d piece(s) name a FOLDER as their "
            "output_path, and no worker can produce a folder -- the kernel "
            "gives every worker ONE file. Offending pieces: %s. Plan ONE "
            "PIECE PER FILE and give each piece the file it owns "
            "(jobs/<task_id>/frontend/index.html, jobs/<task_id>/server/"
            "app.py), or name the files as a LIST in one piece "
            "(\"output_path\": [\"jobs/<task_id>/a.py\", "
            "\"jobs/<task_id>/b.py\"]) and the kernel splits it into one "
            "piece per file. NOTHING was started: fix the plan and submit "
            "it again." % (len(offenders), names)
        ),
        "refused": "folder_shaped_piece_path",
        "correctable": True,
        "folder_shaped_pieces": offenders,
        "note": (
            "A piece's output_path is a FILE path. If the job needs a "
            "folder of files, every file gets its own piece -- a web app "
            "is jobs/<task_id>/server/app.py, jobs/<task_id>/frontend/"
            "index.html, jobs/<task_id>/frontend/styles.css, "
            "jobs/<task_id>/frontend/app.js, jobs/<task_id>/tests/"
            "test_app.py -- and each piece's assignment says which file it "
            "writes."
        ),
    }


def _assign_the_files_the_pieces_claim(ctx: Any, task_id: str,
                                        created: list[Any]) -> list[dict[str, Any]]:
    """One file, one owner. v2.2.196.

    The kernel has ONE owner per file (v2.2.174) and it was not
    enforcing it on the PLAN: two pieces were dispatched for the same
    file, and the one fixing the script carried a reviewer's notes about
    a different file -- so a worker would have written the script over
    the page.

    So the plan is corrected the way the kernel decides who owns what: a
    piece's file is the declared file its TITLE names, and a file two
    pieces name belongs to the one that names it FIRST. A piece that
    names no declared file keeps the path the plan gave it.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27: the live job had two pieces with the output path
    "jobs/<task>/index.html" and titles that name two different files.
    """
    declared: list[str] = []
    try:
        task = ctx.tasks.get(task_id)
    except Exception:  # noqa: BLE001
        task = None
    spec = getattr(task, "spec", None)
    if isinstance(spec, dict):
        for raw in ((spec.get("deliverable_spec") or {}).get("required_files")
                    or []):
            name = str(raw or "").strip()
            if name and name not in declared:
                declared.append(name)
    if not declared:
        return []
    # (sub, item, [(position, name), ...] in title order)
    claims: list[list[Any]] = []
    for pair in created:
        sub, item = pair[0], pair[1]
        title = str(getattr(sub, "title", "") or "")
        named: list[tuple[int, str]] = []
        for name in declared:
            at = title.find(name)
            if at >= 0:
                named.append((at, name))
        named.sort()
        claims.append([sub, item, named])
    taken: set[str] = set()
    for rec in claims:
        for _at, name in rec[2]:
            if name not in taken:
                taken.add(name)
                rec.append(name)
                break
        else:
            rec.append("")
    out: list[dict[str, Any]] = []
    for rec in claims:
        sub, item, named, chosen = rec[0], rec[1], rec[2], rec[3]
        if not chosen:
            continue
        path = "jobs/%s/%s" % (task_id, chosen)
        piece_spec = getattr(sub, "spec", None)
        if not isinstance(piece_spec, dict):
            continue
        if str(piece_spec.get("output_path") or "") == path:
            continue
        piece_spec["output_path"] = path
        if isinstance(item, dict):
            item["spec"] = piece_spec
        try:
            ctx.tasks.save_subtask(sub)
        except Exception:  # noqa: BLE001
            log.exception("could not record the file of %s",
                          str(getattr(sub, "id", ""))[:8])
            continue
        out.append({"subtask_id": str(getattr(sub, "id", "") or ""),
                    "title": str(getattr(sub, "title", "") or ""),
                    "file": chosen})
        log.info("submit_plan: piece %s owns %s (its title names it)",
                 str(getattr(sub, "id", ""))[:8], chosen)
    return out


def failed_pieces_for_a_file(task_id: str, failed_subs: list[Any],
                             out_path: str) -> list[Any]:
    """Every FAILED piece that owned this file.

    v2.2.291. THE FILE IS THE PATH INSIDE THE JOB FOLDER.

    The comparison used to be by BASENAME, and a basename is not a
    file: "backend/migrations/001_initial.sql" and
    "seed/001_initial.sql" are two files, and the plan that replaced one
    of them was taken for a revision of the other.

    The key is the one the rest of the kernel uses (v2.2.242): the path
    relative to the job folder. A path in ANOTHER job's folder is not
    this job's file at all and reads as nothing.

    And EVERY piece that owned the file is returned, not just the first
    one. One file can have several failed attempts, and the job cannot
    ship while ANY of them is FAILED -- the ship gate skips the job on a
    failed piece (v2.2.57). So replacing only the first one left the
    others FAILED, and the job could neither ship nor fail: it spun.

    Live proof -- the customer's LumiGreet job (8d350c8a), measured on
    the v2.2.289 build. TWO failed pieces owned
    "backend/migrations/001_initial.sql" (28041195 and df68c9a0) and a
    third owned "frontend/public/manifest.webmanifest". The gate logged
    "has FAILED subtask; skipping" 91 times, the kernel said four times
    that it was "failing the piece so the COO can re-plan", and the COO
    was never asked: the plan was locked, and the re-plan the COO would
    have sent would have replaced ONE of the two and left the other
    FAILED for ever.

    The list is ordered oldest first, so the LAST one is the direct
    predecessor -- the attempt the new piece replaces.
    """
    rel = job_relative_name(out_path, task_id) if out_path else ""
    if not rel:
        return []
    owned: list[Any] = []
    for fs in failed_subs or []:
        fs_path = piece_output_path(
            getattr(fs, "spec", None) or {},
            str(getattr(fs, "deliverable_path", "") or ""))
        fs_rel = job_relative_name(fs_path, task_id) if fs_path else ""
        if fs_rel and fs_rel == rel:
            owned.append(fs)
    owned.sort(key=lambda s: float(getattr(s, "created_at", 0) or 0))
    return owned


@tool(
    name="submit_plan",
    description=(
        "Atomically submit a complete plan of subtasks for a task. "
        "Replaces N separate create_subtask calls with ONE call. "
        "The kernel validates the whole list, creates the subtasks "
        "in one go, and locks the plan so no further create_subtask "
        "or submit_plan can add to it. The first call creates and "
        "dispatches the subtasks; subsequent calls for the same task "
        "return already_submitted=True with the existing subtask ids."
    ),
    parameters={
        "type": "object",
        "properties": {
            "task_id": {
                "type": "string",
                "description": "The parent task id the plan is for.",
            },
            "subtasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "spec": {"type": "object"},
                        "assigned_to": {"type": "string"},
                        "depends_on": {"type": "array", "items": {"type": "string"}},
                        "final": {"type": "boolean"},
                    },
                    "required": ["title", "spec", "assigned_to"],
                },
                "description": "List of subtask dicts to create atomically.",
            },
        },
        "required": ["task_id", "subtasks"],
    },
)
async def _submit_plan(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """Atomic plan submission. Validates, creates, dispatches, locks.

    Idempotent: second call for the same task_id returns
    already_submitted=True with the existing plan.

    v2.2.304. AND A PLAN MAY BE SUBMITTED IN BATCHES.

    The plan lock waits for the plan that COVERS the brief: while the
    brief still owes files, a call that adds those files is a batch, not
    a duplicate. A job that declares nothing is locked after one call,
    exactly as before.
    """
    # v2.2.304. THE ARGUMENTS AS THEY ARRIVED. The refusal has to be able
    # to say "your call carried nothing" apart from "your call carried
    # something the kernel could not read", and that difference is only
    # here -- before the kernel fills anything in.
    raw_args: dict[str, Any] = dict(args) if isinstance(args, dict) else {}
    task_id = args.get("task_id")
    plan_items = args.get("subtasks") or []
    task_id_filled_in = False
    if not task_id:
        # v2.2.162. The kernel KNOWS which job this role is planning for,
        # so a missing task id is not a dead end -- it is a CORRECTION.
        #
        # Live proof: the Tico Coffee brew calculator (job ``122636d1``)
        # on the deployed v2.2.161 build. The COO called::
        #
        #     submit_plan({})
        #
        # and the answer was ``submit_plan requires 'task_id'`` -- which
        # names no job, no piece and no file. The COO then spent eight
        # minutes reading files that had nothing to do with the job
        # (TASK.md, README.md, a folder, another job's manifest), never
        # planned, and the kernel had to take the planning over on the
        # agent's behalf twenty-one minutes into the job.
        #
        # So the missing id is filled in from the one the kernel already
        # knows, and the answer says what it did. The empty-plan
        # correction (v2.2.159) then applies to the SAME call, because
        # a plan with no pieces is the same problem one level down.
        current = str(getattr(ctx, "current_task_id", "") or "")
        if not current:
            return {
                "error": "submit_plan requires 'task_id'",
                "correctable": True,
                "note": (
                    "You are not planning for any job right now, so there is "
                    "no task id to plan for. End your turn; the HARNESS will "
                    "route you to the job you are planning."
                ),
            }
        task_id = current
        task_id_filled_in = True
        ctx.bus.crutch_counters["submit_plan_task_id_filled_in"] = (
            ctx.bus.crutch_counters.get("submit_plan_task_id_filled_in", 0) + 1
        )
        log.warning(
            "submit_plan: no task_id was given; using the job this role is "
            "planning for (%s).", task_id[:8],
        )
    if not plan_items or not isinstance(plan_items, list):
        return _empty_plan_refusal(task_id, ctx, raw_args=raw_args)
    # v0.8.18.2: reject if the COO's submit_plan targets a different
    # task than the one it's currently planning for. Without this,
    # the model can hallucinate a task_id from earlier context and
    # silently redirect the dispatch (root cause of the live v0.8.18
    # bug where the COO submitted a plan for task A when the
    # HARNESS had asked it to plan for task B — A got worked, B
    # got abandoned and sat past its deadline).
    if ctx.current_task_id and ctx.current_task_id != task_id:
        cur_top = ctx.tasks.get(ctx.current_task_id)
        cur_top_id = cur_top.id if cur_top else ctx.current_task_id
        if cur_top_id != task_id:
            return {
                "error": (
                    f"submit_plan task_id mismatch: you are planning for "
                    f"task {ctx.current_task_id[:8]!r}, but submit_plan was "
                    f"called with task_id={task_id[:8]!r}. Refusing to "
                    f"redirect the plan to a different task. End your turn "
                    f"so the HARNESS can route you to the correct task."
                ),
                "current_task_id": ctx.current_task_id,
                "submitted_task_id": task_id,
            }
    # v2.2.307. ONE FILE, ONE OWNER -- WHATEVER THE PROVIDER SAID.
    #
    # A plan item that names SEVERAL files is split HERE -- before
    # anything is validated, created or dispatched -- because the kernel
    # is built around one file per piece and the provider writes a piece
    # that owns three as ONE item with three paths.
    plan_items = _split_multi_file_items(ctx, task_id, plan_items)
    # v3.8: same parent_id fix as _create_subtask — coerce subtask-id
    # to top-level task-id.
    if (ctx.tasks.get(task_id) is None
            and ctx.tasks.get_subtask(task_id) is not None):
        cur = ctx.tasks.get_subtask(task_id)
        top_task_id = cur.parent_id if cur else None
        while top_task_id and ctx.tasks.get(top_task_id) is None:
            parent_sub = ctx.tasks.get_subtask(top_task_id)
            top_task_id = parent_sub.parent_id if parent_sub else None
        if top_task_id is None:
            top_task_id = cur.parent_id if cur else None
        ctx.bus.crutch_counters["parent_id_normalized"] += 1
        log.warning(
            "submit_plan: task_id=%s is a subtask, not a task. "
            "Coercing to top-level task_id=%s.", task_id, top_task_id,
        )
        task_id = top_task_id or task_id

    # v2.2.353. A REVISION NAMES A PIECE. IF THE NAME IS NOT A PIECE, IT
    # IS NOT A REVISION.
    #
    # The model sent "null", ": null", "False" and "{}" as the id of the
    # piece a plan item replaces. Every reader did
    # ``str(spec.get("revision_of") or "")`` and treated a TRUTHY value as
    # a piece id -- so a plan with no revision at all was accepted as a
    # REVISION plan (a revision plan is exempt from the plan lock), the
    # pin was skipped, the inheritance found no piece to inherit from,
    # and the worker was told it had a rejection to answer. None of that
    # was true: there was no piece to replace.
    #
    # So the name is checked ONCE, here, where the plan enters the
    # kernel, and a name that is not a piece of this job becomes "".
    #
    # Live proof -- the Beacon & Form eval job (0a446352) and the
    # NimbusDesk eval job (318b03cc), measured on the v2.2.352 build,
    # 2026-11-25: EVERY piece of the Beacon & Form job carried
    # revision_of "null", and four of the NimbusDesk job's pieces carried
    # ": null". Both jobs were planned as revisions of pieces that do not
    # exist.
    _revision_names_fixed = 0
    try:
        from .paths import revision_target_id as _revision_target_id
    except Exception:  # noqa: BLE001 -- a reader must never crash
        log.exception("submit_plan: could not load the revision reader")
        _revision_target_id = None
    if _revision_target_id is not None:
        for _item in (plan_items or []):
            if not isinstance(_item, dict):
                continue
            _ispec = _item.get("spec")
            if not isinstance(_ispec, dict) or "revision_of" not in _ispec:
                continue
            _raw = _ispec.get("revision_of")
            _named = _revision_target_id(ctx.tasks, str(task_id or ""), _ispec)
            if _named:
                _ispec["revision_of"] = _named
                continue
            if str(_raw or "").strip():
                _ispec["revision_of"] = ""
                _revision_names_fixed += 1
                log.warning(
                    "submit_plan: the plan item %r names %r as the piece it "
                    "replaces, and that is not a piece of this job -- so it "
                    "is not a revision",
                    str(_item.get("title") or "")[:48], _raw)
        if _revision_names_fixed:
            try:
                ctx.bus.crutch_counters[
                    "plan_revision_of_a_name_that_is_not_a_piece"] = (
                        ctx.bus.crutch_counters.get(
                            "plan_revision_of_a_name_that_is_not_a_piece", 0)
                        + _revision_names_fixed)
            except Exception:  # noqa: BLE001
                pass

    # v2.2.21: is this plan a REVISION?
    #
    # A revision plan names the subtask it replaces in
    # ``spec.revision_of`` and carries the QC notes in
    # ``spec.qc_feedback``. The plan lock exists to stop a duplicate
    # INITIAL plan, but it was also blocking revisions: the lock was
    # never released, so the COO's revision submit_plan always came
    # back "already_submitted" and no replacement subtask was ever
    # created. Live symptom: task 5f811c3b's QC ruled nine times on
    # the same unchanged file, because the revision loop could not
    # run and the QC kept being asked to look at the same bytes.
    is_revision = any(
        isinstance(it, dict)
        and isinstance(it.get("spec"), dict)
        and str(it["spec"].get("revision_of") or "")
        for it in (plan_items or [])
    )
    revision_targets = {
        str(it["spec"]["revision_of"])
        for it in (plan_items or [])
        if isinstance(it, dict)
        and isinstance(it.get("spec"), dict)
        and str(it["spec"].get("revision_of") or "")
    }

    # v2.2.24: INFER the revision from the task, not from the model.
    #
    # The kernel knows which subtasks failed and why. The COO prompt
    # says a replacement subtask must carry spec.revision_of, but a
    # model that omits it produced a plan the plan lock then refused:
    # no revision, and the job sat in qc_review with a failed subtask
    # (task e0674fb2). The kernel must not depend on the model
    # remembering a field.
    #
    # The signal is the output_path: a replacement subtask MUST target
    # the same file as the subtask it replaces. So if this plan has an
    # item whose output_path matches a FAILED subtask's output path,
    # it IS a revision -- whatever the model wrote in the spec.
    if not is_revision:
        try:
            failed_subs = [
                s for s in ctx.tasks.all_subtasks(parent_id=task_id)
                if s.state == "failed"     # SubtaskState is a str Enum
            ]
        except Exception:  # noqa: BLE001
            failed_subs = []
        for item in (plan_items or []):
            if not isinstance(item, dict):
                continue
            ispec = item.get("spec") or {}
            if not isinstance(ispec, dict):
                continue
            # v2.2.153: BOTH sides are read by the ONE reader. The plan
            # puts its path in ``spec.output_path`` or in
            # ``spec.requirements.output_path``, and the failed piece's
            # path is in the same two places -- so reading only the first
            # one made this comparison compare two EMPTY strings and
            # never match. Live: task cfc2db7b. The failed Copywriter's
            # file was ``tips-copy.md`` and the replacement plan named
            # the same file, and the kernel called the plan a duplicate
            # of the locked plan.
            out_path = piece_output_path(
                ispec, str(item.get("output_path") or ""))
            # v2.2.291. THE FILE IS THE PATH INSIDE THE JOB FOLDER, AND
            # EVERY FAILED PIECE THAT OWNED IT IS REPLACED.
            #
            # The reader is ``failed_pieces_for_a_file`` -- one reader
            # for one contract -- and the reason it exists is in that
            # function's docstring: the comparison used to be by
            # BASENAME, and one file can have SEVERAL failed attempts.
            # Replacing only the first left the others FAILED, and the
            # ship gate skips a job on a failed piece, so the job could
            # neither ship nor fail.
            owned_by = failed_pieces_for_a_file(
                task_id, failed_subs, out_path)
            if not owned_by:
                continue
            is_revision = True
            # The most recent attempt is the direct predecessor -- the one
            # the worker is replacing -- and every earlier attempt for the
            # same file is superseded with it.
            for fs in owned_by:
                revision_targets.add(fs.id)
            fs = owned_by[-1]
            # Stamp it on the item so the rest of the flow
            # (and the worker) sees it too.
            ispec["revision_of"] = fs.id
            if not ispec.get("qc_feedback"):
                # v2.2.239. THE NOTES MUST DESCRIBE THE FILE ON
                # DISK, HERE TOO.
                #
                # This path stamped the failed piece's own
                # ``last_notes`` -- the reviewer's verdict on the
                # version that piece wrote -- with no word about
                # whether that version is still on disk. The ONE
                # reader (``paths.piece_redo_notes``) now answers
                # that question, and it also says when the file
                # has moved on, so the worker is not sent to
                # re-fix bytes that are already gone.
                #
                # Live proof -- the Neuragreet web-app job
                # (13f6a6c9), measured on the v2.2.237 build: the
                # replacement piece carried the reviewer's real
                # verdict ("four defects remain") but told the
                # worker "the file on disk is the version that was
                # rejected", which it was not -- the four defects
                # were already fixed in the file on disk.
                try:
                    from .paths import piece_redo_notes
                    _hash = _file_content_hash(
                        str(getattr(ctx, "company_id", "") or ""),
                        str(task_id or ""), out_path)
                except Exception:  # noqa: BLE001
                    _hash = ""
                try:
                    ispec["qc_feedback"] = piece_redo_notes(
                        ctx.tasks, str(task_id or ""), fs.id,
                        current_hash=_hash)
                except Exception:  # noqa: BLE001
                    ispec["qc_feedback"] = fs.last_notes
            log.info(
                "submit_plan: inferred a revision of subtask %s "
                "(the plan reuses its output_path)",
                fs.id[:8],
            )
            if len(owned_by) > 1:
                # v2.2.291. Every earlier attempt at the SAME file is
                # superseded with it -- otherwise one of them stays
                # FAILED and the ship gate skips the job for ever.
                log.info(
                    "submit_plan: the revision also replaces %d earlier "
                    "failed attempt(s) of the same file: %s",
                    len(owned_by) - 1,
                    ", ".join(s.id[:8] for s in owned_by[:-1]),
                )
            if is_revision:
                break

    # Idempotency: if a plan is already locked for this task, return
    # the existing plan ids. A revision plan is exempt: it is a
    # deliberate re-plan, not a duplicate.
    #
    # v2.2.304. AND A BATCH IS EXEMPT TOO. The plan lock waits for the
    # plan that COVERS the brief: while the brief still owes files, a
    # call that adds those files is a batch, not a duplicate. The
    # customer's LumiGreet job (3f32a037) declares twenty-eight files,
    # and one tool call could not carry them all.
    existing_plan: list[dict[str, Any]] = []
    is_batch = False
    if ctx.bus.is_plan_locked(task_id) and not is_revision:
        existing = ctx.bus.get_existing_plan(task_id) or []
        if _batch_items_for_a_job(ctx, task_id, plan_items):
            is_batch = True
            existing_plan = list(existing)
            log.info(
                "submit_plan: task %s is adding a BATCH to a plan of %d "
                "piece(s) -- the brief still owes files",
                str(task_id)[:8], len(existing))
        else:
            return _refuse_locked_plan(task_id, ctx, existing)

    # Clear planning_active so the CEO can re-delegate if the plan
    # is later rejected.
    ctx.bus.clear_planning_active(task_id)

    from .task import Subtask, SubtaskState

    # v2.2.163. The roles that exist are read BEFORE the validation loop,
    # because a refusal that names the way out needs them.
    #
    # Live proof: the user's Neuragreet job (7104eb60) on the deployed
    # v2.2.161 build. The COO's plan was refused with
    # "subtasks[3] requires 'assigned_to'" -- which names the piece and
    # nothing else. The COO could not have known which roles this
    # company staffs, and the kernel knows. A refusal that says how to
    # fix it is a CORRECTION, not a dead end (v2.2.153).
    live = _live_roles(ctx)

    # v2.2.358. ONE PIECE OWNS ONE FILE, AND THE PLAN SAYS WHICH FILE.
    #
    # The check runs BEFORE any piece is created, so a refused plan has
    # nothing to roll back: nothing started, and the COO can re-plan.
    folder_shaped = _plan_items_that_name_a_folder(plan_items, str(task_id))
    if folder_shaped:
        return _refuse_a_plan_that_names_folders(ctx, task_id, folder_shaped)

    # Phase 1: validate the whole list
    valid_items = []
    for idx, item in enumerate(plan_items):
        if not isinstance(item, dict):
            return {"error": f"subtasks[{idx}] must be a dict",
                    "refused": "plan_item_not_a_dict",
                    "correctable": True}
        if not item.get("title"):
            return {"error": f"subtasks[{idx}] requires 'title'",
                    "refused": "plan_item_no_title",
                    "correctable": True}
        # v2.2.261. A SPEC THAT IS NOT A DICT IS A NOTE, NOT A CRASH.
        #
        # The model put its instruction in the wrong field: the plan
        # item's "spec" was the string "URGENT - the manifest still on
        # disk is the OLD rejected revision. Overwrite it now with
        # write_file...". The piece was stored with that string as its
        # spec, and every reader that expected a dict raised -- and the
        # rescue planner raised with them, so the job's only recovery
        # route was closed.
        #
        # So the text is KEPT -- it is the instruction for the worker --
        # and it is kept where the kernel reads instructions from.
        _spec = item.get("spec")
        if _spec is not None and not isinstance(_spec, dict):
            item["spec"] = {"brief": str(_spec)}
        if not item.get("assigned_to"):
            legal = role_roster.assignable_roles(live) if live else []
            return {
                "error": f"subtasks[{idx}] requires 'assigned_to'",
                # v2.2.214. THE MARKER.
                #
                # A refusal is a correction, not an error, and the
                # stuck-on-errors guard must leave the model alone
                # while it fixes its plan. The house says "every
                # refusal carries it"; this one did not, so four
                # corrections killed the turn and the job never got a
                # plan. Live: the LumiGreet job 69d124c5.
                "refused": "plan_item_no_role",
                "correctable": True,
                "assignable_roles": list(legal),
                "note": (
                    "Every piece needs a role that has an agent in this "
                    "company. Assign subtasks[%d] to one of: %s. The brief "
                    "is already in the job, so each piece's spec only needs "
                    "its own instructions." % (idx, ", ".join(legal) or "(none)")
                ),
            }
        if item.get("spec") is None:
            return {"error": f"subtasks[{idx}] requires 'spec'",
                    "refused": "plan_item_no_spec",
                    "correctable": True}
        # v2.2.216. THE ROLE IS SPELLED THE WAY THE ROSTER SPELLS IT.
        #
        # The bus delivers a message to the queues of a role's CURRENT
        # subscribers, and a subscription is keyed by the EXACT role name.
        # So a piece assigned to "designer" is published to a role nobody
        # holds: the message is written to the log and DROPPED, and the
        # piece sits in READY with nobody working on it.
        #
        # Live proof -- the LumiGreet job (69d124c5), 2026-10-27: the
        # COO's plan at 23:20 assigned three pieces to "designer" and
        # "programmer". ``role_exists`` compares case-insensitively, so
        # the plan was ACCEPTED -- and then those three pieces
        # (fcb7106e styles.css, 8fe3e38d manifest.webmanifest, 5e94640f
        # sw.js) were never picked up by anybody, while the job sat on
        # files nobody was working on.
        #
        # So the role is stored the way the roster spells it: the piece
        # record, the customer panel and the dispatch all say the same
        # thing, and the assignment reaches the agent that exists.
        canonical = role_roster.canonical_role(
            str(item.get("assigned_to") or ""), live)
        if canonical and canonical != str(item.get("assigned_to") or ""):
            item["assigned_to"] = canonical
        valid_items.append(item)

    # v2.2.349. A PLAN ITEM MAY NOT CLAIM A FILE THE BRIEF DOES NOT
    # DECLARE.
    #
    # The offending ITEM is dropped and the rest of the plan is created --
    # see ``_drop_items_that_claim_an_undeclared_file`` for why the item
    # and not the plan.
    valid_items, dropped_items, declared_files = (
        _drop_items_that_claim_an_undeclared_file(ctx, task_id, valid_items))
    if dropped_items:
        try:
            ctx.bus.crutch_counters["undeclared_file_dropped"] = (
                int(ctx.bus.crutch_counters.get("undeclared_file_dropped", 0))
                + len(dropped_items))
        except Exception:  # noqa: BLE001
            pass
        if not valid_items:
            # Every piece of the plan claimed a file the brief does not
            # declare. The plan is a CORRECTION, not a dead end: it says
            # what the brief asks for, so the COO can re-plan in one more
            # turn.
            #
            # v2.2.354. A DOCUMENT JOB IS REFUSED IN ITS OWN WORDS. The
            # answer a document job needs is "one piece, and it owns this
            # one file" -- not "one piece per declared file", which for a
            # document is the same advice with a hat on.
            try:
                _parent_now = ctx.tasks.get(str(task_id or ""))
                _document_now = job_is_a_document(
                    getattr(_parent_now, "spec", None) or {})
            except Exception:  # noqa: BLE001 -- a plan must never crash
                _document_now = False
            if _document_now:
                _refusal = (
                    "the plan was refused: this brief declares ONE file "
                    "(%s) and no piece of the plan owns it, so NOTHING was "
                    "started. A document job has ONE owner: a piece whose "
                    "output_path is exactly that file. Do NOT plan side "
                    "files, drafts or a second owner -- and a revision "
                    "rewrites the file IN PLACE (the same output_path)."
                    % ", ".join(declared_files)
                )
            else:
                _refusal = (
                    "the plan was refused: every piece of it claims a file "
                    "this brief does not declare, so NOTHING was started. "
                    "The brief declares: %s. Write one piece per declared "
                    "file, and rewrite a file IN PLACE when a piece is "
                    "revised (the same output_path) -- a revision does not "
                    "create a new file name."
                    % ", ".join(declared_files)
                )
            return {
                "error": _refusal,
                "refused": "every_piece_claimed_an_undeclared_file",
                "correctable": True,
                "declared_files": list(declared_files),
                "dropped_items": dropped_items,
            }

    # v2.2.46: refuse a plan that assigns work to a role with no agent.
    #
    # A plan is atomic -- one call creates every subtask -- so the
    # refusal names EVERY bad role, not the first one. Fixing them one
    # at a time would burn a turn per role, and the COO would keep
    # rediscovering the same hole.
    # v2.2.209. A PIECE IS NEVER HANDED TO AN ORCHESTRATOR.
    #
    # ``agentkernel.roster`` says it in so many words: "the CEO, CFO,
    # COO, QC and Sales talk to each other, they do not get work handed
    # to them." The rule was written down and never enforced -- the
    # check below only asked whether the role HAS an agent, and QC
    # does.
    #
    # So a plan could hand a piece to the REVIEWER. That is a deadlock,
    # not a plan: the kernel routes a finished piece to QC by itself,
    # so a piece assigned to QC is a piece waiting for a verdict on
    # itself. The QC role wakes up, hunts for the piece it should rule
    # on, finds only itself, and the job dies.
    #
    # Live proof -- the LumiGreet job (8205de8f), 2026-10-27: the COO's
    # plan had an Engineer piece and a "QC: verify the deliverable"
    # piece. The Engineer wrote the files, the QC piece woke up, and the
    # job ended "failed" with the reason "Probing for the copywriter
    # subtask id so I can record the QC verdict."
    #
    # The check does NOT need the live roster: an orchestrator is an
    # orchestrator whether or not this company staffs one, and the
    # reviewer's own name does not depend on who is subscribed.
    orchestrator_bad: dict[str, list[int]] = {}
    for idx, item in enumerate(valid_items):
        role = str(item.get("assigned_to") or "")
        if role.lower() in {r.lower() for r in role_roster.ORCHESTRATOR_ROLES}:
            orchestrator_bad.setdefault(role, []).append(idx)
    if orchestrator_bad:
        legal = role_roster.assignable_roles(live)
        try:
            ctx.bus.crutch_counters["orchestrator_assignment_refused"] += 1
        except Exception:  # noqa: BLE001
            pass
        details = "; ".join(
            f"'{role}' (subtask {idxs[0]}"
            + (f" and {len(idxs) - 1} more" if len(idxs) > 1 else "")
            + ")"
            for role, idxs in sorted(orchestrator_bad.items())
        )
        return {
            "error": (
                f"{len(orchestrator_bad)} piece(s) in this plan are "
                f"assigned to an orchestrator: {details}. The reviewer is "
                f"not a worker -- the kernel sends every finished piece to "
                f"it by itself, so a piece assigned to it would wait for a "
                f"verdict on itself. Give that work to one of: "
                f"{', '.join(legal) if legal else '(none)'}, and leave the "
                f"review out of the plan."
            ),
            "correctable": True,
            # v2.2.214. THE MARKER -- see above.
            "refused": "plan_orchestrator_piece",
            "orchestrator_roles": sorted(orchestrator_bad),
            "assignable_roles": legal,
        }

    # v2.2.213. ONE PIECE DOES NOT OWN FOUR FILES.
    #
    # A piece that owns too many files cannot be finished inside a turn,
    # and the job dies with nothing to show. Twice, live, on
    # 2026-10-27: one piece owned all six files and the Engineer hit
    # the tool cap with five written; the Programmer's piece owned four
    # and its model call was cut by the turn budget.
    #
    # The claim is read by ``paths.piece_claimed_files`` -- the ONE
    # reader -- and the refusal is CORRECTABLE, so the COO can split
    # the plan in the same turn and the job carries on.
    try:
        declared_now: list[str] = []
        try:
            task_now = ctx.tasks.get(task_id) if task_id else None
            spec_now = (getattr(task_now, "spec", None) or {})
            declared_now = list(
                (spec_now.get("deliverable_spec") or {})
                .get("required_files") or [])
        except Exception:  # noqa: BLE001
            declared_now = []
        if declared_now:
            too_broad: list[tuple[int, list[str]]] = []
            for idx, item in enumerate(valid_items):
                claims = piece_claimed_files(
                    item.get("spec") or {}, declared_now)
                if len(claims) > 2:
                    too_broad.append((idx, claims))
            if too_broad:
                try:
                    ctx.bus.crutch_counters["piece_too_broad_refused"] += 1
                except Exception:  # noqa: BLE001
                    pass
                details = "; ".join(
                    "subtasks[%d] claims %d files (%s)"
                    % (idx, len(claims), ", ".join(claims))
                    for idx, claims in too_broad)
                return {
                    "error": (
                        f"{details}. One piece owns at most two of the "
                        f"files this job must deliver -- a piece that owns "
                        f"four cannot be finished inside a turn, and the "
                        f"job dies with nothing to show. Split the work: "
                        f"one piece per file (or two), each with its own "
                        f"brief, and list what each piece owns."
                    ),
                    "correctable": True,
                    # v2.2.214. THE MARKER -- see above.
                    "refused": "plan_piece_too_broad",
                    "declared_files": declared_now,
                }
    except Exception:  # noqa: BLE001
        log.exception("could not check the breadth of the plan")
    if live:
        bad: dict[str, list[int]] = {}
        for idx, item in enumerate(valid_items):
            role = str(item.get("assigned_to") or "")
            if not role_roster.role_exists(role, live):
                bad.setdefault(role, []).append(idx)
        if bad:
            legal = role_roster.assignable_roles(live)
            try:
                ctx.bus.crutch_counters["assignment_refused"] += 1
            except Exception:  # noqa: BLE001
                pass
            details = "; ".join(
                f"'{role}' (subtask {idxs[0]}"
                + (f" and {len(idxs) - 1} more" if len(idxs) > 1 else "")
                + ")"
                for role, idxs in sorted(bad.items())
            )
            return {
                "error": (
                    f"{len(bad)} role(s) in this plan have no agent in this "
                    f"company: {details}. That work could never start. "
                    f"Assign one of: {', '.join(legal) if legal else '(none)'}. "
                    f"Re-plan with roles from that list."
                ),
                "unassignable_roles": sorted(bad),
                "assignable_roles": legal,
                # v2.2.214. THE MARKER -- see above.
                "refused": "plan_role_no_agent",
                "correctable": True,
            }

    # Phase 1.5: reject duplicate titles (case-insensitive) within the
    # same plan. This catches the "model rewrote the same plan twice
    # with slight variations" failure mode.
    seen_titles: dict[str, int] = {}
    for idx, item in enumerate(valid_items):
        t = (item.get("title") or "").strip().lower()
        if t in seen_titles:
            return {
                "error": (
                    f"duplicate title '{item.get('title')}' in plan "
                    f"(also at index {seen_titles[t]}). Each subtask "
                    f"must have a unique title."
                )
            }
        seen_titles[t] = idx

    # v2.2.304. THE PLAN DOES NOT REPEAT THE BRIEF.
    #
    # Live, on the deployed v2.2.303 build: the customer's LumiGreet job
    # (3f32a037) declares TWENTY-EIGHT files, and the COO's card said to
    # put `"brief": <full brief>` in EVERY subtask. The brief is 5,936
    # characters, so one tool call had to carry it twenty-eight times --
    # about 240 KB of JSON. The provider could not deliver it: the call
    # came back with no arguments, and the job never started.
    #
    # The job ALREADY carries the brief, and the kernel already knows it.
    # So the kernel hands each piece the job's brief, and the COO's plan
    # carries only what only the COO knows: the assignment, the
    # requirements, the risks, the inputs, the output_path, and the
    # shared brief.
    #
    # The shared brief is ONE thing, written once. The COO's own rule
    # says "write a shared_brief once and put it identically in every
    # subtask spec" -- so the kernel does the putting.
    try:
        from . import brief as brief_contract
        _parent = ctx.tasks.get(str(task_id or ""))
        _job_brief = brief_contract.brief_text(
            getattr(_parent, "spec", None) or {})
    except Exception:  # noqa: BLE001 -- the plan must never crash
        log.exception("could not read the brief of %s", str(task_id)[:8])
        _job_brief = ""
    _shared_brief = ""
    for _it in valid_items:
        _sp = _it.get("spec") if isinstance(_it.get("spec"), dict) else {}
        _sb = _sp.get("shared_brief")
        if isinstance(_sb, str) and _sb.strip():
            _shared_brief = _sb
            break
    if (_job_brief or _shared_brief) and not is_revision:
        for _it in valid_items:
            _sp = _it.get("spec")
            if not isinstance(_sp, dict):
                continue
            if _job_brief and not str(_sp.get("brief") or "").strip():
                _sp["brief"] = _job_brief
            if _shared_brief and not str(_sp.get("shared_brief") or "").strip():
                _sp["shared_brief"] = _shared_brief

    # v2.2.313. A PLAN MAY NOT PLAN A FILE THAT A WORKING PIECE OWNS.
    #
    # The plan is applied to the job's pieces BEFORE anything is created,
    # so a plan that names a file a worker is writing does not take that
    # file away from it. The kernel's OWN rescue plan already obeyed
    # this (v2.2.202); the model's plan did not, and the two paths
    # disagreed about one contract.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured on
    # the v2.2.312 build, 2026-11-22: a re-plan superseded twenty
    # RUNNING pieces and every worker was told "your subtask is
    # superseded; there is nothing left to do on it". The job's file
    # count did not move for fifteen minutes.
    try:
        valid_items, _dropped_targets = _plan_items_for_files_a_working_piece_owns(
            valid_items, ctx, task_id)
        # The pieces a dropped item named are NOT superseded: the plan no
        # longer has an item for them, and a piece that is still working
        # keeps its file.
        revision_targets -= set(_dropped_targets)
    except Exception:  # noqa: BLE001
        log.exception("submit_plan: could not keep the live work's files "
                      "out of the plan for %s", str(task_id)[:8])
    # v2.2.337. A PLAN MAY NOT PLAN WORK FOR A FILE THAT IS NOT OWED.
    #
    # The check above keeps the work in FLIGHT out of the plan. This one
    # keeps work that was never OWED out of it: a file that is whole on
    # disk and that nobody has asked to change.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    # deployed v2.2.335 build, 2026-11-23: all thirty declared files were
    # whole on disk, and one plan superseded eighteen pieces in a single
    # second -- every one of them for a file nobody had complained about.
    # The job reached 1,391 pieces without one of them changing.
    try:
        valid_items, _not_owed_targets = _plan_items_for_files_that_are_not_owed(
            valid_items, ctx, task_id)
        revision_targets -= set(_not_owed_targets)
    except Exception:  # noqa: BLE001
        log.exception("submit_plan: could not keep the work that is not owed "
                      "out of the plan for %s", str(task_id)[:8])

    # Phase 2: create all subtasks (in memory, not yet dispatched).
    # We translate `depends_on_titles` (human-readable) to
    # `depends_on` (id-based) after all subtasks exist.
    created: list[tuple[Subtask, dict]] = []
    title_to_sub: dict[str, Subtask] = {}
    # Pre-collect existing subtasks for keyword-overlap dedupe
    existing_for_dedupe = list(ctx.tasks.all_subtasks(parent_id=task_id))
    for item in valid_items:
        # v3.6: idempotency on create_subtask — if a subtask with the
        # same (parent, role, normalized title) already exists, reuse
        # it instead of creating a duplicate. Also dedupe on
        # high keyword overlap.
        norm_title = (item.get("title") or "").strip().lower()
        new_words = set(w for w in norm_title.split()
                        if len(w) > 2 and w not in _DEDUPE_STOPWORDS)
        # v2.2.259. A PLAN ITEM THAT REVISES A PIECE CREATES A NEW PIECE.
        #
        # The dedupe below exists to avoid a DUPLICATE of a piece that is
        # already there. A revision is not a duplicate: it is a NEW
        # attempt at work that was already tried, and it has to be a new
        # piece or the revision does nothing at all.
        #
        # The plan reused a piece that had already PASSED -- and the READY
        # transition is refused for a passed piece ("the piece is passed
        # and may not start again") -- so the plan dispatched NOTHING and
        # the resume said "the job cannot resume in place".
        #
        # Live proof -- the LumiGreet job (8d350c8a), 2026-10-29:
        #
        #   the replacement plan for 8d350c8a dispatched nothing
        #   (b268c2ab, 086d7ac8, 5002f385, 181fc671): the job cannot
        #   resume in place
        #
        # The job sat parked, and the only route that moves it -- the
        # customer's own resume -- could not. That is the whole of
        # "the customer asked for the job to carry on and the product
        # said no".
        #
        # And the rule is NARROW on purpose: it applies to a plan item
        # that names the piece it REPLACES, and to nothing else. A fresh
        # plan -- one that names no piece -- still reuses the work that
        # is done, so a plan never redoes a file for nothing.
        _revises = str((item.get("spec") or {}).get("revision_of") or "")
        existing = None
        for s in existing_for_dedupe:
            if _revises:
                # A revision is a NEW attempt. Never a reuse.
                break
            # v2.2.21: the subtask a revision replaces must NOT be
            # reused. It has the same role and (usually) the same title
            # as the replacement, so the dedupe below would happily
            # return the failed subtask -- and the revision would
            # silently do nothing.
            if s.id in revision_targets:
                continue
            # v2.2.57: a FAILED piece is never "the same piece".
            #
            # The dedupe exists to avoid creating a DUPLICATE of a piece
            # that is already there. A failed piece is not a duplicate:
            # it is an attempt that the QC rejected, and the plan that
            # asks for that work again is a REVISION. Reusing it made
            # the revision silently do nothing -- the plan "succeeded",
            # the failed piece stayed failed, and the job could neither
            # ship nor fail.
            #
            # Live symptom: the first landing-page run (f409f69e). The
            # COO re-planned "Build the page" for the Programmer; the
            # old piece was titled "the Programmer piece"; the two
            # titles shared the word "the", the overlap ratio was 0.33,
            # and the plan REUSED the failed piece instead of replacing
            # it.
            if s.state == SubtaskState.FAILED:
                continue
            # v2.2.128: a SUPERSEDED piece is never "the same piece"
            # either.
            #
            # A superseded piece is one that a PREVIOUS revision
            # already replaced. It is history, exactly like a failed
            # piece: the plan that names that work again is asking for
            # the work to be DONE AGAIN, so reusing the replaced piece
            # made the revision do nothing at all.
            #
            # Live symptom: task cbc59594. The COO's third plan said
            # "revision of writer618f74a8". The dedupe skipped that
            # piece (it was in revision_targets) and skipped the
            # FAILED pieces, but it matched the SUPERSEDED piece
            # 778381a7 on title-word overlap -- 0.83, over the 0.3
            # threshold. So ``existing`` was the superseded piece, NO
            # new piece was created, and the job was left with ZERO
            # live pieces, which the auto-deliver watchdog then
            # shipped.
            if s.state == SubtaskState.SUPERSEDED:
                continue
            if s.assigned_to.lower() != item["assigned_to"].lower():
                continue
            # v2.2.241. TWO ITEMS THAT WRITE DIFFERENT FILES ARE NOT THE
            # SAME PIECE.
            #
            # The dedupe decides "the same piece" on title-word overlap.
            # A title that ends in boilerplate -- "X -- owed by the job
            # (no owner)" -- shares every word of that boilerplate with
            # every other title of the same shape, so the overlap was 0.8
            # across pieces that write COMPLETELY DIFFERENT files. The
            # plan's twenty-six items all landed on ONE piece, and the
            # plan dispatched nothing.
            #
            # Live proof -- the LumiGreet job (8d350c8a), measured on the
            # v2.2.240 build: "submit_plan: reused subtask e4516d9c now
            # carries the plan's newest spec" twenty-six times, then
            # "refused to dispatch subtask e4516d9c -- the READY
            # transition was refused (state=passed)". The job sat with
            # twenty-six files owed and no plan that could move.
            _new_file = str(piece_spec(item).get("output_path")
                            or item.get("output_path") or "")
            _ex_file = str(piece_spec(s).get("output_path") or "")
            if not _same_declared_file(_new_file, _ex_file):
                continue
            ex_norm = (s.title or "").strip().lower()
            if ex_norm == norm_title:
                existing = s
                break
            ex_words = set(w for w in ex_norm.split()
                           if len(w) > 2 and w not in _DEDUPE_STOPWORDS)
            if not new_words or not ex_words:
                continue
            overlap = len(new_words & ex_words)
            ratio = overlap / max(len(new_words), len(ex_words))
            if ratio >= 0.3:
                existing = s
                break
        if existing is not None:
            # v2.2.128: a REUSED piece must carry the NEWEST QC verdict.
            #
            # The reused piece's own spec is what gets dispatched, so
            # without this merge the plan's freshest ``qc_feedback``
            # -- the reviewer's most recent, corrected notes -- was
            # thrown away and the worker was sent back to the notes
            # of an earlier review.
            #
            # Live symptom: task cbc59594. The third dispatch carried
            # the FIRST QC's 1,668 characters of notes instead of the
            # SECOND QC's 2,433 characters.
            merged = _merge_plan_spec(existing.spec or {},
                                      item.get("spec") or {})
            if merged != (existing.spec or {}):
                existing.spec = merged
                ctx.tasks.save_subtask(existing)
                log.info(
                    "submit_plan: reused subtask %s now carries the "
                    "plan's newest spec (qc_feedback %s chars)",
                    existing.id[:8], len(str(merged.get("qc_feedback") or "")),
                )
            created.append((existing, item))
            title_to_sub[norm_title] = existing
            continue
        sub = Subtask.new(
            parent_id=task_id,
            assigned_to=item["assigned_to"],
            title=item["title"],
            # v2.2.9: pin the task's declared deliverable file name onto
            # the final subtask.
            #
            # v2.2.345. And a REPLACEMENT inherits the file of the piece
            # it replaces, so a piece can never be created with no path
            # at all -- a piece with no path owns nothing, cannot be
            # handed over, is invisible to the watchdog and blocks the
            # ship. See ``_inherit_the_replaced_piece_path``.
            # v2.2.352. THE INHERITANCE FIRST, THEN THE PIN.
            #
            # The pin moves a final piece onto the job's declared file,
            # and a REVISION owns the file of the piece it revises. The
            # inheritance only fills an EMPTY path, so when the pin ran
            # first it wrote the ENTRY onto the revision and the
            # revision inherited nothing -- and the worker was asked to
            # "revise the stylesheet" and handed the HTML.
            spec=_pin_deliverable_filename(
                _inherit_the_replaced_piece_path(
                    ctx,
                    task_id,
                    item.get("spec") or {},
                ),
                ctx.tasks.get(task_id),
                task_id,
                bool(item.get("final", False)),
            ),
            final=bool(item.get("final", False)),
            depends_on=item.get("depends_on") or [],
            # v2.2.21: a replacement subtask records what it replaces.
            supersedes=(str((item.get("spec") or {}).get("revision_of") or "")
                        or None),
        )
        ctx.tasks.save_subtask(sub)
        created.append((sub, item))
        title_to_sub[norm_title] = sub

    # v2.2.21: supersede the subtasks this revision replaces, so the
    # failed originals do not keep the task from shipping
    # (``_delivery_is_allowed`` and ``all_finals_passed`` ignore
    # superseded subtasks).
    #
    # v2.2.56: the dependencies are resolved FIRST, and a plan that
    # cannot resolve one is ROLLED BACK rather than half-created.
    #
    # The old order created the subtasks, then resolved the deps, then
    # returned an error -- so the error left the other subtasks created
    # but never dispatched, and the job sat there forever. A plan that
    # cannot be resolved is not a plan: it is rolled back whole, and the
    # COO is told what it may call the pieces.
    candidates: list[tuple[str, str, str]] = [
        (s.id, s.title or "", piece_spec(s).get("output_path", "") or "")
        for s, _item in created
    ]
    # v2.2.367. THE SHIPPERS ARE NOT WORK.
    #
    # The shipper waits for the pieces of the set (below), and a plan may
    # carry SEVERAL shippers -- the end-to-end test has two, and when the
    # shipper waited for every sibling the two waited for each other and
    # the job never delivered.
    #
    # A shipper is what the customer is given; it is not part of the work
    # the shipper waits for. So the shippers wait for the WORK, and not
    # for each other.
    final_ids: set[str] = {s.id for s, _item in created if bool(s.final)}
    if is_batch:
        # v2.2.304. A BATCH MAY DEPEND ON AN EARLIER BATCH. The shipper
        # of the package comes in the last batch and waits for the pieces
        # the earlier batches made, and a dependency it names is a title
        # from a batch that is already locked.
        try:
            _made = {s.id for s, _ in created}
            for s in ctx.tasks.all_subtasks(parent_id=task_id):
                if s.id in _made:
                    continue
                candidates.append((s.id, s.title or "",
                                   piece_spec(s).get("output_path", "") or ""))
                if bool(s.final):
                    final_ids.add(s.id)
        except Exception:  # noqa: BLE001
            log.exception("submit_plan: could not read the earlier pieces "
                          "of %s", str(task_id)[:8])
    for sub, item in created:
        siblings = [c for c in candidates if c[0] != sub.id]
        wanted: list[str] = []
        raw_deps = list(sub.depends_on or [])
        title_deps = list(item.get("depends_on_titles") or [])
        for dep in raw_deps:
            hit = _resolve_dependency(dep, siblings)
            if hit is None:
                hit = _resolve_dependency(dep, candidates)
            if hit is None:
                return _reject_unresolvable_plan(
                    ctx, created, sub, dep, candidates)
            wanted.append(hit)
        for dep in title_deps:
            hit = _resolve_dependency(dep, siblings)
            if hit is None:
                return _reject_unresolvable_plan(
                    ctx, created, sub, dep, candidates)
            wanted.append(hit)
        # v2.2.347. A PIECE MAY NOT DEPEND ON ITSELF.
        #
        # The resolver falls back to the whole candidate list -- which
        # includes the piece being resolved -- so a dependency that names
        # the piece's own title or file can resolve to the piece itself.
        # A piece that waits for itself can never be ready: its
        # dependency is not PASSED until the piece passes, and the piece
        # does not start until its dependency is met. The piece waits for
        # ever and the job waits with it.
        #
        # Live proof -- the Beacon & Form eval job (aaac9fdc), measured
        # on the build that ships, 2026-11-25: the piece a242dc9c --
        # the last shipper the job had -- carried ITSELF in its own
        # depends_on. It was never ready, it never ran, and nothing said
        # so.
        if sub.id in wanted:
            log.warning(
                "submit_plan: the piece %s would depend on ITSELF -- the "
                "self-dependency is dropped", sub.id[:8])
            wanted = [d for d in wanted if d != sub.id]
        # v2.2.367. THE SHIPPER IS HANDED THE FINISHED SET.
        #
        # A final piece merges the finished files and reports the folder,
        # so it may not run before they exist. The plan may say what it
        # waits for; when it says nothing, the kernel supplies the
        # dependency it obviously means.
        #
        # Live proof -- the operator's own job (17f01626), measured on the
        # deployed v2.2.366 build, 2026-11-30: the Integrator's pieces
        # named no dependency, so the shipper ran FIRST -- before the six
        # files existed -- and it auto-failed with "think_and_act exited
        # via stuck detection with no tool calls completed". The job sat
        # in qc_review with files on disk and no way to ship.
        if sub.final and not wanted:
            wanted = [c[0] for c in siblings if c[0] not in final_ids]
            if wanted:
                log.info(
                    "submit_plan: the shipper %s waits for the %d piece(s) "
                    "of the set -- it merges the finished files",
                    sub.id[:8], len(wanted))
        sub.depends_on = wanted
        ctx.tasks.save_subtask(sub)

    if revision_targets:
        from .task import SubtaskState as _SS
        # v2.2.132. THE REPLACEMENT OF A PIECE IS KNOWN HERE, so the
        # DEPENDENTS can be told about it.
        #
        # The deadlock this closes. A piece B may depend on a piece A.
        # ``Subtask.is_ready`` says B is ready when every dependency is
        # PASSED. When the QC rejects A, A is superseded by a NEW piece
        # A' -- a different id -- and A becomes SUPERSEDED, which is
        # terminal and is NOT PASSED. So B waits for A forever: A can
        # never pass again, and A' is not A. ``_release_dependents``
        # looks for siblings whose ``depends_on`` names the piece that
        # just passed, so when A' passes it does not find B. B stays
        # BLOCKED for ever and the job can never ship.
        #
        # In a graph runtime this is the conditional edge: the edge B
        # -> A has to FOLLOW the revision. Here the edge is a field, so
        # the edge is REDIRECTED.
        replacement_for: dict[str, str] = {}
        for sub, item in created:
            spec = item.get("spec") or {}
            rev_of = str(spec.get("revision_of") or "")
            if rev_of:
                replacement_for[rev_of] = sub.id

        for old in ctx.tasks.all_subtasks(parent_id=task_id):
            if old.id not in revision_targets:
                continue
            if old.state == _SS.SUPERSEDED:
                continue
            # v2.2.323. A PIECE THAT IS NOT OVER OWNS ITS FILE.
            #
            # The v2.2.263 path below already says this -- "Only a piece
            # that is OVER is superseded this way. A piece that is still
            # working owns the file until it is done (v2.2.202)" -- and this
            # path did not, so the two paths disagreed about one contract
            # and the disagreeing one ended live workers' turns.
            #
            # Live proof -- the customer's LumiGreet job (44c4247c), measured
            # on the deployed v2.2.322 build, 2026-11-22: three READY pieces
            # were superseded, a worker picked one up a second later, and
            # the kernel ended its turn --
            #
            #     turn complete: Programmer's subtask af4dc971 is superseded;
            #     ending turn.
            #
            # The file was never written, the hand-over was refused, the
            # piece failed, the file was owed again, and the round repeated.
            # 696 pieces had been superseded by then.
            if old.state in (_SS.READY, _SS.RUNNING, _SS.IN_QC,
                             _SS.BLOCKED):
                log.info(
                    "submit_plan: the piece %s is still working -- it keeps "
                    "its file and is not superseded", old.id[:8])
                continue
            was = old.state.value
            old.state = _SS.SUPERSEDED
            old.updated_at = time.time()
            old.history.append({
                "at": time.time(), "from": was,
                "to": _SS.SUPERSEDED.value, "by": "kernel",
                "note": "replaced by a revision subtask",
            })
            ctx.tasks.save_subtask(old)
            log.info("submit_plan: superseded subtask %s (replaced by a revision)",
                     old.id[:8])

        # v2.2.263. A NEW PIECE FOR A FILE TAKES THE FILE FROM THE PIECE
        # THAT OWNS IT.
        #
        # The plan named a file that a PASSED piece had already shipped,
        # and created a new piece for it. So the file had TWO owners: the
        # piece that shipped it, and the piece that was told to redo it.
        # The new owner wrote the file -- and the kernel refused it:
        #
        #     jobs/8d350c8a/.../frontend/index.html has already shipped:
        #     the QC passed that deliverable. A delivered file is final
        #     and must not be overwritten.
        #
        # So the new piece was told to do the one thing it could not do,
        # burned its turn, and failed -- and the job never moved.
        #
        # Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: five
        # files had two live pieces each, four of them "passed" and
        # "failed" side by side, and every write to them was refused.
        #
        # The piece that OWNS a file is the one that decides, and a new
        # piece for that file TAKES the file: the old owner is
        # superseded, exactly as the piece the plan names is. One file,
        # one owner.
        #
        # Only a piece that is OVER is superseded this way. A piece that
        # is still working owns the file until it is done (v2.2.202).
        def _owned_file_key(sub: Any) -> str:
            spec = getattr(sub, "spec", None)
            spec = spec if isinstance(spec, dict) else {}
            path = str(spec.get("output_path")
                       or getattr(sub, "deliverable_path", "") or "")
            if not path:
                return ""
            prefix = "jobs/%s/" % str(task_id or "")
            if prefix and path.startswith(prefix):
                path = path[len(prefix):]
            return path.strip().lower()

        _claimed_by = {}
        for sub, _item in created:
            key = _owned_file_key(sub)
            if key:
                _claimed_by.setdefault(key, sub.id)
        _created_ids = {s.id for s, _i in created}
        for old in ctx.tasks.all_subtasks(parent_id=task_id):
            if old.id in _created_ids:
                continue
            if old.state == _SS.SUPERSEDED:
                continue
            if old.state not in (SubtaskState.PASSED, SubtaskState.FAILED):
                continue
            key = _owned_file_key(old)
            new_id = _claimed_by.get(key)
            if not key or not new_id or new_id == old.id:
                continue
            was = old.state.value
            old.state = _SS.SUPERSEDED
            old.updated_at = time.time()
            old.history.append({
                "at": time.time(), "from": was,
                "to": _SS.SUPERSEDED.value, "by": "kernel",
                "note": ("replaced by the new piece that owns this file "
                         "(%s)" % new_id[:8]),
            })
            ctx.tasks.save_subtask(old)
            log.info(
                "submit_plan: superseded subtask %s -- the new piece %s "
                "owns its file now", old.id[:8], new_id[:8])

        if replacement_for:
            _redirect_dependents_after_revision(
                ctx, task_id, replacement_for)

    # Phase 2.5 was: translate `depends_on_titles` to ids. v2.2.56
    # moved that translation ABOVE, into the single resolution pass, so
    # there is one place that resolves a dependency name and one place
    # that refuses a plan it cannot resolve. Two readers of a
    # dependency name is how the two disagreed.

    # Phase 3: validate deps now that all subtasks exist. v3.8.1:
    # auto-resolve deps that look like file paths ("01-categorized.csv")
    # by matching to a sibling subtask's output_path basename. If a dep
    # is a human title ("the categorizer step"), match by title.
    all_subs = {s.id: s for s in ctx.tasks.all_subtasks(parent_id=task_id)}
    for sub, _ in created:
        new_deps = []
        for dep_id in (sub.depends_on or []):
            if dep_id in all_subs:
                new_deps.append(dep_id)
                continue
            # Try resolving as a file path basename
            dep_basename = dep_id.split("/")[-1] if "/" in dep_id else dep_id
            resolved = None
            for sib in all_subs.values():
                if sib.id == sub.id:
                    continue
                sib_out = piece_spec(sib).get("output_path", "")
                if sib_out and sib_out.split("/")[-1] == dep_basename:
                    resolved = sib.id
                    break
            if resolved is None:
                # Try title match (case-insensitive, contains)
                dep_lower = dep_id.lower()
                for sib in all_subs.values():
                    if sib.id == sub.id:
                        continue
                    if dep_lower in (sib.title or "").lower():
                        resolved = sib.id
                        break
            if resolved is not None:
                log.warning(
                    "submit_plan: resolved dep '%s' to subtask %s (file/title match)",
                    dep_id, resolved[:8],
                )
                new_deps.append(resolved)
            else:
                sub.transition(SubtaskState.FAILED, by="harness",
                               note=f"unknown dependency: {dep_id}")
                ctx.tasks.save_subtask(sub)
                return {
                    "error": f"unknown dependency: {dep_id}",
                    "subtask_id": sub.id,
                }
        sub.depends_on = new_deps
        ctx.tasks.save_subtask(sub)

    # v2.2.196. ONE FILE, ONE OWNER.
    #
    # The plan is corrected BEFORE anything is dispatched: a piece's file
    # is the declared file its title names, and a file two pieces name
    # belongs to the one that names it first.
    #
    # Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    # 2026-10-27: the COO's plan put index.html on two pieces at once,
    # and the one fixing the script carried a reviewer's notes about
    # app.js -- so a worker would have written the script over the page.
    try:
        _assign_the_files_the_pieces_claim(ctx, task_id, created)
    except Exception:  # noqa: BLE001
        log.exception("submit_plan: could not assign the files of %s",
                      str(task_id)[:8])

    # Phase 4: transition READY (where deps are satisfied) and dispatch
    dispatched: list[str] = []
    refused: list[dict[str, Any]] = []
    plan_record: list[dict] = []
    for sub, item in created:
        all_subs = {s.id: s for s in ctx.tasks.all_subtasks(parent_id=task_id)}
        if sub.is_ready(all_subs):
            # v2.2.128: a REFUSED transition is not a dispatch.
            #
            # ``Subtask.transition`` returns False when the piece may
            # not move -- a terminal piece (passed, failed or
            # superseded) does not go back to READY. The old code threw
            # the answer away and dispatched the piece anyway.
            #
            # Live symptom: task cbc59594. The piece the plan reused
            # was SUPERSEDED, so the READY transition was refused and
            # the piece stayed superseded -- and the kernel handed it
            # to a worker, which died at once with "subtask ... is
            # superseded; ending turn".
            if not sub.transition(SubtaskState.READY, by="harness",
                                  note="plan ready"):
                state = getattr(sub.state, "value", str(sub.state))
                refused.append({
                    "subtask_id": sub.id,
                    "title": sub.title,
                    "state": state,
                    "reason": (f"the piece is {state} and may not start "
                               "again"),
                })
                log.error(
                    "submit_plan: refused to dispatch subtask %s -- the "
                    "READY transition was refused (state=%s). The plan "
                    "does not dispatch it.",
                    sub.id[:8], state,
                )
            else:
                ctx.tasks.save_subtask(sub)
                # v2.2.192. ONE PUBLISHER, ONE ASSIGNMENT.
                #
                # This used to build its own message -- the ids, the title
                # and the spec -- while the kernel's ONE dispatcher
                # (``_dispatch``) builds the assignment properly: the
                # DRAFT the worker is revising, the sections its role
                # card will be CHECKED on, and the spec without the job's
                # original brief (which the assignment already carries as
                # context).
                #
                # A piece dispatched by the PLAN therefore got none of it.
                # And the assignment for a revision SAYS the current
                # content is in the message -- "the delivered text is in
                # this message as `previous_draft` ... Do NOT go looking
                # for it ... do not run python to inspect the workspace" --
                # and the message did not carry it.
                #
                # So the worker went looking. Live proof -- the
                # Programmer that had to redo index.html spent its whole
                # turn looking for the file it had been told was in the
                # message: twenty-five run_python calls, directory
                # listings, a walk of the workspace, a search of the
                # transcript for its own subtask id -- and wrote NOTHING.
                # The turn ended on the tool cap.
                #
                # That is the waste the customer pays for: a turn of
                # model time to find something the kernel promised and did
                # not deliver.
                await _dispatch(sub, ctx, from_role=ctx.role)
                dispatched.append(sub.id)
        plan_record.append({
            "subtask_id": sub.id,
            "title": sub.title,
            "assigned_to": sub.assigned_to,
            "final": sub.final,
        })

    # Phase 5: lock the plan
    #
    # v2.2.304. A BATCH ADDS TO THE PLAN. The record the job keeps is
    # the WHOLE plan, so the reconcile below does not supersede the
    # pieces the earlier batches created.
    if is_batch and existing_plan:
        plan_record = list(existing_plan) + plan_record
    ctx.bus.lock_plan(task_id, plan_record)

    # v2.2.57: a re-plan drops the pieces of the plan it replaces.
    #
    # The kernel only ever superseded the ONE piece whose output_path a
    # revision reused. Every other piece of the old plan stayed in the
    # table as ``ready`` or ``failed``: nobody would ever dispatch it
    # (the plan is locked and only a plan dispatches), and the delivery
    # gate refused to ship the job because of it. Live symptom: the
    # first landing-page run had three orphans from a replaced plan and
    # the watchdog logged "has FAILED subtask; skipping" every 15
    # seconds, forever.
    #
    # So the plan that is locked is the plan that is enforced: the
    # pieces it does not name, and that cannot move on their own, are
    # superseded.
    try:
        from . import plan_reconcile as plan_reconcile
        plan_reconcile.reconcile(ctx.tasks, task_id, plan_record,
                                 company_id=str(ctx.company_id or ""))
    except Exception:  # noqa: BLE001 -- bookkeeping must never break a plan
        log.exception("submit_plan: plan reconciliation failed for %s",
                      str(task_id)[:8])

    # v2.2.171. A piece must not wait for a piece that no longer exists,
    # and a piece whose dependencies are all satisfied must RUN.
    #
    # This is where the corpse is made: the reconcile above supersedes
    # the pieces the new plan dropped. The repair makes the graph honest
    # again, and the release makes the job move.
    try:
        from . import plan_reconcile as plan_reconcile
        plan_reconcile.repair_dead_edges(ctx.tasks, task_id, plan_record)
    except Exception:  # noqa: BLE001
        log.exception("submit_plan: the edge repair failed for %s",
                      str(task_id)[:8])
    try:
        await _release_ready_dependents(ctx, task_id)
    except Exception:  # noqa: BLE001
        log.exception("submit_plan: the release sweep failed for %s",
                      str(task_id)[:8])

    refused_ids = {str(r.get("subtask_id")) for r in refused}
    deferred = [s.id for s, _ in created
                if s.id not in dispatched and s.id not in refused_ids]
    # v2.2.304. WHAT THE BRIEF STILL OWES.
    #
    # The plan is only COMPLETE when every file the brief declares has an
    # owner. Until then the COO's turn must go on, because a plan that
    # stops short leaves the customer a deliverable with holes in it.
    needs = _what_the_job_still_needs(ctx, task_id)
    owed_files = list(needs.get("owed_files") or [])
    # v2.2.345. AND WHEN IT HAS A SHIPPABLE PIECE.
    #
    # "Every file has an owner" is not the same as "the job can be handed
    # over". The CEO is woken by "every FINAL piece has passed", and the
    # delivery gate asks for the final pieces. A plan that covers the brief
    # but names no shippable piece produces a job that can never be handed
    # to the customer -- and the kernel said nothing about it.
    #
    # Live proof -- the Beacon & Form eval job (c7bee7d6), measured
    # 2026-11-24: the reconciler dropped the job's only shippable piece
    # when a revision plan replaced it, and no later plan carried one. The
    # kernel reported "plan submitted: 1 subtasks, 1 dispatched, 0 deferred,
    # 0 refused" and "plan_complete: true", and the job sat in qc_review
    # for 55 minutes with every file on disk and passed.
    has_shipper = bool(needs.get("has_shipper"))
    plan_complete = (not owed_files) and has_shipper
    result = {
        "task_id": task_id,
        "submitted": True,
        "subtask_count": len(created),
        "subtask_ids": [s.id for s, _ in created],
        "dispatched": dispatched,
        "deferred": deferred,
        # v2.2.128: the pieces the kernel refused to dispatch are named
        # here. A plan must not claim it dispatched work it did not
        # dispatch.
        "refused": refused,
        # v2.2.349. The pieces that claimed a file this brief does not
        # declare, named so the COO can see the correction.
        "dropped_items": dropped_items,
        "plan_locked": True,
        # v2.2.304. The plan is complete only when the brief is covered.
        "plan_complete": plan_complete,
        "owed_files": owed_files,
        # v2.2.345. The two facts the plan path is judged on, named so the
        # model can see what is missing without guessing.
        "has_shipper": has_shipper,
        "note": (
            f"plan submitted: {len(created)} subtasks, "
            f"{len(dispatched)} dispatched, {len(deferred)} deferred, "
            f"{len(refused)} refused."
        ),
    }
    if not plan_complete:
        if owed_files:
            result["note"] += (
                " The brief still owes %d file(s): %s. Call submit_plan again "
                "with a piece for each of them (a BATCH is accepted while "
                "files are still owed). The shippable piece (final: true) "
                "must come in your LAST batch."
                % (len(owed_files), ", ".join(owed_files))
            )
        else:
            result["note"] += (
                " The plan covers the brief's files, but it has NO shippable "
                "piece (final: true), so the job cannot be handed over. Call "
                "submit_plan again with a single piece marked final: true "
                "(the Integrator's assembly piece, or the single worker's if "
                "there is no integration). That piece owns no file of the "
                "set, so it may come in a batch of its own."
            )
    # v2.2.162: when the task id was FILLED IN from the job the role is
    # planning for, the answer says so. A plan that lands on a job the
    # model did not name must not look like a plan the model chose.
    if task_id_filled_in:
        result["task_id_was_filled_in"] = True
        result["note"] = (
            "No task_id was given; this plan was recorded against the job "
            "you are planning for (%s). %s" % (task_id[:8], result["note"])
        )
    return result


@tool(
    name="ping_user",
    description="Last-resort escalation to the user. Only use when the agent has exhausted self-recovery and needs human help.",
    parameters={
        "type": "object",
        "properties": {
            "reason": {"type": "string"},
            "suggested_action": {"type": "string"},
        },
        "required": ["reason"],
    },
)
async def _ping_user(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    reason = args.get("reason")
    if not reason:
        return {"error": "ping_user requires 'reason'"}
    suggested = args.get("suggested_action", "")
    await ctx.bus.publish(Message.new(
        from_role=ctx.role,
        to_role="OWNER",
        kind=MessageKind.PING_USER,
        body={"reason": reason, "suggested_action": suggested},
        company_id=ctx.company_id,
    ))
    if ctx.on_ping_user:
        await ctx.on_ping_user(reason, suggested)
    return {"pinged": True}


def _atomic_write(path: Any, content: str) -> None:
    """Write a file so that no reader can ever see it half-written.

    v2.2.53. A plain ``write_text`` truncates the target first and then
    writes into it, so every reader that looks during the write sees a
    PARTIAL file. There are several such readers: the QC reads the
    deliverable from disk, and the auto-deliver watchdog scans the job
    folder for finished deliverables.

    Live symptom: the QC rejected the BlueWave API client as "still
    the truncated partial, not a finished document ... ends mid-table
    in ## Configuration" -- while the file on disk was complete and
    correct. The QC had read it mid-write.

    So the content goes to a temporary file in the SAME directory and
    is then renamed onto the target. A rename within a directory is
    atomic, so a reader sees either the old file or the new one and
    never a mixture.
    """
    import tempfile
    import time
    from pathlib import Path
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".tmp-",
                               suffix=p.suffix or "")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
        # Windows refuses to replace a file another process holds open,
        # and the readers here (the QC, the auto-deliver watchdog) open
        # it briefly and often. The window is short, so retry rather
        # than fall back: a direct write would put the race back.
        replaced = False
        for _ in range(25):
            try:
                os.replace(tmp, p)
                replaced = True
                break
            except OSError:
                time.sleep(0.02)
        if not replaced:
            # Still held open after 500ms. A direct write is worse than
            # nothing, but failing the turn is worse still.
            os.unlink(tmp)
            p.write_text(content, encoding="utf-8")
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@tool(
    name="write_file",
    description=(
        "Write a text file inside the company's volume (e.g., a draft). "
        "To write a file that is longer than one message can carry, write "
        "the first part with this tool and every part after it with "
        "append=true."
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
            "append": {
                "type": "boolean",
                "description": ("add the content to the end of the file "
                                "instead of replacing it"),
            },
        },
        "required": ["path", "content"],
    },
)
async def _write_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from pathlib import Path
    path = args.get("path")
    content = args.get("content")
    if not path:
        return {"error": "write_file requires 'path'"}
    if content is None:
        return {"error": "write_file requires 'content'"}
    # v2.2.319. A LONG FILE IS WRITTEN IN PARTS.
    append_mode = bool(args.get("append"))
    # Write to the company volume's WORKSPACE/ dir (the agent's working
    # area). v2.2.137: the volume is not computed HERE any more. ONE
    # resolver (agentkernel.paths) says where this company lives, so
    # the writer and the reader can never disagree about it -- and the
    # folder the writer lands in is the folder the reader looks in.
    base = _workspace_root(ctx.company_id)
    base.mkdir(parents=True, exist_ok=True)
    # v2.1.5: if a bare filename like "landing-page.md" was passed and we
    # know which task the agent is working on, prepend jobs/<task_id>/ so
    # the file lands at the path the COO/subtask plan specified. The auto-
    # deliver watchdog keys off jobs/<task_id>/<filename>; without this
    # rewrite the bot writes to workspace/landing-page.md and the watchdog
    # never finds it. If the path already starts with "jobs/" we leave it
    # alone (the agent is following the spec's output_path exactly).
    # v2.2.90: ONE place decides where a file goes.
    #
    # Until now this function had its own idea of the layout, and the
    # worker had another: the worker's CWD is the COMPANY ROOT, so a
    # relative "jobs/<task>/index.html" means "<company>/jobs/<task>/"
    # to the worker and "<company>/workspace/jobs/<task>/" to the kernel.
    # And an ABSOLUTE path was worse: ``base / path`` with an absolute
    # path DISCARDS ``base`` (pathlib), so the file landed outside the
    # workspace and the kernel never saw it.
    #
    # Live proof: the Tico Coffee revision (fd52ea79) -- the assignment
    # still carried an absolute job path from the inherited brief, and
    # the worker wrote to it three times while the kernel was reading a
    # different folder entirely.
    #
    # So the layout is decided in ONE module (``agentkernel.paths``) and
    # this function asks it. An absolute path inside the job's own
    # folder is accepted and rewritten to the relative form; an
    # absolute path anywhere else is REFUSED, with the one path that
    # would have worked named in the refusal.
    from . import paths as job_paths
    rel_path, path_error = job_paths.normalize_write_path(
        ctx.company_id, str(getattr(ctx, "current_task_id", "") or ""), path)
    if path_error:
        try:
            ctx.bus.crutch_counters["absolute_path_refused"] = (
                ctx.bus.crutch_counters.get("absolute_path_refused", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        note = (
            f"{path} is not a path this job may write to. {path_error}"
        )
        return {
            "error": note,
            "path": path,
            "refused": "path_outside_job",
            "note": note,
            "message": note,
        }
    path = rel_path
    # v2.2.13: write to the PINNED output path.
    #
    # The subtask spec names the exact file the deliverable must land
    # in, and the kernel pinned it (jobs/<task_id>/<declared filename>).
    # The model still guessed: on the live run the Bolt job wrote
    # "deliverable.md" and the MiraTent job wrote
    # "mirentent-translation.md" (a misspelling of "miratent"). Both
    # landed outside the contract, so the file the QC was asked to
    # review was not the file the user asked for.
    #
    # The contract is not negotiable: the kernel writes where the plan
    # says, and tells the model where it wrote.
    pinned = _pinned_output_path(ctx)
    rewritten_to = None
    # v2.2.142: a write that is NOT one of the deliverable's own files.
    #
    # The live job (Northgate Freight, task d4a748c3) is what this is
    # for. The deliverable was a SET of two files -- a migration guide
    # and a cutover checklist. The roles asked each other for copies
    # and notes, and the Writer wrote them: "probe.txt",
    # "tmp/probe-writer-d4a748c3.md", "notes/scratch-test.md",
    # "drafts/cutover-checklist.draft.md".
    #
    # Every one of those writes was REDIRECTED onto the pinned
    # deliverable, and then REFUSED by the v2.2.103 guard (the pinned
    # file is on disk, and the set was still incomplete). The refusal
    # named a DIFFERENT action -- "write the missing deliverable file"
    # -- so the worker wrote it, wrote a scratch file, was refused
    # again, and the turn ended on "the same action was refused
    # twice". 169 refusals in twelve minutes, and the job escalated
    # to the owner.
    #
    # Two things were wrong. The REDIRECT put the worker's content for
    # one file on another file's bytes -- with a SET there is no single
    # file for it to land on. And the refusal asked for something
    # other than what the worker was asked to do.
    #
    # So: a SET has no single file to land on, and an out-of-set write
    # is NOT redirected. It is refused, plainly, with the ONE file the
    # worker still owes named -- which is the same answer the worker
    # needs anyway. A SINGLE-file deliverable keeps the v2.2.13
    # redirect: there, a guessed name really is the same file.
    out_of_set = False
    if pinned and _norm_rel(path) != _norm_rel(pinned):
        # v2.2.58: a deliverable that is a SET has a SET of pins.
        #
        # The pin exists so the file the reviewer gets is the file the
        # plan asked for. But a landing page is THREE files, and the
        # single pin forced every write onto index.html: the worker
        # wrote index.html, then wrote styles.css -- which the kernel
        # rewrote to index.html -- and was told "already written in this
        # turn". The second and third file could not be written at all.
        #
        # So when the brief declares a set, the pin is the set: each
        # declared file may be written at its own path.
        allowed = _declared_set_paths(ctx, pinned)
        if not (allowed and _norm_rel(path) in allowed):
            if allowed:
                out_of_set = True
            else:
                rewritten_to = path
                path = pinned
    # v2.2.44: a job's folder belongs to that job.
    #
    # The last guard. Even with the pin fixed and the context fixed, a
    # worker must not be able to write into ANOTHER job's folder --
    # that is how the Bolt guide ended up inside the already shipped
    # FlowSync landing page. A path under jobs/<id>/ may only be
    # written by the turn whose job is <id>.
    #
    # The deliverable folder IS the task id: the kernel pins
    # ``jobs/<parent id>/<declared filename>`` and rewrites a bare
    # filename to ``jobs/<current task id>/<filename>``. So the owner of
    # a folder is the task id, and there is no other one.
    #
    # The owner is the CURRENT TASK and nothing else. The current
    # subtask's parent is deliberately NOT an owner: a stale subtask id
    # is exactly the cross-job pointer this is here to stop, so it must
    # not be allowed to widen the set.
    current_task = str(getattr(ctx, "current_task_id", "") or "")
    if current_task:
        parts = _norm_rel(path).split("/")
        if len(parts) >= 2 and parts[0] == "jobs" and parts[1] != current_task:
            try:
                ctx.bus.crutch_counters["cross_job_write_refused"] = (
                    ctx.bus.crutch_counters.get("cross_job_write_refused", 0) + 1
                )
            except Exception:  # noqa: BLE001
                pass
            note = (
                f"You asked for {path}, but that file belongs to another job "
                f"({parts[1]}). This job is {current_task}, so its deliverable "
                f"must be written to jobs/{current_task}/<file>. The file was "
                f"NOT written. Write it to jobs/{current_task}/<file> instead."
            )
            return {
                "error": note,
                "path": path,
                "refused": "cross_job_path",
                "note": note,
                "message": note,
            }
    # v2.2.44: a DELIVERED file is final.
    #
    # A subtask the QC has passed has shipped its deliverable. Writing
    # over it is what happened on the live run: the FlowSync landing
    # page was passed, shipped, and then replaced by the Bolt guide
    # while the job still said "delivered".
    #
    # A FAILED or SUPERSEDED subtask's file is NOT final -- the
    # revision that replaces a rejected draft writes to the same path,
    # and that revision is a NEW subtask, so the check below only
    # blocks a file whose subtask has actually PASSED.
    if current_task:
        settled = _settled_deliverable_path(ctx, current_task, path)
        if settled:
            try:
                ctx.bus.crutch_counters["settled_write_refused"] = (
                    ctx.bus.crutch_counters.get("settled_write_refused", 0) + 1
                )
            except Exception:  # noqa: BLE001
                pass
            note = (
                f"{path} has already shipped: the QC passed that deliverable. "
                f"A delivered file is final and must not be overwritten. "
                f"Write a NEW file, or do not write at all."
            )
            return {
                "error": note,
                "path": path,
                "refused": "settled_deliverable",
                "note": note,
                "message": note,
            }
    # v2.2.142: a write that is NOT one of the deliverable's files.
    #
    # This job's folder IS the deliverable: the archive the customer
    # downloads is built from it, so every file in it ships. A file that
    # is not one of the deliverable's own files has no business being
    # there -- and with a SET there is no single file for it to land on
    # (the v2.2.13 redirect needs exactly ONE file).
    #
    # Before this, such a write was REDIRECTED onto the pinned file.
    # The live job (Northgate Freight, task d4a748c3) is what that
    # cost. The deliverable was a SET of two files, and the roles asked
    # each other for copies and notes, so the Writer wrote "probe.txt",
    # "tmp/probe-writer-d4a748c3.md", "notes/scratch-test.md",
    # "drafts/cutover-checklist.draft.md" -- and every one of them was
    # redirected onto the pinned deliverable, and then REFUSED by the
    # set-incomplete guard, whose note named a DIFFERENT action ("write
    # the missing deliverable file") than the one the worker asked for.
    # The worker could not converge: 169 refusals in twelve minutes,
    # then the job escalated to the owner and shipped nothing.
    #
    # So the write is REFUSED, and the refusal says three things: what
    # happened to the file (NOT written), what the deliverable actually
    # is, and the ONE file the worker still owes. A refusal that names
    # an action the worker can take is information; one that names a
    # different action is a loop being bought.
    if out_of_set:
        try:
            ctx.bus.crutch_counters["out_of_set_write_refused"] = (
                ctx.bus.crutch_counters.get("out_of_set_write_refused", 0) + 1
            )
        except Exception:  # noqa: BLE001
            pass
        _set = _current_declared_set(ctx) or {}
        _names = [str(n) for n in (_set.get("names") or []) if str(n or "").strip()]
        # ONE action, from the ONE builder. It is "" when the set is
        # already complete -- and then the action is to hand it over.
        _action = _one_thing_to_do(dict(_set))
        if not _action:
            _action = (
                f"This deliverable is complete ({', '.join(_names)}). "
                f"Hand it over to the QC."
                if _names else "Hand the deliverable over to the QC."
            )
        _p = base / path
        try:
            _exists = _p.is_file()
        except OSError:
            _exists = False
        note = (
            f"{path} is not one of this deliverable's files"
            + (f" (the deliverable is: {', '.join(_names)})" if _names else "")
            + ". It was NOT written"
            + (" and NOT changed." if _exists else ".")
            + " This job's folder IS the deliverable -- every file in it "
              "ships to the customer -- so only the deliverable's own "
              "files go there. "
            + _action
        )
        return {
            "error": note,
            "path": str(_p),
            "refused": "out_of_set_write",
            "out_of_set": True,
            "missing_files": list(_set.get("missing") or []),
            "missing_paths": list(_set.get("missing_paths") or []),
            "note": note,
            "message": note,
        }
    p = base / path
    p.parent.mkdir(parents=True, exist_ok=True)
    # v2.2.389. A WRITE THAT CHANGES NOTHING IS NOT WORK.
    #
    # The kernel used to let the write LAND and discover the truth at the
    # hand-over: the file on disk was byte for byte the version the QC
    # had rejected, so the hand-over was refused, the refusal was
    # CHARGED to the file's refusal budget, and -- on the third one --
    # the file's rework was ENDED ("it is not planned again"). And
    # because the file had "moved", the failed piece stopped holding the
    # job, and the job SHIPPED the broken file.
    #
    # Live proof -- the operator's own Northwind Labs job (48f3ba8f),
    # round 3, measured on the deployed v2.2.387 build, 2026-12-01. The
    # Engineer's write was 3,741 bytes with the sha256 the file already
    # had: the previous draft, sent back unchanged.
    #
    # So the write is REFUSED AT THE WRITE, where the worker can still
    # be told what to do, and the file on disk does not move -- so the
    # rejected bytes keep holding the job and the job cannot ship them.
    if not append_mode:
        try:
            _task_id = str(getattr(ctx, "current_task_id", "") or "")
            if p.is_file() and _the_file_on_disk_is_the_rejected_version(
                    ctx, _task_id, path):
                with open(p, "rb") as _fh:
                    _on_disk = _fh.read()
                if _the_bytes_change_nothing(_on_disk, str(content)):
                    note = (
                        f"{path} was NOT written: the content you sent is "
                        f"byte for byte the version that is already on disk "
                        f"-- and that version is the one the QC REJECTED. "
                        f"The change that was asked for is not in these "
                        f"bytes. Redo the work and write the file again with "
                        f"the CHANGED content, then hand it over."
                    )
                    try:
                        ctx.bus.crutch_counters["no_op_write_refused"] = (
                            ctx.bus.crutch_counters.get(
                                "no_op_write_refused", 0) + 1)
                    except Exception:  # noqa: BLE001
                        pass
                    log.warning(
                        "write REFUSED for %s: the content is byte for byte "
                        "the version already on disk, and that version is "
                        "the one the QC rejected.", str(p)[:120])
                    return {
                        "error": note,
                        "path": str(p),
                        "refused": "no_op_write",
                        "note": note,
                        "message": note,
                    }
        except OSError:
            pass
    # v2.2.319. THE APPEND.
    #
    # The provider's answer can be cut off in the middle of a long file
    # (v2.2.319), and a file that stops in the middle of a line is a
    # broken deliverable. So a long file is written in PARTS: the first
    # part with write_file(path=..., content=...), every part after it with
    # write_file(path=..., content=..., append=true).
    #
    # The gates ABOVE still apply -- inside this job's folder, not another
    # job's, not a file this job has already shipped, and one of the
    # deliverable's own files. An append is not a way around the
    # contract.
    #
    # The draft rules do NOT apply, because an append is not a re-draft:
    # it adds to the file, it does not replace it. And the file is NOT
    # handed to the QC here: an append is by definition not the whole
    # file, so the QC must not be given half of it. The worker hands it
    # over when it is whole.
    if append_mode:
        try:
            with open(p, "a", encoding="utf-8", newline="") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            note = (f"{path} could not be appended to: {exc}. Nothing was "
                    f"written.")
            return {"error": note, "path": path, "note": note,
                    "message": note}
        added = len(content.encode("utf-8"))
        total = p.stat().st_size if p.is_file() else added
        note = (
            f"Appended {added} bytes to {path}; the file is now {total} "
            f"bytes. If the file is not whole yet, append the next part the "
            f"same way, and hand it to the QC when it IS whole."
        )
        return {
            "path": str(p),
            "appended": True,
            "bytes_appended": added,
            "total_bytes": total,
            "note": note,
            "message": note,
        }
    # ---- v2.2.32: keep the best draft ----
    #
    # The pinned deliverable is not "the file the worker wrote last"; it is
    # the BEST draft produced so far. Write-once-per-turn did not protect
    # it, because a revision is a NEW turn: a live run replaced a
    # 19 003-byte draft that passed every check with an 887-byte draft
    # that did not, and the job shipped the worse file.
    checks = _deterministic_checks_for(ctx)
    candidate = drafts.score_content(content, checks, path=path)
    existing_score: drafts.DraftScore | None = None
    existing_content: str | None = None
    # Keep-the-best only compares against a previous draft of THIS
    # deliverable. A sibling subtask's file that happens to share a name
    # must not gate this write.
    if _owns_path(ctx, path) and p.exists() and p.is_file():
        try:
            existing_content = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            existing_content = None
        if existing_content is not None:
            # v2.2.329. A FILE THAT IS NOT A WHOLE FILE IS NOT A DRAFT
            # WORTH KEEPING.
            #
            # The keep-the-best rule keeps the draft on disk when the
            # candidate is STRICTLY WORSE -- and without deterministic
            # checks the only signal is SIZE, so a candidate shorter than
            # the existing one is worse.
            #
            # Live proof -- the customer's LumiGreet job (44c4247c), the
            # deployed v2.2.328 build, 2026-11-22. ``tests/e2e/
            # flows.spec.ts`` was on disk at 35,672 bytes with eight
            # unclosed brackets -- a provider response that was cut off
            # in the middle of an expression. The Programmer wrote it
            # again and again, and every rewrite was REFUSED:
            #
            #     kept the best draft for jobs/44c4247c-.../tests/e2e/
            #         flows.spec.ts: the candidate was worse (it was
            #         shorter than the draft already on disk)
            #     turn ended after stop reason: the same action was
            #         refused twice (write_file jobs/44c4247c-.../tests/
            #         e2e/flows.spec.ts)
            #
            # The truncated file won every comparison -- and the work it
            # was supposed to replace was a file that does not parse.
            #
            # v2.2.322 already said the thing this rule follows from: "a
            # file that was not a whole file was never shipped". So a
            # file that is not whole is not a DRAFT worth keeping either:
            # there is nothing to keep, and the worker's rewrite -- or the
            # first PART of it -- lands.
            #
            # The reader is ``complete.file_incomplete_reason`` -- the SAME
            # reader the delivery gate, the owed-file reader and the
            # write gate ask, so the four cannot disagree about which
            # files are broken.
            if _the_file_on_disk_is_not_deliverable(ctx, current_task, path):
                existing_score = None
            elif _the_file_on_disk_is_the_rejected_version(
                    ctx, current_task, path):
                # v2.2.331. A FILE THE QC REJECTED IS NOT A DRAFT WORTH
                # KEEPING.
                #
                # The keep-the-best rule keeps what is on disk when the
                # candidate is STRICTLY WORSE -- and with no
                # deterministic checks to compare, the only signal is
                # SIZE, so a shorter candidate is "worse".
                #
                # But the file on disk is the version the QC REFUSED.
                # The job does not want those bytes: the reviewer said
                # what was wrong with them, and the worker's rewrite is
                # the attempt to fix it. Keeping them means the bytes
                # NEVER change -- so the hand-over is refused for an
                # UNCHANGED content hash, the refusal cap is spent, and
                # the file's rework ends with the REJECTED content on
                # disk.
                #
                # Live proof -- the customer's LumiGreet job (44c4247c),
                # the deployed v2.2.330 build, 2026-11-22. The v2.2.330
                # read fix WORKED: the worker read the file the kernel
                # told it to read, and wrote a new version of it. And
                # then:
                #
                #     kept the best draft for jobs/44c4247c-.../README.md:
                #         the candidate was worse (it is shorter than the
                #         draft already on disk (2155 words < 5614 words))
                #     hand-off on disk REFUSED for 44c4247c: the file at
                #         jobs/.../README.md is the version the QC REJECTED
                #         (content hash fbf5a4f1d8ef8be70eb2ef8d5d09a689)
                #     hand-off on disk REFUSED and CAPPED for 44c4247c:
                #         the worker did not redo the work the QC asked
                #         for after 3 refusals -- failing the piece and
                #         ENDING this file's rework: it is not planned
                #         again
                #
                # So the rule kept the bytes the QC had refused, because
                # the fix was SHORTER. "Shorter than the version the
                # reviewer rejected" is not a bar worth keeping.
                #
                # The reader is ``rejected_bytes_on_disk`` -- the SAME
                # reader the hand-over gate asks, so the rule and the
                # gate cannot disagree about which bytes are rejected.
                existing_score = None
            elif _the_file_on_disk_is_the_version_the_customer_asked_to_change(
                    ctx, current_task, path):
                # v2.2.382. THE DELIVERED VERSION THE CUSTOMER ASKED TO
                # CHANGE IS NOT A DRAFT WORTH KEEPING.
                #
                # The keep-the-best rule keeps what is on disk when the
                # candidate is STRICTLY WORSE -- and with no
                # deterministic checks to compare, the only signal is
                # SIZE, so a shorter candidate is "worse".
                #
                # But the file on disk here is not a draft: it is the
                # version the customer RECEIVED and asked to change. It
                # is the BASELINE of the change, and a change that
                # removes code is SUPPOSED to be shorter.
                #
                # Live proof -- the operator's own Northwind Labs job
                # (48f3ba8f), round 3, measured on the deployed
                # v2.2.381 build, 2026-12-01. The customer's quote route
                # answered 500 because the server awaited a data layer
                # that is not awaitable. The Engineer took the ``await``
                # off -- and the kernel threw the fix away:
                #
                #     kept the best draft for jobs/48f3ba8f-.../
                #         server/main.py: the candidate was worse (it is
                #         shorter than the draft already on disk
                #         (1014 words < 1016 words))
                #
                # Two words. The delivered version stayed on disk, the
                # fix was never made, and the customer's package kept
                # answering 500.
                #
                # The reader is ``_the_file_on_disk_is_the_version_the_
                # customer_asked_to_change`` -- the SAME reader the
                # write gate and the change-request gate ask, so the
                # rule and the gates cannot disagree about which bytes
                # are the delivered ones.
                existing_score = None
            else:
                existing_score = drafts.score_content(
                    existing_content, checks, path=path)
    keep_existing = (
        existing_score is not None
        and drafts.compare(candidate, existing_score) < 0
    )
    # v2.2.9: a worker writes its deliverable ONCE.
    #
    # Every worker prompt says "Write the file ONCE. Your first draft IS
    # the deliverable. Do NOT rewrite the file." The model did not
    # comply: on live task 5441bfc7 the Copywriter called write_file SIX
    # times with six different drafts before finally reporting to QC.
    # Each rewrite is a full document generation, so the job spent
    # minutes and thousands of tokens re-drafting a file that was
    # already fine.
    #
    # A second write to the same path in the same turn is refused. A
    # genuine revision is a NEW turn (a revision subtask carries
    # spec.qc_feedback), so this never blocks a legitimate rewrite.
    #
    # v2.2.32: the ONE exception is a draft that keep-the-best REJECTED.
    # The model was told exactly which checks failed, so a rewrite is a
    # fix-your-draft loop with feedback -- not the blind re-draft hole
    # this rule was written to close.
    _wrote = ctx.turn_written_paths
    if _wrote is None:
        _wrote = set()
    _attempts = ctx.turn_draft_attempts
    if _attempts is None:
        _attempts = {}
        ctx.turn_draft_attempts = _attempts
    _rejected = ctx.turn_draft_rejected
    if _rejected is None:
        _rejected = set()
        ctx.turn_draft_rejected = _rejected
    # v2.2.329. A FILE THAT IS NOT WHOLE MAY BE WRITTEN AGAIN.
    #
    # The rule above is "a worker writes its deliverable ONCE per turn",
    # and it exists because every rewrite is a full document generation:
    # on the live run a model called write_file SIX times with six
    # different drafts of a file that was already fine.
    #
    # But a file that does not PARSE is not a draft worth protecting, and
    # a worker that wrote one cannot fix it in the same turn -- the rule
    # refuses the repair with "already written in this turn", the model
    # tries again, the same refusal comes back, and the turn ends with a
    # broken file on disk.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), the deployed
    # v2.2.328 build, 2026-11-22: ``tests/e2e/flows.spec.ts`` was on disk
    # at 35,672 bytes with eight unclosed brackets, and the Programmer's
    # repair was refused twice:
    #
    #     turn ended after stop reason: the same action was refused twice
    #         (write_file jobs/44c4247c-.../tests/e2e/flows.spec.ts)
    #
    # So a REPAIR is allowed: a file that is not a whole file may be
    # written again in the same turn. The reader is
    # ``complete.file_incomplete_reason`` -- the SAME reader the delivery
    # gate, the owed-file reader and the keep-the-best rule ask.
    if (path in _wrote and path not in _rejected
            and not _the_file_on_disk_is_not_deliverable(ctx, current_task,
                                                         path)):
        ctx.bus.crutch_counters["duplicate_write_blocked"] = (
            ctx.bus.crutch_counters.get("duplicate_write_blocked", 0) + 1
        )
        # v2.2.13: this is NOT an error.
        #
        # Returning {"error": ...} made the model retry: four refused
        # rewrites in a row tripped the stuck-on-errors guard and the
        # worker's turn was force-stopped BEFORE it handed the file to
        # QC. The deliverable was on disk and nobody reviewed it.
        # A non-error result with a clear instruction lets the model
        # move on to the hand-off.
        # v2.2.354. A REFUSAL NAMES THE FILE THE WORKER ASKED FOR.
        #
        # The worker asked for one file and the kernel answered about
        # another, so the worker learned nothing it could act on: it
        # wrote the same name again and the turn ended on "the same action
        # was refused twice".
        #
        # Live proof -- the Neuragreet eval job (34094845), measured on
        # the v2.2.352 build, 2026-11-25: the Writer asked for
        # "part-b-token-economics-security.md", the kernel redirected it
        # onto the piece's own file and answered about THAT file, and the
        # content the Writer wrote for the name it asked for was silently
        # DISCARDED. The refusal has to say three things: what the worker
        # asked for, which file is actually its own, and that its content
        # was not saved.
        note = (
            f"{path} was already written in this turn. Do NOT call "
            "write_file again for THIS file. The file on disk is the "
            "deliverable. "
            "Call update_task(task_id=<subtask_id>, status=\"delivered\") "
            "then send_message(to=\"QC\", kind=\"request\", body={...}) with "
            f"deliverable_path=\"{path}\"."
        )
        # v2.2.58: when the deliverable is a SET, this message used to
        # stop the worker. It said "the file on disk is the deliverable"
        # -- and the worker believed it, so it handed over one file of
        # three and the reviewer failed it for the two that were never
        # written.
        #
        # So the message has to say what is STILL yours to write.
        try:
            # v2.2.103: the missing files are named by PATH.
            #
            # A worker cannot write "styles.css" -- it writes
            # "jobs/<task id>/styles.css" -- so the bare name is a name it
            # cannot act on, and a name it cannot act on is a name it
            # re-drafts the file it already wrote instead.
            _set = _current_declared_set(ctx)
            _missing_paths = list((_set or {}).get("missing_paths") or [])
            if _missing_paths:
                # v2.2.105. ONE thing to do.
                #
                # The old note said "Write every missing file (one
                # write_file call per file)" -- more than one action, and
                # the file the worker had just written was in the room.
                # The live job (c2dc804d) shows what a model does with
                # that: it wrote index.html again, and again.
                #
                # So the note names ONE file -- the FIRST missing one --
                # and it is the SAME string the bus's ask is.
                _state = dict(_set or {})
                _state["on_disk_paths"] = list(
                    _state.get("on_disk_paths") or []) + [str(path)]
                note = _one_thing_to_do(_state) or note
        except Exception:  # noqa: BLE001
            pass
        # v2.2.354. THE FILE THE WORKER ASKED FOR.
        #
        # The note above is REPLACED by the "one thing to do" builder when
        # the deliverable is unfinished, so the asked-for file has to be
        # named AFTER it -- otherwise the worker never learns which name it
        # used, and it writes the same name again.
        #
        # Live proof -- the Neuragreet eval job (34094845), measured on the
        # v2.2.352 build, 2026-11-25: the Writer asked for
        # "part-b-token-economics-security.md", the kernel redirected it
        # onto the piece's own file and answered about THAT file, and the
        # content the Writer wrote for the name it asked for was silently
        # DISCARDED. The turn then ended on "the same action was refused
        # twice".
        if rewritten_to:
            note = (
                f"You asked for {rewritten_to}: that is not this piece's "
                f"file. This piece's file is {path}, and your content for "
                f"{rewritten_to} was NOT saved. " + note
            )
        return {
            "path": str(p),
            "already_written": True,
            "note": note,
            "message": note,
        }
    if path in _rejected:
        used = _attempts.get(path, 1)
        if used >= drafts.MAX_DRAFT_ATTEMPTS:
            note = (
                f"You have tried {used} times to replace {path} and every "
                f"draft was rejected ({'; '.join(candidate.failures) or 'it was not an improvement'}). "
                "The previous draft was kept. Do NOT call write_file again. "
                "Send the COO a message explaining what you could not fix "
                "and end your turn."
            )
            return {
                "path": str(p),
                "draft_attempts_exhausted": True,
                "note": note,
                "message": note,
            }
    if keep_existing:
        # Park the candidate. The pinned file is NOT touched: it is the
        # better draft and it stays there.
        sidecar = None
        try:
            sidecar = drafts.next_sidecar(base, path, "candidate")
            _atomic_write(sidecar, content)
        except Exception:  # noqa: BLE001
            log.exception("could not write the draft sidecar for %s", path)
            sidecar = None
        _attempts[path] = _attempts.get(path, 0) + 1
        _rejected.add(path)
        _wrote.add(path)
        ctx.bus.crutch_counters["draft_kept_best"] = (
            ctx.bus.crutch_counters.get("draft_kept_best", 0) + 1
        )
        ctx.bus.crutch_counters["draft_rejected"] = (
            ctx.bus.crutch_counters.get("draft_rejected", 0) + 1
        )
        if candidate.failures:
            reasons = "; ".join(candidate.failures)
        else:
            reasons = (
                f"it is shorter than the draft already on disk "
                f"({candidate.words} words < {existing_score.words} words)"
            )
        left = max(0, drafts.MAX_DRAFT_ATTEMPTS - _attempts[path])
        note = (
            f"Your draft was NOT accepted as the deliverable for {path}: "
            f"{reasons}. The previous draft was KEPT -- it is the better "
            f"draft, and the deliverable on disk was not changed. "
            f"Fix the problems above and call write_file again with the "
            f"corrected content ({left} attempt(s) left this turn)."
        )
        if sidecar is not None:
            note += f" Your rejected draft was saved at {sidecar}."
        log.warning(
            "kept the best draft for %s: the candidate was worse (%s)",
            path, reasons,
        )
        return {
            "path": str(p),
            "kept_existing": True,
            "candidate_path": str(sidecar) if sidecar else "",
            "reasons": candidate.failures,
            "note": note,
            "message": note,
        }
    # v2.2.103: while the declared SET is unfinished, a write to a file
    # that is ALREADY on disk is REFUSED.
    #
    # The live job (Verdem Coffee, task dc1c9104): the deliverable was a
    # SET of three files -- index.html, styles.css, app.js. The worker
    # wrote index.html and then wrote it again, four times, and never
    # wrote app.js. Every rewrite was a whole document generation, and
    # the turn died on the tool cap with two files still missing and
    # nothing shipped.
    #
    # The reason it could do that: the "already written" rule is scoped
    # to the TURN (ctx.turn_written_paths), and those four rewrites were
    # spread over several turns, so the rule never fired. What is NOT
    # scoped to the turn is the FILE ON DISK: it was already there, and
    # the set was still unfinished. So while the set is unfinished, a
    # write to a path that already exists is refused -- the file is not
    # overwritten, and the worker is told exactly which files it still
    # owes, by path.
    #
    # A revision is NOT blocked by this: the reviewer only ever sees a
    # COMPLETE set, so by the time a revision runs the rule does not
    # fire. And a subtask that declares ONE file is not a set at all.
    #
    # v2.2.375. A FILE THAT IS ON DISK BUT NOT DELIVERABLE IS NOT
    # BLOCKED BY THIS EITHER.
    #
    # That claim was true until v2.2.373 made "on disk" mean "on disk
    # AND a deliverable" -- and the write gate read the new answer as
    # "it does not exist yet". So the set looked unfinished because the
    # file could not be imported, the repair write was refused, and the
    # refusal named the file as the action AND as a file not to write.
    #
    # Live proof -- the Northwind Labs job (178ad5f5cb64), round 3,
    # 2026-11-30: the customer's ``server/main.py`` raises on import
    # (``AssertionError: Cannot use 'Query' for path param 'symbols'``),
    # the change request asked for exactly that repair, and the Engineer's
    # write was refused with "redraft_while_set_incomplete".
    #
    # So the exception is the ONE reader: a file that is on disk and is
    # not a deliverable may ALWAYS be written again. It is the work the
    # job owes.
    _set = _current_declared_set(ctx)
    _set_missing_paths = list((_set or {}).get("missing_paths") or [])
    if (len((_set or {}).get("names") or []) > 1
            and _set_missing_paths and p.is_file()
            and not _the_file_on_disk_is_not_deliverable(ctx, current_task,
                                                          path)):
        try:
            ctx.bus.crutch_counters["redraft_while_set_incomplete"] = (
                ctx.bus.crutch_counters.get("redraft_while_set_incomplete", 0) + 1
            )
        except Exception:  # noqa: BLE001
            pass
        # v2.2.105. ONE thing to do: the file that does not exist YET.
        #
        # The old note said "Write these files now (one write_file call
        # per file)" -- which is TWO actions at once, and it listed the
        # file the worker already had among the things to write. The
        # live job (c2dc804d) shows what a model does with that: it
        # wrote index.html again, three more times, and the two files
        # that were missing were never written.
        #
        # So the note names ONE file -- the FIRST missing one, by path
        # -- and says exactly what to do with it. It is the SAME string
        # the bus's ask produces (ONE builder), so the two cannot drift.
        _state = dict(_set or {})
        # v2.2.142: only a file that IS on disk is "already on disk".
        # The guard fires on a file that exists, so this is always true
        # here -- but the check is kept, because a path that is not on
        # disk must never be described as if it were.
        if p.is_file():
            _state["on_disk_paths"] = list(
                _state.get("on_disk_paths") or []) + [str(path)]
        note = _one_thing_to_do(_state)
        if not note:
            # The set says what is missing, so this cannot happen --
            # but a refusal without an action is a turn spent for
            # nothing, so the old wording stands in as the floor.
            note = (
                f"{path} is already on disk and was NOT changed. This "
                f"deliverable is a SET of files and it is not finished: "
                f"still missing {', '.join(_set_missing_paths)}. Write these "
                f"files now (one write_file call per file), then hand the "
                f"set over."
            )
        return {
            "error": note,
            "path": str(p),
            "refused": "redraft_while_set_incomplete",
            "missing_files": list((_set or {}).get("missing") or []),
            "missing_paths": _set_missing_paths,
            "note": note,
            "message": note,
        }
    out: dict[str, Any] = {"path": str(p)}
    if existing_content is not None:
        # Archive the version we are replacing. Nothing is ever lost.
        try:
            archive = drafts.next_sidecar(base, path, "v")
            _atomic_write(archive, existing_content)
            out["previous_version"] = str(archive)
        except Exception:  # noqa: BLE001
            log.exception("could not archive the previous draft for %s", path)
    # v2.2.53: the deliverable is written ATOMICALLY, so the QC and the
    # auto-deliver watchdog can never read it half-written.
    _atomic_write(p, content)
    _wrote.add(path)
    _attempts[path] = _attempts.get(path, 0) + 1
    if existing_score is not None:
        ctx.bus.crutch_counters["draft_replaced"] = (
            ctx.bus.crutch_counters.get("draft_replaced", 0) + 1
        )
        if out.get("previous_version"):
            out["note"] = (
                "Replaced the previous draft with the better one. The "
                f"previous version was saved at {out['previous_version']}."
            )
    if rewritten_to:
        out["written_to_pinned_path"] = str(p)
        out["note"] = (
            f"You asked for {rewritten_to}, but this subtask's deliverable "
            f"must be {path}. It was written there."
        )
    # v2.2.13: the kernel completes the hand-off to QC.
    #
    # The worker is supposed to call update_task(subtask, delivered) and
    # then send_message(to=QC). Live run: the worker wrote the file,
    # then tried to rewrite it, and the turn was force-stopped before it
    # ever reached QC. The subtask stayed "running", QC never reviewed
    # the file, and the job was marked delivered with nothing reviewed.
    #
    # The contract is now enforced by the kernel: when the deliverable
    # is on disk, QC gets the request. The worker can still call
    # update_task and send to QC; the kernel recognises the duplicate
    # and does not queue a second review.
    handed = await _auto_hand_off_to_qc(ctx, sub=p, rel_path=path)
    if isinstance(handed, dict):
        if handed.get("handed"):
            out["qc_notified"] = True
        else:
            missing = list(handed.get("missing") or [])
            problems = list(handed.get("inconsistent") or [])
            # v2.2.103: the missing files are named by PATH.
            #
            # The hand-off knows WHICH declared files are not on disk
            # (``_missing_declared_files``, the one reader of the brief's
            # contract); this turns those names into the paths the worker
            # has to write.
            _set = _current_declared_set(ctx) or {}
            _parent = str(_set.get("parent_id") or "")
            missing_paths: list[str] = []
            for _name in missing:
                _pth = _declared_file_path(_parent, _name)
                if _pth and _pth not in missing_paths:
                    missing_paths.append(_pth)
            if not missing_paths:
                missing_paths = [str(p) for p in (_set.get("missing_paths") or [])]
            if missing:
                # v2.2.58: the deliverable is a SET and the set is not
                # finished. Say so, and say what is left -- a worker
                # that is not told will hand over a half-written set
                # and the reviewer will fail it for a reason that is
                # about to stop being true.
                out["deliverable_incomplete"] = True
                out["missing_files"] = missing
                out["missing_paths"] = missing_paths
            if problems:
                # v2.2.68: the files do not hang together. Say so HERE,
                # in the tool result the worker is already reading, so
                # it can fix the names -- instead of spending its whole
                # turn hunting for the mismatch by hand.
                out["deliverable_inconsistent"] = True
                out["problems"] = problems
            # v2.2.103: ONE action. The note says what to do next, and
            # when the set is unfinished that is the missing files --
            # never a rewrite of the file that is already on disk.
            #
            # v2.2.105: built by the ONE builder, with the declared set
            # the ONE reader returned, so this note says the same thing
            # as the bus's ask and as the re-draft refusal.
            _note = _write_completion_note(path, missing, missing_paths,
                                           problems, state=_set)
            if _note:
                out["note"] = _note
                out["message"] = _note
    elif handed:
        out["qc_notified"] = True
    # v2.2.329. THE WRITE SAYS WHEN THE FILE IS NOT WHOLE, AND HOW TO
    # FINISH IT.
    #
    # The provider's answer can be cut off in the middle of a long file
    # (v2.2.319), and a file that stops in the middle of an expression is
    # not a deliverable (v2.2.322). The kernel knows: it just wrote the
    # bytes. And the worker did NOT know -- so it wrote the file, and then
    # it was told, at the hand-over, that the file was "the version the QC
    # REJECTED", which is true and says nothing about the cut.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), the deployed
    # v2.2.328 build, 2026-11-22: ``tests/e2e/flows.spec.ts`` was written
    # at 35,672 bytes and stopped mid-expression, and the worker was
    # never told that the file it had just written was cut off.
    #
    # So the write result says it, at the moment it matters, and says how
    # to finish it: an APPEND is not a re-draft, and it is the only way
    # to finish a file that does not fit in one message. The reader is
    # ``complete.file_incomplete_reason`` -- the SAME reader the delivery
    # gate, the owed-file reader and the write gate ask.
    try:
        from . import complete as _complete
        _why = _complete.file_incomplete_reason(p)
    except Exception:  # noqa: BLE001 -- a check must never crash
        log.exception("could not read the completeness of %s",
                      str(path)[:60])
        _why = ""
    if _why:
        _part = (
            f"{path} was written, but it is NOT A WHOLE FILE: {_why}. It "
            f"was cut off. Write the rest of it with "
            f"write_file(path=\"{path}\", content=..., append=true) -- an "
            f"append is not a re-draft, and it is the only way to finish a "
            f"file that does not fit in one message. Hand it to the QC "
            f"when it IS whole."
        )
        out["not_whole"] = _why
        if out.get("note"):
            out["note"] = str(out["note"]) + " " + _part
        else:
            out["note"] = _part
        out["message"] = out["note"]
        log.warning("the file %s was written but is NOT a whole file: %s",
                    str(path)[:80], _why[:140])
    return out


def _norm_rel(path: str) -> str:
    """Normalise a workspace-relative path for comparison."""
    return str(path or "").replace("\\", "/").strip().lstrip("/")


def _the_file_is_not_a_whole_file(ctx: Any, task_id: str,
                                   rel_path: str) -> bool:
    """True when the file on disk is not a whole file (v2.2.322).

    The ONE reader of that question is ``complete.file_incomplete_reason``;
    this only says WHERE the file is. A file that is not there, a file
    that is not source code and a file that cannot be read all answer
    False: the reader has nothing to say about them, and the kernel must
    not treat a file it cannot read as broken.
    """
    target = str(rel_path or "").strip()
    if not target:
        return False
    company_id = str(getattr(ctx, "company_id", "") or "")
    if not company_id:
        return False
    try:
        from . import complete as _complete
        found = _resolve_workspace_file(company_id, target, str(task_id or ""))
        if found is None:
            return False
        return bool(_complete.file_incomplete_reason(found))
    except Exception:  # noqa: BLE001 -- a missing volume is not a crash
        log.exception("could not read the completeness of %s", target[:60])
        return False


def _the_file_cannot_be_imported(ctx: Any, task_id: str,
                                 rel_path: str) -> bool:
    """True when the file on disk cannot be imported (v2.2.373).

    The ONE reader of that question is
    ``importable.the_file_cannot_be_imported``; this only says WHERE the
    file is. A file that is not there, a file that is not Python and a
    file this reader has nothing to say about all answer False: the
    reader has nothing to say about them, and the kernel must not treat
    a file it cannot judge as broken.

    A file that raises on import is not something a customer can run.
    Measured on the operator's own two rounds of the same job: BOTH
    shipped a ``server/main.py`` that cannot be imported, and the round-3
    QC PASSED the file that raises.
    """
    target = str(rel_path or "").strip()
    if not target:
        return False
    company_id = str(getattr(ctx, "company_id", "") or "")
    if not company_id:
        return False
    try:
        from . import importable as _importable
        from . import paths as _job_paths
        found = _resolve_workspace_file(company_id, target, str(task_id or ""))
        if found is None:
            return False
        root = _job_paths.job_dir(company_id, str(task_id or ""))
        return bool(_importable.the_file_cannot_be_imported(found, root))
    except Exception:  # noqa: BLE001 -- a missing volume is not a crash
        log.exception("could not read the importability of %s", target[:60])
        return False


def _the_import_check(ctx: Any, task_id: str, rel_path: str) -> dict[str, Any]:
    """WHAT THE KERNEL FOUND WHEN IT RAN THE FILE. (v2.2.380)

    The ONE reader of that question is ``importable.the_import_check``;
    this only says WHERE the file is.

    An EMPTY dict means the reader has NO OPINION -- the file is not
    there, it is not a Python program, it is too big, or the operator
    has switched the check off. **An answer with no opinion is not an
    answer**, and the kernel must not refuse a verdict on the strength
    of a check that never ran.
    """
    target = str(rel_path or "").strip()
    if not target:
        return {}
    company_id = str(getattr(ctx, "company_id", "") or "")
    if not company_id:
        return {}
    try:
        from . import importable as _importable
        from . import paths as _job_paths
        found = _resolve_workspace_file(company_id, target, str(task_id or ""))
        if found is None:
            return {}
        root = _job_paths.job_dir(company_id, str(task_id or ""))
        return dict(_importable.the_import_check(found, root))
    except Exception:  # noqa: BLE001 -- a missing volume is not a crash
        log.exception("could not read the importability of %s", target[:60])
        return {}


def _the_import_check_fact(ctx: Any, task_id: str, rel_path: str) -> str:
    """The import check, in a sentence the reviewer can read.

    v2.2.380. A FACT about the file, not an instruction: the reviewer
    reads bytes and cannot run them, so the kernel runs them and says
    what happened.
    """
    check = _the_import_check(ctx, task_id, rel_path)
    if not check.get("ran"):
        return ""
    if check.get("ok"):
        return ("the kernel RAN this file the way the customer does -- it "
                "imported cleanly. Do not report that it does not start: "
                "the kernel has run it.")
    return ("the kernel RAN this file the way the customer does and it "
            "raised: %s" % str(check.get("reason") or "")[:300])


def _the_fail_contradicts_the_import_check(ctx: Any, path: str,
                                           notes: str) -> bool:
    """The verdict says the file does not start -- and the kernel ran it.

    v2.2.380. The reviewer reads bytes; the kernel RUNS them. So this
    is the ONE question: does the verdict claim something the kernel
    has already measured to be false?

    Live proof -- the operator's own Northwind Labs job (``48f3ba8f``),
    round 3, 2026-12-01. The Engineer repaired the file that raised on
    import. The reviewer said "server/main.py does not start: ... FastAPI
    0.115 resolves that name to a path parameter and rejects it", and the
    kernel's own gate -- run on the very bytes the reviewer judged --
    said the file imports cleanly and serves ``/api/quote/{symbol}``.
    The verdict was accepted, the piece failed, and the customer kept
    the version that does not start.
    """
    from .verdicts import the_verdict_says_the_file_does_not_start
    if not the_verdict_says_the_file_does_not_start(notes):
        return False
    task_id = str(getattr(ctx, "current_task_id", "") or "")
    check = _the_import_check(ctx, task_id, path)
    return bool(check.get("ran")) and bool(check.get("ok"))




def _the_file_on_disk_is_not_deliverable(ctx: Any, task_id: str,
                                        rel_path: str) -> bool:
    """True when the file is on disk but is NOT a deliverable (v2.2.375).

    THE ONE READER of that question for the WRITE side. It is the sum of
    the two readers that already exist -- the file is not a WHOLE file,
    or the file cannot be imported -- and every gate that decides whether
    a write is allowed asks THIS one, so the write gate and the delivery
    gate cannot disagree about what "on disk" means.

    A file that is on disk and is not a deliverable is not a file the
    worker already has: it is the work the job still owes. Live proof --
    the Northwind Labs job (178ad5f5cb64), round 3, 2026-11-30: the
    customer's ``server/main.py`` could not be imported, the crew was
    asked to repair it, and the kernel refused the repair because the
    file was "already on disk" while the set was unfinished.
    """
    if _the_file_is_not_a_whole_file(ctx, task_id, rel_path):
        return True
    return bool(_the_file_cannot_be_imported(ctx, task_id, rel_path))


def _the_bytes_change_nothing(on_disk: bytes, content: str) -> bool:
    """True when writing ``content`` over ``on_disk`` changes NOTHING.

    THE ONE READER OF THAT QUESTION (v2.2.389).

    Byte for byte is the strong form, and it is the form the kernel
    writes with: ``_atomic_write`` uses ``newline=""``, so a file the
    kernel wrote holds exactly the bytes of the text it was given.

    The line-ending form is the weaker one, and it is here because the
    question is about the CONTENT.  A file that says exactly the same
    thing, spelled with the other line ending, still says exactly the
    same thing -- and the change the customer asked for is not in it.
    So the write is refused there too, instead of moving the file and
    letting the rejected bytes look like work.
    """
    text = str(content or "")
    if on_disk == text.encode("utf-8"):
        return True
    try:
        decoded = on_disk.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return decoded.replace("\r\n", "\n") == text.replace("\r\n", "\n")


def _the_file_on_disk_is_the_rejected_version(ctx: Any, task_id: str,
                                              rel_path: str) -> bool:
    """True when the file on disk is byte for byte the version the QC
    REJECTED (v2.2.331).

    The ONE reader of that question is ``rejected_bytes_on_disk`` -- the
    same reader the hand-over gate asks, so the keep-the-best rule and
    the gate cannot disagree about which bytes are the rejected ones.

    The chain it walks: a revision piece's ``spec.revision_of`` names the
    piece it replaces; that piece carries the hash of the ONE file the
    QC judged; so "did the worker redo the work?" is answered by
    comparing the CURRENT hash with the hash the QC recorded.

    A file that is not a revision, or a piece the QC never judged, or a
    file that cannot be read all answer False: do not guess.
    """
    target = str(rel_path or "").strip()
    if not target:
        return False
    sub_id = str(getattr(ctx, "current_subtask_id", "") or "")
    if not sub_id:
        return False
    try:
        sub = ctx.tasks.get_subtask(sub_id)
    except Exception:  # noqa: BLE001
        return False
    if sub is None:
        return False
    try:
        return bool(rejected_bytes_on_disk(
            ctx.tasks, str(getattr(ctx, "company_id", "") or ""),
            str(task_id or ""), sub, target))
    except Exception:  # noqa: BLE001 -- a missing volume is not a crash
        log.exception("could not read the rejected hash of %s", target[:60])
        return False


def _the_file_on_disk_is_the_version_the_customer_asked_to_change(
        ctx: Any, task_id: str, rel_path: str) -> bool:
    """True when the file on disk is the DELIVERED version the CUSTOMER
    asked to change (v2.2.382).

    THE THIRD MEMBER OF ONE FAMILY.

    * v2.2.329 -- a file that is not WHOLE is not a draft worth keeping;
    * v2.2.331 -- a file that is the version the QC REJECTED is not a
      draft worth keeping;
    * **v2.2.382 -- a file that is the DELIVERED version the CUSTOMER
      asked to change is not a draft worth keeping.**

    The keep-the-best rule keeps what is on disk when the candidate is
    STRICTLY WORSE -- and with no deterministic checks to compare, the
    only signal is SIZE, so a SHORTER candidate reads as "worse". For a
    DRAFT that is right: a draft grows towards the deliverable.

    But the file on disk here is not a draft. It is the version the
    customer RECEIVED and asked to change. It is the BASELINE of the
    change -- and a change that REMOVES code is SUPPOSED to be shorter.
    Taking an ``await`` off a call makes a file two words shorter and
    makes it CORRECT.

    Live proof -- the operator's own Northwind Labs job (company
    ``178ad5f5cb64``, job ``48f3ba8f-e02f-4f17-9d46-4a391bb33de7``),
    round 3, measured on the deployed v2.2.381 build on 2026-12-01.
    The customer's quote route answered 500 because the server awaited a
    data layer that is not awaitable::

        File ".../server/main.py", line 169, in get_quote
          rows = await fetch_quotes([clean])
        TypeError: object list can't be used in 'await' expression

    The Engineer did exactly what was asked -- it took the ``await`` off
    -- and the kernel threw the fix away::

        kept the best draft for jobs/48f3ba8f-.../server/main.py: the
            candidate was worse (it is shorter than the draft already on
            disk (1014 words < 1016 words))

    Two words. The delivered version stayed on disk, the fix was never
    made, and the customer's package kept answering 500.

    THE MARKER IS A FACT, NOT A GUESS. Three of them, and all three
    have to hold:

    * the piece is a CUSTOMER-CHANGE piece -- its ``spec`` carries the
      ``change_request`` the kernel wrote when it built the piece, and
      that request is still WORKING;
    * the file on disk still holds the DELIVERED bytes -- byte for byte
      the file of the base version, the version the customer had when
      they asked (``changes.base_version_of`` and
      ``changes.version_files``, the ONE readers of both facts);
    * the worker has NOT written this path in this turn -- so the file
      on disk is not its OWN draft, which IS a draft worth keeping and
      IS compared.

    A file that fails any one of those answers False: do not guess.
    """
    target = str(rel_path or "").strip()
    if not target:
        return False
    # THE WORKER'S OWN DRAFT IS A DRAFT WORTH KEEPING.
    written = getattr(ctx, "turn_written_paths", None) or set()
    for item in written:
        if str(item or "") == target:
            return False
    sub_id = str(getattr(ctx, "current_subtask_id", "") or "")
    if not sub_id:
        return False
    try:
        sub = ctx.tasks.get_subtask(sub_id)
    except Exception:  # noqa: BLE001
        return False
    if sub is None:
        return False
    spec = getattr(sub, "spec", None)
    spec = spec if isinstance(spec, dict) else {}
    cr_id = str(spec.get("change_request") or "")
    if not cr_id:
        return False
    company_id = str(getattr(ctx, "company_id", "") or "")
    job = str(task_id or "")
    try:
        from . import changes as changes_contract
        cr = changes_contract.store_for(company_id).get(cr_id)
    except Exception:  # noqa: BLE001
        log.exception("could not read the change request %s", cr_id[:8])
        return False
    if cr is None:
        return False
    if str(getattr(cr, "status", "")) != changes_contract.STATUS_WORKING:
        return False
    try:
        base = changes_contract.base_version_of(company_id, job, spec)
    except Exception:  # noqa: BLE001
        return False
    if base <= 0:
        return False
    rel = job_relative_name(target, job)
    if not rel:
        return False
    try:
        before = changes_contract.version_files(company_id, job, base)
    except Exception:  # noqa: BLE001
        return False
    delivered = before.get(rel)
    if delivered is None:
        return False
    try:
        current = job_abs_path(company_id, job, rel).read_text(
            encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return False
    return current == delivered


async def _ask_the_ceo(ctx: Any, task_id: str, reason: str, detail: str,
                       suggested_action: str) -> None:
    """Ask the CEO -- a bot, and the boss -- to decide.

    v2.2.244. ZERO HUMAN IN THE LOOP.

    "all jobs and decisions are to be fully automated and decisions made
    by the bots" ... "ZERO HUMAN IN THE LOOP EVER" ... "the CEO is the
    ultimate boss ... he does not get to stop the completion of the
    project, that is the ultimate goal, to deliver a complete and
    working project, nothing else matters more than that"

    v2.2.41 made this message a PING to the owner, and the owner was a
    person: the task parked in ``awaiting_user_approval`` and the
    dashboard offered a button. A job whose last mile was a button is a
    job that only finishes if a person happens to be looking, and on the
    LumiGreet job (8d350c8a) nobody was.

    So the decision goes to the CEO, who is the boss and a bot. He may
    direct a fix -- but he may NOT stop the completion: the deliverable
    ships.
    """
    try:
        await ctx.bus.publish(Message.new(
            from_role=str(getattr(ctx, "role", "") or "kernel"),
            to_role="CEO",
            kind=MessageKind.REQUEST,
            body={
                "reason": reason,
                "task_id": task_id,
                "detail": detail,
                "suggested_action": suggested_action,
            },
            task_id=task_id,
            company_id=ctx.company_id,
        ))
    except Exception:  # noqa: BLE001
        log.exception("could not notify the owner (%s)", reason)


async def _ping_owner_about_quality_budget(ctx: Any, task_id: str,
                                            detail: str) -> None:
    """Tell the owner that a job is over its quality budget.

    v2.2.35. The budget ESCALATES, it does not abandon: the job stays in
    its phase, the owner is told what happened, and the operator can
    release it explicitly (``POST /api/tasks/{id}/state`` with
    ``{"state": "delivered"}``).

    v2.2.41: the job now also PARKS in ``awaiting_user_approval`` so
    the dashboard shows the release button instead of leaving the
    operator to read the log.
    """
    await _ask_the_ceo(
        ctx, task_id,
        reason="quality budget exceeded",
        detail=detail,
        suggested_action=(
            "The kernel had to intervene unusually often on this job, "
            "so it will not ship unattended. Review the deliverable, "
            "then release the job by setting its state to delivered."
        ),
    )


def _change_request_may_rewrite(ctx: Any, task_id: str) -> bool:
    """Is this write the work of an OPEN customer change request?

    v2.2.85. "A delivered file is final" -- but the customer can ask
    for a change, and the kernel then creates the revision piece that
    writes the new version to the SAME path. The old version is
    snapshotted into ``.versions/v<N>/`` first, so it stays
    downloadable.

    Live proof: the Tico Coffee job (fd52ea79). The customer asked for
    a change; the kernel created the revision piece and dispatched it;
    the Programmer wrote the new version -- and the kernel REFUSED it::

        {"error": "jobs/fd52ea79.../index.html has already shipped: the
          QC passed that deliverable. A delivered file is final and must
          not be overwritten.",
         "refused": "settled_deliverable"}

    So the kernel created a job it then forbade, and the Changes area
    could not ship a single version. The Programmer burned its whole
    model budget writing a file that was refused twice.

    The rule stays: a delivered file is final -- unless the CUSTOMER
    asked for it to change, the old version is safely snapshotted, and
    the kernel itself created the piece that is doing the work.
    """
    sub_id = str(getattr(ctx, "current_subtask_id", "") or "")
    if not sub_id:
        return False
    try:
        sub = ctx.tasks.get_subtask(sub_id)
    except Exception:  # noqa: BLE001
        return False
    if sub is None:
        return False
    spec = getattr(sub, "spec", None)
    spec = spec if isinstance(spec, dict) else {}
    cr_id = str(spec.get("change_request") or "")
    if not cr_id:
        return False
    try:
        from . import changes as changes_contract
        store = changes_contract.store_for(
            str(getattr(ctx, "company_id", "") or ""))
        cr = store.get(cr_id)
    except Exception:  # noqa: BLE001
        log.exception("could not read the change request %s", cr_id[:8])
        return False
    if cr is None:
        return False
    return str(getattr(cr, "status", "")) == changes_contract.STATUS_WORKING


def _settled_deliverable_path(ctx: Any, task_id: str, path: str) -> str:
    """The path if it is a deliverable this job has already SHIPPED.

    v2.2.44. A subtask the QC passed has shipped its file, and a
    shipped file is final. The live run overwrote the passed FlowSync
    landing page with the Bolt brand voice guide while the job still
    said "delivered".

    Only PASSED counts. A failed or superseded subtask's file is
    waiting for its revision -- and the revision writes to the same
    path -- so refusing those would break the revision loop.
    """
    target = _norm_rel(path)
    if not target:
        return ""
    # v2.2.85: a file the CUSTOMER asked to change is not final. The
    # kernel creates the revision piece for a change request and the
    # new version lands on the same path -- with the old version
    # snapshotted, so it stays downloadable. Without this the kernel
    # forbade the very write its own Changes area depends on.
    if _change_request_may_rewrite(ctx, task_id):
        return ""
    try:
        from .task import SubtaskState
        subs = ctx.tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        return ""
    for sub in subs or []:
        if getattr(sub, "state", None) is not SubtaskState.PASSED:
            continue
        candidates = [str(getattr(sub, "deliverable_path", "") or "")]
        spec = getattr(sub, "spec", None)
        if isinstance(spec, dict):
            candidates.append(str(spec.get("output_path") or ""))
        # v2.2.71: the SET is protected, not just its ENTRY.
        #
        # A landing page is index.html + styles.css + app.js, and the
        # subtask records only the ENTRY as its deliverable path (a set
        # has exactly one deliverable path -- its entry). So the guard
        # above protected one file out of three, and the other two could
        # be overwritten after the job had shipped.
        #
        # Live proof: job 690829a3. The QC passed at 20:51:16 and the
        # CEO told the owner "Shipped" at 20:51:50. The Programmer then
        # rewrote styles.css at 20:53:40 and app.js at 20:54:54 -- both
        # AFTER the shipment, both refused for index.html only because
        # index.html happened to be the entry. The customer received an
        # archive that did not match the files.
        try:
            spec_obj = getattr(sub, "spec", None)
            spec_obj = spec_obj if isinstance(spec_obj, dict) else {}
            pinned = str(spec_obj.get("output_path")
                         or getattr(sub, "deliverable_path", "") or "")
            declared, _entry = _declared_set(ctx, pinned, sub)
        except Exception:  # noqa: BLE001
            declared = set()
        # v2.2.151: A PASSED PIECE PROTECTS THE FILES IT OWNS -- NOT
        # EVERY FILE THE BRIEF DECLARES.
        #
        # The live proof: the Salt Creek teaser package (task
        # f0da31e1). The deliverable is TWO files -- a cut sheet and an
        # .srt. The Copywriter wrote the .srt and the QC passed it. The
        # Writer was told to write the cut sheet, wrote it, and the
        # kernel REFUSED the write:
        #
        #     jobs/f0da31e1-.../saltcreek-teaser-cut-sheet.md has already
        #     shipped: the QC passed that deliverable. A delivered file is
        #     final and must not be overwritten.
        #
        # The cut sheet had NEVER BEEN WRITTEN. It was not on disk, and
        # no piece had produced it. What had shipped was the OTHER file.
        #
        # The reason is v2.2.71: "the SET is protected, not just its
        # ENTRY". It protected every file of the DECLARED set, so a file
        # the brief merely NAMES became un-writable the moment any piece
        # passed. The job could never finish: the piece that owed the
        # cut sheet was forbidden to write it, and the COO's recovery
        # (a replacement piece) was refused as a duplicate -- so the job
        # sat in qc_review for ever and the customer got ONE file of two.
        #
        # The rule is v2.2.148's: a piece is responsible for the files it
        # produces. So a passed piece protects the files IT OWNS, and a
        # file another piece still owes is still owed.
        owned: set[str] = set()
        try:
            # v2.2.242. The names are PATHS inside the job folder, so
            # the ownership reader compares like with like. A PASSED
            # file in a subdirectory was not protected at all before
            # this: the set it was looked up in was a set of nonsense
            # paths, so nothing matched and the file could be
            # overwritten after the job had shipped it.
            names = [job_relative_name(str(p), task_id)
                     for p in (declared or set())]
            owned = {str(n) for n in
                     _piece_ownable_files(ctx, task_id, sub, names)}
        except Exception:  # noqa: BLE001
            log.exception("could not decide what the passed piece owns")
        for path_in_set in declared or set():
            if job_relative_name(str(path_in_set), task_id) in owned:
                candidates.append(str(path_in_set))
        for cand in candidates:
            if cand and _norm_rel(cand) == target:
                # v2.2.322. A PASSED PIECE DOES NOT SETTLE A FILE THAT IS
                # NOT A WHOLE FILE.
                #
                # Live proof -- the customer's LumiGreet job (44c4247c),
                # measured on the deployed v2.2.321 build, 2026-11-22. The
                # QC passed a truncated ``frontend/src/App.tsx`` (the file
                # on disk and the passed piece's ``qc_file_hash`` are the
                # same sha256), so the piece SETTLED the file -- and the
                # job was ready to ship a file that does not compile. The
                # replacement piece the owed-file reader plans for it
                # could not write it: this guard refused the write
                # because the file had already shipped.
                #
                # A file that is not a whole file was never shipped.
                if _the_file_is_not_a_whole_file(ctx, task_id, target):
                    return ""
                # v2.2.373. A file that cannot be IMPORTED was never
                # shipped either -- the same rule, the same reason: the
                # customer cannot run it, so it is still owed.
                if _the_file_cannot_be_imported(ctx, task_id, target):
                    return ""
                return target
    return ""


def _pinned_output_path(ctx: Any, sub: Any = None) -> str:
    """The output path the current subtask's contract pins, if any.

    v2.2.328. THE READER CAN BE ASKED ABOUT A PIECE.
    ``sub`` names the piece; without it the reader asks the context for
    the piece it is working on. ONE reader, two ways to name the piece --
    and the piece that OWNS a file is not always the piece the turn
    happens to be about.

    v2.2.13: the subtask spec's ``output_path`` is the file the
    deliverable MUST land in. ``_pin_deliverable_filename`` set it to
    jobs/<parent id>/<declared filename> for final subtasks.

    v2.2.44: the pin belongs to ONE job.

    The contract means "THIS subtask's deliverable must be at THIS
    path". If the subtask the context remembers is not a subtask of the
    task this turn is working on, there is no contract to enforce -- and
    enforcing one rewrites the worker's path into ANOTHER job's
    deliverable. That is not a hypothetical: on the live run the Bolt
    guide was written over the already shipped FlowSync landing page,
    and the kernel's own note said "this subtask's deliverable must be
    jobs/<flowsync>/flowsync-landing-page.md" while the worker was on
    the Bolt brief.

    A stale context is fixed at the source (the agent drops the subtask
    id on a task switch), and THIS check makes the consequence
    impossible even if a stale context arrives by some other route.
    """
    if sub is None:
        sub_id = getattr(ctx, "current_subtask_id", None)
        if not sub_id:
            return ""
        try:
            sub = ctx.tasks.get_subtask(sub_id)
        except Exception:  # noqa: BLE001
            return ""
        if sub is None:
            return ""
    # The pin must belong to the task this turn is working on.
    current_task = str(getattr(ctx, "current_task_id", "") or "")
    parent = str(getattr(sub, "parent_id", "") or "")
    if current_task and parent and parent != current_task:
        try:
            ctx.bus.crutch_counters["stale_subtask_pin_refused"] = (
                ctx.bus.crutch_counters.get("stale_subtask_pin_refused", 0) + 1
            )
        except Exception:  # noqa: BLE001
            pass
        return ""
    # A subtask that has already finished has already shipped its file.
    #
    # The live corruption: the pin named the FLOWSYNC subtask, which the
    # QC had already PASSED. Its file was a shipped deliverable, and the
    # Bolt turn overwrote it. A terminal subtask is not a contract
    # anybody may write to -- the revision that replaces a rejected
    # draft is a NEW subtask with the same path, and it is this
    # subtask that would be pinned.
    state = getattr(sub, "state", None)
    try:
        from .task import SubtaskState
        if state in SubtaskState.terminal():
            try:
                ctx.bus.crutch_counters["terminal_subtask_pin_refused"] = (
                    ctx.bus.crutch_counters.get(
                        "terminal_subtask_pin_refused", 0) + 1
                )
            except Exception:  # noqa: BLE001
                pass
            return ""
    except Exception:  # noqa: BLE001
        pass
    spec = getattr(sub, "spec", None) or {}
    if not isinstance(spec, dict):
        return ""
    out = spec.get("output_path")
    return str(out) if out else ""


def _brief_sections_for(sub: Any, ctx: Any) -> list[str]:
    """The sections the BRIEF for this subtask requires, if it states any.

    v2.2.50. The task's spec is the brief of record: the v2 bridge
    puts the brief there verbatim. The subtask's spec is the worker's
    composition of it, and a composition is a second copy -- copies
    drift. So the task is asked first, and the subtask is the
    fallback.

    Without this, a brief dispatched through the v2 bridge (which
    stores it under ``text``) declared nothing, and the role card's
    list was the only contract the checker knew -- even when the brief
    forbade a section the card demanded.
    """
    specs: list[Any] = []
    try:
        parent_id = str(getattr(sub, "parent_id", "") or "")
        tasks = getattr(ctx, "tasks", None)
        if parent_id and tasks is not None:
            task = tasks.get(parent_id)
            if task is not None:
                specs.append(getattr(task, "spec", None))
    except Exception:  # noqa: BLE001
        pass
    specs.append(getattr(sub, "spec", None))
    return brief_contract.required_sections(*specs)


def _deterministic_checks_for(ctx: Any) -> dict[str, Any]:
    """The deterministic checks the current subtask's role card defines.

    v2.2.32: keep-the-best scores a draft with the SAME checks the QC
    path uses, so the kernel and the rubric can never disagree about what
    "good" means. A role with no card (or a card with no checks) has no
    objective criteria at all.

    v2.2.50: the brief's contract is applied here too, for the same
    reason -- the card's required sections are a DEFAULT, and a brief
    that says otherwise wins.
    """
    sub_id = getattr(ctx, "current_subtask_id", None)
    if not sub_id:
        return {}
    try:
        sub = ctx.tasks.get_subtask(sub_id)
    except Exception:  # noqa: BLE001
        return {}
    if sub is None:
        return {}
    from .role_cards import get_card, card_checks
    card = get_card(str(getattr(sub, "assigned_to", "") or "")) or {}
    checks = card_checks(card)
    return brief_contract.checks_for(checks, _brief_sections_for(sub, ctx))


def _owns_path(ctx: Any, path: str) -> bool:
    """True when the file at ``path`` is this subtask's own deliverable.

    v2.2.32: keep-the-best must only compare against a previous draft of
    THIS deliverable. Two cases count:

    1. the current subtask already produced a file there (it recorded a
       deliverable path) -- e.g. the stall watchdog re-dispatched it;
    2. the current subtask DECLARES that path AND a sibling actually
       produced a file there -- the revision case, where the sibling is
       the subtask QC rejected.

    A sibling that merely *declares* a different path must not gate this
    write, or one subtask could freeze another one's deliverable.
    """
    sub_id = getattr(ctx, "current_subtask_id", None)
    if not sub_id:
        return False
    try:
        cur = ctx.tasks.get_subtask(sub_id)
    except Exception:  # noqa: BLE001
        return False
    if cur is None:
        return False
    target = _norm_rel(path)
    if not target:
        return False
    recorded = _norm_rel(str(getattr(cur, "deliverable_path", "") or ""))
    if recorded and recorded == target:
        return True
    spec = getattr(cur, "spec", None) or {}
    declared = _norm_rel(str(spec.get("output_path") or "")) if isinstance(spec, dict) else ""
    if not declared or declared != target:
        return False
    try:
        siblings = ctx.tasks.all_subtasks(parent_id=cur.parent_id)
    except Exception:  # noqa: BLE001
        return False
    for s in siblings:
        if s.id == cur.id:
            continue
        rec = _norm_rel(str(getattr(s, "deliverable_path", "") or ""))
        if rec and rec == target:
            return True
    return False


def _content_hash_bytes(data: bytes) -> str:
    """The fingerprint of some CONTENT: sha256, truncated to 32 hex chars.

    v2.2.87. One fingerprint, one place -- this is the value the QC's
    verdict records and the watchdog compares against.
    """
    import hashlib
    try:
        return hashlib.sha256(data).hexdigest()[:32]
    except Exception:  # noqa: BLE001
        return ""


def _content_hash(path: Any) -> str:
    """The fingerprint of a file's content, or "" if it cannot be read.

    v2.2.87. ONE fingerprint, ONE place.

    The QC's verdict records the hash of the content it judged, and the
    watchdog compares that hash with the file on disk to answer "did
    the work change?". The two sides used DIFFERENT algorithms: the
    verdict stored ``sha256(...)[:32]`` and the watchdog computed the
    full 64-character sha256. They could never be equal -- so the
    comparison always said "the file changed", and the rule that
    recognises "this revision was never redone" never fired once.

    Live proof: the Tico Coffee job (fd52ea79). The revision piece was
    running with the QC's version still at its path, and the watchdog
    had no idea: the verdict's hash was 32 characters and the file's was
    64, so "unchanged" and "changed" looked identical.

    The value is the truncated sha256 the verdict already stores, so the
    verdicts already on disk still compare correctly.
    """
    from pathlib import Path
    try:
        return _content_hash_bytes(Path(path).read_bytes())
    except Exception:  # noqa: BLE001
        return ""


# The marker a file of a SET contributes when it cannot be read. It is
# part of the fingerprint, not an absence: a set with a missing file is
# a DIFFERENT set from the set that was judged, and the QC has to be
# allowed to rule on it again.
_MISSING_FILE = "missing"


def _set_member_file(company_id: str, task_id: str, name: str,
                      entry_file: Any,
                      extra_job_ids: list[str] | None = None,
                      bus: Any = None) -> Any:
    """The file a declared member of a deliverable SET is on disk, or None.

    A bare name is the file the worker wrote NEXT TO THE ENTRY: a set
    lives in one folder. A name the brief spelled out as a path is
    resolved with the SAME helper ``write_file`` uses, so the kernel
    fingerprints the file the worker actually wrote.

    Nothing here is a guess. A member that cannot be found is None, and
    the fingerprint says so with a marker -- the verdict is not lost to
    a file that happens to be unreadable.
    """
    from pathlib import Path
    rel = str(name or "").replace("\\", "/").strip()
    if not rel:
        return None
    if "/" not in rel and entry_file is not None:
        try:
            sibling = Path(entry_file).parent / rel
            if sibling.is_file():
                return sibling
        except OSError:
            pass
    try:
        p = _resolve_workspace_file(company_id, rel, task_id,
                                    extra_job_ids=extra_job_ids, bus=bus)
    except Exception:  # noqa: BLE001
        p = None
    if p is None:
        return None
    try:
        return p if p.is_file() else None
    except OSError:
        return None


def _deliverable_fingerprint(company_id: str, task_id: str,
                             deliverable_path: str, spec: Any,
                             extra_job_ids: list[str] | None = None,
                             bus: Any = None) -> str:
    """The fingerprint of a DELIVERABLE: the whole SET, not one file of it.

    v2.2.121. A verdict is final for the CONTENT it judged, and the
    content it judged is the WHOLE deliverable -- for a landing page
    that is index.html + styles.css + app.js, not index.html alone.

    The live failure: the QC rules "pass" on the ENTRY, the worker then
    changes the stylesheet, the entry's hash does not move, so the
    verdict STANDS and the job ships with a stylesheet nobody ever
    looked at. The customer gets a page that was never reviewed.

    So the fingerprint of a SET covers every DECLARED file (the entry
    included) plus the entry path. A piece that declares no set -- a
    document job -- keeps the plain content hash of its file, byte for
    byte, so the verdicts already on disk stay comparable and nothing
    re-reviews for no reason.

    The value is stable across processes and restarts: it is built from
    NAMES and content hashes only -- no absolute path, no dict order, no
    timestamp.

    ONE implementation. The verdict handler writes this value and
    ``bus._file_hash`` computes this value with the same inputs, so the
    two sides cannot disagree: a fingerprint written by one and compared
    by the other is worth nothing if they can.

    A set judged by the OLD kernel carries a plain content hash, which is
    a different string from this one. The pair does not match, so the QC
    is allowed to rule once more on that piece -- which is the SAFE
    direction (a re-review, never a blind pass).
    """
    from . import brief as brief_contract
    try:
        contract = brief_contract.contract_for(spec or {})
    except Exception:  # noqa: BLE001
        contract = {}
    names = contract.get("required_files") or []
    declared: list[str] = []
    if isinstance(names, (list, tuple)):
        for raw in names:
            name = str(raw or "").strip()
            if name and name not in declared:
                declared.append(name)

    entry_path = str(deliverable_path or "")
    try:
        entry_file = _resolve_workspace_file(
            company_id, entry_path, task_id,
            extra_job_ids=extra_job_ids, bus=bus)
    except Exception:  # noqa: BLE001
        entry_file = None

    # A DOCUMENT job: the deliverable is one file, and its fingerprint is
    # that file's content hash -- exactly what the kernel stored before,
    # so the verdicts already on disk stay comparable.
    #
    # A set of ONE declared file is a document job too: the file IS the
    # whole deliverable, and fingerprinting it as a set would only churn
    # the stored value for no gain.
    if len(declared) < 2:
        if entry_file is not None and entry_file.exists():
            return _content_hash(entry_file)
        return ""

    # A SET: every declared file, the entry included, plus the entry
    # path -- so the same files delivered under a different entry are a
    # different deliverable.
    parts: list[str] = ["entry-path=" + _norm_rel(entry_path)]
    entry_hash = ""
    if entry_file is not None and entry_file.exists():
        entry_hash = _content_hash(entry_file)
    parts.append("entry=" + (entry_hash or _MISSING_FILE))
    for name in sorted(declared):
        member = _set_member_file(company_id, task_id, name, entry_file,
                                   extra_job_ids=extra_job_ids, bus=bus)
        member_hash = _content_hash(member) if member is not None else ""
        parts.append("file=" + name + "=" + (member_hash or _MISSING_FILE))
    return _content_hash_bytes("\n".join(parts).encode("utf-8"))


def effective_deliverable_spec(company_id: str, parent_id: str, spec: Any,
                                tasks: Any = None) -> dict[str, Any]:
    """The spec that carries the file contract this deliverable really has.

    v2.2.121. The piece's own spec often does NOT carry the contract: the
    contract is the JOB's brief of record, and the COO's composition of
    it is a second copy (v2.2.64, v2.2.104). So the fingerprint asks the
    SAME question the missing-file check asks -- otherwise the verdict
    would fingerprint "no set" for a deliverable the kernel elsewhere
    calls a set of three files.

    ONE implementation: the verdict handler and ``bus._file_hash`` both
    come through here, so both sides fingerprint the same set.
    """
    ctx = _SetContext(company_id, tasks)
    return _effective_set_spec(ctx, str(parent_id or ""),
                                spec if isinstance(spec, dict) else {})


def _resolve_deliverable_path(ctx: Any, sub: Any, reported: str) -> str:
    """The path the deliverable ACTUALLY lives at.

    v2.2.26: the kernel must not trust the path the model reports.

    Live symptom: the MiraTent deliverable was written CORRECTLY to
    ``jobs/<task>/miratent-translation.md`` -- write_file rewrote the
    model's misspelling to the pinned path -- but the worker then
    reported "mirentent-translation.md" in its hand-off message, and
    the kernel recorded THAT. The subtask pointed at a file that did
    not exist: the QC was asked to review a missing file, the
    auto-deliver watchdog looked for the wrong name, and the final
    verification could not find the deliverable.

    The order of authority:
      1. the PINNED path (the contract) if the file is there;
      2. the path the kernel already recorded, if the file is there;
      3. the reported path, if the file is there;
      4. otherwise the reported path, so the QC's "the file is
         missing" verdict stays honest.
    """
    candidates: list[str] = []
    pinned = _pinned_output_path(ctx)
    # v2.2.64: a SET deliverable has ONE deliverable path -- its ENTRY.
    #
    # The live failure: the Engineer handed the QC
    # ``jobs/<task>/styles.css`` and the QC reviewed the CSS file
    # instead of the page. The brief had said, in as many words, "the
    # entry point index.html" -- and the QC rejected the hand-off for
    # misreporting it. So the kernel resolves the entry itself instead
    # of letting a worker pick a member of the set.
    set_paths, set_entry = _declared_set(ctx, pinned, sub)
    # v2.2.77: the set's ENTRY is the deliverable of the subtask that
    # DELIVERS the set -- not of every subtask in the job.
    #
    # The live failure: the Verdem Coffee job's brief declared a set
    # (index.html, styles.css, app.js; entry index.html), and the plan
    # was Copywriter (the deck) -> Programmer (the page). The
    # Copywriter's deck is an INPUT to the page, not a member of the
    # declared set. But the entry was applied to it anyway, so the
    # kernel "corrected" the Copywriter's reported path from
    # jobs/<job>/copy-deck.md to jobs/<job>/index.html -- a file that
    # did not exist yet, because the Programmer had not written it.
    #
    # And the deck was then judged as if it were the page: it was
    # auto-failed with "contains banned phrase: 'placeholder'" -- a
    # phrase the deck never contained. The Copywriter rewrote a clean
    # deck twice and was told twice that the defect was still there.
    #
    # v2.2.74 established the rule for the CHECKS ("the whole-set
    # checks belong to the subtask that delivers the set"). The PATH
    # needs the same rule: a subtask that does not deliver the set has
    # its own deliverable, and that deliverable's path stands.
    if set_entry:
        parent_id = (str(getattr(sub, "parent_id", "") or "")
                     or str(ctx.current_task_id or ""))
        if not _delivers_the_whole_set(ctx, sub, parent_id):
            set_entry = ""
            set_paths = set()
    if set_entry:
        candidates.append(set_entry)
    if pinned:
        candidates.append(pinned)
    existing = str(getattr(sub, "deliverable_path", "") or "")
    if existing:
        candidates.append(existing)
    reported = str(reported or "")
    if reported:
        candidates.append(reported)

    for cand in candidates:
        try:
            p = _resolve_workspace_file(ctx.company_id, cand,
                                        ctx.current_task_id,
                                        extra_job_ids=_scope_job_ids(ctx, sub),
                                        bus=ctx.bus)
        except Exception:  # noqa: BLE001
            p = None
        if p is not None and p.exists():
            if _norm_rel(cand) != _norm_rel(reported) and reported:
                ctx.bus.crutch_counters["deliverable_path_corrected"] = (
                    ctx.bus.crutch_counters.get("deliverable_path_corrected", 0) + 1
                )
                log.warning(
                    "corrected the reported deliverable path: %s -> %s",
                    reported, cand,
                )
            # v2.2.64: and if the path that won is a MEMBER of the set
            # but not the entry, the entry is the deliverable. The
            # customer opens the entry; the QC must review it; the
            # delivery gate must find it.
            if (set_entry and _norm_rel(cand) != _norm_rel(set_entry)
                    and _norm_rel(cand) in set_paths):
                ctx.bus.crutch_counters["deliverable_path_corrected"] = (
                    ctx.bus.crutch_counters.get("deliverable_path_corrected", 0) + 1
                )
                log.warning(
                    "the deliverable is a SET: %s is not the entry; "
                    "using %s", cand, set_entry,
                )
                return set_entry
            return cand
    return reported or existing or ""


def _declared_set_files(ctx: Any, parent_id: str,
                        spec: dict[str, Any]) -> dict[str, str]:
    """The declared deliverable set, as it is ON DISK.

    v2.2.68. The names come from the brief (one reader:
    ``brief.contract_for``); the content comes from the job folder --
    the same folder the package is built from, so "the set is complete"
    and "the set is what the package contains" are the same truth.

    A file that is not on disk is simply absent from the result: the
    checker looks at what EXISTS, and the missing-file check is a
    different check with a different answer.
    """
    from . import brief as brief_contract
    try:
        contract = brief_contract.contract_for(spec)
        if not contract:
            parent_spec = getattr(ctx.tasks.get(parent_id), "spec", None)
            contract = brief_contract.contract_for(parent_spec)
        names = contract.get("required_files") or []
        if not isinstance(names, (list, tuple)) or not names:
            return {}
        folder = _job_folder(ctx, parent_id)
        out: dict[str, str] = {}
        for raw in names:
            name = str(raw or "").strip()
            if not name:
                continue
            if name.startswith("jobs/"):
                parts = name.split("/", 2)
                if len(parts) != 3 or parts[1] != str(parent_id):
                    continue
                name = parts[2]
            if not name:
                continue
            try:
                p = folder / name
                if not p.is_file():
                    continue
                out[name] = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        return out
    except Exception:  # noqa: BLE001
        log.exception("could not read the deliverable set of %s",
                      str(parent_id)[:8])
        return {}


def _declared_set_is_complete(ctx: Any, parent_id: str,
                              spec: dict[str, Any],
                              files: dict[str, str]) -> bool:
    """Is the WHOLE declared set on disk?

    v2.2.234. THE PRODUCTION BAR IS A DELIVERY GATE.

    A set is built one file at a time: the worker writes its file and
    hands THAT file over while the rest of the product is still being
    written by the rest of the crew. So a check that grades the SET only
    means something when the set is COMPLETE -- which is the moment the
    customer is about to get it.

    Live proof -- the LumiGreet job (69d124c5), measured on the v2.2.223
    build: the check said "the brief asks for a server component, and
    the deliverable has no proof of it" to every worker at every step,
    and the hand-off was refused for a reason that is only true while
    the set is incomplete.
    """
    from . import brief as brief_contract
    try:
        contract = brief_contract.contract_for(spec)
        if not contract:
            parent_spec = getattr(ctx.tasks.get(parent_id), "spec", None)
            contract = brief_contract.contract_for(parent_spec)
        names = contract.get("required_files") or []
        if not isinstance(names, (list, tuple)) or not names:
            return False
        wanted = {str(n).strip().lstrip("./") for n in names
                  if str(n or "").strip()}
        if not wanted:
            return False
        have = {str(k).lstrip("./") for k in (files or {})}
        return wanted.issubset(have)
    except Exception:  # noqa: BLE001
        log.exception("could not read the declared set of %s",
                      str(parent_id)[:8])
        return False


def _problems_this_piece_owns(ctx: Any, parent_id: str,
                              spec: dict[str, Any], sub: Any,
                              findings: list[Any]) -> list[str]:
    """The problems in the files THIS PIECE owns.

    v2.2.348. ONE reader for "is this a problem of THIS piece": the same
    one the bus uses (``piece_owned_files`` + ``problems_for_owned_files``),
    so the two paths for "does this deliverable hang together?" cannot
    disagree about the answer.

    Live proof -- the Beacon & Form eval job (``9e63195d``), measured on
    the build that ships, 2026-11-25: the script's hand-off was refused
    for ever over two dead rules in the STYLESHEET, whose piece had
    already passed. The script's worker was asked to fix a file it did
    not own, and the job could neither finish nor fail.
    """
    try:
        owned = piece_owned_files(ctx, parent_id, spec, sub)
        declared = _declared_file_names(ctx, parent_id, spec)
        return problems_for_owned_files(findings, owned, declared)
    except Exception:  # noqa: BLE001
        log.exception("could not read the owned files of %s",
                      str(parent_id)[:8])
        return []


def _web_consistency_findings(ctx: Any, parent_id: str,
                               spec: dict[str, Any]) -> list[Any]:
    """Does this deliverable hang together?

    v2.2.68. A deliverable that is a web page, a stylesheet and a script
    is only a deliverable if the three agree with each other. The live
    Tico Coffee landing page shipped three files that did not: the page
    used ``.container`` where the stylesheet had ``.wrap``, and so on.

    A set that is not a web set produces no findings -- the check never
    invents a contract the brief did not ask for.

    v2.2.101. On a REVISION the findings are judged against the version
    the change was asked to change, so the problems that were already
    there do not come back as work orders.
    """
    findings, _problems, _judged = _deliverable_consistency(
        ctx, parent_id, spec)
    return findings


async def _auto_hand_off_to_qc(ctx: Any, sub: Any, rel_path: str) -> dict[str, Any]:
    """Hand a freshly written deliverable to QC.

    v2.2.13: the worker is supposed to do this with two tool calls.
    The model often did not, and the job shipped with nothing reviewed.
    The kernel does it instead: the subtask moves to IN_QC and QC gets
    the request (through ``_send_message``, so the deterministic QC
    checks still run first).

    v2.2.58: the hand-off waits for the WHOLE SET.

    Live symptom: the Tico Coffee landing page (f409f69e), three
    attempts in a row. The worker wrote ``index.html``, the kernel
    handed it to the QC at once, and the QC's deterministic check said
    "the deliverable is missing the file 'styles.css'; the deliverable
    is missing the file 'app.js'". The subtask was failed -- WHILE THE
    WORKER WAS STILL IN ITS TURN, about to write the other two files.

    So the job failed for a reason that was about to stop being true,
    three times, and the worker never learned it had simply not
    finished.

    A deliverable that is a SET of files is only ready when the SET is
    on disk. The declared set comes from the brief's contract (one
    reader: ``brief.contract_for``), and the files are checked in the
    job folder -- the same place the package is built from.

    Returns ``{"handed": bool, "missing": [...]}``.
    """
    sub_id = getattr(ctx, "current_subtask_id", None)
    if not sub_id:
        return {"handed": False, "missing": []}
    try:
        subtask = ctx.tasks.get_subtask(sub_id)
    except Exception:  # noqa: BLE001
        return {"handed": False, "missing": []}
    if subtask is None:
        return {"handed": False, "missing": []}
    from .task import SubtaskState
    if subtask.state in (SubtaskState.PASSED, SubtaskState.SUPERSEDED):
        return {"handed": False, "missing": []}
    # Already with QC (the kernel or the worker handed it over).
    if subtask.state == SubtaskState.IN_QC and getattr(subtask, "deliverable_path", ""):
        return {"handed": False, "missing": []}
    spec = getattr(subtask, "spec", None) or {}
    if not isinstance(spec, dict):
        spec = {}
    parent_id = str(getattr(subtask, "parent_id", "")
                    or getattr(ctx, "current_task_id", "") or "")
    # v2.2.58: the set must be COMPLETE before the reviewer sees it.
    #
    # v2.2.104: the contract is the EFFECTIVE one (the parent's, when
    # the subtask's own spec carries none), so this agrees with the ONE
    # decision (``set_completion_action``) about what the set is.
    #
    # v2.2.148: the set is the PIECE's set -- the files this piece
    # owns. A job that is split into pieces is a pipeline: the piece
    # that produces the CSV is not answerable for the memo a LATER
    # piece produces, and refusing its hand-over over that file failed
    # it (task 996994e8).
    missing = [str(m) for m in
               (_piece_declared_set(ctx, parent_id, subtask)
                .get("missing") or [])]
    if missing:
        log.info("auto hand-off: subtask %s is not finished yet -- %d "
                 "declared file(s) still missing: %s",
                 sub_id[:8], len(missing), ", ".join(missing))
        # v2.2.59: the worker reads the note and often ends its turn
        # anyway, so the kernel asks for the missing files itself.
        try:
            await ctx.bus.request_incomplete_set(
                parent_id, subtask, missing,
                round_id=getattr(ctx, "round_id", None))
        except Exception:  # noqa: BLE001
            log.exception("could not ask for the missing files of %s",
                          sub_id[:8])
        return {"handed": False, "missing": missing}
    # v2.2.68: the set is COMPLETE, but is it CONSISTENT?
    #
    # The live Tico Coffee landing page (fd52ea79) was written by one
    # Programmer in one turn: index.html + styles.css + app.js. The
    # three files did not agree about class names -- the page used
    # ".container" where the stylesheet had ".wrap", ".site-nav" where
    # it had ".primary-nav", ".farm" where it had ".farm-card". The
    # page the customer would have published had no column width, no
    # navigation styling and no farm cards.
    #
    # The QC found it, and the QC was RIGHT -- but the cost was a whole
    # revision cycle, and the revision turn burned 16 model iterations
    # and most of its tool cap trying to re-derive the mismatch by
    # hand, because the worker had no cheap way to KNOW that its own
    # deliverable did not hang together.
    #
    # So the kernel knows now, in milliseconds. A deliverable that does
    # not hang together is not handed to the reviewer: the reviewer
    # would only re-find what the kernel already knows, at the price of
    # a full review cycle.
    #
    # It is a "not ready" condition, not a failure -- the same shape as
    # an incomplete set (v2.2.58). The worker is told what is wrong and
    # fixes it; the job does not fail because of it.
    findings = _web_consistency_findings(ctx, parent_id, spec)
    # v2.2.348. THE PROBLEMS THAT BLOCK THIS PIECE ARE THE PIECE'S OWN.
    #
    # Live proof -- the Beacon & Form eval job (9e63195d), measured on
    # the build that ships, 2026-11-25. The job declared THREE files. The
    # stylesheet's piece PASSED at 11:46:57; the script's piece wrote its
    # file at 11:50:42; and at 11:52:55 the kernel's own consistency check
    # refused the SCRIPT's hand-off with "the stylesheet has a rule for
    # 'app-footer' but nothing in the page uses that class" -- and asked
    # the SCRIPT's worker to fix a defect in the STYLESHEET.
    #
    # The script's worker cannot fix it by changing the script. The
    # hand-off was refused for ever, the piece stayed `running`, and the
    # delivery gate ("a subtask QC has not ruled on yet") never opened:
    # the job could neither finish nor fail, and it shipped nothing.
    #
    # The kernel already has the rule -- "a finding that names a file is
    # that file's problem" (v2.2.174) -- and the BUS path applies it.
    # The AUTO HAND-OFF path did not: it took every error in the set. ONE
    # rule, TWO readers, and they disagreed.
    #
    # So the same reader answers here. A piece that owns one file of the
    # set is not held hostage to a defect in another one: the REVIEWER is
    # the judge of the set, and the reviewer has the whole package.
    problems = _problems_this_piece_owns(ctx, parent_id, spec, subtask,
                                         findings)
    if problems:
        log.info("auto hand-off: subtask %s is not consistent yet -- %s",
                 sub_id[:8], "; ".join(problems[:4]))
        ctx.bus.crutch_counters["deliverable_inconsistent"] = (
            ctx.bus.crutch_counters.get("deliverable_inconsistent", 0) + 1)
        # v2.2.68: the kernel has rejected this draft, and the model was
        # told exactly what was wrong. That is the ONE exception the
        # write-once-per-turn rule has: a rewrite that fixes a rejected
        # draft is a fix-with-feedback loop, not the blind re-draft the
        # rule was written to stop. Without this the worker would be
        # told "you already wrote that file" and told to hand over a
        # deliverable the kernel has just called broken.
        try:
            _rejected = ctx.turn_draft_rejected
            if _rejected is None:
                _rejected = set()
                ctx.turn_draft_rejected = _rejected
            # v2.2.348. A WORKER MAY NOT REWRITE A FILE IT DOES NOT OWN.
            #
            # The exception lists the files the worker may write again, and
            # it listed the WHOLE declared set -- so the script's worker
            # rewrote the PAGE (another piece's file) and made the set
            # disagreeer rather than agreeer. The live job's page grew from
            # 4,003 to 4,368 bytes under a worker that did not own it.
            #
            # The piece owns its files: the same reader (v2.2.174).
            for name in piece_owned_files(ctx, parent_id, spec, subtask):
                _rejected.add(f"jobs/{parent_id}/{name}")
        except Exception:  # noqa: BLE001
            log.exception("could not allow a rewrite of %s", sub_id[:8])
        try:
            await ctx.bus.request_consistency_fix(
                parent_id, subtask, problems,
                round_id=getattr(ctx, "round_id", None))
        except Exception:  # noqa: BLE001
            log.exception("could not tell %s to fix its deliverable",
                          sub_id[:8])
        return {
            "handed": False,
            "missing": [],
            "inconsistent": problems,
            "warnings": [f.detail for f in findings if f.severity != "error"][:10],
        }
    brief = spec.get("brief") or spec.get("assignment") or ""
    requirements = spec.get("requirements")
    body: dict[str, Any] = {
        "text": f"Deliverable ready for review: {getattr(subtask, 'title', '')}",
        "deliverable_path": rel_path,
        "subtask_id": subtask.id,
        "brief": brief,
        "auto_handoff": True,
    }
    if requirements:
        body["requirements"] = requirements
    # v2.2.55: package the job folder and tell the reviewer what is in
    # it. The reviewer used to see ONE file and had no way to know that
    # a landing page is a page plus a stylesheet plus a script -- so a
    # deliverable could be "a file with the right name" and still be
    # missing everything the brief asked for.
    # v2.2.55: package the job folder and tell the reviewer what is in
    # it.
    #
    # v2.2.149: the reviewer's view is built in ONE place, so the package,
    # the file list and the files' text are ONE snapshot -- and the
    # reviewer is told that the archive is the kernel's.
    try:
        body = attach_review_input(ctx, body, subtask, parent_id)
    except Exception:  # noqa: BLE001
        log.exception("could not attach the deliverable for %s", sub_id[:8])
    package_path = str(body.get("deliverable_package") or "")
    manifest = body.get("deliverable_manifest") or {}
    if package_path:
        files = manifest.get("files") or []
        listed = ", ".join(f.get("path", "") for f in files[:40])
        body["text"] = (
            f"Deliverable ready for review: {getattr(subtask, 'title', '')}. "
            f"It is {len(files)} file(s): {listed}. "
            f"All of them are in the package {package_path}."
        )
    # The subtask is now IN_QC and the file is on record as handed
    # over. The QC request itself still goes through _send_message so
    # the deterministic checks run first.
    try:
        subtask.transition(SubtaskState.IN_QC, by="kernel",
                           note="deliverable written; handed to QC")
        # v2.2.58: for a SET, the deliverable path is the ENTRY -- the
        # pinned path -- not whichever file happened to be written last.
        # The delivery gate and the customer both look for the entry.
        subtask.deliverable_path = _pinned_output_path(ctx) or rel_path
        ctx.tasks.save_subtask(subtask)
    except Exception:  # noqa: BLE001
        log.exception("auto hand-off could not mark %s as in QC", sub_id[:8])
        return {"handed": False, "missing": []}
    try:
        out = await _send_message.fn(
            {"to": "QC", "kind": "request", "body": body}, ctx)
    except Exception:  # noqa: BLE001
        log.exception("auto hand-off to QC failed for %s", sub_id[:8])
        return {"handed": False, "missing": []}
    if isinstance(out, dict) and out.get("error"):
        # The deterministic check refused the file. The subtask was
        # auto-failed; the worker will be told and revise.
        return {"handed": False, "missing": []}
    return {"handed": bool(out and out.get("sent")), "missing": []}


def _declared_set(ctx: Any, pinned: str, sub: Any = None) -> tuple[set[str], str]:
    """The paths a SET deliverable may be written to, and its ENTRY.

    v2.2.58. When the brief declares a set of files, the pinned path
    is only the ENTRY of that set, not the whole contract. The set is
    the declared file names, each in the job folder of the task.

    v2.2.64. The ENTRY is returned as well, and the CONTRACT comes from
    the TASK's spec, not the subtask's.

    The task's spec is the brief of record (v2.2.50); the subtask's
    spec is the COO's composition of it, and a composition is a second
    copy -- copies drift. The live proof: the COO's REVISION subtask
    carried no ``output_path``, so the pin was empty, so the resolver
    fell through to whatever path the worker happened to report -- and
    the QC was handed the CSS file to review instead of the page. The
    brief had named the entry in as many words ("entry: index.html")
    and nobody read it, because nobody asked the BRIEF.

    The folder is the JOB's folder -- ``jobs/<task id>`` -- which does
    not depend on a pin, a plan or a composition.
    """
    try:
        if sub is None:
            sub_id = getattr(ctx, "current_subtask_id", None)
            if not sub_id:
                return set(), ""
            sub = ctx.tasks.get_subtask(sub_id)
        if sub is None:
            return set(), ""
        parent_id = str(getattr(sub, "parent_id", "") or "")
        from . import brief as brief_contract

        # The brief of record first, the composition second.
        specs: list[Any] = []
        if parent_id:
            try:
                task = ctx.tasks.get(parent_id)
                if task is not None:
                    specs.append(getattr(task, "spec", None))
            except Exception:  # noqa: BLE001
                pass
        specs.append(getattr(sub, "spec", None))

        required: list[Any] = []
        entry_name = ""
        for spec in specs:
            contract = brief_contract.contract_for(spec)
            got = contract.get("required_files") or []
            if isinstance(got, (list, tuple)) and len(got) >= 2:
                required = list(got)
                entry_name = str(contract.get("entry") or "")
                break
        if not required:
            return set(), ""

        # v2.2.242. THE FOLDER IS THE JOB'S FOLDER.
        #
        # "jobs need to finnish there is no getting stuck unless its
        # something like the API key stops working bots dont get to
        # decide the completion of the job."
        #
        # The set of paths a deliverable may be written to was built by
        # joining each DECLARED NAME onto the DIRECTORY OF THE PINNED
        # FILE. That is only right when the pinned file sits at the root
        # of the job folder -- and the moment the deliverable has a
        # subdirectory, every declared name was joined onto the wrong
        # root: "jobs/<job>/frontend" + "backend/src/config.ts" =
        # "jobs/<job>/frontend/backend/src/config.ts", a path that does
        # not exist and never will.
        #
        # Live proof -- the LumiGreet job (8d350c8a), measured on the
        # v2.2.241 build. The brief declares twenty-eight files and the
        # first piece to be written lives in a subdirectory
        # ("frontend/index.html"), so the allowed set became a set of
        # nonsense paths. The kernel told the Programmer "Write
        # backend/src/config.ts ... it is OWED and it is yours", the
        # Programmer did exactly that, and the kernel REFUSED ITS OWN
        # INSTRUCTION:
        #
        #     jobs/<job>/backend/src/config.ts is not one of this
        #     deliverable's files. It was NOT written. ... Hand the
        #     deliverable over to the QC.
        #
        # Twice refused is the end of a turn, so the Programmer never
        # wrote a byte: five of twenty-eight files on disk, twenty-four
        # pieces "running", the tool cap firing, the force-progress
        # takeover finding nothing produced, and the job re-dispatching
        # the same piece into the same wall. The customer was told the
        # same old files were the ones being produced, and they were
        # right -- the old ones were the only ones the kernel would let
        # anybody write.
        #
        # The docstring above this code already said the truth: "The
        # folder is the JOB's folder -- jobs/<task id> -- which does not
        # depend on a pin, a plan or a composition." The code did the
        # opposite, and the pin won. The job's folder is the folder, and
        # the pin is only ever a FILE inside it.
        #
        # Three readers of this set are fixed by this one line: the
        # write gate (a declared file may be written), the settled-
        # deliverable guard (a PASSED nested file may not be
        # overwritten) and the QC hand-off (the entry of the set is
        # resolved against the job's folder).
        folder = ""
        if parent_id:
            folder = f"jobs/{parent_id}"
        if not folder and pinned and "/" in _norm_rel(pinned):
            folder = _norm_rel(pinned).rsplit("/", 1)[0]
        if not folder:
            return set(), ""

        out: set[str] = set()
        for raw in required:
            name = str(raw or "").strip()
            if not name:
                continue
            if name.startswith("jobs/"):
                out.add(_norm_rel(name))
            else:
                out.add(_norm_rel(f"{folder}/{name}"))
        # v2.2.318. THE SET IS CLOSED UNDER THE DELIVERABLE'S OWN REFERENCES.
        #
        # The set above is what the customer's words named. A deliverable
        # can name a file the contract never mentioned -- a web manifest
        # names its icons, and a test config names the build config it
        # runs -- and a file outside the set may not be written, so the job
        # owed an asset nobody could produce.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c) on the
        # v2.2.317 build: ``frontend/public/manifest.webmanifest`` names
        # "/icons/icon-192.png", "/icons/icon-512.png" and
        # "/icons/icon-maskable-512.png", none of them is in the package,
        # and every attempt to write one was refused as a file that is not
        # one of the deliverable's files. The job could not ship.
        #
        # v2.2.320: the same rule, one pointer further -- the config files
        # the deliverable's own files POINT AT (a tool's ``--config``
        # flag). One reader, so the write gate, the plan and the batch
        # check cannot disagree about what the job owes.
        try:
            from .paths import closure_owed_files
            for extra in closure_owed_files(ctx.company_id, parent_id,
                                            required):
                rel_extra = _norm_rel(f"{folder}/{extra}")
                if rel_extra:
                    out.add(rel_extra)
        except Exception:  # noqa: BLE001 -- a missing volume is not a crash
            pass
        if len(out) < 2:
            return set(), ""

        # The entry: the name the brief declared. If the brief declared
        # none, the pinned path is the contract's own word for where the
        # deliverable lands -- but only if it is a member of the set.
        entry = ""
        if entry_name:
            if entry_name.startswith("jobs/"):
                entry = _norm_rel(entry_name)
            else:
                entry = _norm_rel(f"{folder}/{entry_name}")
            if entry and entry not in out:
                entry = ""
        if not entry and pinned and _norm_rel(pinned) in out:
            entry = _norm_rel(pinned)
        return out, entry
    except Exception:  # noqa: BLE001
        return set(), ""


def _declared_set_paths(ctx: Any, pinned: str) -> set[str]:
    """The paths a SET deliverable may be written to.

    v2.2.58. See ``_declared_set`` -- this is the write-side view.
    """
    paths, _entry = _declared_set(ctx, pinned)
    return paths


def missing_deliverable_files(company_id: str, task_id: str,
                               spec: dict[str, Any]) -> list[str]:
    """The files the brief declared for this deliverable that are NOT on disk.

    v2.2.75. The brief declares the file contract and ``brief.py`` is the
    ONE reader of it. This asks that reader and checks the job folder.

    Both delivery paths use it, so there is one place that decides
    whether the deliverable is complete.

    A brief that declares no files returns an empty list: nothing changes
    for the deliverable that never had a file contract.
    """
    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.company_id = company_id
    try:
        return _missing_declared_files(ctx, task_id, spec or {})
    except Exception:  # noqa: BLE001
        return []


def _delivers_the_whole_set(ctx: Any, sub: Any, parent_id: str,
                             declared: list[str] | None = None) -> bool:
    """Does this subtask deliver the WHOLE declared deliverable?

    v2.2.74. A plan can split a job into parts: a copy deck, then the
    page, then the assembly. Only ONE of them delivers the set -- the
    one the plan marked ``final``.

    The whole-set checks -- "is every declared file there?", "does the
    entry run?", "does the entry contain these words?" -- were applied
    to EVERY subtask. So the first part to hand off was auto-failed for
    missing files it was never going to write, and the job could never
    pass.

    Live proof: the Rainshadow Coffee job. The plan was Copywriter
    (copy-deck.md) -> Engineer (index.html) -> Integrator (the whole
    set, the only ``final`` subtask). The Copywriter handed its deck
    over at 21:32:24 and was auto-failed with "the deliverable is
    missing the file 'index.html'; ... 'styles.css'; ... 'app.js'" --
    three files that belonged to the other two subtasks. The job then
    sat with its remaining subtasks blocked on a part that had already
    failed, and never moved again.

    A plan that marks NO subtask final is treated as before: every live
    subtask delivers the set. Every job that has ever shipped marks its
    subtasks final, so their behaviour is unchanged.

    v2.2.160. That last sentence was a claim about the past, and the
    live Tico Coffee brew calculator (job ``db281b55``) proved it is
    not always true. The COO's plan marked NO piece final, so every
    piece "delivered the whole set", and the COPYWRITER -- whose piece
    was ``tips.md`` -- was told it still owed ``index.html``,
    ``styles.css`` and ``app.js``. It went looking for them, called
    ``read_file`` on the job FOLDER, and died with four
    ``IsADirectoryError`` results in a row: "think_and_act exited via
    stuck detection with no tool calls completed".

    "Every piece delivers the set" is not a plan. It hands every worker
    the WHOLE job, and a worker that is asked for files it does not own
    will try to produce them.

    So when the plan forgot to say who ships, the shipper is decided by
    CLAIM: the live piece that claims a file the job DECLARED. And the
    LAST such claimant ships, because the shipper assembles last.
    """
    try:
        siblings = ctx.tasks.all_subtasks(parent_id=parent_id)
    except Exception:  # noqa: BLE001
        siblings = []
    if not siblings:
        return True
    # v2.2.294. ONE SHIPPER.
    #
    # The rule below reads "if the plan marked a piece final, that piece
    # delivers the set". With ONE final piece that is right. With SEVERAL
    # final pieces it is wrong twice over: every one of them owns the whole
    # set, so a problem with the set is reported to all of them, and none
    # of them is the shipper anybody can name.
    #
    # Live proof -- the customer's LumiGreet job (8d350c8a), measured on
    # the v2.2.289 build. The job had 27 pieces marked final -- every
    # revision inherited the flag -- and TWO of them were live: 1ae1ff7a
    # (backend/src/worker.ts) and c10bc214 (infra/compose.production.yaml).
    # Both owned all 28 declared files, so the production bar told BOTH
    # of them "the deliverable has no proof of a server component", and
    # the force-progress gate told BOTH of them to fix it. Two workers
    # were each told to fix a problem that is the WHOLE SET's, and the
    # set's shipper was nobody in particular.
    #
    # The v2.2.160 rule already answers this: when the plan does not say
    # who ships, the shipper is the LAST live claimant, because the
    # shipper assembles last. That rule is used here -- and only here --
    # when the plan names more than one live shipper, which is the only
    # case where "the piece the plan marked final" does not name ONE
    # piece.
    #
    # A plan with zero or one live final piece behaves exactly as before.
    # A piece that is superseded or failed cannot ship anything: it will
    # never write another byte. So the shipper is always a LIVE piece.
    _sub_state = str(getattr(getattr(sub, "state", ""), "value",
                              getattr(sub, "state", "")) or "")
    if _sub_state in ("superseded", "failed"):
        return False
    live_finals = [
        s for s in siblings
        if getattr(s, "final", False)
        and str(getattr(getattr(s, "state", ""), "value",
                        getattr(s, "state", "")) or "") not in
        ("superseded", "failed")
    ]
    if len(live_finals) > 1:
        return _ships_by_claim(ctx, sub, parent_id, siblings, declared)
    if any(getattr(s, "final", False) for s in siblings):
        return bool(getattr(sub, "final", False))
    return _ships_by_claim(ctx, sub, parent_id, siblings, declared)


def _ships_by_claim(ctx: Any, sub: Any, parent_id: str,
                    siblings: list[Any],
                    declared: list[str] | None) -> bool:
    """The shipper, when the plan forgot to say who ships.

    v2.2.160. The rule is CLAIM: a live piece that claims a file the
    job DECLARED is on the critical path, and the last of them is the
    shipper -- the shipper assembles last.

    A piece that claims a file the job does NOT declare (a side file,
    like the copy piece's ``tips.md``) is not a candidate: the side
    file is not the deliverable.

    And when NOTHING claims a declared file the old answer stands --
    every live piece delivers the set -- because there is no claim to
    decide by, and that is what every job that has ever shipped
    relies on.
    """
    names = {str(n) for n in (declared or [])}
    if not names:
        try:
            names = set(_contract_file_names(
                _effective_set_spec(ctx, parent_id, {})))
        except Exception:  # noqa: BLE001
            log.exception("could not read the declared files of %s",
                          str(parent_id)[:8])
            names = set()
    if not names:
        # The job declares NO files, so there is no set and no shipper
        # to decide. The old answer stands, and every job that has
        # ever shipped without a file contract keeps it.
        return True
    # v2.2.242. The declared names and the claims are compared as the
    # PATHS they are inside the job folder.
    rel_names = {job_relative_name(str(n), parent_id) for n in names}
    rel_names.discard("")
    claimants: list[Any] = []
    for piece in siblings:
        state = getattr(piece, "state", "")
        state = str(getattr(state, "value", state) or "")
        if state in ("superseded", "failed"):
            continue
        piece_spec = getattr(piece, "spec", None) or {}
        path = piece_output_path(
            piece_spec, str(getattr(piece, "deliverable_path", "") or ""))
        name = job_relative_name(path, parent_id) if path else ""
        if not name:
            continue
        if rel_names and name not in rel_names:
            continue
        claimants.append(piece)
    if not claimants:
        return True
    shipper = claimants[-1]
    return (str(getattr(shipper, "id", "") or "")
            == str(getattr(sub, "id", "") or ""))


#: The extensions whose name claims TEXT. A file whose name claims text
#: and whose bytes are an image is lying about what it is.
#:
#: v2.2.297. This is deliberately a list of TEXT names and not "every
#: name that is not an image name": a declared file with no extension at
#: all (an icon called ``icon``) is not a lie, it is a file with an odd
#: name, and the kernel does not invent a contract the brief did not ask
#: for.
_TEXT_CLAIMING_EXTENSIONS = {
    ".yaml", ".yml", ".json", ".jsonc", ".ts", ".tsx", ".js", ".jsx",
    ".mjs", ".cjs", ".sql", ".md", ".markdown", ".txt", ".html", ".htm",
    ".css", ".scss", ".xml", ".toml", ".ini", ".cfg", ".conf", ".env",
    ".lock", ".webmanifest", ".example", ".sh", ".py", ".go", ".rs", ".rb",
    ".php", ".java", ".kt", ".swift", ".c", ".h", ".cpp", ".hpp", ".csv",
    ".graphql", ".proto", ".gitignore", ".editorconfig", ".eslintrc",
    ".prettierrc", ".babelrc",
}

#: The largest file the kernel will read the bytes of to decide what it
#: is. A picture is never bigger than this, and a deliverable can be.
_MAX_SNIFF_BYTES = 64 * 1024 * 1024


def _name_claims_text(name: str) -> bool:
    """Does this NAME claim that the file is TEXT?

    v2.2.301. ONE reader of the text-claiming extensions, so the reader
    that checks a file and the note that explains it cannot disagree
    about what a name claims.

    The rule is deliberately about NAMES and not about contents: the
    extension is the claim, and the bytes are the truth (v2.2.297).
    """
    try:
        suffix = Path(str(name or "")).suffix.lower()
    except Exception:  # noqa: BLE001
        return False
    return suffix in _TEXT_CLAIMING_EXTENSIONS


def _lies_about_what_it_is(path: Path, name: str) -> str:
    """Is this file an IMAGE wearing the name of a TEXT file?

    v2.2.297. Returns the format it really is ("" when it is not an
    image, or when it is honest).

    The extension is a claim about the contents and the bytes are the
    truth -- the rule ``imagecheck`` already states. This asks the
    question in the direction that hid the most: a file whose NAME says
    "code" and whose BYTES say "picture".

    Live proof -- the customer's LumiGreet job (8d350c8a): the job's
    declared entry, ``compose.yaml``, is a 96,114-byte JPEG. Every
    existence check passed -- the file was there, and it was not empty --
    so the job nearly shipped a web app whose entry point was a
    photograph.

    ONE reader of "what is this file": ``imagecheck.read_image``. The
    check and the reviewer cannot disagree about a file.
    """
    from . import imagecheck
    if not _name_claims_text(name):
        return ""
    try:
        if path.stat().st_size > _MAX_SNIFF_BYTES:
            return ""
    except OSError:
        return ""
    try:
        info = imagecheck.read_image(path)
    except Exception:  # noqa: BLE001
        return ""
    if info is None:
        return ""
    return info.fmt


def _the_declared_files_on_disk(ctx: Any, parent_id: str,
                                 spec: dict[str, Any]) -> dict[str, Any]:
    """The declared set, read against the disk -- THREE answers.

    v2.2.375. "Is the file there?" and "is the file a DELIVERABLE?" are
    different questions, and the kernel needs both:

    * ``missing``  -- the declared files that are not a deliverable;
    * ``broken``   -- the missing files that ARE on disk: the bytes are
      there and the file is not one the customer can run;
    * ``present``  -- the declared files that are on disk and are a
      deliverable.

    The ``broken`` list is new, and it is what the message the worker
    reads needs: a file that is on disk and broken is not a file that
    "does not exist yet", and telling the worker that is how the kernel
    ends up asking for a file it has just told the worker not to write.

    v2.2.58. The contract comes from the brief (one reader:
    ``brief.contract_for``), and the files live in the job folder -- the
    same folder the package is built from, so "the set is complete" and
    "the package contains the set" are the same truth.

    A brief that declares no files returns three empty lists, and the
    caller falls back to the old behaviour: hand over as soon as a file
    is written.

    v2.2.297. THE CHECK READS THE BYTES, NOT ONLY THE NAME.

    A file that is on disk is not automatically the file the job
    declared. The customer's entry file, ``compose.yaml``, was a
    96,114-byte JPEG: it existed, it was not empty, and it was not the
    declared file. So a declared file whose name claims text and whose
    bytes are a picture is OWED -- the worker is told to write it, and
    the reason is in the log, naming the file.
    """
    out: dict[str, Any] = {"missing": [], "broken": [], "present": []}
    try:
        from . import brief as brief_contract
        contract = brief_contract.contract_for(spec)
    except Exception:  # noqa: BLE001
        return out
    required = contract.get("required_files") or []
    if not isinstance(required, (list, tuple)) or not required:
        return out
    folder = _job_folder(ctx, parent_id)
    workspace = _workspace_root(ctx.company_id)
    missing: list[str] = []
    broken: list[str] = []
    present: list[str] = []
    for raw in required:
        name = str(raw or "").strip()
        if not name:
            continue
        if name.startswith("jobs/"):
            path = workspace / name
        else:
            path = folder / name
        try:
            on_disk = path.is_file()
        except OSError:
            on_disk = False
        if not on_disk:
            # v2.2.328. THE GATE READS THE FILE THAT SHIPS.
            #
            # The packer re-roots a path that names the job folder twice
            # (v2.2.321), so the archive and its manifest hold
            # "frontend/public/icons/icon-512.png" while the DELIVERABLE
            # FOLDER holds the bytes at
            # "jobs/<job>/frontend/public/icons/icon-512.png". The gate
            # asked the folder and said "missing" -- about a file the
            # customer is going to get, under the right name, with the
            # right bytes.
            #
            # So the gate asks the PACKER's reader (v2.2.326: one reader
            # for the name a path ships under) and judges the bytes of
            # the file that SHIPS. The gate and the packer cannot
            # disagree about the deliverable any more.
            try:
                from .package import the_shipped_file as _the_shipped_file
                shipped = _the_shipped_file(folder, name, str(parent_id))
            except Exception:  # noqa: BLE001 -- a check must never crash
                log.exception("could not read the shipped file for %s",
                              name[:60])
                shipped = None
            if shipped is not None:
                path = shipped
                on_disk = True
        # v2.2.375. THE FILE IS THERE AND THE FILE IS A DELIVERABLE ARE
        # TWO ANSWERS.
        #
        # Everything below asks the second one, and the first one is kept:
        # a file that is on disk and is not a deliverable is a file the
        # job still OWES, and the message the worker reads has to say so
        # honestly.
        deliverable = on_disk
        if deliverable:
            # v2.2.297: the file is there. Is it the file the job
            # declared?
            lying = _lies_about_what_it_is(path, name)
            if lying:
                log.warning(
                    "declared file %s is on disk but its bytes are a %s "
                    "image: the name claims text and the contents are a "
                    "picture, so the declared file is still owed",
                    name, lying.upper())
                deliverable = False
        if deliverable:
            # v2.2.327. THE DELIVERY GATE READS THE BYTES.
            #
            # The gate asked "is the file there?" -- and a file that was
            # cut off in the middle of an expression IS there. So the
            # whole-file rule (v2.2.322) was enforced at the PIECE hand
            # over and nowhere else: a declared file that was truncated
            # after the QC passed it was delivered to the customer.
            #
            # The reader is ``complete.file_incomplete_reason`` -- the SAME
            # reader the owed-file reader and the write gate ask, so the
            # three cannot disagree about which files are broken. A file
            # that is not source code, that cannot be read, or that is
            # missing answers "" and is never blocked here.
            try:
                from . import complete as _complete
                reason = _complete.file_incomplete_reason(path)
            except Exception:  # noqa: BLE001 -- a check must never crash
                log.exception("could not read the completeness of %s",
                              name[:60])
                reason = ""
            if reason:
                log.warning(
                    "declared file %s is on disk but is not a whole file: %s "
                    "-- the deliverable is not ready", name, reason[:160])
                deliverable = False
        if deliverable:
            # v2.2.373. A FILE THAT CANNOT BE IMPORTED IS NOT A DELIVERABLE.
            #
            # The whole-file rule asks whether the bytes are WHOLE. This asks
            # whether the file RUNS -- and the two are different questions:
            # the round-3 package the customer has is whole, and its
            # ``server/main.py`` raises on import.
            #
            # The reader is ``importable.the_file_cannot_be_imported`` -- the
            # SAME reader the QC's deterministic check and the owed-file
            # reader ask, so the three cannot disagree about which files
            # cannot run.
            try:
                from . import importable as _importable
                reason = _importable.the_file_cannot_be_imported(path, folder)
            except Exception:  # noqa: BLE001 -- a check must never crash
                log.exception("could not read the importability of %s",
                              name[:60])
                reason = ""
            if reason:
                log.warning(
                    "declared file %s is on disk but cannot be imported: %s "
                    "-- the deliverable is not ready", name, reason[:160])
                deliverable = False
        if deliverable:
            if name not in present:
                present.append(name)
            continue
        if name not in missing:
            missing.append(name)
        if on_disk and name not in broken:
            broken.append(name)
    out["missing"] = missing
    out["broken"] = broken
    out["present"] = present
    return out


def _missing_declared_files(ctx: Any, parent_id: str, spec: dict[str, Any]) -> list[str]:
    """The declared files of this deliverable that are NOT a deliverable.

    v2.2.375. This is ONE of the three answers the ONE reader gives, kept
    as a function of its own because six callers want exactly this list.
    The other two -- the files that are on disk and are NOT a deliverable,
    and the files that are on disk and ARE one -- live in
    ``_the_declared_files_on_disk``, so no caller can get one of the
    answers without the others.
    """
    read = _the_declared_files_on_disk(ctx, parent_id, spec)
    return [str(n) for n in (read.get("missing") or [])]


def _declared_file_path(parent_id: str, name: str) -> str:
    """The workspace path of a declared file.

    v2.2.103. A declared file is NAMED ("styles.css"); a worker has to
    WRITE a path ("jobs/<task id>/styles.css"). This is the one place
    that turns a name into the path, so the kernel never tells a worker
    to write a name it cannot write.

    The name may already be a path ("jobs/<id>/styles.css"), and then it
    is the path.
    """
    raw = str(name or "").strip()
    if not raw:
        return ""
    if raw.startswith("jobs/"):
        return _norm_rel(raw)
    return f"jobs/{parent_id}/{raw}"


def _current_declared_set(ctx: Any) -> dict[str, Any]:
    """The current subtask's declared deliverable set, and what is missing.

    v2.2.103. ONE place asks the brief what the deliverable is (one
    reader: ``brief.contract_for``) and the job folder what is on disk
    (one reader: ``_missing_declared_files``), so the kernel has ONE
    answer to "what is this deliverable, and what is still missing?".

    The missing files come back as PATHS ("jobs/<task id>/app.js"): a
    bare name is not something a worker can write, and the path it has to
    write is the path it must be told.

    v2.2.104. The contract is the EFFECTIVE one -- the parent's, when
    the subtask's own spec carries none -- so this agrees with the ONE
    decision (``set_completion_action``) about what the set is.

    v2.2.148. The set is the PIECE'S set: the files this piece owns.
    A job that is split into pieces is a pipeline, and each piece
    produces ONE file. Asking a piece for the whole job's set asked the
    Grayling Programmer for the Integrator's memo, failed it for not
    producing it, and left the job stuck (task 996994e8).
    """
    out: dict[str, Any] = {
        "parent_id": "",
        "names": [],
        "missing": [],
        "missing_paths": [],
        "missing_on_disk": [],
    }
    try:
        sub = ctx.tasks.get_subtask(
            getattr(ctx, "current_subtask_id", "") or "")
    except Exception:  # noqa: BLE001
        return out
    if sub is None:
        return out
    spec = getattr(sub, "spec", None) or {}
    if not isinstance(spec, dict):
        return out
    parent_id = str(getattr(sub, "parent_id", "")
                    or getattr(ctx, "current_task_id", "") or "")
    out["parent_id"] = parent_id
    piece = _piece_declared_set(ctx, parent_id, sub)
    out["names"] = [str(n) for n in (piece.get("names") or [])]
    missing = [str(m) for m in (piece.get("missing") or [])]
    out["missing"] = list(missing)
    paths: list[str] = []
    for name in missing:
        path = _declared_file_path(parent_id, name)
        if path and path not in paths:
            paths.append(path)
    out["missing_paths"] = paths
    # v2.2.375. THE MISSING FILES THAT ARE ON DISK.
    #
    # The message the worker reads says what to do NEXT, and "that file
    # does not exist yet" is only true of a file that is not there. A
    # file that is there and cannot be run is the work the job owes, and
    # the worker has to be told THAT.
    on_disk: list[str] = []
    for name in (piece.get("broken") or []):
        path = _declared_file_path(parent_id, name)
        if path and path not in on_disk:
            on_disk.append(path)
    out["missing_on_disk"] = on_disk
    return out


def _effective_set_spec(ctx: Any, parent_id: str,
                        spec: dict[str, Any]) -> dict[str, Any]:
    """The spec that carries the file contract this deliverable really has.

    v2.2.104. The contract comes from the brief (one reader:
    ``brief.contract_for``). A subtask whose own spec carries no
    contract inherits the parent job's -- the same fallback
    ``_declared_set_files`` has always used.

    This matters for the INCOMPLETE case, and it is why the fallback
    lives here rather than in one caller: without it, the
    missing-file check (which read the SUBTASK's contract, found
    nothing and reported no missing files) and the consistency check
    (which read the PARENT's contract and saw a partial set) would
    disagree about the same deliverable. That is the live Verdem
    Coffee shape -- a half-written set judged as if it were whole.
    """
    try:
        from . import brief as brief_contract
        contract = brief_contract.contract_for(spec or {})
        if isinstance(contract, dict) and contract.get("required_files"):
            return {"deliverable_spec": contract}
        tasks = getattr(ctx, "tasks", None)
        if tasks is not None:
            parent = tasks.get(str(parent_id or ""))
            parent_spec = getattr(parent, "spec", None)
            if isinstance(parent_spec, dict):
                pcontract = brief_contract.contract_for(parent_spec)
                if isinstance(pcontract, dict) and pcontract.get("required_files"):
                    return {"deliverable_spec": pcontract}
    except Exception:  # noqa: BLE001
        log.exception("could not read the file contract of %s",
                      str(parent_id)[:8])
    return spec if isinstance(spec, dict) else {}


def _contract_file_names(spec: dict[str, Any]) -> list[str]:
    """The file NAMES a spec's contract declares.

    v2.2.148. ONE reader of the contract's file list: ``brief
    .contract_for``. The names are names ("styles.css"), not paths -- a
    worker writes a path, and the path is derived from the name later.

    v2.2.185. THE NAME IS THE FIX.
    This reader was called ``_declared_file_names``, and so was the
    reader that answers "which files does the JOB have on disk?". Python
    kept the last definition, so the job reader -- the one
    ``piece_owned_files`` calls -- was handed the wrong function and
    raised a TypeError that its caller swallowed. The ownership scoping
    therefore never ran: the worker was told about the problems of the
    WHOLE SET again, which is the bug v2.2.174 was written to kill.

    Two readers, two names. This one reads the CONTRACT; the other reads
    the JOB's folder.
    """
    try:
        from . import brief as brief_contract
        contract = brief_contract.contract_for(spec)
    except Exception:  # noqa: BLE001
        log.exception("could not read the declared file names")
        return []
    if not isinstance(contract, dict):
        return []
    required = contract.get("required_files") or []
    if not isinstance(required, (list, tuple)):
        return []
    out: list[str] = []
    for raw in required:
        name = str(raw or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def _files_owned_by_other_pieces(ctx: Any, parent_id: str,
                                  subtask_id: str) -> set[str]:
    """The declared file names that OTHER live pieces of this job own.

    v2.2.148. The house rule is "every subtask gets a UNIQUE output_path"
    (``prompts.py``): a job that is split into pieces is a PIPELINE, and
    each piece produces ONE file.

    The set-completion gate used to ask the current piece for the WHOLE
    job's declared set, so a piece that produced one file of a two-file
    deliverable was asked for the other one -- a file that belongs to a
    LATER piece, and that the worker was never told to produce.

    The live proof is the Grayling Market job (task 996994e8, v2.2.146):
    three pieces -- the Programmer wrote the CSV, the Report Writer wrote
    the memo draft, the Integrator wrote the final memo. The Programmer
    was asked three times for ``grayling-settlement-memo.md`` (the
    Integrator's file), was FAILED for not producing it, and the two
    pieces that depended on it sat BLOCKED while the job sat
    ``in_progress``.

    So the ask is scoped to the files this piece owns: the piece that
    ships the set (``_delivers_the_whole_set``) owns all of them, and
    every other piece owns the declared files that no other live piece
    owns.

    A piece that was SUPERSEDED or FAILED owns nothing: its file is
    nobody's, so a piece that can still produce it is asked for it.

    v2.2.153. The path of a piece is read by ``piece_output_path`` -- the
    ONE reader -- because a plan puts it in ``spec.output_path`` OR in
    ``spec.requirements.output_path``, and a piece whose path was in the
    second place was invisible here: its claim was not counted, so the
    files it owned were handed to somebody else.
    """
    out: set[str] = set()
    for name in _piece_file_claims(ctx, parent_id, subtask_id)[0]:
        out.add(name)
    return out


def _piece_file_claims(ctx: Any, parent_id: str,
                        subtask_id: str) -> tuple[set[str], set[str]]:
    """(the file names LIVE pieces claim, the names DEAD pieces claimed).

    v2.2.153. The ONE place the claims of a job's pieces are read.

    A DEAD piece (failed or superseded) claims nothing: its file is
    nobody's, and a piece that can still produce it is asked for it.
    That is why the dead claims are returned separately -- the live
    claims say "somebody owns this", the dead claims say "somebody OWED
    this and nobody does now".
    """
    live: set[str] = set()
    dead: set[str] = set()
    if not parent_id:
        return live, dead
    tasks = getattr(ctx, "tasks", None)
    if tasks is None:
        return live, dead
    try:
        subs = tasks.all_subtasks(parent_id)
    except Exception:  # noqa: BLE001
        log.exception("could not list the pieces of %s", str(parent_id)[:8])
        return live, dead
    for piece in subs or []:
        pid = str(getattr(piece, "id", "") or "")
        if not pid or pid == str(subtask_id or ""):
            continue
        state = getattr(piece, "state", "")
        state = str(getattr(state, "value", state) or "")
        piece_spec = getattr(piece, "spec", None) or {}
        path = piece_output_path(piece_spec,
                                  str(getattr(piece, "deliverable_path", "") or ""))
        if not path:
            continue
        # v2.2.242. A claim is a PATH inside the job folder, not a
        # basename: "backend/src/config.ts" is not "config.ts".
        name = job_relative_name(path, parent_id)
        if not name:
            continue
        if state in ("superseded", "failed"):
            dead.add(name)
        else:
            live.add(name)
    return live, dead


def _piece_ownable_files(ctx: Any, parent_id: str, sub: Any,
                          declared: list[str]) -> list[str]:
    """The declared files THIS PIECE is responsible for.

    v2.2.148. Two rules, in order:

    1. a piece that DELIVERS THE WHOLE SET (the one the plan marked
       ``final`` -- ``_delivers_the_whole_set``, the rule the QC already
       uses) owns the whole declared set;
    2. every other piece owns the declared files that no other live
       piece owns.

    Rule 1 is the SAME rule the QC uses for its whole-set checks, so the
    gate and the QC cannot disagree about which piece ships the set: the
    gate never asks a piece for a file the QC would fail it over, and the
    QC never reviews a set the gate would not wait for.

    The job-level contract is untouched: the customer still gets the
    whole set, and the job-level check (every piece's own file on disk,
    plus the brief's file contract) is what says the job is finished.

    v2.2.153. Rule 2 is now the rule it says it is.

    Rule 2 used to be "every other piece owns the declared files that no
    other live piece owns", and that handed a file to whoever was left
    over -- including a piece that had CLAIMED a different file. Live,
    on the deployed product (task cfc2db7b): the brief declares three
    files (index.html, styles.css, app.js); the Programmer piece claims
    index.html; the Copywriter piece claims tips-copy.md, which is not
    one of the three. So styles.css and app.js were claimed by NOBODY,
    and the Copywriter -- whose job is COPY -- was told it still owed
    them. It wrote them. The QC then failed the copy for contradicting
    the app it sat next to, and the job never shipped.

    So a piece owns a declared file when it CLAIMS it. A declared file
    that a DEAD piece (failed or superseded) claimed and no live piece
    claims is still owned -- by a piece that can still produce it, which
    is v2.2.148's rule and it is unchanged. And a declared file that
    NOBODY claimed belongs to the piece that SHIPS the set: the shipper
    is answerable for the whole declared set (rule 1), so the files it
    under-declared are its files, and not the last piece's.
    """
    if not declared:
        return []
    try:
        if _delivers_the_whole_set(ctx, sub, parent_id, list(declared)):
            # v2.2.148 rule 1, unchanged: the shipper owns the WHOLE
            # declared set. v2.2.186 needs it to be that way, and two
            # tests say so out loud.
            return list(declared)
    except Exception:  # noqa: BLE001
        log.exception("could not decide who ships the set of %s",
                      str(parent_id)[:8])
    live, dead = _piece_file_claims(
        ctx, parent_id, str(getattr(sub, "id", "") or ""))
    my_spec = getattr(sub, "spec", None) or {}
    mine = piece_output_path(
        my_spec, str(getattr(sub, "deliverable_path", "") or ""))
    mine_name = job_relative_name(mine, parent_id) if mine else ""
    others = {n for n in live if n != mine_name}
    owned: list[str] = []
    # v2.2.242. The comparison is on the PATH inside the job folder.
    # The declared name and the piece's claim are the same file when
    # they are the same path -- "backend/src/config.ts" is not
    # "config.ts", and a basename comparison said it was.
    for name in declared:
        if (mine_name
                and job_relative_name(name, parent_id) == mine_name
                and mine_name not in others):
            owned.append(name)
    # v2.2.148, unchanged: a DEAD piece's file is nobody's, so a piece
    # that can still produce it is asked for it.
    for name in declared:
        rel = job_relative_name(name, parent_id)
        if (rel and rel in dead and rel not in others and name not in owned):
            owned.append(name)
    return owned


def _piece_declared_set(ctx: Any, parent_id: str, sub: Any) -> dict[str, Any]:
    """The set THIS PIECE owns: its names, and the ones not on disk yet.

    v2.2.148. The piece-level answer to "what does this worker still
    owe?". The job-level answer ("what does the customer get?") stays
    whole-set, and so does the consistency check: a set that is missing a
    file cannot be judged for consistency (v2.2.104).
    """
    out: dict[str, Any] = {"names": [], "missing": [], "broken": []}
    spec = getattr(sub, "spec", None)
    spec = spec if isinstance(spec, dict) else {}
    try:
        effective = _effective_set_spec(ctx, parent_id, spec)
    except Exception:  # noqa: BLE001
        log.exception("could not read the set of %s", str(parent_id)[:8])
        return out
    declared = _contract_file_names(effective)
    owned = _piece_ownable_files(ctx, parent_id, sub, declared)
    out["names"] = list(owned)
    if not owned:
        return out
    scoped = {"deliverable_spec": {"required_files": list(owned)}}
    try:
        read = _the_declared_files_on_disk(ctx, parent_id, scoped)
    except Exception:  # noqa: BLE001
        log.exception("could not read the missing files of %s",
                      str(parent_id)[:8])
        read = {}
    missing = [str(m) for m in (read.get("missing") or [])]
    out["missing"] = [str(m) for m in missing if str(m) in owned]
    # v2.2.375. THE FILES THAT ARE ON DISK AND ARE NOT A DELIVERABLE.
    #
    # These are the files the job still owes even though the bytes are
    # there, and the message the worker reads has to be able to tell the
    # two apart.
    out["broken"] = [str(b) for b in (read.get("broken") or [])
                     if str(b) in owned]
    return out


class _NoTasks:
    """The task store that is not there.

    v2.2.104. ``set_completion_action`` is asked by callers that hold a
    company id and a task id -- ``agent.py`` and ``bus.py`` -- not a
    store. The parent job's own brief can carry the file contract, but
    without a store it cannot be read, so the contract of the spec
    alone is used. The caller that HAS a store passes it.
    """

    def get(self, *_args: Any, **_kwargs: Any) -> Any:
        return None


class _SetContext:
    """The little context the set decision needs.

    v2.2.104. The decision is made on a company id (where the files
    live) and, when there is one, the task store (the parent job's own
    brief can carry the file contract).
    """

    def __init__(self, company_id: str, tasks: Any = None) -> None:
        self.company_id = str(company_id or "")
        self.tasks = tasks if tasks is not None else _NoTasks()


def set_completion_action(company_id: str, task_id: str,
                          spec: dict[str, Any],
                          tasks: Any = None,
                          subtask_id: str = "") -> tuple[str, list[str]]:
    """What must the worker do next about the deliverable set?

    Returns ("missing", [<paths>]) when a declared file is not on disk,
    ("inconsistent", [<problems>]) when the set is complete and the files
    disagree, and ("ok", []) when there is nothing to say.

    ONE decision, asked in ONE place, so every message the kernel sends
    about a deliverable gives the SAME action.

    v2.2.104. THE LIVE DEFECT: the Verdem Coffee landing page (task
    ``dc1c9104``) was a SET of three files -- ``index.html``,
    ``styles.css`` and ``app.js``. The worker wrote ``index.html`` and
    handed the set over. The kernel ran the consistency check on the
    HALF-WRITTEN set, and the check said: the page loads 'app.js' with
    <script> but that file is not part of the deliverable -- and told
    the worker to "write the file again". The worker took that
    literally: it rewrote ``index.html`` four times, never once wrote
    ``app.js``, and the job shipped nothing.

    A set that is missing a file cannot be judged for consistency: the
    CSS and the JS are not there to agree with the HTML. So the order
    is fixed:

      1. is the set COMPLETE? If not, the ONE action is to write the
         missing files, named by PATH;
      2. only then, do the files agree? If not, the ONE action is to
         fix the disagreement.

    The paths, not the names: a worker writes "jobs/<id>/app.js", and a
    name it cannot act on is a name it guesses at.

    v2.2.148. The decision is made for the PIECE, so it needs to know
    which piece this is: ``subtask_id``. The files it names are the
    files THIS PIECE owns (see ``_piece_declared_set``), because a job
    that is split into pieces is a pipeline and each piece produces ONE
    file. The consistency check below still reads the WHOLE set: a set
    that is missing a file cannot be judged for consistency (v2.2.104).
    """
    ctx = _SetContext(company_id, tasks)
    parent_id = str(task_id or "")
    missing: list[str] = []
    sub = None
    if subtask_id and tasks is not None:
        try:
            sub = tasks.get_subtask(subtask_id)
        except Exception:  # noqa: BLE001
            sub = None
    if sub is not None:
        piece = _piece_declared_set(ctx, parent_id, sub)
        missing = [str(m) for m in (piece.get("missing") or [])]
    else:
        try:
            missing = _missing_declared_files(
                ctx, parent_id, _effective_set_spec(ctx, parent_id, spec))
        except Exception:  # noqa: BLE001
            log.exception("could not read the declared set of %s",
                          parent_id[:8])
            missing = []
    if missing:
        paths: list[str] = []
        for name in missing:
            path = _declared_file_path(parent_id, name)
            if path and path not in paths:
                paths.append(path)
        return ("missing", paths)
    _findings: list[Any] = []
    try:
        _findings, problems, _judged = _deliverable_consistency(
            ctx, parent_id, spec)
    except Exception:  # noqa: BLE001
        log.exception("could not check the deliverable of %s",
                      parent_id[:8])
        problems = []
    # v2.2.348. THE PROBLEMS ARE THE PIECE'S PROBLEMS.
    #
    # Live proof -- the Beacon & Form eval job (9e63195d), measured on the
    # build that ships, 2026-11-25. The job declared three files; the
    # stylesheet's piece had PASSED, and the script's piece was refused a
    # hand-over for ever over two dead rules in the STYLESHEET -- a file
    # the script's worker did not own and could not fix. The piece stayed
    # `running`, the delivery gate never opened, and the job could neither
    # finish nor fail.
    #
    # The decision is made FOR THE PIECE (v2.2.148), so the missing files
    # are already the piece's. The problems are now scoped the same way,
    # with the SAME reader the bus uses (v2.2.174): a finding that names
    # a file is that file's problem.
    if sub is not None:
        try:
            owned = piece_owned_files(ctx, parent_id, spec, sub)
            declared = _declared_file_names(ctx, parent_id, spec)
            problems = problems_for_owned_files(_findings, owned, declared)
        except Exception:  # noqa: BLE001
            log.exception("could not read the owned files of %s",
                          parent_id[:8])
            problems = [str(p) for p in problems]
    else:
        problems = [str(p) for p in problems]
    if problems:
        return ("inconsistent", problems)
    return ("ok", [])


def _current_set_action(ctx: Any) -> tuple[str, list[str]]:
    """The set action for the piece this turn is about.

    v2.2.104. The ``ToolContext`` flavour of ``set_completion_action``:
    the current subtask's parent job and its spec, and then the ONE
    decision. There is no second rule here.
    """
    sub_id = getattr(ctx, "current_subtask_id", None)
    if not sub_id:
        return ("ok", [])
    try:
        sub = ctx.tasks.get_subtask(sub_id)
    except Exception:  # noqa: BLE001
        return ("ok", [])
    if sub is None:
        return ("ok", [])
    spec = getattr(sub, "spec", None) or {}
    if not isinstance(spec, dict):
        return ("ok", [])
    parent_id = str(getattr(sub, "parent_id", "")
                    or getattr(ctx, "current_task_id", "") or "")
    try:
        return set_completion_action(
            str(getattr(ctx, "company_id", "") or ""), parent_id, spec,
            tasks=getattr(ctx, "tasks", None), subtask_id=str(sub_id or ""))
    except Exception:  # noqa: BLE001
        log.exception("could not decide the deliverable set of %s",
                      parent_id[:8])
        return ("ok", [])


def _write_completion_note(path: str, missing: list[str],
                           missing_paths: list[str],
                           problems: list[str],
                           state: dict[str, Any] | None = None) -> str:
    """The note of a write that did not finish the deliverable. ONE action.

    v2.2.103. The worker reads this note and does what it says, so the
    note must say ONE thing to do.

    The live job (Verdem Coffee, task ``dc1c9104``): the deliverable was
    a SET of three files. The worker wrote ``index.html`` and the note it
    was reading said "write the file again" -- because the "the files do
    not hang together" note overwrote the "the set is not finished" note
    that named what was missing. So it wrote ``index.html`` four more
    times, never wrote ``app.js``, and the job shipped nothing.

    So: when files are missing, the ONE action is to write THOSE files,
    named by PATH. The problems, if there are any, are stated as what
    the set must ALSO satisfy once the files exist. The "write the file
    again" note stays exactly where it belongs: the case where every
    declared file IS on disk and they disagree.

    v2.2.105: this note is now built by ``_one_thing_to_do`` -- the ONE
    builder -- so the message the worker reads IMMEDIATELY after a
    successful write says the same thing as the message the bus sends it
    and as the refusal it gets for a re-draft. Before this, this note
    still said "write these files now (one write_file call per file)":
    a list of two things to do, in the one place where the model was
    about to choose. The live job read it, and re-wrote the file it
    already had.

    ``state`` is what the ONE declared-set reader returns. It is optional
    so that a caller without a context can still get a note.
    """
    listed = ", ".join(missing_paths) if missing_paths else ", ".join(missing)
    if missing:
        note = ""
        if state:
            try:
                note = _one_thing_to_do(state)
            except Exception:  # noqa: BLE001
                note = ""
        if not note:
            note = (
                f"Wrote {path}. This deliverable is a SET of files and it is "
                f"NOT finished: still missing {listed}. Write these files now "
                f"(one write_file call per file) -- the SET is the deliverable. "
                f"{path} is already on disk; do not write it a second time."
            )
        if problems:
            note += (
                " Once they exist, the files must also hang together: "
                + "; ".join(str(p) for p in problems)
            )
        return note
    if problems:
        return (
            f"Wrote {path}. The deliverable is NOT ready: the files "
            f"do not hang together. Fix the problems below, write "
            f"the file again, and only then hand the work over."
        )
    return ""


# ---- ONE THING TO DO ---------------------------------------------------
#
# v2.2.105. THE LIVE DEFECT: the landing-page job ``c2dc804d``.
#
# The deliverable was a SET of three files: index.html, styles.css,
# app.js. The worker wrote index.html -- and then wrote it AGAIN, three
# more times, and the kernel refused it three more times. Every refusal
# was a whole document generation (a 6 KB HTML page) spent on an action
# the kernel had already refused, and the two files that were missing
# were never written.
#
# Why the model kept going: every message it read said "write these
# files now" or "write the file again", and "the file" is the file it
# ALREADY had. The message never said WHICH file to write NEXT, so the
# model picked the one it knew, and the missing-files message sat in
# its inbox, unread, for the whole turn.
#
# So the message says ONE thing now, and the thing it says is a PATH:
# the FIRST missing file is THE action, the rest are what comes after
# it, the file that is already on disk is named as DONE, and a missing
# file is a file that does not exist YET -- never a file that is "not
# part of the deliverable".
#
# ONE builder, TWO callers: the ``write_file`` refusal and the bus's
# "your deliverable is a SET and it is not finished" ask. They are the
# same string, so they cannot drift.


class _SubtaskStore:
    """A store that holds ONE subtask, and the real store behind it.

    v2.2.105. The declared-set reader takes a ``ToolContext``. The bus
    holds a company id, a task id and a subtask -- not a context -- and
    it has to ask the SAME question, or the two messages drift.
    """

    def __init__(self, subtask: Any, store: Any = None) -> None:
        self._subtask = subtask
        self._store = store

    def get_subtask(self, _sub_id: str = "") -> Any:
        return self._subtask

    def get(self, task_id: str) -> Any:
        # The parent job, for the reader's spec fallback.
        if self._store is None:
            return None
        try:
            return self._store.get(task_id)
        except Exception:  # noqa: BLE001
            return None

    def all_subtasks(self, parent_id: str | None = None) -> Any:
        # v2.2.148: the pieces of this job, so the reader can tell which
        # declared files the OTHER pieces own.
        if self._store is None:
            return []
        try:
            return self._store.all_subtasks(parent_id)
        except Exception:  # noqa: BLE001
            return []


class _SubtaskView:
    """The declared-set reader's view of ONE subtask.

    v2.2.105. Just enough of a ``ToolContext`` for the ONE reader.
    """

    def __init__(self, company_id: str, task_id: str, subtask: Any,
                 tasks: Any = None) -> None:
        self.company_id = str(company_id or "")
        self.current_task_id = str(task_id or "")
        self.current_subtask_id = str(getattr(subtask, "id", "") or "")
        self.tasks = _SubtaskStore(subtask, tasks)


def _declared_set_for_subtask(company_id: str, task_id: str, subtask: Any,
                               tasks: Any = None) -> dict[str, Any]:
    """The declared set of ONE subtask, read the ONE way.

    v2.2.105. ``_current_declared_set`` is the ``ToolContext`` flavour of
    this reader. The bus cannot call it (it holds no context), and the
    bus MUST ask the same question -- so it asks through this view.
    """
    if subtask is None:
        return {}
    try:
        return _current_declared_set(
            _SubtaskView(company_id, task_id, subtask, tasks))
    except Exception:  # noqa: BLE001
        log.exception("could not read the declared set of %s",
                      str(task_id or "")[:8])
        return {}


def _one_thing_to_do(state: dict[str, Any]) -> str:
    """The message that tells a worker WHICH FILE TO WRITE NEXT.

    v2.2.105. The ONE builder for "what is the worker told to do next".

    ``state`` is what the ONE declared-set reader returns: the declared
    NAMES, the missing NAMES, the missing PATHS, the missing PATHS that
    are ON DISK, and (optionally) the paths that are already on disk.

    The rules, in the order the model reads them:

    * the FIRST missing file is THE action, named by PATH -- a worker
      cannot write "styles.css", it writes "jobs/<id>/styles.css";
    * the rest are listed as what comes AFTER that one;
    * a file that is already on disk is named as DONE -- "do not write
      it again" -- so the model cannot pick it as the action;
    * a missing file is a file the job still owes. It is never
      described as "not part of the deliverable", and the message never
      says "write the file again": "the file" is the file the worker
      already has, and that is how the worker got stuck.

    v2.2.375. TWO RULES THAT THE TWO KINDS OF MISSING FILE NEED.

    * A file that is missing is NOT always a file that is absent. Since
      v2.2.373 a file that is on disk and cannot be imported is missing
      too -- and "that file does not exist yet" is a lie about it. So
      the action is described by what is TRUE: on disk but not a
      deliverable, rewrite it.
    * A file is NEVER both the action and a file not to write. The
      kernel telling a worker "write this one" and "do not write this
      one" in the same breath is how the round-3 repair of a file that
      could not be imported never happened.

    Returns "" when there is nothing missing -- there is no action to
    name, and a message without an action is a message that costs a
    turn for nothing.
    """
    state = state if isinstance(state, dict) else {}
    parent_id = str(state.get("parent_id") or "")
    names = [str(n) for n in (state.get("names") or []) if str(n or "").strip()]
    missing = [str(n) for n in (state.get("missing") or [])
               if str(n or "").strip()]
    paths = [str(p) for p in (state.get("missing_paths") or [])
             if str(p or "").strip()]
    if not paths:
        for name in missing:
            p = _declared_file_path(parent_id, name)
            if p and p not in paths:
                paths.append(p)
    if not paths:
        return ""
    on_disk: list[str] = []
    for name in names:
        if name in missing:
            continue
        p = _declared_file_path(parent_id, name)
        if p and p not in on_disk:
            on_disk.append(p)
    on_disk_paths: list[str] = []
    for raw in (state.get("on_disk_paths") or []):
        p = str(raw or "").strip()
        if p and p not in on_disk_paths:
            on_disk_paths.append(p)
    # v2.2.375. A FILE IS NEVER BOTH THE ACTION AND THE FORBIDDEN FILE.
    #
    # The action is the FIRST missing path. A path that is missing cannot
    # be in the "already on disk -- do not write it again" list, or the
    # kernel tells the worker to write a file it has just told it not to
    # write.
    #
    # Live proof -- the Northwind Labs job (178ad5f5cb64), round 3,
    # 2026-11-30. The write gate refused the repair of a ``server/main.py``
    # that could not be imported, and the refusal said:
    #
    #     THE NEXT FILE IS: .../server/main.py (that file does not exist
    #     yet). Do this now: write_file(path=".../server/main.py", ...)
    #     Do not write .../data/fetcher.py, .../frontend/index.html,
    #     .../packaging/build.py, .../server/main.py again -- it is already
    #     written and was NOT changed.
    #
    # The SAME path, twice, in opposite senses. The Engineer answered in
    # prose and the file was never repaired.
    for p in on_disk_paths:
        if p not in on_disk and p not in paths:
            on_disk.append(p)
    on_disk = [p for p in on_disk if p not in paths]
    first = paths[0]
    rest = paths[1:]
    lines: list[str] = []
    # v2.2.354. ONE DOCUMENT IS NOT A SET OF ONE FILE.
    #
    # The kernel fixed the COO's view of a one-file job (v2.2.353) and left
    # the worker's view calling it "a SET of 1 files". The worker is the
    # one who has to produce the file, so the shape it is told about is the
    # shape it acts on.
    document = len(names) == 1
    if names:
        if document:
            lines.append("Your deliverable is ONE document and it is not "
                         "finished.")
        else:
            lines.append(f"Your deliverable is a SET of {len(names)} files "
                         "and it is not finished.")
    else:
        lines.append("Your deliverable is a SET of files and it is not "
                     "finished.")
    if on_disk:
        lines.append(f"{', '.join(on_disk)} is already on disk.")
    # v2.2.375. THE ACTION IS NAMED HONESTLY.
    #
    # "that file does not exist yet" is true of a file that is not there.
    # A file that IS there and cannot be run is the work the job owes,
    # and the worker has to be told that it has to REWRITE it.
    missing_on_disk = [str(p) for p in (state.get("missing_on_disk") or [])]
    if first in missing_on_disk or first in on_disk_paths:
        lines.append(f"THE NEXT FILE IS: {first} (it is on disk, but it is "
                     "not a deliverable -- rewrite it).")
    else:
        lines.append(f"THE NEXT FILE IS: {first} (that file does not exist "
                     "yet).")
    lines.append(f'Do this now: write_file(path="{first}", content=...)')
    if rest:
        lines.append(f"After that one is on disk: {', '.join(rest)}")
    if on_disk:
        lines.append(f"Do not write {', '.join(on_disk)} again -- it is "
                     "already written and was NOT changed.")
    if document:
        lines.append("When it is on disk, hand it over to the QC.")
    else:
        lines.append("When every file is on disk, hand the set over to "
                     "the QC.")
    return " ".join(lines)


# ---- the deliverable PACKAGE -------------------------------------------
#
# v2.2.55. A deliverable is a set of files, and the customer gets them
# two ways: listed (every file, individually downloadable, always) and
# packed (one archive, one click). The individual files are the
# contract and the archive is the convenience -- so a corrupt archive
# costs the customer a click, not the work.
#
# The kernel builds the package, never the model. A model asked to zip
# its own work forgets a file, and a package that quietly misses half
# the deliverable is worse than no package at all.


def _job_folder(ctx: Any, parent_id: str) -> "Path":
    """The folder a job's deliverable lives in."""
    from pathlib import Path
    return _workspace_root(ctx.company_id) / "jobs" / str(parent_id)


# v2.2.384. THE ENDPOINT THE CUSTOMER NAMED IS CALLED.
#
# Every reader the kernel had looked at BYTES: is the file whole, can
# it be imported, does it carry a banned phrase. None of them ever RAN
# the deliverable, and the customer paid for an endpoint that answered
# 422 (round 3) and one that did not exist (round 4).
#
# The check belongs to the piece that OWNS the file the customer named
# with the endpoint, because that is the piece whose work can change
# the answer. An endpoint the customer named in the BRIEF belongs to
# the piece that owns the server, because that is the piece that can
# answer it.
def _the_files_of_the_piece(ctx: Any, parent_id: str, sub: Any,
                            deliverable_path: str = "") -> list[str]:
    """The job-relative files a piece owns."""
    from . import paths as job_paths
    try:
        spec = getattr(sub, "spec", None) or {}
        owned = job_paths.piece_output_paths(spec, deliverable_path)
    except Exception:  # noqa: BLE001 -- a reader must not crash
        return []
    out: list[str] = []
    for name in owned or []:
        rel = job_paths.job_relative_name(str(name), parent_id)
        if rel and rel not in out:
            out.append(rel)
    return out


def _the_piece_serves_the_endpoint(endpoint: Any, owned: list[str]) -> bool:
    """True when this piece is the one that carries this endpoint.

    A change request that names an endpoint names it WITH a file, and
    that file is the piece the check belongs to. An endpoint the
    customer named in the brief belongs to the piece that owns the
    server -- the piece that can answer it.
    """
    named = str(getattr(endpoint, "file", "") or "")
    if named:
        for name in owned:
            if name == named or name.endswith("/" + named):
                return True
            if named.endswith("/" + name) or name.endswith("/" + named):
                return True
        return False
    for name in owned:
        lowered = name.lower()
        if lowered.startswith("server/"):
            return True
        base = lowered.rsplit("/", 1)[-1]
        if base in ("main.py", "app.py", "api.py", "server.py",
                    "application.py", "asgi.py", "wsgi.py"):
            return True
    return False


def _the_customer_endpoint_failures(ctx: Any, parent_id: str, sub: Any,
                                    deliverable_path: str = "") -> list[str]:
    """The endpoints the customer named, CALLED against the delivered files.

    v2.2.384. The answer is a FACT about the deliverable, in the same
    way "the file imports" is a fact: the kernel runs it and reports
    what happened. A deliverable that does not answer the customer's
    endpoint is not a deliverable, and the worker is told exactly what
    happened so it can fix it.
    """
    from . import endpoint as endpoint_contract
    try:
        job = ctx.tasks.get(parent_id)
    except Exception:  # noqa: BLE001
        job = None
    spec = getattr(job, "spec", None) or {}
    try:
        endpoints = endpoint_contract.the_named_endpoints_of_a_job(
            ctx.company_id, parent_id, spec)
    except Exception:  # noqa: BLE001 -- a reader must not crash
        log.exception("could not read the endpoints the customer named")
        return []
    if not endpoints:
        return []
    owned = _the_files_of_the_piece(ctx, parent_id, sub, deliverable_path)
    folder = _job_folder(ctx, parent_id)
    failures: list[str] = []
    for endpoint in endpoints:
        if not _the_piece_serves_the_endpoint(endpoint, owned):
            continue
        try:
            answer = endpoint_contract.the_endpoint_answers(
                folder, endpoint.method, endpoint.path,
                values=endpoint.values)
        except Exception:  # noqa: BLE001 -- a check must never crash
            log.exception("the endpoint check could not run")
            continue
        # No opinion is not an answer: the kernel must not fail a good
        # deliverable on the strength of a check that never ran.
        if answer.get("ok") is False:
            failures.append(
                endpoint_contract.the_failure_sentence(endpoint, answer))
    return failures


def _package_target_name(spec: dict[str, Any], primary_path: str) -> str:
    """The archive's file name.

    The stem of the declared deliverable, so the archive reads as the
    deliverable it contains: "landing-page.zip" for a landing page,
    "deliverable.zip" for a job that never named one.

    v2.2.111. The name is the SAME for every version of a job.

    It used to fall back to the stem of the piece's primary path, so a
    job whose deliverable is ``index.html`` was packed as ``index.zip``.
    A revision of that job was packed as ``index.zip`` too -- but the
    version the customer had already downloaded was ``deliverable.zip``,
    because that is what the first delivery was called. So the archive
    the customer clicks changed NAME between versions, and the folder
    ended up holding two: the new one and the stale one.

    Live proof: the Tico Coffee job (``fd52ea79``). Version 1 shipped
    ``deliverable.zip`` (5877 bytes). The grounded change shipped
    version 2 -- and the kernel built ``index.zip`` (6375 bytes) and
    left ``deliverable.zip`` in the folder, stale. The kernel's own
    verifier said so: "deliverable.zip is in the deliverable folder but
    not in the package".

    The archive names the DELIVERABLE, not one of its files. A job that
    never named one is "deliverable". And the name does not change when
    the job is revised.

    ``primary_path`` is kept for the callers, and is deliberately NOT
    used: the primary path is the ENTRY file, and the entry file is
    not the deliverable's name.
    """
    from pathlib import Path
    declared = str(spec.get("deliverable_filename") or "").strip()
    base = Path(declared).stem if declared else "deliverable"
    return (base or "deliverable")


def _kernel_archives(folder: Any) -> list[Any]:
    """The archives in a job folder that the KERNEL built.

    A kernel package always has its sidecar manifest next to it, so the
    sidecar is what identifies it. An archive the WORKER supplied is an
    input asset, not a package, and it is left alone.

    v2.2.111. The folder must hold ONE package. A package left over
    under an old name would otherwise be packed INTO the new package,
    and the customer would download a zip with a zip inside it.
    """
    out = []
    try:
        for p in sorted(folder.iterdir()):
            if not p.is_file():
                continue
            if p.name.lower().endswith((".zip", ".tar", ".tar.gz", ".tgz")):
                sidecar = p.with_name(p.name + ".manifest.json")
                if sidecar.exists():
                    out.append(p)
    except OSError:
        pass
    return out


def _package_job(ctx: Any, sub: Any, parent_id: str,
                 spec: dict[str, Any]) -> tuple[str, dict[str, Any], list[str]]:
    """Package a job folder. Returns (archive path, manifest, problems).

    The archive path is relative to the company workspace, the same
    shape as every other deliverable path in the kernel. The problems
    list is empty when the package is good; it is never fatal, because
    the individual files are the real deliverable and the job must
    still ship when the archive cannot be built.
    """
    from pathlib import Path as _P
    from . import package as _pkg

    folder = _job_folder(ctx, parent_id)
    if not folder.is_dir():
        return "", {}, []
    primary = str(getattr(sub, "deliverable_path", "") or "")
    fmt = _pkg.normalise_format(spec.get("package_format"))
    name = _package_target_name(spec, primary)
    ext = {"zip": ".zip", "tar": ".tar", "tar.gz": ".tar.gz"}[fmt]
    archive = folder / f"{name}{ext}"
    # v2.2.111. The folder holds ONE package. A package left over under
    # an old name is removed before the new one is built -- otherwise it
    # is packed INTO the new one, and the customer downloads a zip with
    # a zip inside it. Only the KERNEL's own packages are removed (they
    # are the ones with a sidecar manifest); an archive the worker
    # supplied is an input asset and stays.
    for old in _kernel_archives(folder):
        if old.name == archive.name:
            continue
        try:
            old.unlink()
        except OSError:
            pass
        try:
            old.with_name(old.name + ".manifest.json").unlink()
        except OSError:
            pass
    try:
        manifest = _pkg.package_directory(
            folder, archive, fmt,
            exclude=[archive.name, archive.name + ".manifest.json"],
            # v2.2.271. A DECLARED file ships, even when its name is
            # hidden: ".env.example" and ".github/workflows/ci.yml" are
            # in the contract and the customer is entitled to them.
            contract=_job_contract(ctx, parent_id, spec),
            # v2.2.321. A path that names the job folder twice is the same
            # file, so the packer has to know which job this is.
            job_id=str(parent_id or ""))
    except Exception as e:  # noqa: BLE001
        log.warning("could not package the deliverable for %s: %s",
                    parent_id[:8], e)
        return "", {}, [f"the deliverable could not be packed: {e}"]
    ok, problems = _pkg.verify_package(
        archive, manifest, folder=folder,
        declared=_pkg.declared_names(_job_contract(ctx, parent_id, spec)),
        # v2.2.326. The verifier reads the folder the way the packer read
        # it, so it has to know which job this is.
        job_id=str(parent_id or ""))
    if not ok:
        log.warning("the package for %s did not verify: %s",
                    parent_id[:8], problems)
    rel = f"jobs/{parent_id}/{archive.name}"
    return rel, manifest.as_dict(), problems


def _ship_package(ctx: Any, task_id: str) -> None:
    """Rebuild the package of a job that SHIPS, and close what it shipped.

    v2.2.114. The ONE place a job's package is rebuilt at delivery, so
    every path that ships a job does the same thing: the model's own
    ``update_task``, the auto-deliver watchdog, and the operator's
    release.

    Live proof: the Tico Coffee job (``fd52ea79``). The grounded change
    was made, the QC passed it, and the customer approved it from the
    dashboard -- and the archive they downloaded still held the version
    BEFORE their change, because the release endpoint set the state and
    stopped. The change request stayed "working" for ever: the customer
    could not ask for anything else, and the next change would be told
    it produced a version that does not exist.
    """
    try:
        # v2.2.167. The README is written HERE, and BEFORE the package is
        # rebuilt, so the archive the customer downloads carries it. It is
        # written at DELIVERY rather than at hand-off on purpose: the QC
        # rules on the package as it was handed over, and a file the
        # customer did not ask for must not appear at the moment a rule
        # is judging the package.
        from . import readme as _readme
        _readme.write_job_readme(ctx, task_id)
    except Exception:  # noqa: BLE001
        # A deliverable that cannot get a README still ships. The FILES
        # are the deliverable; a missing guide is not a reason to
        # withhold the work.
        log.exception("could not write the README for %s", task_id[:8])
    try:
        refresh_task_package(ctx, task_id)
    except Exception:  # noqa: BLE001
        log.exception("could not refresh the package for %s", task_id[:8])

def ship_task(ctx: Any, task_id: str, new_state: Any, note: str = "",
              by: str = "kernel") -> dict[str, Any]:
    """Move a job to a terminal state -- the ONE way a job ships.

    v2.2.114. The operator's release used to set the state and stop, so
    the package was never rebuilt and the change request was never
    closed. It goes through here now, and so does everything else.

    ``force=True``: this is the explicit operator override, so it may
    move a job out of a terminal state.
    """
    from .task import TaskState
    t = ctx.tasks.get(task_id)
    if t is None:
        return {"error": "no such task: %s" % task_id}
    old = t.state
    t.transition(new_state, by=by, note=note, force=True)
    ctx.tasks.save(t)
    if new_state == TaskState.DELIVERED:
        _ship_package(ctx, task_id)
    return {"task_id": t.id, "from": old.value, "to": new_state.value,
            "by": by}


def refresh_task_package(ctx: Any, task_id: str) -> tuple[str, dict[str, Any], list[str]]:
    """Rebuild the package for a job so it describes the files as they are NOW.

    v2.2.71. The package is built at HAND-OFF -- when the worker gives
    the file to the QC. A worker may then find a better draft and rewrite
    it. The QC rules on the NEW file, but the archive still holds the OLD
    one, so the customer downloads a zip that is not the deliverable, and
    the manifest's sha256 disagrees with the file next to it.

    Live proof: job 690829a3. The package was built at 20:49:27; the
    worker rewrote index.html at 20:50:58; the QC passed at 20:51:16 and
    the job shipped at 20:51:27. All three files' sha256 in the manifest
    disagreed with the files on disk, and so did the archive.

    So the package is rebuilt at DELIVERY: the moment a job ships is the
    moment the archive must describe the final files. The individual
    files are still the contract -- this only makes the archive agree
    with them.

    The archive it rebuilds is the one the KERNEL'S RULE names -- the
    same rule the hand-off uses. v2.2.111. It used to hunt for the
    archive by its sidecar instead, and a job with two archives (one
    under an old name) made the hunt pick whichever sorted first. So
    the two paths could disagree about the archive's NAME, and the
    customer's download changed depending on which path ran.

    One rule, one name, and the folder holds ONE package: the rule
    names it, and any other package the kernel built is removed.

    The manifest also records the CONTRACT the kernel enforced -- the
    files the deliverable must have, its entry point, the strings it
    must carry. The manifest is the one kernel-written document the
    product already reads, and the contract is what the product needs
    to measure the delivered work against what was asked for.
    """
    from pathlib import Path as _P
    from . import package as _pkg

    folder = _job_folder(ctx, task_id)
    if not folder.is_dir():
        return "", {}, []

    subs: list[Any] = []
    try:
        subs = list(ctx.tasks.all_subtasks(parent_id=task_id) or [])
    except Exception:  # noqa: BLE001
        subs = []
    sub = next((s for s in subs if getattr(s, "deliverable_path", "")), None)
    spec = dict(getattr(sub, "spec", None) or {}) if sub is not None else {}
    primary = str(getattr(sub, "deliverable_path", "") or "") if sub is not None else ""
    # The contract the kernel ENFORCED, recorded in the manifest so the
    # product can measure the delivered work against what was DECLARED.
    # ``brief`` is the ONE reader of a contract -- a second parser here
    # would drift from the one the QC checks the deliverable with. A
    # job that declared no contract gets an EMPTY one: nothing is
    # invented, because a manifest that claims a contract nobody
    # declared is worse than one that claims none.
    try:
        from . import brief as brief_contract
        contract = brief_contract.contract_for(getattr(sub, "spec", None))
        if not contract:
            # v2.2.125: the contract lives on the JOB; a piece carries the
            # files, not the contract. The manifest recorded an empty
            # contract for every job whose piece did not repeat it, so
            # the product could not measure the delivered work against
            # what was DECLARED -- which is the whole point of recording
            # it. Same fallback the reviewer uses, so the manifest and
            # the review cannot disagree.
            parent_spec = getattr(ctx.tasks.get(task_id), "spec", None)
            contract = brief_contract.contract_for(parent_spec)
    except Exception:  # noqa: BLE001
        # A contract that cannot be read is not a reason not to ship.
        contract = {}
    try:
        fmt = _pkg.normalise_format(spec.get("package_format"))
    except Exception:  # noqa: BLE001
        fmt = _pkg.DEFAULT_PACKAGE_FORMAT
    ext = {"zip": ".zip", "tar": ".tar", "tar.gz": ".tar.gz"}[fmt]
    archive = folder / f"{_package_target_name(spec, primary)}{ext}"

    # v2.2.111. The folder holds ONE package. A package left over under
    # another name is removed before the new one is built -- otherwise it
    # is packed INTO the new one, and the customer downloads a zip with
    # a zip inside it.
    for old in _kernel_archives(folder):
        if old.name == archive.name:
            continue
        try:
            old.unlink()
        except OSError:
            pass
        try:
            old.with_name(old.name + ".manifest.json").unlink()
        except OSError:
            pass

    try:
        # v2.2.78: the version of the deliverable this package holds.
        # Version 1 is the first delivery; every customer change request
        # produces the next one, and the earlier version stays
        # downloadable in ``.versions/``.
        try:
            from . import changes as _changes
            version = _changes.current_version(ctx.company_id, task_id)
        except Exception:  # noqa: BLE001
            version = 1
        manifest = _pkg.package_directory(
            folder, archive, fmt,
            exclude=[archive.name, archive.name + ".manifest.json"],
            version=version, contract=contract,
            # v2.2.321. A path that names the job folder twice is the same
            # file, so the packer has to know which job this is.
            job_id=str(task_id or ""))
    except Exception as e:  # noqa: BLE001
        log.warning("could not refresh the package for %s: %s",
                    task_id[:8], e)
        return "", {}, [f"the deliverable could not be packed: {e}"]
    ok, problems = _pkg.verify_package(
        archive, manifest, folder=folder,
        declared=_pkg.declared_names(contract),
        # v2.2.326. The verifier reads the folder the way the packer read
        # it, so it has to know which job this is.
        job_id=str(task_id or ""))
    if not ok:
        log.warning("the refreshed package for %s did not verify: %s",
                    task_id[:8], problems)
    # v2.2.78: the version that just shipped closes the change request
    # that asked for it. This is the ONE place that decides "the job
    # shipped, here is its package", so it is the one place that says
    # the request is done.
    try:
        from . import changes as _changes
        _changes.close_shipped_version(ctx.company_id, task_id, version)
    except Exception:  # noqa: BLE001
        log.exception("could not close the change request for %s",
                      task_id[:8])
    rel = f"jobs/{task_id}/{archive.name}"
    return rel, manifest.as_dict(), problems


def _package_list_files(folder: "Path") -> list[str]:
    """The deliverable's file list -- what is in the job folder."""
    from . import package as _pkg
    try:
        return _pkg.list_files(folder)
    except Exception:  # noqa: BLE001
        return []


def _run_package_checks(company_id: str, task_id: str,
                        checks: dict[str, Any],
                        manifest: dict[str, Any],
                        tasks: Any = None) -> list[str]:
    """The checks that only make sense for a SET of files.

    * ``required_files``       -- every named file is in the manifest
    * ``required_file_contains`` -- a named file contains a string
    * ``runs``                 -- the deliverable is served and fetched
    * (always) a manifest that points at a file the package does not
      contain

    A text check cannot tell a landing page from a paragraph. These can.

    v2.2.314: the manifest check is always on. A package is a package
    because the customer receives ALL of it, so a manifest that names an
    icon the zip does not hold is a broken package -- and no amount of
    text checking can see it.
    """
    from . import package as _pkg

    failures: list[str] = []
    if not isinstance(checks, dict) or not manifest:
        return failures
    listed = {str(f.get("path")) for f in (manifest.get("files") or [])}

    for name in (checks.get("required_files") or []):
        want = str(name)
        if want not in listed:
            failures.append(f"the deliverable is missing the file {want!r}")

    folder = None
    if (checks.get("required_file_contains") or checks.get("runs")
            or listed):
        folder = _workspace_root(company_id) / "jobs" / str(task_id)

    for name, needle in (checks.get("required_file_contains") or {}).items():
        if folder is None:
            break
        path = folder / str(name)
        if not path.is_file():
            failures.append(
                f"the deliverable is missing the file {str(name)!r}")
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            failures.append(f"could not read {str(name)!r} in the deliverable")
            continue
        if str(needle).lower() not in text.lower():
            failures.append(
                f"{str(name)!r} does not contain {str(needle)!r}")

    runs = checks.get("runs")
    if runs and folder is not None:
        if isinstance(runs, bool):
            runs = {"entry": "index.html"}
        if not isinstance(runs, dict):
            runs = {}
        ok, problems = _pkg.serve_and_probe(
            folder,
            entry=str(runs.get("entry") or "index.html"),
            expect_status=int(runs.get("expect_status") or 200),
            expect_text=str(runs.get("expect_text") or ""),
        )
        failures.extend(problems)
    if folder is not None:
        failures.extend(_manifest_reference_failures(
            folder, manifest, tasks=tasks, task_id=str(task_id)))
    return failures


def _files_the_job_still_owes(tasks: Any, task_id: str) -> list[str]:
    """The paths a LIVE piece of this job still owes.

    A file that a piece has not written YET is late, not missing. The
    manifest check must not fail a package because the icon belongs to
    a piece that is still working.
    """
    out: list[str] = []
    if tasks is None:
        return out
    try:
        subs = tasks.all_subtasks(parent_id=str(task_id))
    except Exception:  # noqa: BLE001
        return out
    for piece in subs or []:
        state = str(getattr(getattr(piece, "state", None), "value",
                            getattr(piece, "state", "")) or "")
        if state == "superseded":
            continue
        spec = getattr(piece, "spec", None) or {}
        if not isinstance(spec, dict):
            continue
        for key in ("output_path", "output_paths"):
            value = spec.get(key)
            values = (list(value) if isinstance(value, (list, tuple))
                      else [value])
            for raw in values:
                rel = str(raw or "").replace("\\", "/").strip()
                if rel:
                    out.append(rel)
    return out


def _manifest_reference_failures(folder: "Path", manifest: dict[str, Any],
                                 tasks: Any = None,
                                 task_id: str = "") -> list[str]:
    """The files the package's manifests point at that the package lacks.

    v2.2.314. The customer's LumiGreet package declared 28 files and one
    of them -- ``frontend/public/manifest.webmanifest`` -- named three
    icons that were not in the package. The QC passed it: the static
    checker bans the word "placeholder", looks for unfilled template
    slots and reads the required sections, and none of those can see a
    file that is simply not there.

    The customer receives a zip. An icon that is not in the zip does not
    exist, and the app they install has no icon at all.
    """
    from . import manifestcheck
    failures: list[str] = []
    try:
        listed = [str(f.get("path") or "")
                  for f in (manifest.get("files") or [])]
    except Exception:  # noqa: BLE001
        return failures
    owed = _files_the_job_still_owes(tasks, task_id)

    def _is_owned(ref: str) -> bool:
        segs = [s for s in str(ref or "").replace("\\", "/").strip("/")
                .split("/") if s]
        if not segs:
            return False
        for path in owed:
            psegs = [s for s in path.replace("\\", "/").strip("/").split("/")
                     if s]
            if len(psegs) >= len(segs) and psegs[-len(segs):] == segs:
                return True
        return False

    for rel in listed:
        if not manifestcheck.is_manifest(rel):
            continue
        try:
            content = (folder / rel).read_text(encoding="utf-8",
                                                errors="replace")
        except OSError:
            continue
        try:
            missing = manifestcheck.missing_references(
                content, folder, is_owned=_is_owned)
        except Exception as e:  # noqa: BLE001
            failures.append(f"check error: {e}")
            continue
        for ref in missing:
            failures.append(
                f"the manifest {rel!r} references {ref!r}, which is not in "
                f"the package")
    return failures


def _workspace_root(company_id: str) -> "Path":
    """The company workspace dir: <company root>/workspace.

    v2.2.137: the company root is the ONE the resolver gives, so the
    workspace, the job folders and the reader all live under the same
    folder -- the one that really holds this company's files.
    """
    from pathlib import Path
    return _company_root(company_id) / "workspace"


def _scope_job_ids(ctx: Any, source: Any = None) -> list[str]:
    """The job ids whose folders a file lookup may search.

    v2.2.77. A lookup may search the job the agent is working on and the
    job the subtask belongs to -- and no other.

    The second one is there because of the case the old name-only
    search existed for: a worker's current task id may differ from the
    subtask's parent job. That is a difference between two JOBS, and
    it is bounded by jobs -- not by filenames.

    ``source`` may be a message body (with a ``subtask_id``) or a
    subtask object.
    """
    out: list[str] = []

    def _add(value: Any) -> None:
        v = str(value or "").strip()
        if v and v not in out:
            out.append(v)

    _add(getattr(ctx, "current_task_id", ""))
    sub_id = None
    if isinstance(source, dict):
        sub_id = source.get("subtask_id")
    elif source is not None:
        _add(getattr(source, "parent_id", ""))
        sub_id = getattr(source, "id", None)
    if not sub_id:
        sub_id = getattr(ctx, "current_subtask_id", None)
    if sub_id:
        try:
            sub = ctx.tasks.get_subtask(sub_id)
        except Exception:  # noqa: BLE001
            sub = None
        if sub is not None:
            _add(getattr(sub, "parent_id", "") or "")
    return out


def _resolve_workspace_file(company_id: str, rel_path: str,
                            task_id: str | None = None,
                            extra_job_ids: list[str] | None = None,
                            bus: Any = None) -> "Path | None":
    """Find a file a worker wrote, using the SAME rules write_file used.

    v2.2.4: this was the bug behind "deterministic QC failed: file not
    found". ``write_file`` rewrites a bare filename ("deliverable.md")
    to ``jobs/<current_task_id>/deliverable.md`` so the auto-deliver
    watchdog can find it, but the deterministic QC check looked for
    ``workspace/deliverable.md`` — a path that never exists. Every
    subtask with a ``file_exists`` check was auto-failed before the LLM
    QC ever saw it.

    Resolution order:
      1. workspace/<rel_path>            (explicit relative path)
      2. workspace/jobs/<job_id>/<rel>   (the write_file rewrite), for
         every job id in scope
      3. workspace/jobs/<job_id>/<name>  (the worker named the wrong
         folder), for every job id in scope

    v2.2.77: the search NEVER leaves the job.

    The old search ended with a name-only sweep of the whole workspace:
    "any task dir" and then "any file under workspace/ whose name
    matches". So a path that was not in the job could resolve to
    ANOTHER JOB'S FILE, and every consumer — the QC, the deterministic
    checks, the revision hand-off — judged that other job's artifact.

    Live proof: the Verdem Coffee job. The Copywriter's deck was
    auto-failed twice with "contains banned phrase: 'placeholder'" — a
    phrase the deck never contained. The kernel had first "corrected"
    the reported path from the deck to the brief's set entry
    (jobs/<job>/index.html, which did not exist yet), and the resolver
    then answered with ANOTHER JOB's index.html, which did contain the
    phrase. The Copywriter rewrote a clean deck twice, and was told
    twice that the defect was still there.

    The scope is the job ids the CALLER is working on: the current task
    and, when the caller knows it, the subtask's parent job. That is
    the legitimate reason the old search existed ("the worker's
    current_task_id may differ from the subtask's parent") — and it is
    bounded by jobs, not by filenames.

    Step 3 keeps that rescue: a worker that reports "jobs/<other>/x.md"
    but wrote the file into ITS OWN job's folder still gets its file
    found. What it cannot do any more is have another job's file
    substituted for its own.

    When the file is not in scope but ANOTHER job has a file with that
    name, the resolver refuses and COUNTS it: a refusal nobody can see
    is not a refusal.
    """
    from pathlib import Path
    base = _workspace_root(company_id)
    try:
        rel = str(rel_path).replace("\\", "/").lstrip("/")
    except Exception:
        return None
    if not rel:
        return None
    scope: list[str] = []
    for jid in [task_id] + list(extra_job_ids or []):
        jid = str(jid or "").strip()
        if jid and jid not in scope:
            scope.append(jid)
    candidates: list[Path] = [base / rel]
    for jid in scope:
        candidates.append(base / "jobs" / jid / rel)
    for c in candidates:
        try:
            if c.exists() and c.is_file():
                return c
        except OSError:
            continue
    # A name may only be found inside a job in scope. This keeps the
    # legitimate rescue (the worker named the wrong folder) and drops
    # the illegitimate one (another job's file).
    name = rel.rsplit("/", 1)[-1]
    if name:
        for jid in scope:
            c = base / "jobs" / jid / name
            try:
                if c.exists() and c.is_file():
                    return c
            except OSError:
                continue
    # v2.2.77: it is not here. Another job may have a file with this
    # name — and reading it would judge another job's artifact. Refuse,
    # and make the refusal visible.
    if name:
        try:
            for other in sorted((base / "jobs").glob(f"*/{name}")):
                if not other.is_file():
                    continue
                if bus is not None:
                    try:
                        bus.crutch_counters["cross_job_file_refused"] = (
                            bus.crutch_counters.get(
                                "cross_job_file_refused", 0) + 1)
                    except Exception:  # noqa: BLE001
                        pass
                log.warning(
                    "refusing to read %s from another job (%s): the file is "
                    "not in this job's folder.",
                    name, other.parent.name[:8],
                )
                break
        except OSError:
            pass
    return None


#: The roles that OWN a deliverable -- the ones that WRITE files.
#:
#: v2.2.140. One list, in one place. The kernel uses it to decide who
#: may be told "you have not written it yet" (a worker owns its file;
#: the reviewer does NOT own the file it is judging, and telling IT to
#: write the file would be an invitation to write the work it is
#: supposed to judge).
DELIVERABLE_OWNING_ROLES = frozenset({
    "Copywriter", "Designer", "Engineer", "Marketer", "Writer",
    "Researcher", "Integrator", "Programmer",
})


def _file_not_found(root: "Path", rel: str, asked: Any,
                    looked_in: list[str], task_id: str = "",
                    reads: int = 1,
                    role: str = "",
                    owned_names: list[str] | None = None) -> dict[str, Any]:
    """One honest correction for a file that is not there.

    v2.2.137. Found live, on the deployed product. The CFO called
    ``read_file`` for seven files that never existed -- ``state.json``,
    ``messages.json``, ``inbox.json``, ``jobs/index.json``,
    ``ledger.json``, ``memory/CFO.md``, ``tasks.ndjson`` -- and every
    answer said::

        file not found: /tmp/agent-corp-data/<cid>/workspace/state.json

    That folder holds nothing in the deployed product, so the message
    named a path that does NOT exist. The model read the consistent
    prefix as the truth, kept probing inside it, and the turn ended on
    "v3 stuck-on-errors: 4 consecutive error results". It happened
    twice.

    So the miss is now reported against the truth:

    * ``error``/``path`` name what the worker asked for;
    * ``looked_in`` lists the absolute paths that were really tried --
      every one of them under the ONE company root, never a
      hard-coded folder that does not exist;
    * ``available`` lists the entries of the nearest existing directory
      on the way to the file, so the model can see what IS there;
    * ``note`` names the company workspace root and tells the model to
      read one of those entries instead of guessing another path.

    One correction, not seven wasted calls.

    v2.2.138. And when the file that is missing is the worker's OWN
    deliverable -- the one it was told to write -- the answer is
    different, because the action is different: there is nothing to
    read, there is something to WRITE. Measured live on the deployed
    product: 64% of the ``read_file`` calls missed, one path was asked
    for FOUR times in a row, three model calls were spent learning
    nothing, and the turn ended on "stuck-on-errors".
    """
    workspace = root / "workspace"
    asked_text = str(asked)
    job_rel = ""
    if task_id:
        from . import paths as job_paths
        job_rel = job_paths.job_rel_dir(task_id)
    # v2.2.212. "YOUR deliverable" means a file THIS PIECE owns.
    #
    # It used to mean "a path inside your job's folder" -- and every
    # file of the job is inside the job's folder. So the kernel told
    # the WRITER (which owned README.md) to write the Programmer's
    # app.js, index.html, sw.js and manifest.webmanifest. A worker told
    # to write a file it does not own writes it, and then two roles
    # write the same file.
    #
    # So the correction is now scoped to the files this piece OWNS --
    # read by ``_piece_ownable_files``, the ONE reader the QC and the
    # gate already use. When the kernel does not know the piece's files
    # (``owned_names`` is None), the old, looser rule stands, because
    # not knowing is not the same as knowing that the file is somebody
    # else's.
    own_job = bool(job_rel) and (rel == job_rel or rel.startswith(job_rel + "/"))
    if own_job and owned_names is not None:
        # v2.2.242. "YOUR deliverable" is the PATH inside the job
        # folder, so the comparison is on the path too.
        wanted = job_relative_name(rel, task_id)
        own_job = bool(wanted) and any(
            job_relative_name(str(n), task_id) == wanted
            for n in owned_names)
    # v2.2.140. Only a role that OWNS a deliverable may be told to write
    # it. The reviewer reads the file it judges; if it were told "you
    # have not written it yet", it would be invited to write the work it
    # is supposed to judge -- and the judgement would become a
    # self-review.
    if role and role not in DELIVERABLE_OWNING_ROLES:
        own_job = False
    reads = max(1, int(reads or 1))
    if own_job:
        # The worker is trying to READ the deliverable it was told to
        # WRITE. That file does not exist BECAUSE the work has not been
        # done yet -- and the answer has to say so, or the model keeps
        # checking.
        if reads > 1:
            note = ("This is YOUR job's deliverable and it does not exist "
                    "on disk yet -- you have asked for it %d times and it "
                    "is still not there. Stop reading it. Write it now with "
                    "write_file(path=\"%s\", content=...) and then send that "
                    "exact path to QC." % (reads, rel))
        else:
            note = ("This is YOUR job's deliverable and it does not exist "
                    "on disk yet -- you have not written it. Write it now "
                    "with write_file(path=\"%s\", content=...) and then send "
                    "that exact path to QC. Do not read it before writing "
                    "it." % (rel,))
        return {
            "error": "file not found: %s -- you have not written it yet"
                     % asked_text,
            "path": asked_text,
            "looked_in": looked_in,
            "available": [],
            "not_written_yet": True,
            "note": note,
        }
    # v2.2.211. THE PATH NAMES ANOTHER JOB.
    #
    # The worker asked for a file in a DIFFERENT job's folder -- a job
    # id it picked up out of the company's shared files. The read is
    # refused (that has always been right), but the refusal used to
    # name the other job's folder as the place to read from: the note
    # said "read one of the entries listed in available", and
    # ``available`` listed the other job's files.
    #
    # So the refusal pointed the worker INTO the folder it had just
    # refused, and the worker kept going there -- live, the LumiGreet
    # Engineer hit the tool cap reading another customer's file with
    # five of six deliverables already written.
    #
    # So: the refusal names the OTHER job, names the worker's OWN job
    # folder, and lists the worker's own folder. One correction, and it
    # points the right way.
    other_job = ""
    parts = rel.split("/")
    if len(parts) >= 2 and parts[0] == "jobs" and parts[1]:
        if not job_rel or not rel.startswith(job_rel):
            other_job = parts[1]
    if other_job:
        own_entries: list[str] = []
        if job_rel:
            for base in (workspace, root):
                own_dir = base / job_rel
                try:
                    if own_dir.is_dir():
                        own_entries = sorted(
                            child.name + ("/" if child.is_dir() else "")
                            for child in own_dir.iterdir())[:40]
                        break
                except OSError:  # pragma: no cover - unreadable mount
                    own_entries = []
        note = (f"jobs/{other_job}/ belongs to ANOTHER job, so its files are "
                f"not yours to read -- reading them would judge another "
                f"job's work. YOUR job is {job_rel or '(unknown)'}: read the "
                f"files listed in \"available\", or the paths in your "
                f"assignment. Nothing was read.")
        if reads > 1:
            note += (" You have asked for this %d times. Stop asking for it "
                     "and work on the job you were given." % reads)
        return {
            "error": ("file not found: %s -- that path belongs to another job"
                      % asked_text),
            "path": asked_text,
            "looked_in": looked_in,
            "available": own_entries,
            "another_job": other_job,
            "note": note,
        }
    # The nearest EXISTING directory on the way to the file: the
    # sub-directory the worker named, else the workspace, else the
    # company folder.
    parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
    folders: list[Path] = []
    if parent:
        folders.append(workspace / parent)
        folders.append(root / parent)
    folders.append(workspace)
    folders.append(root)
    nearest: Path | None = None
    for folder in folders:
        try:
            if folder.is_dir():
                nearest = folder
                break
        except OSError:  # pragma: no cover - unreadable mount
            continue
    available: list[str] = []
    if nearest is not None:
        try:
            for child in nearest.iterdir():
                try:
                    is_dir = child.is_dir()
                except OSError:  # pragma: no cover
                    is_dir = False
                available.append(child.name + ("/" if is_dir else ""))
        except OSError:  # pragma: no cover - unreadable mount
            available = []
        available = sorted(available)[:40]
    if nearest is not None and not available:
        note = (f"This company's workspace root is {workspace} and the "
                f"folder {nearest} is empty, so there is nothing to read "
                f"there -- put the file in that folder instead of guessing "
                f"another path.")
    elif nearest is not None:
        note = (f"This company's workspace root is {workspace}, and "
                f"{asked_text} is not in it -- read one of the entries "
                f"listed in \"available\" instead of guessing another path.")
    elif workspace.exists():
        note = (f"This company's workspace root is {workspace}, and it "
                f"holds no {asked_text} -- read one of the entries listed "
                f"in \"available\" instead of guessing another path.")
    else:
        note = (f"This company's folder is {root} and its workspace "
                f"directory ({workspace}) does not exist yet, so there is "
                f"nothing to read there -- put the file in that workspace "
                f"instead of guessing another path.")
    if reads > 1:
        # v2.2.138: a repeated miss must ESCALATE. The same answer four
        # times is not an answer -- the model keeps asking, and the
        # kernel ends the turn on "stuck-on-errors" instead of on
        # progress.
        note = ("You have asked for %s %d times and it is still not "
                "there. %s Do not ask for it again -- act on one of the "
                "entries above instead." % (asked_text, reads, note))
    return {
        "error": f"file not found: {asked_text}",
        "path": asked_text,
        "looked_in": list(looked_in),
        "available": available,
        "note": note,
    }


@tool(
    name="read_file",
    description="Read a text file from the company's workspace.",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    },
)
async def _read_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from pathlib import Path
    path = args.get("path")
    if not path:
        return {"error": "read_file requires 'path'"}
    # Track reads per (agent, file) so we can warn on repeat reads.
    # Real models often get stuck re-reading the same brief file. After
    # the 2nd read of the same file, we return the cached content with
    # a hint to move on. This is purely advisory — the model can still
    # call the tool, but the stuck-detector will fire faster.
    if not hasattr(ctx, "_read_counts"):
        ctx._read_counts = {}
    key = (ctx.role, path)
    ctx._read_counts[key] = ctx._read_counts.get(key, 0) + 1
    # v2.2.90: a READ is contained by the COMPANY.
    #
    # ``base / path`` DISCARDS ``base`` when the path is absolute, so a
    # worker could name any file on the machine. An absolute path inside
    # the company is fine -- it becomes the relative form of the same
    # file -- and an absolute path outside it is refused.
    from . import paths as job_paths
    rel, path_error = job_paths.normalize_read_path(
        ctx.company_id, str(getattr(ctx, "current_task_id", "") or ""), path)
    if path_error:
        try:
            ctx.bus.crutch_counters["absolute_read_refused"] = (
                ctx.bus.crutch_counters.get("absolute_read_refused", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        return {"error": path_error, "refused": "path_outside_company",
                "path": str(path), "note": path_error}
    # v2.2.137: ONE company root, and the file is looked for under it.
    #
    # The reader used to build the path itself (from AGENT_CORP_DATA) and
    # then FALL BACK to a hard-coded /tmp/agent-corp-data/<company_id>
    # that holds nothing in the deployed product. A miss was therefore
    # reported against a path that does not exist -- and the model
    # believed it. See _file_not_found for the whole story.
    root = _company_root(ctx.company_id)
    workspace = root / "workspace"
    p = None
    looked_in: list[str] = []
    for base in (workspace, root):
        candidate = base / rel
        looked_in.append(str(candidate))
        if candidate.exists():
            p = candidate
            break
    if p is None:
        # The OTHER layouts somebody really deployed. A company whose
        # files live in one of them is still readable -- but they are
        # NOT the answer we give the model when the file is missing.
        for other in job_paths.company_root_candidates(ctx.company_id):
            if other == root:
                continue
            for base in (other / "workspace", other):
                candidate = base / rel
                if candidate.exists():
                    p = candidate
                    break
            if p is not None:
                break
    if p is None:
        # v2.2.215. THE JOB'S OWN FILES ARE READABLE BY THE NAME THEY
        # WERE WRITTEN UNDER.
        #
        # ``write_file`` rewrites a bare name ("styles.css") to
        # ``jobs/<task_id>/styles.css`` (v2.2.4) -- so the file the
        # worker WROTE lives in the job folder, while the bare name the
        # worker READS with lives in the workspace root, where nothing
        # is. The lookup above searched the workspace root and the
        # company root, so it found neither, and the worker was told
        # "file not found" about a file it had just written.
        #
        # Live proof -- the LumiGreet job (69d124c5), 2026-10-27: the
        # Designer's revision turn read "styles.css" and was told it did
        # not exist, while the file sat on disk at
        # ``workspace/jobs/69d124c5-3dad-42fe-b6af-f4457d34d3fe/styles.css``
        # (26,512 bytes). The Programmer's app.js turn burned its whole
        # tool budget guessing job folders, and the QC's instruction to
        # "read the current file and fix it" could not be acted on,
        # because the current file could not be read.
        #
        # So the miss falls back to the reader the rest of the kernel
        # already uses -- ``_resolve_workspace_file``, the one the QC,
        # the hand-off and the file hash use, the one that knows where
        # ``write_file`` puts a file. One reader, one builder: a worker
        # reads back exactly what it wrote.
        #
        # The search is job-scoped (``_scope_job_ids``): it can only find
        # the file in the job the worker is working on, so another job's
        # file is never substituted (v2.2.77).
        try:
            p = _resolve_workspace_file(
                ctx.company_id, rel,
                str(getattr(ctx, "current_task_id", "") or ""),
                extra_job_ids=_scope_job_ids(ctx),
                bus=ctx.bus)
        except Exception:  # noqa: BLE001
            p = None
    if p is None:
        # v2.2.212. Which files does THIS PIECE own?
        #
        # Read by ``_piece_ownable_files`` -- the ONE reader the QC and
        # the gate use -- so the correction and the review cannot
        # disagree about who owns what.
        owned_names: list[str] | None = None
        try:
            task_id_now = str(getattr(ctx, "current_task_id", "") or "")
            sub_id_now = str(getattr(ctx, "current_subtask_id", "") or "")
            if task_id_now and sub_id_now:
                sub_now = ctx.tasks.get_subtask(sub_id_now)
                if sub_now is not None:
                    declared: list[str] = []
                    try:
                        task_now = ctx.tasks.get(task_id_now)
                        spec_now = (getattr(task_now, "spec", None) or {})
                        declared = list(
                            (spec_now.get("deliverable_spec") or {})
                            .get("required_files") or [])
                    except Exception:  # noqa: BLE001
                        declared = []
                    owned_names = _piece_ownable_files(
                        ctx, task_id_now, sub_now, declared)
        except Exception:  # noqa: BLE001
            owned_names = None
        return _file_not_found(
            root, rel, path, looked_in,
            task_id=str(getattr(ctx, "current_task_id", "") or ""),
            reads=ctx._read_counts.get(key, 1),
            role=str(getattr(ctx, "role", "") or ""),
            owned_names=owned_names)
    # v2.2.160. A FOLDER is not a FILE, and asking for one must not
    # CRASH the reader.
    #
    # Live: the Tico Coffee brew calculator (job db281b55). The
    # Copywriter was asked for the app's three files (a defect of its
    # own -- the other half of this version), went looking for them,
    # and called read_file on the job FOLDER. The read raised
    # IsADirectoryError, the tool returned an error result, and it did
    # that FOUR TIMES: the kernel's stuck-on-errors guard broke the
    # turn and the Copywriter died with "think_and_act exited via stuck
    # detection with no tool calls completed".
    #
    # So a directory is refused the way a missing file is refused: with
    # a note that says what IS in there, so the agent reads one of
    # those instead of guessing another path.
    if p.is_dir():
        entries: list[str] = []
        try:
            for child in sorted(p.iterdir(), key=lambda c: c.name)[:40]:
                try:
                    is_dir = child.is_dir()
                except OSError:  # pragma: no cover
                    is_dir = False
                entries.append(child.name + ("/" if is_dir else ""))
        except OSError:  # pragma: no cover - unreadable mount
            entries = []
        reads = ctx._read_counts.get(key, 1)
        note = (f"{path} is a FOLDER, not a file. Read one of the entries "
                f"listed in \"available\" instead -- asking for a folder "
                f"will not produce what is inside it.")
        if reads > 1:
            # v2.2.138: a repeated miss must ESCALATE. The same answer
            # four times is not an answer -- the model keeps asking, and
            # the kernel ends the turn on "stuck-on-errors" instead of on
            # progress.
            note = ("You have asked for %s %d times and it is a FOLDER. %s "
                    "Do not ask for it again -- act on one of the entries "
                    "above instead." % (path, reads, note))
        return {
            "error": f"not a file: {path} is a folder",
            "path": str(path),
            "folder": str(p),
            "available": entries,
            "note": note,
        }
    # v2.2.278. THE JOB'S OWN CONVERSATION IS NOT THE WORK.
    #
    # The kernel keeps the job's conversation next to the deliverable
    # (v2.2.275) so that the customer can always read it -- the company's
    # message log rotates, and a conversation that lives only there is a
    # conversation that disappears. That file is the KERNEL's file, not
    # the customer's, and an agent that reads it is reading the
    # transcript of its own conversation. That is not work, and it is not
    # free: the read RESULT is a message, so the conversation grows by
    # the size of the read and the NEXT read is bigger.
    #
    # Live proof -- the FINAL measurement's own Neuragreet job (5b317440),
    # 2026-11-10, on the build that ships. The COO read
    # ``conversation.jsonl`` and got **28,158,740 bytes**; the read was
    # recorded as a message, so the file grew to **51,342,384 bytes** in
    # three minutes, and the second read was 12,322,218 bytes. The job's
    # own transcript was eating the job.
    #
    # So the read is REFUSED, with the reason, the way an absolute path
    # outside the company is refused -- and the refusal names what to do
    # instead, because a refusal that does not is a dead end.
    try:
        from .bus import JOB_CONVERSATION_NAME as _CONVERSATION_NAME
        task_id_now = str(getattr(ctx, "current_task_id", "") or "")
        if task_id_now:
            conversation_file = (
                job_paths.job_dir(ctx.company_id, task_id_now) / _CONVERSATION_NAME)
            if conversation_file.exists() and p.resolve() == conversation_file.resolve():
                return {
                    "error": ("this is the job's own conversation transcript, "
                              "which the kernel keeps so the customer can "
                              "read it. It is not the work."),
                    "refused": "kernel_own_file",
                    "path": str(p),
                    "note": ("Do not read it. The work for this job is the "
                             "file(s) the plan named -- read one of those, "
                             "or act on the brief."),
                }
    except Exception:  # noqa: BLE001
        pass
    # v2.2.298. A FILE THAT IS NOT TEXT IS A FACT ABOUT THE FILE.
    #
    # v2.2.160 refused a FOLDER the way a missing file is refused, because
    # asking for one must not CRASH the reader. The same is true of a file
    # that is not text: the reader raised UnicodeDecodeError, the tool
    # returned an error result, and it did that FOUR TIMES -- the
    # stuck-on-errors guard broke the turn and the worker died with
    # "think_and_act exited via stuck detection with no tool calls
    # completed".
    #
    # Live proof -- the customer's LumiGreet job (8d350c8a), measured on
    # the deployed build: 77 UnicodeDecodeError tracebacks in the
    # company's own log, 93 "stuck-on-errors" events, and 988
    # superseded pieces. The file every one of them read was the job's
    # ENTRY, compose.yaml -- a JPEG (v2.2.296 is why it is a JPEG).
    #
    # The worker that was told "redo this file" read the file, got an
    # exception instead of an answer, wrote nothing, and the piece
    # failed. The QC could not rule on it either. And the kernel told
    # the model "UnicodeDecodeError: 'utf-8' codec can't decode byte
    # 0xff" -- a fact about the CODEC, not about the file the model has
    # to write.
    #
    # So the read never raises. A file that is not UTF-8 is said out
    # loud -- and when it is an image, the kernel says WHAT IMAGE it is,
    # because the reader already knows (imagecheck is the one reader).
    try:
        # The TEXT path reads exactly what it read before: read_text
        # translates the line endings, and a file's line endings are
        # part of what the model sees.
        content = p.read_text(encoding="utf-8")
        not_text = False
    except UnicodeDecodeError:
        not_text = True
        try:
            raw = p.read_bytes()
        except OSError as exc:
            return {"error": "could not read %s: %s" % (p, exc), "path": str(p)}
        content = raw.decode("utf-8", errors="replace")
    except OSError as exc:
        return {"error": "could not read %s: %s" % (p, exc), "path": str(p)}
    what = ""
    is_picture = False
    if not_text:
        try:
            from . import imagecheck
            info = imagecheck.read_image(p)
        except Exception:  # noqa: BLE001
            info = None
        if info is not None:
            is_picture = True
            what = ("a %s image (%d x %d)" % (info.fmt.upper(),
                                              info.width, info.height))
        else:
            what = "a binary file"
    extra: dict[str, Any] = {}
    if not_text:
        # v2.2.298. The note NAMES the file (v2.2.295): a correction that
        # names no file cannot be acted on, and this one has to be acted
        # on -- the file has to be WRITTEN again.
        #
        # v2.2.301. BUT ONLY WHEN THE NAME PROMISED TEXT.
        #
        # The note used to say "it is not the file the job declared" and
        # "the file has to be WRITTEN again" for EVERY file that is not
        # text -- including a PNG the job DECLARED and that is perfectly
        # good. That is a FALSE INSTRUCTION, and a model that believes it
        # writes nonsense over a correct file.
        #
        # So the note asks ONE reader -- ``_name_claims_text`` -- and only
        # a file whose NAME promised text is told to be written again. A
        # file that is simply not text is described, and nothing more is
        # owed: the kernel does not invent a contract the brief did not
        # ask for (the same rule v2.2.297 states).
        if _name_claims_text(p.name):
            if is_picture:
                note = (
                    "%s is NOT text -- it is %s. The name claims text and "
                    "the contents are a picture, so the file has to be "
                    "WRITTEN again as the file the job declared."
                    % (p.name, what))
            else:
                note = (
                    "%s is NOT text -- it is %s. The name claims text and "
                    "the contents are not, so the file has to be WRITTEN "
                    "again as the file the job declared." % (p.name, what))
        else:
            note = (
                "%s is not a text file -- it is %s, so it cannot be read "
                "as text. Its name does not claim to be text either, so "
                "there is nothing owed for it." % (p.name, what))
        extra = {
            "not_text": True,
            "note": note,
        }
    if ctx._read_counts[key] > 1:
        # v2.2.14: the hint names the NEXT action for the role. A
        # generic "stop reading" made the QC re-read the deliverable
        # three times in one response and then stall.
        if ctx.role == "QC":
            nxt = (
                "You already have the file. Judge it against the brief now "
                "and send your verdict: send_message(to=\"CEO\", "
                "kind=\"response\", body={\"verdict\": \"pass\"|\"fail\", "
                "\"deliverable_path\": \"<path>\", \"notes\": \"<why>\"}). "
                "Do not read the file again."
            )
        elif ctx.role == "CEO":
            nxt = (
                "You already have the brief. Act on it now -- ask Sales and "
                "CFO for a quote, or delegate the plan to the COO. Do not "
                "read the file again."
            )
        else:
            nxt = (
                "Stop reading and proceed to the next step. Call send_message "
                "to delegate to the next agent in the workflow."
            )
        return {
            "path": str(p),
            "content": content,
            **extra,
            "_hint": (
                f"You have already read this file {ctx._read_counts[key]-1} time(s). "
                f"{nxt}"
            ),
        }
    return {"path": str(p), "content": content, **extra}


@tool(
    name="run_python",
    description=(
        "Execute a small Python script (≤8 KB, ≤5s) inside the company "
        "volume. The script's CWD is the JOB'S OWN FOLDER when you are "
        "working on a job, and the company volume otherwise -- so a file "
        "your script writes lands IN the deliverable. stdout is returned. "
        "Useful for deterministic transforms: classify rows, compute "
        "aggregates, build the deliverable .md table. Path and os are "
        "auto-imported at the top so you can use them without import "
        "statements."
    ),
    parameters={
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "Python source. Max 8 KB."},
        },
        "required": ["code"],
    },
)
async def _run_python(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    import subprocess
    import tempfile
    from pathlib import Path
    code: str = args["code"]
    if len(code) > 8 * 1024:
        return {"error": "code too long (max 8 KB)"}
    vol = _company_root(ctx.company_id)
    if not vol.exists():
        return {"error": f"volume not found: {vol}"}
    # v2.2.245. THE SCRIPT RUNS IN THE JOB'S OWN FOLDER.
    #
    # "a complete and working project, nothing else matters more than
    # that" -- and a worker that BUILDS the deliverable with a script
    # has to be able to put the file where the deliverable is.
    #
    # The CWD was the COMPANY VOLUME ROOT, which is the folder ABOVE the
    # workspace: a script that wrote "backend/src/server.ts" wrote it
    # beside the workspace, where no deliverable ever lives, and the
    # piece that was supposed to produce that file was judged on a file
    # that does not exist. The worker had no way to know: nothing it was
    # told said where the job folder was.
    #
    # Live measurement -- the LumiGreet job (8d350c8a), v2.2.244 build:
    # the Programmer made 398 model calls and 385 run_python calls in one
    # window and wrote NO file at all, while every other role spent its
    # turn on read_file. So the script was doing the writing, and the
    # script was writing to the wrong folder.
    cwd = str(vol)
    task_id = str(getattr(ctx, "current_task_id", "") or "")
    if task_id:
        try:
            from .paths import job_abs_path
            job_dir = job_abs_path(str(getattr(ctx, "company_id", "") or ""),
                                   task_id, "")
            if job_dir.is_dir():
                cwd = str(job_dir)
        except Exception:  # noqa: BLE001
            pass
    # Auto-import common names so the model can use Path/os/csv/json
    # without remembering to import them.
    prelude = "from pathlib import Path\nimport os, csv, json, sys\nimport collections\n"
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(prelude + code)
        script_path = f.name
    try:
        proc = subprocess.run(
            ["python3", script_path],
            cwd=cwd, capture_output=True, text=True, timeout=5,
        )
        out = proc.stdout
        if len(out) > 8 * 1024:
            out = out[:8 * 1024] + "\n[truncated]"
        return {
            "returncode": proc.returncode,
            "stdout": out,
            "stderr": proc.stderr[:2 * 1024] if proc.stderr else "",
        }
    except subprocess.TimeoutExpired:
        return {"error": "script exceeded 5s timeout"}
    finally:
        try:
            os.unlink(script_path)
        except OSError:
            pass


@tool(
    name="npm_lockfile",
    description=(
        "Produce an npm lockfile (package-lock.json) the way npm itself "
        "produces it: the real transitive closure of the dependencies in "
        "package.json, with the real integrity hashes, so that `npm ci` "
        "installs. A lockfile is NOT something you can type -- its content "
        "is the resolver's output, and a hand-written one does not install. "
        "Call this once with the path of the lockfile you owe; it resolves "
        "the dependencies from the npm registry and writes that one file."
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": ("the lockfile to write, e.g. "
                                "jobs/<task id>/package-lock.json"),
            },
        },
        "required": ["path"],
    },
)
async def _npm_lockfile(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """Write the lockfile the resolver produces.

    v2.2.318. A lockfile is the RESOLVER'S output: the transitive closure
    of the dependency tree and the registry's own integrity hashes. A
    model cannot type it -- measured on the customer's own package.json it
    is 382 packages and 184 893 bytes -- and it cannot be faked, because
    the integrity hashes are the SHA-512 of each tarball.

    So the kernel runs npm itself, over the job's OWN package.json, and
    writes npm's own output to the path the job owes. The kernel does
    not invent the lockfile: it runs the resolver the customer will run.

    The gates are the SAME gates ``write_file`` has, read by the SAME
    readers: the path must be inside this job's folder, must not belong
    to another job, must not be a file this job has already shipped, and
    must be one of the deliverable's own files.
    """
    from . import npmlock
    from . import paths as job_paths
    raw_path = args.get("path")
    if not raw_path:
        return {"error": "npm_lockfile requires 'path'"}
    company_id = str(getattr(ctx, "company_id", "") or "")
    current_task = str(getattr(ctx, "current_task_id", "") or "")
    rel_path, path_error = job_paths.normalize_write_path(
        company_id, current_task, raw_path)
    if path_error:
        note = (f"{raw_path} is not a path this job may write to. "
                f"{path_error}")
        return {"error": note, "path": str(raw_path),
                "refused": "path_outside_job", "note": note, "message": note}
    path = _norm_rel(rel_path)
    name = os.path.basename(path)
    if not npmlock.is_a_lockfile(name):
        note = (
            f"{path} is not an npm lockfile. This tool produces "
            f"{' or '.join(npmlock.LOCKFILE_NAMES)} -- the resolver's own "
            "output for a package.json. A file with any other name is "
            "written with write_file."
        )
        return {"error": note, "path": path, "refused": "not_a_lockfile",
                "note": note, "message": note}
    # v2.2.44: a job's folder belongs to that job.
    parts = path.split("/")
    if (current_task and len(parts) >= 2 and parts[0] == "jobs"
            and parts[1] != current_task):
        note = (
            f"You asked for {path}, but that file belongs to another job "
            f"({parts[1]}). This job is {current_task}, so its deliverable "
            f"must be written to jobs/{current_task}/<file>. The file was "
            f"NOT written."
        )
        return {"error": note, "path": path, "refused": "cross_job_path",
                "note": note, "message": note}
    # v2.2.44: a DELIVERED file is final.
    if current_task and _settled_deliverable_path(ctx, current_task, path):
        note = (
            f"{path} has already shipped: the QC passed that deliverable. "
            f"A delivered file is final and must not be overwritten. "
            f"Write a NEW file, or do not write at all."
        )
        return {"error": note, "path": path,
                "refused": "settled_deliverable", "note": note, "message": note}
    # v2.2.142: a write that is NOT one of the deliverable's own files.
    pinned = _pinned_output_path(ctx)
    allowed = _declared_set_paths(ctx, pinned) if pinned else set()
    if allowed:
        if path not in allowed:
            _set = _current_declared_set(ctx) or {}
            _names = [str(n) for n in (_set.get("names") or [])
                      if str(n or "").strip()]
            note = (
                f"{path} is not one of this deliverable's files. It was NOT "
                f"written. This deliverable is ({', '.join(_names)}). Write "
                f"the file of THIS piece, and only that one."
            )
            return {"error": note, "path": path, "refused": "out_of_set",
                    "note": note, "message": note}
    elif pinned and path != _norm_rel(pinned):
        note = (
            f"{path} is not this subtask's deliverable. It was NOT written. "
            f"This subtask's deliverable is {pinned}."
        )
        return {"error": note, "path": path, "refused": "out_of_set",
                "note": note, "message": note}
    # v2.2.9: a worker writes its deliverable ONCE per turn.
    _wrote = ctx.turn_written_paths
    if _wrote is None:
        _wrote = set()
        ctx.turn_written_paths = _wrote
    if path in _wrote:
        note = (
            f"{path} was already written in this turn. Do NOT call "
            "npm_lockfile again for THIS file. The file on disk is the "
            "deliverable."
        )
        return {"path": path, "note": note, "message": note}
    base = _workspace_root(company_id)
    target = base / path
    job_dir = job_paths.job_dir(company_id, current_task)
    try:
        result = await npmlock.resolve_lockfile(job_dir, target)
    except Exception as exc:  # noqa: BLE001 -- the network can fail
        note = (f"The lockfile was NOT written: {type(exc).__name__}: {exc}")
        return {"error": note, "path": path, "note": note, "message": note}
    if result.get("error"):
        note = str(result.get("error"))
        return {"error": note, "path": path, "note": note, "message": note}
    _wrote.add(path)
    note = (
        f"Wrote {path}: {result.get('bytes')} bytes, "
        f"{result.get('packages')} packages in the closure, "
        f"{result.get('integrity')} of them with an integrity hash. It was "
        f"resolved by npm from the job's own package.json. Do NOT write it "
        f"again; hand it to the QC."
    )
    out: dict[str, Any] = dict(result)
    out["path"] = path
    out["note"] = note
    out["message"] = note
    return out


@tool(
    name="check_deliverable",
    description=(
        "Check the deliverable you just wrote for internal consistency, "
        "before you hand it over. For a web deliverable (a page plus a "
        "stylesheet plus a script) it reports: the class names the page "
        "uses that no stylesheet rule targets, the stylesheet rules "
        "nothing uses, the selectors the script queries that do not "
        "exist in the page, and the files the page loads that are not "
        "part of the deliverable. Fix everything it reports and write "
        "the file again."
    ),
    parameters={"type": "object", "properties": {}},
)
async def _check_deliverable(args: dict[str, Any],
                             ctx: ToolContext) -> dict[str, Any]:
    """Does the deliverable hang together?

    v2.2.68. The worker could not know, before this tool existed, that
    the page used one class vocabulary and the stylesheet another. The
    live Tico Coffee landing page shipped exactly that, and the revision
    turn then burned 16 model iterations re-deriving the mismatch by
    hand. One call answers it.

    The answer is never a bare "fine": it says WHICH files were looked
    at, so a worker is never told "all clear" about a set the checker
    did not read.
    """
    from . import static_check
    sub_id = getattr(ctx, "current_subtask_id", None)
    if not sub_id:
        return {"error": ("no subtask is in scope. Call this while you "
                          "are working on a job.")}
    try:
        sub = ctx.tasks.get_subtask(sub_id)
    except Exception:  # noqa: BLE001
        sub = None
    if sub is None:
        return {"error": ("no subtask is in scope. Call this while you "
                          "are working on a job.")}
    parent_id = str(getattr(sub, "parent_id", "")
                    or getattr(ctx, "current_task_id", "") or "")
    spec = getattr(sub, "spec", None) or {}
    findings, _problems, judged_against_base = _deliverable_consistency(
        ctx, parent_id, spec)
    checked = sorted(_declared_set_files(ctx, parent_id, spec))
    if not findings:
        return {
            "checked": checked,
            "ok": True,
            "problems": [],
            "note": (
                "nothing to check: this deliverable is not a page with a "
                "stylesheet and a script" if checked else
                "the declared deliverable files are not on disk yet"
            ),
        }
    errors = static_check.errors_of(findings)
    warns = [f for f in findings if f.severity != "error"]
    if judged_against_base and not errors:
        note = (
            "the deliverable hangs together as far as THIS CHANGE is "
            "concerned: the problems it already had are not yours to fix, "
            "and this change did not add any."
        )
    elif judged_against_base:
        note = (
            "the problems below are the ones THIS CHANGE introduced. Fix "
            "them, write the file again, and only then hand it over. The "
            "problems the delivered version already had are not yours to "
            "fix -- this change is judged on what it changed."
        )
    else:
        note = (
            "the deliverable hangs together" if not errors else
            "the deliverable does NOT hang together. Fix every problem "
            "above, write the file again, and only then hand it over."
        )
    return {
        "checked": checked,
        "ok": not errors,
        "problems": [f.detail for f in errors],
        "warnings": [f.detail for f in warns],
        "note": note,
    }


BUILTIN_TOOLS: list[Tool] = [
    _send_message, _read_messages, _update_task,
    _create_subtask, _submit_plan,
    _ping_user, _write_file, _read_file, _run_python,
    # v2.2.318: the lockfile is the RESOLVER's output, so the resolver
    # writes it. A model cannot type 382 packages of transitive closure
    # with the registry's integrity hashes -- and it cannot fake them.
    _npm_lockfile,
    # v2.2.15: the QC's dedicated way to rule. The QC used to have to
    # read_file + send_message(kind="response"); on the live run it
    # read the same file three times and the turn was killed before it
    # could rule.
    _qc_verdict,
    # v2.2.68: the worker's way to KNOW that its own deliverable hangs
    # together. The live Tico Coffee landing page shipped three files
    # that disagreed about class names, and the revision turn burned 16
    # model iterations re-deriving the mismatch by hand. This one call
    # answers it in milliseconds.
    _check_deliverable,
]


def _banned_phrases_in_owned_files(
    ctx: Any,
    parent_id: str,
    sub: Any,
    spec: Any,
    checks: dict[str, Any],
    delivered: str = "",
) -> list[str]:
    """The banned words in the OTHER files this piece owns.

    v2.2.183. THE BANNED-PHRASE RULE APPLIES TO EVERY FILE THE PIECE
    OWNS.

    The deterministic checks run on ONE file: the one the worker handed
    over. A piece that OWNS more than one file therefore has only one
    of them judged, and a banned word in the other one reaches the
    customer with the job's own contract broken.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. The Copywriter's piece wrote README.md and handed over
    SHIP_HYGIENE.md. The QC judged SHIP_HYGIENE.md, the piece PASSED,
    and README.md -- the file the customer reads first -- shipped with
    the word "placeholder" in it, which the job's own deliverable_spec
    bans.

    Only the banned-phrase rule is widened. ``min_words`` and
    ``required_sections`` describe the DELIVERED document; running them
    against a sibling file would fail a piece for a file it did not
    write.
    """
    banned = (checks or {}).get("no_banned_phrases") or []
    if not banned:
        return []
    try:
        owned = piece_owned_files(ctx, parent_id, spec, sub)
    except Exception:  # noqa: BLE001
        log.exception("could not read the owned files of %s",
                      str(parent_id)[:8])
        return []
    if not owned:
        return []
    delivered_name = str(delivered or "").rsplit("/", 1)[-1].strip()
    failures: list[str] = []
    for name in sorted(owned):
        if name == delivered_name:
            continue
        path = _owned_file_on_disk(ctx, parent_id, name)
        if path is None:
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            continue
        try:
            problems = drafts.check_text(
                content, {"no_banned_phrases": list(banned)}, path=name)
        except Exception:  # noqa: BLE001
            log.exception("could not check the owned file %s", name)
            continue
        for problem in problems or []:
            failures.append("%s: %s" % (name, problem))
    return failures


def _owned_file_on_disk(ctx: Any, parent_id: str, name: str) -> Any:
    """The file of the JOB FOLDER with this name, if it is there."""
    try:
        folder = _job_folder(ctx, parent_id)
    except Exception:  # noqa: BLE001
        return None
    if folder is None:
        return None
    from pathlib import Path as _P
    try:
        candidate = _P(folder) / str(name)
    except Exception:  # noqa: BLE001
        return None
    try:
        if candidate.exists() and candidate.is_file():
            return candidate
    except Exception:  # noqa: BLE001
        return None
    return None


def _run_deterministic_checks(
    deliverable_path: str,
    checks: dict[str, Any],
    company_id: str | None = None,
    task_id: str | None = None,
    bus: Any = None,
) -> list[str]:
    """v3.7: run kernel-level checks on a deliverable file BEFORE
    the LLM QC sees it. Returns a list of failure messages (empty
    list = all checks passed).

    Supported checks:
    - file_exists: bool
    - min_words: int
    - max_words: int
    - csv_has_columns: list[str]
    - row_count_equals_input: bool (requires spec to have 'input_row_count')
    - no_banned_phrases: list[str]
    - required_sections: list[str] (markdown headers)

    v2.2.4: ``company_id`` / ``task_id`` let the check resolve the file
    exactly the way ``write_file`` wrote it. Previously it globbed
    ``companies/*/workspace/<path>`` while write_file had actually put
    the file at ``companies/<cid>/workspace/jobs/<task_id>/<path>`` — so
    every ``file_exists`` check auto-failed the subtask before the LLM
    QC ever saw the deliverable.

    v2.2.38: the function no longer returns early when the role card
    defines no checks of its own. There is an ALWAYS-ON rule (a
    deliverable may not be an unfilled template), and it has to run
    even for a role whose card asks for nothing. Returning early here
    is exactly how a press kit full of "[EMAIL]" reached the QC with
    every check green.
    """
    failures: list[str] = []
    from pathlib import Path
    # v2.2.48: the checks are a MAPPING. A card that lists them as
    # prose (a list of sentences) used to crash this function with
    # ``AttributeError: 'list' object has no attribute 'get'`` -- and
    # this function runs inside the hand-off to the QC, so the crash
    # stranded the job. The callers coerce now; this is the backstop,
    # because a crash here is never acceptable.
    if not isinstance(checks, dict):
        checks = {}
    # The worker's write_file writes to <company root>/workspace/{path},
    # and the company root is the ONE the resolver gives.
    file_found = None
    if company_id:
        file_found = _resolve_workspace_file(company_id, deliverable_path,
                                            task_id, bus=bus)
    if file_found is None:
        # Legacy fallback: try the raw path and the company's workspace.
        #
        # v2.2.77: it is scoped to THIS company. The old code globbed
        # "companies/*/workspace/<path>", so a path that named a bare
        # file ("index.html") could resolve to another company's
        # deliverable -- and the check would then judge a stranger's
        # artifact.
        from . import paths as job_paths
        candidates = [Path(deliverable_path)]
        if company_id:
            candidates.append(
                _workspace_root(str(company_id)) / str(deliverable_path))
        elif not candidates[0].exists():
            for cid_dir in job_paths.data_root().glob(
                    "companies/*/workspace/" + str(deliverable_path)):
                candidates.append(cid_dir)
        for p in candidates:
            if p.exists() and p.is_file():
                file_found = p
                break
    if checks.get("file_exists") and file_found is None:
        failures.append(f"file not found: {deliverable_path}")
        return failures
    if file_found is None:
        return failures
    # v2.2.92: an IMAGE deliverable is checked as an image.
    #
    # The text rules cannot see a picture: a PNG read as text is mojibake,
    # and a zero-byte PNG passes every text rule. A poster that is not a
    # poster has to fail HERE, before the reviewer is asked to look at it.
    suffix = ("." + str(deliverable_path).rsplit(".", 1)[-1].lower()) \
        if "." in str(deliverable_path) else ""
    if suffix in _VISION_SUFFIXES or suffix == ".svg":
        try:
            from . import imagecheck
            failures.extend(imagecheck.check_image(file_found))
        except Exception as e:  # noqa: BLE001
            failures.append(f"check error: {e}")
        return failures
    try:
        content = file_found.read_text(encoding="utf-8", errors="ignore")
    except Exception as e:
        failures.append(f"check error: {e}")
        return failures
    # v2.2.322. A FILE THAT STOPS IN THE MIDDLE OF A LINE IS NOT A
    # DELIVERABLE.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    # deployed v2.2.321 build, 2026-11-22. ``frontend/src/App.tsx`` was
    # written by a provider response that was cut off in the middle of an
    # expression, and the model QC PASSED those exact bytes -- the file on
    # disk and the passed piece's ``qc_file_hash`` are the same sha256.
    # The reviewer cannot compile a file, and nothing else in the kernel
    # reads a TypeScript file at all.
    #
    # So the check runs HERE, before the reviewer ever sees the file, and
    # it fails the piece: a file whose brackets do not balance does not
    # parse, and a file that does not parse is not a deliverable. The
    # reader is ``complete.file_incomplete_reason`` -- the same reader the
    # owed-file reader asks, so the two cannot disagree.
    try:
        from . import complete as _complete
        reason = _complete.file_incomplete_reason(file_found)
    except Exception as e:  # noqa: BLE001 -- a check must never crash
        log.exception("could not read the completeness of %s",
                      str(deliverable_path)[:60])
        reason = ""
        del e
    if reason:
        failures.append(reason)
    # v2.2.373. A FILE THAT CANNOT BE IMPORTED IS NOT A DELIVERABLE.
    #
    # The whole-file rule above asks whether the bytes are WHOLE. This asks
    # whether the file RUNS, and the two are different questions: the
    # round-3 package the customer has is whole, and its ``server/main.py``
    # raises ``AssertionError: Cannot use `Query` for path param
    # 'symbols'`` -- so the app the customer was sold never starts. The
    # round-3 QC PASSED that file.
    #
    # The check runs HERE, before the reviewer ever sees the file, and it
    # fails the piece: the reviewer reads bytes, and it cannot run them.
    # The reader is ``importable.the_file_cannot_be_imported`` -- the same
    # reader the delivery gate and the owed-file reader ask.
    try:
        from . import importable as _importable
        from . import paths as _job_paths
        root = _job_paths.job_dir(str(company_id or ""), str(task_id or ""))
        broken = _importable.the_file_cannot_be_imported(file_found, root)
    except Exception:  # noqa: BLE001 -- a check must never crash
        log.exception("could not read the importability of %s",
                      str(deliverable_path)[:60])
        broken = ""
    if broken:
        failures.append(broken)
    # v2.2.32: the text-level rules live in ``agentkernel.drafts`` so the
    # keep-the-best scorer and the QC path can never disagree about what
    # "good" means. One implementation, two callers.
    failures.extend(drafts.check_text(content, checks, path=deliverable_path))
    return failures


def _redirect_dependents_after_revision(
        ctx: Any, task_id: str,
        replacement_for: dict[str, str]) -> list[str]:
    """Point the dependents of a revised piece at the REVISION.

    v2.2.132. ``replacement_for`` maps the id of a superseded piece to
    the id of the piece that replaces it.

    Two things happen, and they are the two halves of one rule:

    1. **The edge is redirected.** A piece whose ``depends_on`` names
       the superseded piece now names the REPLACEMENT. Without this the
       dependent waits for a piece that can never pass again, and the
       job can never ship.

    2. **A stale dependent is invalidated.** A piece that had already
       PASSED -- it integrated the copy the QC rejected -- is reset to
       BLOCKED, so it waits for the new copy and runs again. Its old
       output was built on content that no longer exists; shipping it
       would ship something nobody reviewed.

    The invalidation is TRANSITIVE: if C depends on B and B depends on
    A, then a revision of A invalidates B and C.

    What it does NOT do:

    * It does not touch a piece that is already SUPERSEDED or FAILED.
      Those are dead branches; the kernel leaves them alone.
    * It does not re-dispatch anything. The piece goes to BLOCKED and
      the normal ``_release_dependents`` path releases it when the
      replacement passes. One path releases a dependent, not two.
    * It does not touch a DELIVERED job. A delivered job is final
      unless the CUSTOMER asks for a change, and that is an explicit
      versioned reopening through the changes contract, not a side
      effect of a plan.

    Returns the ids of the pieces that were reset.
    """
    from .task import SubtaskState as _SS
    try:
        siblings = ctx.tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        log.exception("could not read the pieces of %s", str(task_id)[:8])
        return []
    if not siblings:
        return []

    # A delivered job is final. The customer's change request is the
    # only thing that reopens it.
    try:
        parent = ctx.tasks.get(task_id)
        if parent is not None:
            from .task import TaskState
            st = getattr(parent, "state", None)
            if isinstance(st, str):
                st = TaskState(st)
            if st in TaskState.terminal():
                return []
    except Exception:  # noqa: BLE001
        log.exception("could not read the task %s", str(task_id)[:8])
        return []

    by_id = {s.id: s for s in siblings}

    # 1. FIND the stale pieces, from the ORIGINAL graph.
    #    This has to happen BEFORE the edges are redirected: after the
    #    redirect a dependent names the REPLACEMENT, so the superseded
    #    piece is no longer in its deps and the piece looks fresh when
    #    it is not.
    #
    #    Stale means: the piece (transitively) depends on a superseded
    #    piece. Whether it must be RESET is decided later, from its
    #    own state.
    superseded = set(replacement_for.keys())
    stale: set[str] = set()
    frontier = set(superseded)
    changed = True
    while changed:
        changed = False
        for s in siblings:
            if s.id in stale or s.id in frontier:
                continue
            if any(d in frontier for d in (s.depends_on or [])):
                stale.add(s.id)
                frontier.add(s.id)
                changed = True

    # 2. REDIRECT the edges.
    for s in siblings:
        deps = list(s.depends_on or [])
        if not deps:
            continue
        new_deps = [replacement_for.get(d, d) for d in deps]
        if new_deps != deps:
            s.depends_on = new_deps
            try:
                ctx.tasks.save_subtask(s)
            except Exception:  # noqa: BLE001
                log.exception("could not save the redirected deps of %s",
                              s.id[:8])
            log.info(
                "revision: piece %s now depends on the revision of %s",
                s.id[:8], ",".join(d[:8] for d in deps
                                   if d in replacement_for))

    # 3. INVALIDATE the stale pieces that already produced something on
    #    top of the content that has just been replaced.
    reset: list[str] = []
    for sid in sorted(stale):
        s = by_id.get(sid)
        if s is None:
            continue
        if s.state not in (_SS.PASSED, _SS.IN_QC):
            # BLOCKED pieces are already waiting; the redirect is enough.
            continue
        was = s.state.value
        # force=True: PASSED is terminal, and this is the ONE case where
        # the kernel deliberately reopens a passed piece -- because the
        # content it was built on has been replaced.
        moved = s.transition(_SS.BLOCKED, by="kernel", force=True,
                             note=("its input was revised; it must run "
                                   "again against the new version"))
        if not moved:
            continue
        s.updated_at = time.time()
        try:
            ctx.tasks.save_subtask(s)
        except Exception:  # noqa: BLE001
            log.exception("could not save the reset piece %s", s.id[:8])
        reset.append(s.id)
        log.info("revision: piece %s (%s) was PASSED on content that has "
                 "been revised; it is reset so it runs again",
                 s.id[:8], was)
    return reset


async def _release_dependents(passed_subtask, ctx) -> None:
    """When a subtask becomes PASSED, find every subtask whose
    `depends_on` referenced it, and if all of its deps are now passed,
    transition it to READY and dispatch the worker."""
    from .task import SubtaskState
    siblings = ctx.tasks.all_subtasks(parent_id=passed_subtask.parent_id)
    all_map = {s.id: s for s in siblings}
    for s in siblings:
        if s.state != SubtaskState.BLOCKED:
            continue
        if passed_subtask.id not in s.depends_on:
            continue
        if s.is_ready(all_map):
            s.transition(SubtaskState.READY, by="harness", note="deps passed")
            ctx.tasks.save_subtask(s)
            await _dispatch(s, ctx)


def _dispatched_spec(spec: Any) -> Any:
    """The spec as the WORKER sees it.

    v2.2.118. A revision's spec carries the ORIGINAL brief of the job
    under ``original_brief``: the kernel's own capture, so the second
    change request on a job reads the job's brief and not the first
    revision's assignment.

    The worker does not need that capture. The assignment's CONTEXT
    block already carries the original brief, labelled as context. So
    dispatching the capture as well would put the job's brief in front
    of the worker TWICE -- the very duplication this version removes.
    The capture stays in the STATE (the piece's spec), where the next
    change request reads it from; it does not travel with the work
    order.
    """
    if not isinstance(spec, dict):
        return spec
    try:
        from . import changes as change_contract
        key = change_contract.ORIGINAL_BRIEF_KEY
    except Exception:  # noqa: BLE001
        key = "original_brief"
    if key not in spec:
        return spec
    out = dict(spec)
    out.pop(key, None)
    return out


class _DispatchCtx:
    """The little the dispatcher needs: the store, the bus, the company.

    v2.2.171. The bus's own watchdog has to release a piece, and it has
    no ``ctx`` -- it IS the bus. This is the whole of what
    ``_dispatch`` reads, so a caller that has the three can dispatch.
    """

    def __init__(self, tasks: Any, bus: Any, company_id: str = "") -> None:
        self.tasks = tasks
        self.bus = bus
        self.company_id = company_id


async def _release_ready_dependents(ctx, task_id: str) -> list[str]:
    """Release every BLOCKED piece whose dependencies are all PASSED.

    v2.2.171. ``_release_dependents`` releases the dependents of ONE
    piece, and only when THAT piece becomes PASSED -- so it is called
    from the QC verdict and from the state change, and nowhere else.

    That is not enough. A piece whose dependencies were satisfied by
    something ELSE never got released, and it sat in ``blocked`` for
    ever. THE DEFECT, live, on the deployed v2.2.170 build (the Tico
    Coffee brew calculator, job ``42a21ee4``):

    * 12:18:18 the QC rejected the Designer's stylesheet;
    * 12:18:37 the COO revised it. The revision PASSED at 12:18:57 --
      but the Programmer still waited for the COPY, which had not passed
      yet, so it was not released then;
    * 12:20:09 the copy PASSED, and the Programmer's dependencies were
      all satisfied -- but the Programmer had been SUPERSEDED at
      12:18:37, in the same moment the plan was revised, so nothing was
      left to release;
    * and the Integrator, the last owner of ``index.html``, still waited
      for the Programmer. A SUPERSEDED piece is not PASSED and never
      will be, so the Integrator waited for a corpse, the job could
      neither ship nor fail, and the evaluation gave up on it at the
      2400 s timeout.

    So this is the general sweep: whatever made the dependencies
    satisfied -- a verdict, a revision, a repaired edge -- a piece whose
    dependencies are all PASSED now RUNS.

    It never releases a piece whose dependencies are not all PASSED, and
    it never releases the same piece twice: the piece leaves ``blocked``
    the first time, and ``blocked`` is where it has to be to be a
    candidate.
    """
    from .task import SubtaskState
    # v2.2.309. THE PIECES OF A JOB THAT IS GONE ARE NOT RELEASED.
    #
    # ``all_subtasks(parent_id=...)`` answers "the pieces whose parent
    # id IS this string" -- and a parent id that names no job (a
    # placeholder, a slug, a path) still has pieces. Releasing them
    # wakes workers for work that can never land, so the ONE reader
    # answers first: is this a job that is still open?
    try:
        parent_live = bool(ctx.tasks.parent_job_is_live(task_id))
    except Exception:  # noqa: BLE001
        parent_live = False
    if not parent_live:
        log.warning(
            "release: no piece of %s is released -- the job is not in the "
            "store, so its pieces are orphans", str(task_id)[:12])
        return []
    try:
        siblings = ctx.tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        log.exception("could not read the pieces of %s", str(task_id)[:8])
        return []
    all_map = {s.id: s for s in siblings}
    released: list[str] = []
    for s in siblings:
        if s.state != SubtaskState.BLOCKED:
            continue
        if not s.is_ready(all_map):
            continue
        s.transition(SubtaskState.READY, by="harness",
                     note="its dependencies are satisfied")
        try:
            ctx.tasks.save_subtask(s)
        except Exception:  # noqa: BLE001
            log.exception("could not save the released piece %s", s.id[:8])
            continue
        released.append(s.id)
        log.info("release: piece %s (%s) was released -- every dependency "
                 "is satisfied", s.id[:8], s.title)
        try:
            await _dispatch(s, ctx)
        except Exception:  # noqa: BLE001
            log.exception("could not dispatch the released piece %s", s.id[:8])
    return released


async def _dispatch(sub, ctx, from_role: str = "harness") -> None:
    """Send the worker a REQUEST to start its READY subtask.

    v2.2.192. ONE PUBLISHER, ONE ASSIGNMENT.

    Every dispatch of a worker goes through here, so the assignment a
    worker reads is the same one whether the piece was released by a
    dependency, created by a change request, or created by a plan.

    v2.2.309. A PIECE WHOSE JOB IS GONE IS NOT DISPATCHED.

    A piece is work FOR A JOB. If the job is not in the store -- never
    existed, or was pruned -- the piece is an orphan: nothing can
    review it, nothing can ship it, and waking a worker for it spends
    the customer's money on work that can never land.

    Live proof -- the customer's own company (b0882d0f5ac3), measured
    on the deployed v2.2.308 build: eleven pieces were still
    ``running`` or ``blocked`` with parent ids that were not job ids
    at all (``PENDING``, ``neuragreet-web-app``, a path). They had
    been alive for weeks.
    """
    from .task import SubtaskState
    from .message import Message, MessageKind
    # v2.2.309. The ONE reader of "is this piece still the work".
    try:
        parent_live = bool(ctx.tasks.parent_job_is_live(sub.parent_id))
    except Exception:  # noqa: BLE001
        parent_live = False
    if not parent_live:
        log.warning(
            "not dispatching piece %s: its job %s is not in the store, so "
            "the piece is an orphan and no worker will ever be told to "
            "do it", str(getattr(sub, "id", ""))[:8],
            str(getattr(sub, "parent_id", "") or "")[:12])
        try:
            ctx.bus.crutch_counters["orphan_piece_not_dispatched"] = (
                ctx.bus.crutch_counters.get(
                    "orphan_piece_not_dispatched", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        return
    body: dict[str, Any] = {
        # v2.2.13: ids first -- see the note in _submit_plan.
        "subtask_id": sub.id,
        "task_id": sub.parent_id,
        "title": sub.title,
        "spec": _dispatched_spec(sub.spec),
    }

    # v2.2.29: hand the worker the DRAFT IT IS REVISING.
    #
    # A revision subtask carries spec.revision_of and spec.qc_feedback.
    # The worker has to see the previous draft to revise it, but the
    # worker prompt says not to call read_file, and a worker that
    # ignores that loops on the read: the repeat guard ended the turn
    # with nothing written.
    #
    # Live symptom: the Designer received the Tico logo revision and
    # the log read "stuck detection: Designer called the same read
    # tool 3x in a row: read_file". The revision was never written and
    # the job could neither finish nor fail.
    #
    # So the kernel reads the previous draft and puts it in the
    # assignment. The worker never has to read anything.
    rev_of = ""
    spec = sub.spec if isinstance(sub.spec, dict) else {}
    rev_of = str(spec.get("revision_of") or "")
    if rev_of:
        try:
            old = ctx.tasks.get_subtask(rev_of)
        except Exception:  # noqa: BLE001
            old = None
        if old is not None:
            old_path = str(getattr(old, "deliverable_path", "") or "")
            # v2.2.110. For a CUSTOMER CHANGE the draft is the file the
            # change is ABOUT.
            #
            # The draft was the revised piece's ``deliverable_path`` --
            # the ENTRY file. But the assignment for a customer change
            # points at the file the customer NAMED, and says: "the
            # delivered text is in this message as ``previous_draft`` ...
            # Do NOT go looking for it ... do not run python to inspect
            # the workspace".
            #
            # Live proof: the Tico Coffee job (``fd52ea79``). The
            # customer asked for a change in ``styles.css``. The
            # assignment carried the content of ``index.html`` as the
            # draft -- so the stylesheet the worker had to change was
            # NOT in the message, and the worker went to the workspace
            # for it: thirty ``run_python`` calls, reading the same
            # stylesheet, and nothing written.
            #
            # So for a customer change the draft is the TARGET file. The
            # kernel promises content in the message, so it has to be
            # the content of the file the message names.
            # v2.2.193. THE DRAFT IS THE FILE THE PIECE WRITES.
            #
            # The draft is the content the worker is about to change, so
            # it is the content of the file the assignment tells it to
            # write.
            #
            # For a CUSTOMER CHANGE that is the file the customer NAMED
            # (v2.2.110): the piece's own path is the ENTRY file, and
            # the change is about another one. For everything else it is
            # the piece's OWN output path.
            #
            # The predecessor's deliverable_path was the fallback, and it
            # is the wrong file when the predecessor handed over
            # something else -- which is what the Copywriter's piece
            # did: it handed over SHIP_HYGIENE.md and was asked to
            # rewrite README.md, so the draft it was given was the wrong
            # file, and the worker went looking for the right one.
            #
            # Live proof -- the Neuragreet web-app job (13f6a6c9),
            # deployed 2026-10-27: the index.html revision was dispatched
            # with 3604 bytes of draft and the app.js revision with
            # 16981 -- and the README revision with NOTHING.
            _draft_path = ""
            _target = str(spec.get("target_file") or "").split("/")[-1]
            if not _target and str(spec.get("change_request") or ""):
                try:
                    from .changes import _named_target_file
                    _declared = ((spec.get("deliverable_spec") or {})
                                 .get("required_files") or [])
                    _target = _named_target_file(
                        str(spec.get("qc_feedback") or ""), _declared)
                except Exception:  # noqa: BLE001
                    _target = ""
            if _target and sub.parent_id:
                _draft_path = "jobs/%s/%s" % (sub.parent_id, _target)
                # v2.2.374: THE PATH OF THE FILE, not its name.
                #
                # A file in a SUBFOLDER is not at the root of the job
                # folder, so a draft path built from the name alone points
                # at a file that does not exist -- and the worker was
                # handed no current content to change. The path is
                # resolved by the ONE reader, against the declared set.
                try:
                    from .changes import the_target_path
                    _target_rel = the_target_path(spec, str(sub.parent_id))
                    if _target_rel:
                        _draft_path = "jobs/%s/%s" % (sub.parent_id,
                                                      _target_rel)
                except Exception:  # noqa: BLE001
                    pass
            if not _draft_path:
                try:
                    _draft_path = str(piece_output_path(spec) or "")
                except Exception:  # noqa: BLE001
                    _draft_path = ""
            if not _draft_path:
                _draft_path = old_path
            if _draft_path:
                try:
                    p = _resolve_workspace_file(ctx.company_id, _draft_path,
                                                sub.parent_id,
                                                extra_job_ids=_scope_job_ids(ctx),
                                                bus=ctx.bus)
                except Exception:  # noqa: BLE001
                    p = None
                if p is not None and p.exists():
                    try:
                        body["previous_draft"] = p.read_text(
                            encoding="utf-8", errors="replace")[:24000]
                        body["previous_draft_path"] = _draft_path
                        body["qc_feedback"] = str(
                            getattr(old, "last_notes", "") or "")[:4000]
                    except Exception:  # noqa: BLE001
                        pass

    # v2.2.31: tell the worker which sections its ROLE CARD requires.
    #
    # The kernel's deterministic QC check rejects a deliverable that is
    # missing a required section ("dimensions", "typography", "on-asset
    # text" for the Designer). But nothing in the assignment said so:
    # the brief came from the user, the plan came from the COO, and the
    # worker's role card was the only place the sections were listed --
    # and the role card is not in the assignment.
    #
    # Live symptom: the Tico logo brief. The Designer wrote a good,
    # substantial asset spec, the deterministic check failed it on three
    # missing headings, and the job went round the revision loop
    # forever: the worker could not satisfy a check it was never told
    # about.
    #
    # A check the worker cannot know about is a check that can never
    # pass. The kernel now puts the required sections in the
    # assignment.
    try:
        from .role_cards import get_card, card_checks
        card = get_card(sub.assigned_to) or {}
        # v2.2.48: coerced, for the same reason as the QC path -- a
        # card that lists its checks as prose used to crash here too.
        checks = card_checks(card)
        # v2.2.50: inject the sections that will actually be CHECKED.
        # Injecting the card's list while checking the brief's list
        # tells the worker two different contracts, and the one it is
        # measured against is the one it was never told.
        wanted = brief_contract.effective_sections(
            [str(x) for x in (checks.get("required_sections") or [])],
            _brief_sections_for(sub, ctx),
        )
        if wanted:
            spec_copy = dict(body.get("spec") or {})
            line = ("Required sections (use these exact markdown headings): "
                    + ", ".join(wanted))
            existing = str(spec_copy.get("requirements") or "")
            if line not in existing:
                spec_copy["requirements"] = (existing + "\n\n" + line).strip()
            body["spec"] = spec_copy
            body["required_sections"] = wanted
    except Exception:  # noqa: BLE001
        pass

    await ctx.bus.publish(Message.new(
        from_role=from_role,
        to_role=sub.assigned_to,
        kind=MessageKind.REQUEST,
        body=body,
        task_id=sub.parent_id,
        company_id=ctx.company_id,
    ))
    sub.transition(SubtaskState.RUNNING, by="harness", note="dispatched after deps")
    ctx.tasks.save_subtask(sub)
    # v2.2.11: a worker picking up a subtask is the in-progress phase.
    task_flow.on_worker_dispatch(ctx.tasks, sub.parent_id, by="harness")


def _qc_feedback_map(pieces: list[Any]) -> dict[str, str]:
    """The QC notes a worker is HANDED, per piece -- and only the ones
    that name a defect.

    v2.2.316. THE NOTES HANDED OVER MUST NAME A DEFECT.

    v2.2.312 refused a hollow FAIL when it was RECORDED. That was the
    right place and it was not the whole truth: the notes the COO and
    the CEO were given came from the piece's ``last_notes``, which is
    the kernel's own sentence wrapped around the reviewer's notes -- and
    the reviewer's notes inside it could be a verdict that had already
    been refused, or that named the REVIEWER's own trouble.

    So the hollow verdict came BACK, wrapped, and the COO was told::

        spec.qc_feedback=<QC notes verbatim>

    with "verbatim" meaning "the kernel's sentence plus a placeholder".
    The plan carried it, the brief said "the notes below say why", and
    the notes below were "placeholder - not a real review".

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the deployed v2.2.315 build, 2026-11-22. Three of the seven failed
    pieces were handed feedback that named no defect at all::

        placeholder - not a real review
        Not a deliverable review -- placeholder pending file write.
        Not yet written -- I have not received the brief for job 44c4247c-...

    The worker rewrote the file, the kernel saw the same bytes, refused
    the hand-off ("the worker wrote nothing this turn"), and the piece
    failed. Three failures for one file, and no reviewer had ever ruled
    on it.

    So the notes that go out are the REVIEWER's own notes, and they are
    the notes that name a defect. When there are none, the answer is
    "" -- the honest one, and the one that makes the revision brief say
    the file is OWED rather than invent a rejection.
    """
    out: dict[str, str] = {}
    for piece in pieces or []:
        pid = str(getattr(piece, "id", "") or "")
        notes = actionable_notes(reviewer_notes_only(
            str(getattr(piece, "last_notes", "") or "")))
        out[pid] = notes[:4000]
    return out


async def _emit_qc_failed(task_id: str, ctx) -> None:
    """Push a `qc_fail` wake-up event onto the CEO's queue.

    v2.2.20. The CEO's prompt says it acts on ``event="qc_fail"``: it
    looks at the subtask table, and for every failed subtask it sends
    the COO ONE request carrying ``failed_subtask_ids`` and
    ``qc_feedback``.

    The kernel never emitted that event. A QC verdict travelled to the
    CEO as a plain RESPONSE, so the CEO had to notice on its own that
    a subtask had failed and that a revision was owed. Live symptom:
    task ``87ac5397`` (reconcile_wallet docs) sat in ``qc_review``
    with a failed subtask and no revision was ever planned -- the job
    could neither finish nor fail.

    The kernel now emits exactly the event the CEO's prompt describes,
    with the facts attached, so the CEO does not have to infer them.
    """
    from .message import Message, MessageKind
    from .task import SubtaskState

    subs = ctx.tasks.all_subtasks(parent_id=task_id)
    failed = [
        s for s in subs
        if s.state == SubtaskState.FAILED and s.last_verdict == "fail"
    ]
    if not failed:
        return

    # v2.2.314. A JOB THAT IS STILL WORKING IS NOT ASKED TO RE-PLAN.
    #
    # v2.2.313 gated ONE of the two paths that ask the COO for a new
    # plan: the delivery gate. This is the other one, and it was still
    # open. When a piece fails the QC, this function does TWO things:
    # it wakes the CEO (whose prompt tells it to ask the COO to re-plan)
    # and it tells the COO DIRECTLY. Both happened while the rest of the
    # job was still working -- and a plan replaces the pieces it names,
    # so every ask was a fresh round of work thrown away.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured
    # on the deployed v2.2.313 build, 2026-11-22: the job reached 377
    # superseded pieces and stopped moving. The pieces it superseded
    # were the REVISIONS of the failed piece: each failed piece asked
    # for a new plan, each new plan superseded the revision that was
    # already working on that file, and the file was never finished.
    #
    # So the ask waits for the job to be QUIET -- the same rule, the
    # same reason, the same place: a job with one failed piece and
    # twenty pieces in flight is not a job that needs a new plan, it is
    # a job that needs its workers to finish.
    #
    # The ask is NOT lost: the delivery gate (bus.
    # ``_request_a_replan_for_failed_pieces``) asks for the re-plan when
    # the job is quiet, counts the asks, and ends the job with the truth
    # if nobody re-plans (v2.2.290). One rule, one place.
    def _state_of(piece: Any) -> str:
        return str(getattr(getattr(piece, "state", None), "value",
                           getattr(piece, "state", "")) or "")

    # v2.2.350. A PIECE THAT OWNS A FOLDER IS NOT WORKING. It is a
    # check no worker can do: it can never be handed over, so waiting
    # for it means the re-plan is never asked for and the job hangs.
    working = [
        s for s in subs
        if _state_of(s) in ("running", "in_qc")
        and not piece_owns_a_folder(
            s.spec if isinstance(getattr(s, "spec", None), dict) else {},
            str(getattr(s, "deliverable_path", "") or ""),
            str(getattr(ctx, "company_id", "") or ""), str(task_id or ""))]
    if working:
        try:
            ctx.bus.crutch_counters["qc_fail_deferred_until_quiet"] = (
                ctx.bus.crutch_counters.get("qc_fail_deferred_until_quiet", 0)
                + 1)
        except Exception:  # noqa: BLE001
            pass
        log.info(
            "qc_fail for task %s is DEFERRED: %d piece(s) are still "
            "working; the re-plan ask waits for them",
            str(task_id)[:8], len(working))
        return

    payload_subs = [{
        "subtask_id": s.id,
        "assigned_to": s.assigned_to,
        "status": s.state.value,
        "final": s.final,
        "depends_on": s.depends_on,
        "revision_count": s.revision_count,
        "last_verdict": s.last_verdict,
        "last_notes": s.last_notes,
        "deliverable_path": s.deliverable_path,
    } for s in subs]

    # v2.2.316. THE NOTES THAT GO OUT NAME A DEFECT, OR THEY ARE "".
    qc_feedback = _qc_feedback_map(failed)

    event = {
        "event": "qc_fail",
        "task_id": task_id,
        "task_status": "",
        "failed_subtask_ids": [s.id for s in failed],
        "qc_feedback": qc_feedback,
        "subtasks": payload_subs,
    }
    try:
        ctx.bus.get_wakeup_queue("CEO").put_nowait(event)
        log.info("emitted qc_fail for task %s (%d failed subtask(s))",
                 task_id[:8], len(failed))
    except Exception:  # noqa: BLE001
        log.exception("could not emit the qc_fail event for %s", task_id[:8])

    # Tell the COO directly as well. The CEO is the one that decides,
    # but a decision that depends on the CEO model noticing a generic
    # reply is exactly the kind of dependency that strands a job. The
    # COO gets the revision request the CEO would send: the failed
    # subtask ids and the QC notes verbatim.
    try:
        task = ctx.tasks.get(task_id)
        spec = task.spec if isinstance(task.spec, dict) else {}
        body = {
            "text": ("Revision needed. QC rejected the deliverable below. "
                     "Call submit_plan ONCE with a replacement subtask per "
                     "failed subtask: same role, same output_path, "
                     "spec.revision_of=<old subtask_id>, "
                     "spec.qc_feedback=<QC notes verbatim>."),
            "task_id": task_id,
            "title": getattr(task, "title", ""),
            "failed_subtask_ids": [s.id for s in failed],
            "qc_feedback": qc_feedback,
            "brief": brief_contract.brief_text(spec),
            "shared_brief": spec.get("shared_brief", ""),
            "limits": spec.get("limits", {}),
            "is_revision": True,
        }
        # v2.2.159: NAME THE FILE, and hand over the replacement
        # payload. The request says "same output_path" and never says
        # WHICH path -- the live Tico Coffee job (db281b55) showed what
        # that costs when the agent has to work it out. The kernel knows
        # it: it is the failed piece's own file.
        replacements = failed_piece_replacements(
            ctx.tasks, task_id, hash_reader=_ctx_hash_reader(ctx),
            company_id=str(getattr(ctx, "company_id", "") or ""))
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
        await_publish = getattr(ctx.bus, "publish", None)
        if await_publish is not None:
            await await_publish(Message.new(
                from_role="QC",
                to_role="COO",
                kind=MessageKind.REQUEST,
                body=body,
                task_id=task_id,
                company_id=ctx.company_id,
            ))
    except Exception:  # noqa: BLE001
        log.exception("could not send the revision request to the COO for %s",
                      task_id[:8])


def _emit_all_final_passed(task_id: str, ctx) -> None:
    """Push an `all_final_passed` wake-up event onto the CEO's queue
    along with the full subtask table. Idempotent.
    """
    from .task import SubtaskState
    # v2.2.34: the event fires ONCE per set of passed finals.
    #
    # With a QC pool, two QC instances can pass the last two finals at
    # the same time. Both save their subtask, both await
    # _release_dependents, and both then see "every final has passed" --
    # and both would wake the CEO for the same task. That is a double
    # hand-off, a double auto-deliver schedule, and a CEO that thinks
    # the job is twice as far along as it is.
    #
    # The key is the SET of passed final subtask ids, so a genuine
    # re-emit still works: after a revision the old subtask is
    # superseded (and therefore excluded) and the new one joins the set.
    #
    # The check and the record are both synchronous, so on a single event
    # loop they cannot interleave with another instance's check.
    finals = sorted(
        s.id for s in ctx.tasks.all_subtasks(parent_id=task_id)
        if s.final and s.state != SubtaskState.SUPERSEDED
    )
    if not finals:
        return
    if ctx.bus.all_final_passed_already_emitted(task_id, finals):
        ctx.bus.crutch_counters["all_final_passed_duplicate_blocked"] = (
            ctx.bus.crutch_counters.get("all_final_passed_duplicate_blocked", 0) + 1
        )
        log.info(
            "all_final_passed for %s was already announced; not waking the "
            "CEO twice", task_id[:8],
        )
        return
    ctx.bus.mark_all_final_passed_emitted(task_id, finals)
    # v2.2.11: every final passed QC -> the task is in CEO review.
    task_flow.on_all_finals_passed(ctx.tasks, task_id, by="kernel")
    subs = [s.to_dict() for s in ctx.tasks.all_subtasks(parent_id=task_id)]
    # Compact each subtask dict for the wake-up payload
    payload_subs = []
    for s in ctx.tasks.all_subtasks(parent_id=task_id):
        payload_subs.append({
            "subtask_id": s.id,
            "assigned_to": s.assigned_to,
            "status": s.state.value,
            "final": s.final,
            "depends_on": s.depends_on,
            "revision_count": s.revision_count,
            "last_verdict": s.last_verdict,
            "last_notes": s.last_notes,
            "deliverable_path": s.deliverable_path,
        })
    event = {
        "event": "all_final_passed",
        "task_id": task_id,
        "task_status": "",
        "subtasks": payload_subs,
    }
    try:
        ctx.bus.get_wakeup_queue("CEO").put_nowait(event)
    except Exception:
        pass
    # v3.8.1: schedule a 30s watchdog. If the CEO doesn't update
    # the task to DELIVERED by then, auto-deliver (kernel crutch).
    _schedule_auto_deliver(task_id, ctx)


def _schedule_auto_deliver(task_id: str, ctx) -> None:
    """If the CEO doesn't mark the task delivered within 30s of
    all_final_passed, auto-deliver it. This is a kernel crutch
    for slow CEOs (the model is sometimes too slow to call
    update_task(delivered) before the job timeout). Counter:
    auto_delivered_slow_ceo.
    """
    import asyncio
    from .task import TaskState

    async def _watch():
        try:
            await asyncio.sleep(30)
        except Exception:
            return
        t = ctx.tasks.get(task_id)
        if t is None:
            return
        if t.state == TaskState.DELIVERED:
            return
        # All finals must STILL be passed
        if not ctx.tasks.all_finals_passed(task_id):
            return
        ctx.bus.crutch_counters["auto_delivered_slow_ceo"] += 1
        log.warning(
            "auto-deliver: task %s not delivered by CEO 30s after "
            "all_final_passed; auto-delivering (kernel crutch).",
            task_id[:8],
        )
        t.transition(TaskState.DELIVERED, by="kernel",
                     note="auto-delivered by kernel: CEO too slow")
        ctx.tasks.save(t)
        # v2.2.71: the package describes the files as they are NOW.
        try:
            refresh_task_package(ctx, task_id)
        except Exception:  # noqa: BLE001
            log.exception("could not refresh the package for %s", task_id[:8])
        # Wake the CEO with a status event so it can react if still around
        try:
            ctx.bus.get_wakeup_queue("CEO").put_nowait({
                "event": "task_auto_delivered",
                "task_id": task_id,
            })
        except Exception:
            pass

    # Fire and forget. Try to schedule on the running event loop.
    # If we're not in an async context (e.g. called from a sync
    # function), the watch is silently dropped — the busy-loop poll
    # in run_one_company will still catch the task as not-delivered
    # at the job timeout, so this is safe.
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        try:
            loop = asyncio.get_event_loop_policy().get_event_loop()
            if loop.is_closed():
                return
        except Exception:
            return
    try:
        loop.create_task(_watch())
    except Exception:
        pass


def capability_tools_for(role: str, capabilities: dict[str, list[str]]) -> list[Tool]:
    """Build the capability tool list for an agent based on what the
    company has access to.

    `capabilities` is a dict like:
        {"reasoning": ["gpt-4o", "claude-opus-4-8"],
         "image": ["gpt-image-2-5-sunburst"]}

    For each capability this agent uses, register the corresponding
    tool bound to the first available model (agents can override
    via `model` argument).
    """
    out: list[Tool] = []

    if "reasoning" in capabilities and capabilities["reasoning"]:
        out.extend(_text_tools(capabilities["reasoning"]))
    if "image" in capabilities and capabilities["image"]:
        out.extend(_image_tools(capabilities["image"]))
    if "video" in capabilities and capabilities["video"]:
        out.extend(_video_tools(capabilities["video"]))
    if "tts" in capabilities and capabilities["tts"]:
        out.extend(_tts_tools(capabilities["tts"]))
    return out


def _text_tools(models: list[str]) -> list[Tool]:
    @tool(
        name="text_generate",
        description="Generate text using one of the configured text models.",
        parameters={
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "model": {"type": "string"},
                "max_tokens": {"type": "integer", "default": 2048},
            },
            "required": ["prompt"],
        },
    )
    async def _text_gen(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        model = args.get("model") or models[0]
        r = await ctx.model_client.call(
            model=model,
            messages=[{"role": "user", "content": args["prompt"]}],
            max_tokens=int(args.get("max_tokens", 2048)),
        )
        ctx.meter.record(ctx.role, model, r.usage, cost_credits=_credits(r.usage))
        return {"text": r.text, "model": model, "tokens": r.usage.total}

    return [_text_gen]


def _is_a_render_name(name: str) -> bool:
    """Does this name CLAIM to be a render?

    v2.2.296. The extension is a claim about the contents, and this is
    the one place that asks the question -- ``imagecheck.EXTENSION_FORMATS``
    is the reader that knows what an image file is.

    A render is saved under a name that claims a render. A render saved
    under a name that does NOT claim one is a picture wearing the name of
    a code file, and that is the shape of the live failure on the
    customer's LumiGreet job: the job's ENTRY was ``compose.yaml`` and
    the render was written there, so the job's front door became a
    96,114-byte JPEG.
    """
    from . import imagecheck
    try:
        suffix = Path(str(name or "").strip()).suffix.lower()
    except Exception:  # noqa: BLE001
        return False
    return suffix in imagecheck.EXTENSION_FORMATS


def _declared_render_name(ctx: Any) -> tuple[str, str]:
    """The file name the job's contract gives this deliverable, and the
    name it REFUSED.

    v2.2.296. Two answers, from ONE reader of the contract:

      * the first is the name a render may be saved under -- empty when
        the contract's name does not claim to be a render, and the caller
        keeps its own ``image-0.png`` name;
      * the second is the name that was refused, so the model is told
        WHY its render did not land in the file the job declared. A
        model that is not told will look for its render in the declared
        file and find it missing, and it will ask the kernel to write a
        file that is already there.

    v2.2.124. A render saved as ``image-0.png`` fails a job that asked
    for ``poster.png``: the contract check looks for the DECLARED file,
    and the Designer's tools carry no ``run_python``, so it cannot copy
    or rename a binary it did not write. So the render is saved under the
    name the contract declares.

    ONE reader of the contract: ``brief.contract_for``. This does not
    parse a brief or a spec a second time -- it asks the same reader
    the missing-file check asks, and takes the same fallback.

    v2.2.296. THE DECLARED NAME MUST CLAIM A RENDER.

    v2.2.124 gave the render the contract's name, and the contract's
    name is the job's ENTRY -- the front door of the deliverable. For a
    job that asks for one picture (``poster.png``) that is exactly
    right. For a job that asks for a WEB APP whose entry is
    ``compose.yaml`` it is a catastrophe: the image tool overwrites the
    job's entry point with a picture.

    Live proof -- the customer's LumiGreet job (8d350c8a), measured on
    the deployed build: ``compose.yaml`` is 96,114 bytes of JPEG with
    the image provider's own AIGC metadata in it, and it has been that
    way since the job's FIRST shipped version. Every existence check
    passed: the file was there, and it was not empty. The QC read the
    entry, found a picture, and told the owner the job could not be
    authored.

    So the name the render wears must claim to be a render. A name that
    does not is not a render destination, and the caller keeps its own
    ``image-0.png`` name.
    """
    try:
        from . import brief as brief_contract
        sub = None
        tasks = getattr(ctx, "tasks", None)
        if tasks is not None:
            sub = tasks.get_subtask(
                getattr(ctx, "current_subtask_id", "") or "")
        spec = getattr(sub, "spec", None) if sub is not None else None
        if not isinstance(spec, dict):
            spec = {}
        parent_id = str(getattr(sub, "parent_id", "")
                        or getattr(ctx, "current_task_id", "") or "")
        own = brief_contract.contract_for(spec)
        effective = _effective_set_spec(ctx, parent_id, spec)
        contract = brief_contract.contract_for(effective)
    except Exception:  # noqa: BLE001
        log.exception("could not read the declared deliverable name")
        return "", ""
    if not isinstance(contract, dict):
        contract = {}
    entry = str((own or {}).get("entry") or contract.get("entry") or "").strip()
    if entry:
        # v2.2.296: only a name that claims a render may hold a render.
        return (entry, "") if _is_a_render_name(entry) else ("", entry)
    # No entry named: a deliverable set of exactly ONE declared file IS
    # that file. A job that asks for "poster.png" and nothing else wants
    # the render under that name; a job that asks for two files has no
    # single answer, so it keeps the old name.
    required = contract.get("required_files") or []
    if isinstance(required, (list, tuple)) and len(required) == 1:
        only = str(required[0] or "").strip()
        # v2.2.296: same rule -- one declared file is only a render
        # destination when it claims to be one.
        return (only, "") if _is_a_render_name(only) else ("", only)
    return "", ""


def _render_dest(folder: Path, name: str) -> Path | None:
    """The file a declared name names, inside the job folder -- or None.

    v2.2.124. The declared name is the job's, not the tool's, so it may
    not be allowed to walk out of the job folder: a name that escapes is
    refused and the caller keeps the old name. Nothing is written
    outside the job the customer asked for.
    """
    rel = str(name or "").replace("\\", "/").strip()
    if not rel or rel.startswith("/"):
        return None
    head = rel.split("/")[0]
    if ":" in head:
        return None
    try:
        root = folder.resolve()
        target = (folder / rel).resolve()
    except OSError:
        return None
    if target != root and root not in target.parents:
        return None
    return folder / rel


def _conform_render(dest: Path) -> tuple[str, str]:
    """Make a saved render agree with the name it was saved under.

    v2.2.125. The extension is a CLAIM about the contents and the bytes
    are the truth. The image provider returns JPEG -- measured on the
    live deployment: 92,202 bytes of ``\\xff\\xd8\\xff\\xe0 ... JFIF`` --
    and the kernel saved those bytes under the name the job DECLARED,
    so a job that asked for ``marigold-hero.png`` got a JPEG wearing a
    PNG's name. The kernel's own reviewer caught it:

        marigold-hero.png -- the file is named .png but its bytes are a
        JPEG image: the extension and the content disagree

    A product that ships a file its own reviewer refuses is not
    finished. So the render is made to agree with its name:

      * when the bytes can be re-encoded, they are -- a JPEG becomes a
        real PNG, which is what the customer asked for;
      * when they cannot (no image library on this runtime), the file
        is renamed after the format it really is, so it never lies.

    Returns ``(path, note)``. The note is empty when the file already
    agreed with its name.
    """
    from . import imagecheck
    try:
        info = imagecheck.read_image(dest)
    except Exception:  # noqa: BLE001
        info = None
    if info is None or not info.fmt:
        return str(dest), ""
    expected = imagecheck.EXTENSION_FORMATS.get(dest.suffix.lower(), "")
    if not expected:
        # v2.2.296. THE NAME DOES NOT CLAIM A RENDER AND THE BYTES ARE ONE.
        #
        # v2.2.125 fixed this shape in the other direction: a file named
        # ``.png`` that held JPEG bytes was re-encoded to match its name.
        # The reverse -- a file named ``.yaml`` that holds a JPEG -- was
        # not covered at all, because ``EXTENSION_FORMATS`` has no entry
        # for ``.yaml`` and the old code read that as "nothing to do".
        #
        # So the picture kept the code file's name, every existence check
        # passed, and the job's entry point became a picture. Live proof:
        # the customer's ``compose.yaml`` is a 96,114-byte JPEG.
        #
        # The file is renamed after the truth, and the declared file it
        # was wearing is then MISSING -- which is the truth, and the
        # customer is told.
        truth = {"png": ".png", "jpeg": ".jpg", "gif": ".gif", "webp": ".webp"}
        suffix = truth.get(info.fmt)
        if suffix:
            renamed = dest.with_name(dest.stem + suffix)
            try:
                dest.replace(renamed)
                return str(renamed), (
                    f"the bytes are a {info.fmt.upper()} image and the name "
                    f"{dest.name!r} does not claim to be one; the render was "
                    f"saved as {renamed.name} so the file matches its "
                    f"contents, and {dest.name!r} still has to be written")
            except OSError:
                pass
        return str(dest), ""
    if info.fmt == expected:
        return str(dest), ""

    # The file lies. Try to make it true first.
    try:
        from PIL import Image  # type: ignore
    except Exception:  # noqa: BLE001
        Image = None  # type: ignore
    if Image is not None:
        tmp = None
        try:
            import tempfile
            mode = "RGB"
            with Image.open(dest) as im:
                if "A" in im.mode or im.mode == "P":
                    mode = "RGBA"
                fmt = {"png": "PNG", "jpeg": "JPEG", "gif": "GIF",
                       "webp": "WEBP"}.get(expected, "PNG")
                handle = tempfile.NamedTemporaryFile(
                    dir=str(dest.parent), prefix=".", suffix=dest.suffix,
                    delete=False)
                tmp = Path(handle.name)
                handle.close()
                im.convert(mode).save(tmp, fmt)
            tmp.replace(dest)
            return str(dest), (
                f"the provider returned {info.fmt.upper()} and the job declared "
                f"{dest.suffix.lstrip('.').upper()}; the render was re-encoded as "
                f"{expected.upper()} so the file matches its name")
        except Exception as exc:  # noqa: BLE001
            if tmp is not None:
                try:
                    tmp.unlink()
                except OSError:
                    pass
            log.warning("could not re-encode %s as %s: %s",
                        dest, expected, exc)

    # No image library here: the file is renamed after the truth, so it
    # never lies. The contract check will then say the declared file is
    # missing -- which is the truth, and the customer is told.
    truth = {"png": ".png", "jpeg": ".jpg", "gif": ".gif", "webp": ".webp"}
    suffix = truth.get(info.fmt)
    if suffix:
        renamed = dest.with_name(dest.stem + suffix)
        try:
            dest.replace(renamed)
            return str(renamed), (
                f"the provider returned {info.fmt.upper()} and this runtime cannot "
                f"re-encode it; the render was saved as {renamed.name} so the file "
                f"matches its contents")
        except OSError:
            pass
    return str(dest), ""


def _render_formats(paths: list[str]) -> dict[str, str]:
    """What each saved render actually IS, read from its bytes.

    v2.2.125. The model is told the format of the file it just wrote,
    so it can hand over a real PNG instead of guessing from the name.
    """
    from . import imagecheck
    out: dict[str, str] = {}
    for p in paths:
        name = Path(p).name
        try:
            info = imagecheck.read_image(p)
        except Exception:  # noqa: BLE001
            info = None
        out[name] = (info.fmt if info else "") or ""
    return out


def _image_tools(models: list[str]) -> list[Tool]:
    @tool(
        name="image_generate",
        description="Generate an image using one of the configured image models. Returns the saved file path so you can hand it to the user.",
        parameters={
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "model": {"type": "string"},
                "size": {"type": "string", "default": "1024x1024"},
                "n": {"type": "integer", "default": 1},
            },
            "required": ["prompt"],
        },
    )
    async def _image_gen(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        """Generate an image and save it to the agent's workspace.

        v2.1.6: real wire-up. Calls the configured image provider (minimax
        image-01 by default) via ModelClient.image_generate, downloads the
        result, and writes it to the workspace under a path derived from the
        current task. Returns the saved file path so the agent can pass it
        to QC and the user can open it from the dashboard.
        """
        from pathlib import Path
        prompt = args.get("prompt") or ""
        if not prompt:
            return {"error": "image_generate requires 'prompt'"}
        model = args.get("model") or models[0]
        size = args.get("size", "1024x1024")
        n = max(1, int(args.get("n", 1)))
        client = ctx.model_client
        # ModelClient is a Protocol; RealModelClient exposes image_generate.
        # Mock providers return a stub.
        if not hasattr(client, "image_generate"):
            return {"error": "model_client does not support image_generate", "model": model}
        result = await client.image_generate(model=model, prompt=prompt, size=size, n=n)
        if result.get("error"):
            return result
        # Save under jobs/<task_id>/image-<idx>.<ext>. Extension defaults
        # to .png for raster; minimax image-01 returns PNGs.
        base = _workspace_root(ctx.company_id)
        if ctx.current_task_id:
            dest_dir = base / "jobs" / ctx.current_task_id
        else:
            dest_dir = base
        dest_dir.mkdir(parents=True, exist_ok=True)
        saved_paths: list[str] = []
        # v2.2.124: the render is saved under the name the JOB declared,
        # so the contract check finds the file the customer asked for.
        # With no contract the old name stands.
        #
        # v2.2.296: ONLY a name that claims a render may hold a render.
        # The job's ENTRY is the front door of the deliverable, and a
        # web app's entry is code -- so a picture written there is a
        # picture wearing the job's front door's name. Live proof: the
        # customer's ``compose.yaml`` is a 96,114-byte JPEG.
        declared, refused_name = _declared_render_name(ctx)
        # n>1 case: API may return multiple URLs/data.
        # For now we accept single-url payloads; for b64_json with n>1 we
        # would need to parse a list. The minimax API returns one of:
        #   - data.url (single)
        #   - data.b64_json (single)
        # If n>1 and the provider supports it, the response shape is a list.

        def _dest(ext: str) -> Path:
            """Where this render goes: the declared name, or the old one."""
            if declared:
                named = _render_dest(dest_dir, declared)
                if named is not None:
                    if not named.suffix:
                        named = named.with_name(named.name + "." + ext)
                    named.parent.mkdir(parents=True, exist_ok=True)
                    return named
            return dest_dir / f"image-{len(saved_paths)}.{ext}"

        if result.get("url"):
            ext = "png"
            url = result["url"]
            if url.lower().endswith(".svg"):
                ext = "svg"
            elif url.lower().endswith(".jpg") or url.lower().endswith(".jpeg"):
                ext = "jpg"
            elif url.lower().endswith(".webp"):
                ext = "webp"
            dest = _dest(ext)
            dl = await client.download_to_file(url, str(dest))
            if dl.get("error"):
                return {"error": f"download failed: {dl['error']}", "url": url, "model": model}
            saved_paths.append(str(dest))
        elif result.get("b64_json"):
            import base64
            ext = "png"
            dest = _dest(ext)
            try:
                dest.write_bytes(base64.b64decode(result["b64_json"]))
                saved_paths.append(str(dest))
            except Exception as e:
                return {"error": f"b64 decode failed: {e}", "model": model}
        if not saved_paths:
            return {"error": "no image bytes returned", "url": result.get("url"),
                    "b64_json": result.get("b64_json"), "model": model}
        # v2.2.125: the render must AGREE with the name it was saved
        # under. The provider returns JPEG; the job declared a PNG; the
        # kernel saved one under the other's name and its own reviewer
        # refused the file. The bytes are made to match the name, and
        # the model is told what happened so it can stop guessing.
        notes: list[str] = []
        conformed: list[str] = []
        for raw_path in saved_paths:
            try:
                fixed, note = _conform_render(Path(raw_path))
            except Exception:  # noqa: BLE001
                fixed, note = raw_path, ""
            conformed.append(fixed)
            if note:
                notes.append(note)
        saved_paths = conformed
        # v2.2.296: the model must be told WHY its render did not land in
        # the file the job declared. A model that is not told looks for
        # its render in the declared file, finds it missing, and asks the
        # kernel to write a file that is already there -- which is how a
        # job spends its whole budget on a file nobody wanted.
        if refused_name:
            notes.append(
                "the render was NOT saved as %r: that name does not claim "
                "to be a picture, and a picture wearing that name would "
                "replace the file the job declared (%r). The render is "
                "under its own name; %r still has to be written as the "
                "file the job declared."
                % (refused_name, refused_name, refused_name))
        # Meter the call: image_generate uses model_call pricing; we
        # approximate via 1 image = 1 model call for accounting purposes.
        from .meter import Usage
        ctx.meter.record(ctx.role, model,
                         Usage(input_tokens=len(prompt), output_tokens=0),
                         cost_credits=_media_credits(MEDIA_CREDITS_PER_IMAGE))
        return {"paths": saved_paths, "model": model, "prompt": prompt[:200],
                "notes": notes, "formats": _render_formats(saved_paths)}

    return [_image_gen]


def _video_tools(models: list[str]) -> list[Tool]:
    @tool(
        name="video_generate",
        description=("Generate a video with one of the configured video models and "
                     "save it to the agent's workspace. Returns the saved file path "
                     "so you can hand it to the customer."),
        parameters={
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "model": {"type": "string"},
                "duration": {"type": "integer", "default": 6},
                "resolution": {"type": "string", "default": "768P"},
                "task_id": {"type": "string",
                            "description": "collect a video that is still rendering"},
            },
            "required": [],
        },
    )
    async def _video_gen(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        """Generate a video and save it to the agent's workspace.

        v2.2.60. The catalog has a video capability and the kernel could
        only generate images, so a company with a video model had a
        capability it could never use.

        The video API is asynchronous: the call creates a task, polls it
        until the render finishes, and downloads the result. A render
        that is still going when the tool call runs out of time returns
        the provider's ``task_id``; calling the tool again with that
        task_id collects it.

        The file lands in the job folder next to the rest of the
        deliverable, so the package the customer downloads contains it.
        """
        from pathlib import Path
        prompt = str(args.get("prompt") or "")
        task_id = str(args.get("task_id") or "")
        if not prompt and not task_id:
            return {"error": "video_generate requires 'prompt' (or a 'task_id' "
                            "to collect a video that is still rendering)"}
        model = str(args.get("model") or models[0])
        duration = max(1, int(args.get("duration") or 6))
        resolution = str(args.get("resolution") or "768P")
        client = ctx.model_client
        if not hasattr(client, "video_generate"):
            return {"error": "model_client does not support video_generate",
                    "model": model}
        timeout = float(os.environ.get("AGENT_VIDEO_TIMEOUT", "300") or 300)
        result = await client.video_generate(
            model=model, prompt=prompt, duration=duration,
            resolution=resolution, task_id=task_id, timeout=timeout)
        if result.get("error"):
            return {**result, "model": model}
        if not result.get("url"):
            # Still rendering. The task id is the handle: the worker can
            # call again with it. The instruction is built HERE, so it
            # always names the id -- whatever the provider said.
            handle = result.get("task_id") or task_id
            return {**result, "model": model,
                    "note": (f"the video is still rendering (task_id="
                             f"{handle!r}). Call video_generate("
                             f"task_id={handle!r}) again to collect it.")}
        base = _workspace_root(ctx.company_id)
        task_id_for_path = str(ctx.current_task_id or "untitled")
        dest_dir = base / "jobs" / task_id_for_path
        dest_dir.mkdir(parents=True, exist_ok=True)
        ext = ".mp4"
        name = str(result.get("filename") or "")
        if name.lower().endswith(".webm"):
            ext = ".webm"
        elif name.lower().endswith(".mov"):
            ext = ".mov"
        dest = dest_dir / f"video-0{ext}"
        dl = await client.download_to_file(result["url"], str(dest))
        if dl.get("error"):
            return {"error": f"download failed: {dl['error']}",
                    "url": result.get("url"), "model": model}
        # v2.2.60: the video is a DELIVERABLE, so it goes into the job
        # folder the package is built from -- not into a scratch folder
        # the customer never sees.
        from .meter import Usage
        ctx.meter.record(ctx.role, model,
                         Usage(input_tokens=len(prompt), output_tokens=0),
                         cost_credits=_media_credits(
                             MEDIA_CREDITS_PER_SECOND * duration))
        return {
            "paths": [str(dest)],
            "path": str(dest),
            "model": model,
            "task_id": result.get("task_id"),
            "width": result.get("width"),
            "height": result.get("height"),
            "bytes": dl.get("bytes"),
            "prompt": prompt[:200],
        }

    return [_video_gen]


def _tts_tools(models: list[str]) -> list[Tool]:
    @tool(
        name="tts_generate",
        description=("Synthesize speech with one of the configured TTS models and save "
                     "it to the agent's workspace. Returns the saved file path."),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "model": {"type": "string"},
                "voice": {"type": "string", "default": "English_Graceful_Lady"},
                "speed": {"type": "number", "default": 1.0},
            },
            "required": ["text"],
        },
    )
    async def _tts_gen(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        """Synthesize speech and save it to the agent's workspace.

        v2.2.60. This used to be a stub that returned
        ``{"status": "queued"}`` without making any sound -- so a model
        that called it believed it had produced a voice-over and handed
        the customer nothing. Now it really synthesizes.

        The file lands in the job folder next to the rest of the
        deliverable, so the package the customer downloads contains it.
        """
        from pathlib import Path
        text = str(args.get("text") or "")
        if not text.strip():
            return {"error": "tts_generate requires 'text'"}
        model = str(args.get("model") or models[0])
        client = ctx.model_client
        if not hasattr(client, "tts_generate"):
            return {"error": "model_client does not support tts_generate",
                    "model": model}
        result = await client.tts_generate(
            model=model, text=text,
            voice=str(args.get("voice") or "English_Graceful_Lady"),
            speed=float(args.get("speed") or 1.0),
        )
        if result.get("error"):
            return {**result, "model": model}
        audio = result.get("audio")
        if not audio:
            return {"error": "no audio bytes returned", "model": model}
        base = _workspace_root(ctx.company_id)
        dest_dir = base / "jobs" / str(ctx.current_task_id or "untitled")
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / "voiceover-0.mp3"
        dest.write_bytes(audio)
        from .meter import Usage
        ctx.meter.record(ctx.role, model,
                         Usage(input_tokens=len(text), output_tokens=0),
                         cost_credits=_media_credits(
                             MEDIA_CREDITS_PER_MILLION_CHARS * len(text) / 1_000_000))
        return {
            "path": str(dest),
            "paths": [str(dest)],
            "bytes": len(audio),
            "duration_ms": result.get("duration_ms"),
            "model": model,
            "text": text[:200],
        }

    return [_tts_gen]


def _credits(usage) -> float:
    """Very rough credit estimate; CFO uses a more precise calculation."""
    return round((usage.input_tokens * 0.000003 + usage.output_tokens * 0.000015), 6)


# v2.2.60: media is priced per second / per character / per image, not
# per token. The kernel is standalone -- it does not read the control
# plane's price table -- so these are the public list rates from the
# catalog, used the same rough way as `_credits`.
#
# They matter: `Meter.record` takes `cost_credits`, and the media tools
# were calling it WITHOUT that argument. So every image, video and
# voice-over crashed the tool at the very last step -- after the file
# was written. The file was on disk and the tool reported an error.
MEDIA_CREDITS_PER_SECOND = 0.50
MEDIA_CREDITS_PER_MILLION_CHARS = 100.0
MEDIA_CREDITS_PER_IMAGE = 0.05


def _media_credits(credits: float) -> float:
    return round(max(0.0, float(credits)), 6)


def to_openai_tool_schema(tool: Tool, compact: bool = False) -> dict[str, Any]:
    """Convert an internal Tool into an OpenAI-compatible tool schema
    so the model sees it as a callable function.

    v2.2.361. THE CONTRACT STAYS, THE TEACHING GOES.

    ``compact`` shortens the DESCRIPTIONS -- the tool's own and its
    parameters' -- and keeps the contract: the tool's name, its
    parameter names, their types, what is required and what is allowed.
    The model has to get the contract right to call the tool at all;
    the descriptions only teach it what the tool is for.

    Measured on the operator's own server (2026-11-30): the COO's five
    tools were 2,853 characters on the wire -- 964 tokens, which is 28%
    of a 4,096-token window -- and 1,103 of those characters were
    descriptions. The Programmer's seven tools were 3,931 characters and
    2,241 of them were descriptions.
    """
    if not compact:
        return {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
    params = dict(tool.parameters or {})
    props = params.get("properties")
    if isinstance(props, dict):
        kept_props: dict[str, Any] = {}
        for key, spec in props.items():
            if isinstance(spec, dict):
                kept_props[key] = {k: v for k, v in spec.items()
                                   if k != "description"}
            else:
                kept_props[key] = spec
        params["properties"] = kept_props
    params.pop("description", None)
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": _short_description(tool.description),
            "parameters": params,
        },
    }


def _short_description(description: str, limit: int = 60) -> str:
    """A description that says what the tool is, in one short line.

    v2.2.361. The teaching goes; a HINT of what the tool is stays, so
    the model can still tell two tools apart when the window is small.
    """
    text = " ".join(str(description or "").split())
    if not text:
        return ""
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].strip()
    return (cut or text[:limit]) + "..."


@tool(
    name="request_budget_extension",
    description=(
        "Ask the kernel for more token budget on this task because you are "
        "close to finishing it and just need one more iteration. Use this "
        "ONLY when you have already made real progress (e.g. part of the "
        "deliverable is written) and the budget guard is about to stop you. "
        "Do NOT use it to extend budget for early or noisy iterations."
    ),
    parameters={
        "type": "object",
        "properties": {
            "reason": {
                "type": "string",
                "description": "Why you need more budget. One sentence.",
            },
            "additional_tokens": {
                "type": "integer",
                "description": "How many extra tokens you need. Default 500000.",
                "default": 500000,
            },
        },
        "required": ["reason"],
        "additionalProperties": False,
    },
)
async def _request_budget_extension(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """Grant the calling role more token budget for the current task.

    Caps (all env-overridable):
      - EXT_LIMIT  extensions per role per task   (default 3)
      - EXT_MAX    tokens per extension            (default 2_000_000)
      - HARD_CAP   absolute ceiling on the total   (default 20_000_000)

    The grant is recorded per (role, task) so it does not leak into other
    work. The budget guard in agent.py reads the same ledger via
    budgets.effective_cap(), so an extension granted here takes effect on
    the very next iteration.
    """
    role = ctx.role
    task_id = getattr(ctx, "current_task_id", None) or ""
    if not task_id:
        return {"error": "request_budget_extension: no current_task_id on this turn"}

    counters = getattr(ctx.bus, "_budget_ext_counters", None)
    if counters is None:
        counters = {}
        ctx.bus._budget_ext_counters = counters
    key = (role, task_id)
    used = counters.get(key, 0)
    if used >= EXT_LIMIT:
        return {
            "error": (
                f"request_budget_extension: already used {used}/{EXT_LIMIT} "
                f"extensions on this task."
            ),
            "extensions_used": used,
            "extensions_max": EXT_LIMIT,
        }

    try:
        requested = int(args.get("additional_tokens") or 500000)
    except (TypeError, ValueError):
        requested = 500000
    if requested < 0:
        return {"error": "request_budget_extension: additional_tokens must be >= 0"}
    if requested > EXT_MAX:
        return {
            "error": (
                f"request_budget_extension: requested {requested} exceeds the "
                f"per-call maximum {EXT_MAX}."
            ),
            "requested": requested,
            "max_allowed": EXT_MAX,
        }

    new_extra = add_task_extra(ctx.bus, role, task_id, requested)
    counters[key] = used + 1
    new_cap = min(role_budget(role) + new_extra, HARD_CAP)

    cc = getattr(ctx.bus, "crutch_counters", None)
    if cc is not None:
        cc["budget_extensions"] = cc.get("budget_extensions", 0) + 1

    log.info(
        "v2.2.2 budget extension granted: role=%s task=%s +%d new_cap=%d (%d/%d)",
        role, task_id[:8], requested, new_cap, counters[key], EXT_LIMIT,
    )
    return {
        "granted": True,
        "additional_tokens": requested,
        "new_budget_cap": new_cap,
        "extensions_used": counters[key],
        "extensions_max": EXT_LIMIT,
        "note": (
            f"Budget extended by {requested} tokens; new cap {new_cap}. "
            f"You have {counters[key]}/{EXT_LIMIT} extensions left on this task. "
            "Finish the work and end your turn."
        ),
    }
