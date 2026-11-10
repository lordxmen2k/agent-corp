"""THE REVIEWER'S VERDICTS, AND WHAT HAS TO CHANGE.

WHY (the customer's words):

    "do rejections come with explanations so they can be fixed?"

The answer has to be a SCREEN, not a promise. When the crew's reviewer
rejects a file, the customer has to be able to see three things:

  * WHICH file was rejected;
  * WHAT the reviewer said -- the notes, in the reviewer's own words,
    so the customer can judge whether the reviewer was right;
  * that the work is still OPEN, so it can be fixed.

This module reads the job's own store and answers those three
questions. It judges nothing: the verdict and the notes were written by
the reviewer, and this only carries them to the customer.

THE NOTES COME FROM THE KERNEL'S ONE READER.

``agentkernel.paths.notes_for_piece`` is the same reader the kernel
uses when it tells a worker to redo a file. The customer is therefore
shown the notes the worker was given -- not a second, possibly
different, reading of the same chain.

v2.2.205. Live proof of why one reader matters: on the Neuragreet job
the notes were lost three revisions deep, so the worker was asked to
address feedback nobody could see and burned its turn looking for it.
Two readers would have let the same thing happen with the customer
reading notes the worker never got.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

#: What the customer is told about each piece, in their words and not
#: the kernel's. "failed" is a fact about a piece; "rejected" is what it
#: means for the file.
VERDICT_WORDS = {
    "passed": "passed",
    "failed": "rejected",
    "in_qc": "under review",
    "running": "being written",
    "superseded": "replaced",
    # v2.2.211. A piece that is BLOCKED is waiting for other work
    # before it starts. "unknown" is not a state of the world -- it is
    # the absence of an answer, and the customer learns nothing from it.
    "blocked": "waiting for other work",
    "queued": "waiting for other work",
    "pending": "waiting for other work",
    # v2.2.229. A DECLARED FILE THAT NO PIECE OWNS IS OWED. It is not a
    # verdict on the work -- nobody has done it. Saying so is the only
    # honest answer, and it is the answer the customer needs: a file
    # that is missing from the set, with nobody working on it.
    "owed": "owed",
}

#: The states that mean the file is NOT finished yet.
OPEN_STATES = ("failed", "in_qc", "running")


def _kernel_paths() -> Any:
    """The kernel's paths module -- the ONE reader of the notes.

    The control plane depends on the kernel (it is in the dependency
    list), so this is normally an import. The fallback is for a source
    checkout that has not been installed, and it is the same fallback
    ``app.v2132_rewind`` uses.
    """
    try:
        from agentkernel import paths
        return paths
    except Exception:  # noqa: BLE001
        import sys
        from pathlib import Path
        root = Path(__file__).resolve().parents[2] / "agentkernel"
        if root.exists() and str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from agentkernel import paths
        return paths


def _kernel_brief() -> Any:
    """The kernel's brief module -- the ONE reader of the contract.

    Same fallback as ``_kernel_paths``: an import in the image, and the
    path set up in a source checkout.
    """
    try:
        from agentkernel import brief
        return brief
    except Exception:  # noqa: BLE001
        import sys
        from pathlib import Path
        root = Path(__file__).resolve().parents[2] / "agentkernel"
        if root.exists() and str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from agentkernel import brief
        return brief


def _declared_files(legacy_id: str, task_id: str) -> list[str]:
    """The files the JOB declared -- the contract's own list.

    v2.2.229. The panel used to show only the files a piece owns, so a
    declared file that NO piece owned was invisible: the customer saw a
    set with a hole in it and no sign of what was missing.

    The names come from the kernel's ONE contract reader
    (``brief.contract_for``), so the panel and the crew cannot disagree
    about what the job owes.
    """
    try:
        from app.thread_activity import _resolve_legacy_file
        with open(_resolve_legacy_file(legacy_id, "tasks.json")) as fh:
            stored = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []
    tasks = stored.get("tasks") if isinstance(stored, dict) else stored
    if not isinstance(tasks, list):
        return []
    brief_contract = _kernel_brief()
    for t in (tasks or []):
        if str(t.get("id") or "") != str(task_id):
            continue
        try:
            contract = brief_contract.contract_for(t.get("spec") or {})
        except Exception:  # noqa: BLE001
            contract = {}
        names = contract.get("required_files") or []
        if isinstance(names, str):
            names = [names]
        return [str(n).strip() for n in names if str(n).strip()]
    return []


def _file_name(path: str) -> str:
    """The name of the file a piece writes."""
    text = str(path or "").replace("\\", "/").rstrip("/")
    return os.path.basename(text)


def _is_owned(declared: str, live_paths: list[str]) -> bool:
    """True when a live piece writes this declared file.

    v2.2.270. THE SAME FILE, WHATEVER PATH NAMES IT.

    A piece writes "jobs/<id>/frontend/public/manifest.webmanifest" and
    the contract names "frontend/public/manifest.webmanifest". They are
    the SAME file, and the panel compared the contract's path with the
    piece's NAME -- so they never matched, and every declared file that
    a piece was working on was ALSO on the panel as OWED:

        ".github/workflows/ci.yml owed -- the job declared this file
         and no piece of the job owns it any more, so nobody is
         working on it yet"

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the panel
    told the customer that 18 of the 30 files were owed and that nobody
    was working on them, while 28 pieces were working on exactly
    those files.

    The same rule the kernel uses for a root-absolute link (v2.2.260):
    a declared file is owned when a piece's path ENDS with it, or when
    the two carry the same NAME.
    """
    want = str(declared or "").replace("\\", "/").strip("/").lower()
    if not want:
        return False
    leaf = want.rsplit("/", 1)[-1]
    for path in live_paths:
        got = str(path or "").replace("\\", "/").strip("/").lower()
        if not got:
            continue
        if got == want or got.endswith("/" + want):
            return True
        if leaf and got.rsplit("/", 1)[-1] == leaf:
            return True
    return False


def _verdict_of(state: str) -> str:
    return VERDICT_WORDS.get(str(state or "").strip().lower(), "unknown")


def _live_pieces(pieces: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The piece that owns each file RIGHT NOW.

    A piece is replaced when another piece revises it -- the revision
    names the piece it replaces in ``spec.revision_of`` -- or when the
    kernel says so. What is left owns its file. This is the same
    ownership rule the kernel's rescue plan uses, so the panel and the
    crew cannot disagree about which file is whose.
    """
    # v2.2.266. One reader, and it never raises.
    #
    # A piece whose spec is a STRING -- which the model can write, and
    # did -- used to take the whole panel down with "'str' object has no
    # attribute 'get'", so the customer read:
    #
    #     The reviewer's verdicts could not be read. 500 Internal
    #     Server Error: 'str' object has no attribute 'get'
    #
    # Live proof -- the LumiGreet job (8d350c8a), 2026-10-29, with the
    # job working and 30 of 30 files on disk.
    _paths = _kernel_paths()
    replaced: set[str] = set()
    for piece in pieces:
        spec = _paths.piece_spec(piece)
        rev = str(spec.get("revision_of") or "")
        if rev:
            replaced.add(rev)
    live: dict[str, dict[str, Any]] = {}
    for piece in pieces:
        if str(piece.get("id") or "") in replaced:
            continue
        if str(piece.get("state") or "").strip().lower() == "superseded":
            continue
        name = _file_name(_paths.piece_spec(piece).get("output_path") or "")
        if not name:
            continue
        current = live.get(name)
        if current is None:
            live[name] = piece
            continue
        # Two live pieces for one file: the newer one owns it.
        if _recency(piece) >= _recency(current):
            live[name] = piece
    return live


def _recency(piece: dict[str, Any]) -> tuple[int, float]:
    """How late a piece happened, for deciding which of two owns a file."""
    try:
        revision = int(piece.get("revision_count") or 0)
    except (TypeError, ValueError):
        revision = 0
    try:
        updated = float(piece.get("updated_at") or piece.get("created_at") or 0)
    except (TypeError, ValueError):
        updated = 0.0
    return (revision, updated)


def thread_reviews(thread_id: str) -> dict[str, Any]:
    """The reviewer's verdicts on each file of this job, and the notes.

    Empty is an answer too: a job that has not been reviewed yet says
    so, rather than pretending there is nothing wrong.
    """
    from app.thread_activity import resolve_legacy_binding, _resolve_legacy_file

    legacy_id, task_id = resolve_legacy_binding(thread_id)
    if not legacy_id or not task_id:
        return {
            "thread_id": thread_id,
            "legacy_job_id": task_id or "",
            "files": [],
            "passed": 0,
            "rejected": 0,
            "open": 0,
            "note": "this job has not been dispatched yet",
        }

    pieces: list[dict[str, Any]] = []
    try:
        with open(_resolve_legacy_file(legacy_id, "subtasks.json")) as fh:
            stored = json.load(fh)
        for sub in (stored.get("subtasks") or []):
            if str(sub.get("parent_id") or "") == str(task_id):
                pieces.append(sub)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pieces = []

    if not pieces:
        return {
            "thread_id": thread_id,
            "legacy_job_id": task_id,
            "files": [],
            "passed": 0,
            "rejected": 0,
            "open": 0,
            "note": "the reviewer has not ruled on any file of this job yet",
        }

    kernel_paths = _kernel_paths()
    live = _live_pieces(pieces)

    files: list[dict[str, Any]] = []
    passed = rejected = open_count = 0
    for name, piece in sorted(live.items()):
        state = str(piece.get("state") or "").strip().lower()
        verdict = _verdict_of(state)
        notes = ""
        try:
            notes = str(kernel_paths.notes_for_piece(pieces,
                                                     str(piece.get("id") or "")) or "")
        except Exception:  # noqa: BLE001
            notes = ""
        notes = notes.strip()
        if verdict == "passed":
            passed += 1
            # v2.2.205. An ACCEPTED file carries no notes.
            #
            # The notes a piece carries are the notes of the LAST time
            # it was rejected. Put under a file marked "passed" they
            # read as a verdict on the file the customer is holding, and
            # they are not: they are history. The notes belong to a
            # rejection, so they are only shown with one.
            notes = ""
        elif verdict == "rejected":
            rejected += 1
        if state in OPEN_STATES:
            open_count += 1
        files.append({
            "file": name,
            "verdict": verdict,
            "state": state,
            "role": str(piece.get("assigned_to") or ""),
            "revisions": int(piece.get("revision_count") or 0),
            "notes": notes,
            "has_notes": bool(notes),
            "updated_at": float(piece.get("updated_at") or 0),
        })

    # v2.2.229. THE FILES NOBODY OWNS ARE OWED, AND THE PANEL SAYS SO.
    #
    # A declared file that no piece owns is not a verdict on the work --
    # nobody has done it -- but it IS the truth about the job, and the
    # customer is the one who is waiting for it. So it is on the panel,
    # in the same words as every other line: OWED.
    owed: list[dict[str, Any]] = []
    try:
        declared = _declared_files(legacy_id, task_id)
    except Exception:  # noqa: BLE001
        declared = []
    # v2.2.270. The paths the live pieces write, so a declared file is
    # compared with the file a piece actually owns -- not with the name
    # of one.
    live_paths = [str(kernel_paths.piece_spec(piece).get("output_path") or "")
                  for piece in live.values()]
    for name in declared:
        if _is_owned(name, live_paths):
            continue
        owed.append({
            "file": name,
            "verdict": "owed",
            "state": "owed",
            "role": "",
            "revisions": 0,
            "notes": (
                "the job declared this file and no piece of the job owns it "
                "any more, so nobody is working on it yet"
            ),
            "has_notes": True,
            "updated_at": 0.0,
        })
    if owed:
        open_count += len(owed)
        files.extend(owed)

    files.sort(key=lambda f: (f["verdict"] != "rejected", f["file"]))
    return {
        "thread_id": thread_id,
        "legacy_job_id": task_id,
        "files": files,
        "passed": passed,
        "rejected": rejected,
        "open": open_count,
        "owed": len(owed),
        "note": "",
    }
