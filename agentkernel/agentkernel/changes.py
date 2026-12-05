"""A DELIVERED job can be changed, and the old version stays downloadable.

v2.2.78.

A customer who receives a landing page and then says "the image is not
centred" should not have to open a new job from scratch. The job is the
unit of work; the change is a request against it.

The rule this module exists to enforce:

    **A shipped job is final -- until the CUSTOMER asks for a change.**

v2.2.71 made a shipped job final: the manifest, the archive and the
files on disk must agree, and no worker may write into a shipped job.
That rule is right, and it is why this module does not "un-ship"
anything. A change request is an EXPLICIT, VERSIONED reopening:

  1. the customer describes the change;
  2. the kernel snapshots the version they already have, so it stays
     downloadable (a corrupt or unwanted new version must never cost
     the customer the old one);
  3. the kernel creates the REVISION subtask itself and dispatches the
     worker -- the customer does not have to wait for a CEO and a COO
     to decide that a change is a change;
  4. the worker revises, the QC rules on the CHANGED file (a verdict is
     tied to the content it judged), and the job is delivered again as
     the next version;
  5. the package is rebuilt by the kernel at delivery, so the archive
     describes the files as they are now.

Two kinds of request share the area:

  * ``change`` -- the above. It produces the next version.
  * ``question`` -- routed to the CEO, who answers. It does NOT reopen
    the job and it does NOT touch the deliverable.

Everything here is in the kernel, not in the HTTP layer: the API
endpoint calls ``open_change_request`` and reports what it decided. The
dashboard is a view of this, not a second implementation of it.

The assignment a revision worker reads is built here too, and it is
FOCUSED on purpose. Live symptom: the Tico Coffee Roasters landing
page (job fd52ea79, revision e94f366c). The revision piece inherited
the WHOLE original job brief, which said where the files live, that a
second copy had to be mirrored into ``workspace/jobs/<task>/``, and that
``deliverable.zip`` and its manifest had to be regenerated. The
Programmer made ~20 ``run_python`` calls -- hashing files, listing
directories, comparing ``jobs/`` against ``workspace/jobs/`` -- and wrote
NOTHING until its 900 s model budget ran out.

The rules that the brief broke are the kernel's own: the PATHS (one
path, the one the current version is already on), the PACKAGING (the
kernel builds the archive and the manifest), and the SCOPE (only the
requested change). The kernel states them instead of inheriting a brief
that contradicts them, and it keeps the brief's CONTENT -- what the
deliverable is and is measured against -- as clearly-labelled context
for the QC.

v2.2.101.

The live symptom: a customer asked for one surgical change to a
delivered landing page -- "add ``width: 100%`` to the ``.hero-media``
rule in styles.css and change nothing else" -- and the delivered page
has NO ``.hero-media`` rule and no image at all. The customer's
premise was wrong. The revision worker was never told what to do when
the thing the customer names is not in the file it was given, so it
spent 30 tool calls hunting through the files and running python to
find a rule that was not there, hit the tool cap, and the change could
not ship.

Two rules come out of that, and both are the KERNEL's:

  1. the ASSIGNMENT says what to do when the customer's premise is
     wrong: do NOT go looking for it, say so in one line, change
     nothing. The kernel states the rule; the worker does not guess
     it;
  2. the revision SPEC records WHICH delivered version the change was
     asked against -- ``base_version`` -- so a later consistency check
     judges the revision against that version instead of against
     nothing.

``version_files`` is the reader for that: the files of one version's
snapshot, keyed by file name, so a check can hold the BEFORE and the
AFTER side by side.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import brief as brief_contract
from . import paths

log = logging.getLogger("agentkernel")

VERSIONS_DIR = ".versions"

# The kinds of request the area accepts.
KIND_CHANGE = "change"
KIND_QUESTION = "question"

# The lifecycle of a request.
STATUS_OPEN = "open"          # recorded, not started
STATUS_WORKING = "working"    # the company is on it
STATUS_DONE = "done"          # answered, or the new version shipped
STATUS_DECLINED = "declined"  # the company will not do it
#: v2.2.94. The work was attempted and it FAILED. The customer's
#: delivery still stands; the attempt is recorded so the customer can
#: see what happened and ask again.
STATUS_FAILED = "failed"


def _data_root() -> Path:
    """The data root. The ONE place that knows it: ``paths.data_root``."""
    return paths.data_root()


def company_dir(company_id: str) -> Path:
    """The company's folder. The ONE place that knows it.

    v2.2.137: resolved through the ONE resolver, so the folder the
    change request is recorded in, the folder the deliverable is read
    from and the folder the kernel writes to are the SAME folder -- in
    every layout somebody really deployed.
    """
    return paths.resolve_company_root(company_id)


def job_folder(company_id: str, task_id: str) -> Path:
    """The ONE folder a job's deliverable lives in.

    ``<company>/workspace/jobs/<task_id>``. The kernel reads the
    deliverable from here and nowhere else, so a file written anywhere
    else does not exist as far as the kernel is concerned.
    """
    return paths.job_dir(company_id, task_id)


def store_path(company_id: str) -> Path:
    return company_dir(company_id) / "change_requests.json"


# ---- the record -----------------------------------------------------------

@dataclass
class ChangeRequest:
    """One request against a finished job.

    One list, one record type: a change and a question are the same
    kind of thing the customer said about the job, and they are listed
    together in the area. The kind says what happens next.
    """

    id: str
    task_id: str
    kind: str = KIND_CHANGE
    text: str = ""
    requested_by: str = "OWNER"
    created_at: float = 0.0
    status: str = STATUS_OPEN
    version: int = 0          # the deliverable version this produced (0: none)
    subtask_id: str = ""      # the revision subtask it created
    answer: str = ""          # the reply, for a question
    notes: str = ""
    target: str = ""          # the file the customer named, if any

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "ChangeRequest":
        known = {f for f in ChangeRequest.__dataclass_fields__}  # type: ignore[attr-defined]
        return ChangeRequest(**{k: v for k, v in d.items() if k in known})


# ---- the store ------------------------------------------------------------

class ChangeRequestStore:
    """The change requests of one company, on disk.

    The file is re-read when it changes on disk, so the API process and
    the agent loop never disagree about what the customer asked for.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._cache: dict[str, ChangeRequest] | None = None
        self._mtime = -1.0

    def _load(self) -> dict[str, ChangeRequest]:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = 0.0
        if self._cache is not None and mtime == self._mtime:
            return self._cache
        data: dict[str, Any] = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            data = {}
        items = data.get("change_requests") if isinstance(data, dict) else None
        out: dict[str, ChangeRequest] = {}
        for d in items or []:
            if isinstance(d, dict) and d.get("id"):
                try:
                    cr = ChangeRequest.from_dict(d)
                except Exception:  # noqa: BLE001
                    continue
                out[cr.id] = cr
        self._cache = out
        self._mtime = mtime
        return out

    def _write(self) -> None:
        items = [cr.to_dict() for cr in self._load().values()]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"change_requests": items},
                                  indent=2, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(self.path)
        self._mtime = -1.0

    def all(self, task_id: str | None = None) -> list[ChangeRequest]:
        items = list(self._load().values())
        if task_id is not None:
            items = [c for c in items if c.task_id == task_id]
        items.sort(key=lambda c: c.created_at)
        return items

    def get(self, cr_id: str) -> ChangeRequest | None:
        return self._load().get(cr_id)

    def add(self, cr: ChangeRequest) -> ChangeRequest:
        self._load()[cr.id] = cr
        self._write()
        return cr

    def save(self, cr: ChangeRequest) -> ChangeRequest:
        self._load()[cr.id] = cr
        self._write()
        return cr

    def open_for(self, task_id: str, kind: str | None = None) -> list[ChangeRequest]:
        return [c for c in self.all(task_id)
                if c.status in (STATUS_OPEN, STATUS_WORKING)
                and (kind is None or c.kind == kind)]


def store_for(company_id: str) -> ChangeRequestStore:
    return ChangeRequestStore(store_path(company_id))


# ---- versions -------------------------------------------------------------

def version_dir(company_id: str, task_id: str, version: int) -> Path:
    return job_folder(company_id, task_id) / VERSIONS_DIR / f"v{int(version)}"


def current_version(company_id: str, task_id: str) -> int:
    """The version of the deliverable that is LIVE right now.

    Version 1 is the first delivery. Every change request snapshots the
    live version and produces the next one.

    v2.2.100. This used to be "the number of snapshot folders plus one",
    which counted every ATTEMPT rather than every DELIVERY. Two failed
    revisions left two snapshot folders behind, so a job that had
    delivered ONE version reported the next change as version 5 -- and
    the customer was told "This is version 5 of the deliverable" about
    what was, in fact, their second version.

    The version number now counts the versions the customer RECEIVED: it
    is the highest version a change request produced and the company
    shipped. A request that is being worked on RIGHT NOW counts too, so
    a package built while the revision is in flight is stamped with the
    version it is about to become -- and it stops counting the moment
    that request fails.

    A request with NO subtask behind it is not work in progress: it is a
    request that never reached the worker, and it does not count either.
    """
    delivered = 1
    pending = 1
    try:
        requests = store_for(company_id).all(task_id)
    except Exception:  # noqa: BLE001
        return 1
    for cr in requests:
        if cr.kind != KIND_CHANGE or not cr.version:
            continue
        try:
            version = int(cr.version)
        except (TypeError, ValueError):
            continue
        if cr.status == STATUS_DONE:
            delivered = max(delivered, version)
        elif (cr.status in (STATUS_OPEN, STATUS_WORKING)
              and cr.subtask_id):
            pending = max(pending, version)
    return max(delivered, pending)


def release_snapshot(company_id: str, task_id: str, version: int) -> bool:
    """Give back the snapshot a FAILED change request took.

    v2.2.100. The snapshot exists so the customer keeps the version they
    had WHILE a revision is in flight. When the revision FAILS the
    customer never received a new version, so the snapshot is a duplicate
    of what is live -- and leaving it behind makes the version counter
    count an attempt as if it were a delivery.

    It is released only AFTER the rollback has restored the live files
    from it: the snapshot IS the rollback's source, and releasing it
    first would leave nothing to restore.
    """
    snap = version_dir(company_id, task_id, version)
    if not snap.is_dir():
        return False
    try:
        shutil.rmtree(snap, ignore_errors=True)
    except OSError:
        return False
    return not snap.exists()


def reconcile_versions(company_id: str, task_id: str) -> dict[str, Any]:
    """Make the version state agree with what the customer received.

    v2.2.100. Two things used to drift apart from the delivered history:

    * the SNAPSHOTS -- every change request took one, including the ones
      that FAILED, so the folder held a snapshot per ATTEMPT. Three
      folders for a job that had delivered one version.
    * the REQUESTS -- a request that crashed before its work existed was
      left "open" for ever, with no subtask. The customer saw a request
      the company was never working on, and it consumed a version
      number.

    The live version is the number of versions DELIVERED, so the
    snapshots that belong are the ones BELOW the delivered version, plus
    the one a request in flight is using. Every other snapshot is an
    attempt that never shipped, and it goes.

    Returns what it changed, so the boot log can say so out loud.
    """
    try:
        st = store_for(company_id)
        requests = st.all(task_id)
    except Exception:  # noqa: BLE001
        return {"delivered": 1, "removed_snapshots": [], "closed_requests": []}

    delivered = 1
    in_flight: set[int] = set()
    for cr in requests:
        if cr.kind != KIND_CHANGE or not cr.version:
            continue
        try:
            version = int(cr.version)
        except (TypeError, ValueError):
            continue
        if cr.status == STATUS_DONE:
            delivered = max(delivered, version)
        elif (cr.status in (STATUS_OPEN, STATUS_WORKING)
              and cr.subtask_id):
            in_flight.add(version - 1)

    legit = set(range(1, delivered)) | in_flight

    removed: list[str] = []
    base = job_folder(company_id, task_id) / VERSIONS_DIR
    if base.is_dir():
        try:
            candidates = sorted(p for p in base.glob("v*") if p.is_dir())
        except OSError:
            candidates = []
        for p in candidates:
            try:
                number = int(p.name[1:])
            except ValueError:
                continue
            if number in legit:
                continue
            try:
                shutil.rmtree(p, ignore_errors=True)
            except OSError:
                continue
            if not p.exists():
                removed.append(p.name)

    # A request with no work behind it is not a request the company is
    # working on. It is closed so the customer can see what happened --
    # and so it stops consuming a version number.
    closed: list[str] = []
    for cr in requests:
        if cr.status not in (STATUS_OPEN, STATUS_WORKING) or cr.subtask_id:
            continue
        cr.status = STATUS_FAILED
        cr.notes = ("the request did not reach the worker: nothing was "
                    "changed and the delivered version stands")
        try:
            st.save(cr)
        except Exception:  # noqa: BLE001
            continue
        closed.append(cr.id[:8])

    if removed or closed:
        log.info("the version state of %s was reconciled: %d delivered "
                 "version(s), %d snapshot(s) of failed attempts removed, "
                 "%d request(s) closed",
                 task_id[:8], delivered, len(removed), len(closed))
    return {"delivered": delivered, "removed_snapshots": removed,
            "closed_requests": closed}


def reconcile_company(company_id: str) -> list[dict[str, Any]]:
    """Reconcile the version state of every job in a company.

    v2.2.100. Called at boot. The live Tico Coffee job is what this
    exists for: three snapshot folders for one delivered version, and a
    change request that had been left "open" with no work behind it
    since the %-format crash. Both are repaired before the customer can
    ask for another change, so the version they are told about is the
    version they actually have.
    """
    try:
        requests = store_for(company_id).all()
    except Exception:  # noqa: BLE001
        return []
    task_ids: list[str] = []
    for cr in requests:
        if cr.task_id and cr.task_id not in task_ids:
            task_ids.append(cr.task_id)
    out: list[dict[str, Any]] = []
    for tid in task_ids:
        try:
            rec = reconcile_versions(company_id, tid)
        except Exception:  # noqa: BLE001
            continue
        if rec.get("removed_snapshots") or rec.get("closed_requests"):
            rec["task_id"] = tid
            out.append(rec)
    return out


def list_versions(company_id: str, task_id: str) -> list[dict[str, Any]]:
    """Every version of this job's deliverable, oldest first.

    The last entry is the LIVE one (the files in the job folder); the
    others are the snapshots.
    """
    out: list[dict[str, Any]] = []
    base = job_folder(company_id, task_id) / VERSIONS_DIR
    try:
        snaps = sorted(p for p in base.glob("v*") if p.is_dir())
    except OSError:
        snaps = []
    for p in snaps:
        try:
            n = int(p.name[1:])
        except ValueError:
            continue
        files = []
        try:
            for f in sorted(p.rglob("*")):
                if f.is_file():
                    rel = _rel_posix(f, p)
                    files.append({"path": rel,
                                  "bytes": f.stat().st_size,
                                  # v2.2.88: the path the DELIVERABLE
                                  # ENDPOINT serves. Without it the
                                  # dashboard has to know the on-disk
                                  # layout, and a layout is not a
                                  # contract.
                                  "workspace_path": "jobs/%s/%s/%s/%s" % (
                                      task_id, VERSIONS_DIR, p.name, rel)})
        except OSError:
            pass
        out.append({"version": n, "snapshot": str(p), "files": files,
                    "live": False})
    live = current_version(company_id, task_id)
    folder = job_folder(company_id, task_id)
    files = []
    try:
        for f in sorted(folder.rglob("*")):
            if not f.is_file():
                continue
            rel = _rel_posix(f, folder)
            if rel.startswith(VERSIONS_DIR + "/") or rel.startswith(".revisions/"):
                continue
            files.append({"path": rel,
                          "bytes": f.stat().st_size,
                          "workspace_path": "jobs/%s/%s" % (task_id, rel)})
    except OSError:
        pass
    out.append({"version": live, "snapshot": str(folder), "files": files,
                "live": True})
    return out


def snapshot_version(company_id: str, task_id: str,
                     version: int) -> list[str]:
    """Copy the live deliverable into ``.versions/v<version>/``.

    What the customer has must stay downloadable. The snapshot is taken
    BEFORE the revision writes, so it is exactly what they received.

    The draft history (``.revisions/``) is internal and is not copied;
    the archive and its manifest ARE copied, because the archive is part
    of what was delivered.
    """
    folder = job_folder(company_id, task_id)
    if not folder.is_dir():
        return []
    dest = version_dir(company_id, task_id, version)
    dest.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    try:
        for f in sorted(folder.rglob("*")):
            if not f.is_file():
                continue
            rel = _rel_posix(f, folder)
            if rel.startswith(VERSIONS_DIR + "/"):
                continue
            if rel.startswith(".revisions/"):
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(f, target)
                copied.append(rel)
            except OSError:
                continue
    except OSError:
        pass
    return copied


def _rel_posix(path: Path, base: Path) -> str:
    """The path of ``path`` relative to ``base``, with FORWARD slashes.

    v2.2.94. ``str(Path.relative_to())`` uses the OS separator, so on
    Windows the relative path of ``.versions/v1/index.html`` comes out
    as ``".versions\\v1\\index.html"`` -- and a check for
    ``".versions/"`` does not match it.

    Live cost: the rollback that restores a delivered version treated
    the version snapshots as ordinary files and DELETED the customer's
    history. The kernel runs in a Linux container in production, so
    this never bit there; it bit every Windows run, and it is exactly
    the kind of bug that hides until the one platform nobody tests.
    """
    try:
        return str(path.relative_to(base)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def version_files(company_id: str, task_id: str,
                  version: int) -> dict[str, str]:
    """The files of one version's snapshot, as text.

    ``{"index.html": "<html>...", "styles.css": "..."}`` -- the SAME
    shape ``tools._declared_set_files`` produces, so a check that holds
    the BEFORE and the AFTER can compare them file by file.

    v2.2.101. A revision is judged against the version it was asked to
    change -- the ONE the customer had when they asked. Without that
    version's files there is nothing to compare against, and a check
    that finds "the file does not say what the customer asked for" has
    no way to tell a revision that broke the delivered version from a
    revision of a version that was never there.

    The key is the file's path relative to the snapshot folder, with
    FORWARD slashes: ``"index.html"`` for a flat set, ``"css/site.css"``
    for a nested one.

    v2.2.377. THE BEFORE OF A REVISION IS THE DELIVERABLE'S FILES, and
    this is the SAME fact the reviewer is shown (``tools.
    _previous_version_files``), so it is read through the ONE reader:
    the snapshot also holds the job's chat log -- the Northwind Labs
    round-3 snapshot carries a 1,046,618-byte ``conversation.jsonl`` --
    the archive the kernel built, and the draft sidecars, and none of
    those is a file of the deliverable.

    It never raises. A version that was never snapshotted has no files,
    and a folder that cannot be read has no files either -- the caller
    gets ``{}`` and decides what that means.
    """
    snap = version_dir(company_id, task_id, version)
    try:
        if not snap.is_dir():
            return {}
    except OSError:
        return {}
    try:
        from .tools import _previous_version_files
    except Exception:  # noqa: BLE001 -- a reader must never crash
        return {}
    return _previous_version_files(snap, "")


def restore_version(company_id: str, task_id: str, version: int) -> list[str]:
    """Put a SNAPSHOT back as the live deliverable.

    v2.2.94. A revision that failed wrote files that were never
    approved. Leaving them in the job folder would mean the customer
    downloads the failed attempt -- so the last approved version is
    restored over the top of them, and the files the failed attempt
    added (a stray archive, a half-written page) are removed.

    The snapshots themselves are never touched: every version the
    customer has ever received stays downloadable, which is the whole
    promise of the area.

    Returns the relative paths that were restored.
    """
    folder = job_folder(company_id, task_id)
    snap = version_dir(company_id, task_id, version)
    if not folder.is_dir() or not snap.is_dir():
        return []
    restored: list[str] = []
    try:
        for f in sorted(snap.rglob("*")):
            if not f.is_file():
                continue
            rel = _rel_posix(f, snap)
            target = folder / rel
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target)
                restored.append(rel)
            except OSError:
                continue
    except OSError:
        pass
    # The failed attempt's own files are removed: they were never
    # approved and they are not part of what the customer received.
    keep = set(restored)
    try:
        for f in sorted(folder.rglob("*")):
            if not f.is_file():
                continue
            rel = _rel_posix(f, folder)
            if rel.startswith(VERSIONS_DIR + "/") or rel.startswith(".revisions/"):
                continue
            if rel in keep:
                continue
            try:
                f.unlink()
            except OSError:
                continue
    except OSError:
        pass
    return restored


def base_version_of(company_id: str, task_id: str,
                    spec: dict[str, Any]) -> int:
    """The DELIVERED version a revision was asked to change.

    v2.2.109. The piece records it (``base_version``, v2.2.101). But a
    revision created BEFORE that rule existed does not, and then the
    kernel cannot tell what the customer had: the base version is what
    "the change was not made" is measured against, and what the
    delivered files are restored from.

    Live proof: the Tico Coffee job (``fd52ea79``). The revision piece
    ``0c62cfaa`` was created before v2.2.101, so its spec carries no
    ``base_version`` -- and the change request behind it DOES know: it
    is the version the customer asked to change, and the request's own
    version is the one it would produce. So the base is the request's
    version minus one.

    One reader, one answer: the piece's own record when it has one, and
    the change request when it does not.
    """
    spec = spec if isinstance(spec, dict) else {}
    try:
        base = int(spec.get("base_version") or 0)
    except (TypeError, ValueError):
        base = 0
    if base > 0:
        return base
    cr_id = str(spec.get("change_request") or "")
    if not cr_id:
        return 0
    try:
        requests = store_for(company_id).all(task_id)
    except Exception:  # noqa: BLE001
        return 0
    for cr in requests or []:
        if str(getattr(cr, "id", "") or "") != cr_id:
            continue
        try:
            version = int(getattr(cr, "version", 0) or 0)
        except (TypeError, ValueError):
            return 0
        return max(0, version - 1)
    return 0


def restore_revision_baseline(company_id: str, task_id: str,
                               spec: dict[str, Any]) -> list[str]:
    """Put the DELIVERED version's files back, except the file the change
    is about.

    v2.2.108. A revision changes THE DELIVERED VERSION. The assignment
    says so in as many words: "the others are already on disk -- do NOT
    rewrite them". So the folder must hold the delivered version, or
    that sentence is a lie and the revision ships whatever was left
    behind.

    Live proof: the Tico Coffee job (``fd52ea79``). Three change
    requests failed. Each of them rewrote ``index.html`` -- the wrong
    file -- and the rollbacks restored the delivered version for the
    first two. The third (the request that is being worked on now,
    ``8fba91ed``) has a revision piece that rewrote ``index.html`` four
    times, and while it is RUNNING the folder holds that rewrite
    (9496 bytes) instead of the delivered page (5924 bytes). The
    re-asked revision would then have "left index.html exactly as it
    is" -- and shipped the broken rewrite as the customer's version 2.

    So the baseline is restored before the revision is worked on. The
    file the change is ABOUT is NOT restored: that is the worker's job,
    and a restore there would throw away the change the customer asked
    for.

    Returns the relative paths that were restored.
    """
    spec = spec if isinstance(spec, dict) else {}
    version = base_version_of(company_id, task_id, spec)
    if version <= 0:
        # Without the base version there is nothing to restore from.
        return []
    folder = job_folder(company_id, task_id)
    snap = version_dir(company_id, task_id, version)
    if not folder.is_dir() or not snap.is_dir():
        return []

    target = _file_name(str(spec.get("target_file") or ""))
    if not target:
        try:
            declared = ((spec.get("deliverable_spec") or {})
                        .get("required_files") or [])
            target = _named_target_file(str(spec.get("qc_feedback") or ""),
                                        declared)
        except Exception:  # noqa: BLE001
            target = ""

    restored: list[str] = []
    try:
        for f in sorted(snap.rglob("*")):
            if not f.is_file():
                continue
            rel = _rel_posix(f, snap)
            if rel.startswith(VERSIONS_DIR + "/") or rel.startswith(".revisions/"):
                continue
            if target and rel.split("/")[-1] == target:
                # The file the change is ABOUT: the worker's job.
                continue
            dest = folder / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(f, dest)
                restored.append(rel)
            except OSError:
                continue
    except OSError:
        pass
    return restored


def fail_change_request(company_id: str, task_id: str, subtask_id: str,
                        reason: str) -> ChangeRequest | None:
    """Record the request whose work FAILED.

    v2.2.94. Called from the ONE place that records a reviewer's
    verdict. A request left in "working" for ever is a request the
    customer believes is being worked on and is not -- the same defect
    ``close_shipped_version`` was written to fix, on the other side of
    the loop.

    Returns the request, or None when this subtask was not a
    change-request revision (an ordinary failed piece is not a failed
    CHANGE REQUEST).
    """
    st = store_for(company_id)
    for cr in st.all(task_id):
        if (cr.subtask_id and cr.subtask_id == subtask_id
                and cr.status in (STATUS_OPEN, STATUS_WORKING)):
            cr.status = STATUS_FAILED
            cr.notes = str(reason or "")[:800]
            st.save(cr)
            return cr
    return None


def live_revision_ids(company_id: str, task_id: str, tasks: Any) -> set[str]:
    """The subtask ids of this job's change requests that are IN FLIGHT.

    A live revision is a change-request piece that is ``running`` or
    ``in_qc``: the customer asked for a change and the company is doing
    it RIGHT NOW. Such a job is not stranded -- it is in progress -- and
    it must not be rolled back under the customer's feet, because the
    rollback puts the DELIVERED version back on disk and the in-flight
    revision is writing over it.

    The live Tico Coffee job (``fd52ea79``) is the proof: the request
    ``2154ab31`` failed and was rolled back, and the request ``8fba91ed``
    is being worked on RIGHT NOW. Rolling that job back would throw
    away the work in flight.
    """
    from .task import SubtaskState

    out: set[str] = set()
    try:
        requests = store_for(company_id).all(task_id)
    except Exception:  # noqa: BLE001
        return out
    for cr in requests:
        if not cr.subtask_id:
            continue
        try:
            sub = tasks.get_subtask(cr.subtask_id)
        except Exception:  # noqa: BLE001
            sub = None
        if sub is None:
            continue
        if getattr(sub, "state", None) in (SubtaskState.RUNNING,
                                           SubtaskState.IN_QC):
            out.add(str(sub.id))
    return out


def rollback_failed_change(company_id: str, task_id: str, subtask_id: str,
                           notes: str, tasks: Any = None) -> dict[str, Any] | None:
    """Roll ONE failed change-request revision back. The delivery stands.

    v2.2.103. THE LIVE DEFECT: the Tico Coffee job (``fd52ea79``).

    A revision can fail in THREE ways, and only ONE of them rolled the
    job back:

      * the QC ruled "fail" -- ``tools._roll_back_failed_revision``;
      * the change request was still open, so the boot recovery
        (``recover_stranded_jobs``) picked it up;
      * the STALL watchdog gave up on it -- ``bus._fail_stalled_task``.

    The third one had NO rollback at all. The watchdog failed the
    subtasks, failed the JOB, and the customer was left with a job that
    could not ship and a change they could not ask again for. And the
    boot recovery could not pick it up either, because by then the
    request was already marked failed -- and the recovery only looked
    at the requests that were still open.

    So the rollback lives HERE, once, and every path calls it:

      * ``recover_stranded_jobs`` -- the boot safety net;
      * ``bus._fail_stalled_task`` -- the stall path;
      * ``tools._roll_back_failed_revision`` -- the QC verdict path.

    What it does, in this order:

      1. find the change request behind this subtask -- ANY status. A
         subtask with NO request behind it is an ordinary failed piece,
         the job really did fail, and nothing is rolled back: None
         comes back and the caller keeps today's behaviour;
      2. close the request with the reason, so the customer can see
         what happened and ask again;
      3. restore the version the customer was given over the failed
         attempt, and release the snapshot that was the rollback's
         SOURCE -- an attempt that never shipped must not count as a
         delivered version (v2.2.100);
      4. put the job back to DELIVERED, so the customer can ask for
         another change: the API refuses a change while a job is
         running.

    The job is only moved when it is not terminal already: a job the
    operator declined or retired is not the kernel's to deliver, and a
    job that failed on its own keeps saying so. The FILES are restored
    either way -- they are the customer's.

    Returns the rollback detail, or None when this was an ordinary
    failed piece rather than a change-request revision.
    """
    from .task import TaskState

    try:
        st = store_for(company_id)
        requests = st.all(task_id)
    except Exception:  # noqa: BLE001
        return None

    cr = None
    for candidate in requests:
        if candidate.subtask_id and candidate.subtask_id == subtask_id:
            cr = candidate
            break
    if cr is None:
        # No change request behind this piece. It is an ordinary failed
        # piece and the job really did fail: the caller keeps today's
        # behaviour.
        return None

    # v2.2.112. A failure that a LATER request has superseded is HISTORY.
    #
    # The rollback restores the version the customer was given when this
    # request opened. If the job has moved on since -- a later request
    # exists, and it produced a version -- then that version is what the
    # customer has now, and restoring the OLD one throws their delivery
    # away.
    #
    # Live proof: the Tico Coffee job (``fd52ea79``). It has five change
    # requests. The oldest (``2154ab31``) failed; the newest
    # (``d00b5552``) shipped -- the grounded change, version 2, with the
    # new stylesheet on disk. The boot recovery walked the requests from
    # the oldest, found the failed one, judged the job stranded, and
    # RESTORED VERSION 1 over the shipped version 2: the customer's
    # change was gone, and the version-1 snapshot was released with it.
    #
    # So: only the job's LATEST change request may be rolled back. An
    # earlier failure is history -- the later request owns the job now.
    for other in requests:
        if other.id == cr.id:
            continue
        try:
            newer = float(getattr(other, "created_at", 0) or 0)
        except (TypeError, ValueError):
            newer = 0.0
        try:
            older = float(getattr(cr, "created_at", 0) or 0)
        except (TypeError, ValueError):
            older = 0.0
        if newer > older:
            log.info("the change request %s is superseded by %s: the "
                     "earlier failure is history and is not rolled back",
                     cr.id[:8], other.id[:8])
            return None

    # The request is closed with the reason, so the customer can see
    # what happened. A request that is ALREADY closed keeps the record
    # it has: the customer was told that one.
    if cr.status in (STATUS_OPEN, STATUS_WORKING):
        cr.status = STATUS_FAILED
        cr.notes = str(notes or "")[:800]
        try:
            st.save(cr)
        except Exception:  # noqa: BLE001
            log.exception("could not record the failed change request %s",
                          cr.id[:8])

    # The customer's delivery is the snapshot taken when the request
    # opened: version N-1 for a request that was going to produce N.
    version = max(1, int(cr.version or 1) - 1)
    try:
        restored = restore_version(company_id, task_id, version)
    except Exception:  # noqa: BLE001
        log.exception("could not restore version %d of %s",
                      version, task_id[:8])
        restored = []
    # v2.2.100: the snapshot is released NOW, not before -- and only when
    # the restore actually worked.
    #
    # The snapshot was the rollback's SOURCE -- it holds the delivered
    # version the customer still owns. Once the files are back, the
    # snapshot is a duplicate of the live folder, and leaving it behind
    # makes the version counter count the failed attempt as if it were a
    # delivery. The customer would then be told their next change
    # produces "version 4" when they have had one version.
    #
    # If the restore did NOT work, the snapshot is the ONLY remaining
    # copy of what the customer received -- so it is kept.
    if restored:
        try:
            release_snapshot(company_id, task_id, version)
        except OSError:
            pass

    detail = ("the change did not go through: %s -- the delivered version "
              "%d is still yours and still downloadable"
              % (str(notes or "").strip(), version))

    if tasks is not None:
        try:
            task = tasks.get(task_id)
            if task is not None and task.state not in TaskState.terminal():
                task.transition(TaskState.DELIVERED, by="kernel", force=True,
                                note=("rolled back: %s" % detail[:160]))
                tasks.save(task)
        except Exception:  # noqa: BLE001
            log.exception("could not return %s to delivered", task_id[:8])

    log.info("a failed revision was rolled back on %s: the delivered "
             "version %d is live again (%d files restored)",
             task_id[:8], version, len(restored))
    return {"task_id": task_id, "change_request_id": cr.id,
            "version": version, "restored": restored, "detail": detail}


def delivered_versions(company_id: str, task_id: str) -> int:
    """The number of versions the customer has ACTUALLY received.

    A request that is still being worked on has not produced a version
    yet, so it does not count. A request that shipped does.

    v2.2.113. The live version of the job is the files in the job
    folder, and the snapshot folders are the EARLIER versions. So the
    number the customer has is what the DONE requests say.
    """
    delivered = 1
    try:
        requests = store_for(company_id).all(task_id)
    except Exception:  # noqa: BLE001
        return delivered
    for cr in requests:
        if cr.kind != KIND_CHANGE or not cr.version:
            continue
        if cr.status != STATUS_DONE:
            continue
        try:
            delivered = max(delivered, int(cr.version))
        except (TypeError, ValueError):
            continue
    return delivered


def recover_stranded_jobs(company_id: str, tasks: Any) -> list[dict[str, Any]]:
    """Roll back the jobs that a failed revision left stranded.

    v2.2.94. A job whose revision FAILED used to hang for ever: the
    customer could not ask for another change (the API refuses while a
    job is running) and the job was not delivered either, while the
    files the customer had received sat overwritten by the failed
    attempt.

    The rollback now happens where the verdict is recorded. This is the
    SAFETY NET for the jobs that were stranded before that rule
    existed -- and for any path that fails a revision without going
    through the verdict.

    Called at boot, it repairs the live Tico Coffee job
    (``fd52ea79``): two revisions failed, the reviewer was right both
    times, and the job was left in ``qc_review`` with the customer's
    delivery overwritten.

    v2.2.103. THE TRIGGER WAS TOO NARROW.

    The recovery only looked at the requests that were still open or
    working. So a job whose request had ALREADY been marked failed --
    which is what every path that records a failure does -- was skipped
    and the job stayed stranded: the customer could not ask for another
    change (the job was not terminal) and the job could not ship (the
    delivered version was not on disk).

    That is exactly the state the live Tico Coffee job is in: the
    request ``2154ab31`` is failed, its revision piece failed, and the
    job is still ``in_progress``.

    So the trigger is wider now: a request whose piece FAILED and
    whose job is still open is rolled back, whatever the request's own
    status says.

    Two rules keep that from doing harm:

      * a job with a LIVE revision (another change-request piece that
        is running or in_qc) is left alone -- it is in progress, and
        the rollback would destroy the work in flight;
      * a request whose version SHIPPED has nothing to roll back.

    The rollback itself is ``rollback_failed_change`` -- the ONE
    implementation, shared with the QC verdict path and the stall path.

    Returns one record per job that was rolled back.
    """
    from .task import SubtaskState, TaskState
    out: list[dict[str, Any]] = []
    try:
        st = store_for(company_id)
        requests = st.all()
    except Exception:  # noqa: BLE001
        return out
    for cr in requests:
        if not cr.subtask_id:
            continue
        # A request whose version SHIPPED has nothing to roll back: the
        # customer has that version, and the files on disk are it.
        if cr.status == STATUS_DONE:
            continue
        # v2.2.113. A request that is still OPEN while its JOB is
        # DELIVERED is a request nobody is working on.
        #
        # It is closed here, and closed HONESTLY: the customer received
        # the versions the DONE requests say, so a request whose version
        # is above that never shipped and is recorded as failed. A
        # request left "working" for ever is a request the customer
        # believes is being worked on and is not -- and it consumes a
        # version number, so the NEXT change the customer asks for is
        # told it produces a version that does not exist.
        #
        # Live proof: the Tico Coffee job (fd52ea79). The grounded change
        # (d00b5552) was made and passed, and then the boot recovery
        # rolled it back (v2.2.112). The request stayed "working" with
        # its work gone: the customer could not ask for anything else,
        # and the next change would be told it produced version 3.
        if cr.status in (STATUS_OPEN, STATUS_WORKING):
            try:
                task = tasks.get(cr.task_id)
            except Exception:  # noqa: BLE001
                task = None
            if task is not None and task.state == TaskState.DELIVERED:
                delivered = delivered_versions(company_id, cr.task_id)
                try:
                    version = int(cr.version or 0)
                except (TypeError, ValueError):
                    version = 0
                if version and version <= delivered:
                    cr.status = STATUS_DONE
                    cr.notes = "version %d shipped" % version
                else:
                    cr.status = STATUS_FAILED
                    cr.notes = ("the change did not go through: the work was "
                                "rolled back before the customer received it, "
                                "so the delivered version %d still stands"
                                % delivered)
                try:
                    st.save(cr)
                except Exception:  # noqa: BLE001
                    log.exception("could not close the change request %s",
                                  cr.id[:8])
                    continue
                log.info("the change request %s was closed while its job "
                         "was already delivered: %s", cr.id[:8], cr.notes)
                continue
        try:
            sub = tasks.get_subtask(cr.subtask_id)
        except Exception:  # noqa: BLE001
            sub = None
        if sub is None:
            continue
        # The state is an enum, and it must be compared as one: a
        # ``str(SubtaskState.FAILED)`` is "SubtaskState.FAILED", not
        # "failed", so a string comparison never matched and the
        # recovery silently did nothing.
        if getattr(sub, "state", None) != SubtaskState.FAILED:
            continue
        # v2.2.103: a job with a LIVE revision is not stranded. It is
        # being worked on right now, and the rollback would put the
        # delivered version back on disk under the piece that is
        # writing the new one.
        if live_revision_ids(company_id, cr.task_id, tasks):
            continue
        if cr.status not in (STATUS_OPEN, STATUS_WORKING):
            # v2.2.103: the WIDENED trigger. The request is already
            # closed, so the only thing left to ask is whether the JOB
            # is still open. A job that is already terminal is not
            # stranded: it has an outcome, and the customer can open a
            # new change against it.
            try:
                task = tasks.get(cr.task_id)
            except Exception:  # noqa: BLE001
                task = None
            if task is None or task.state in TaskState.terminal():
                continue
        notes = (str(getattr(sub, "last_notes", "") or "")
                 or "the revision failed")
        rolled = rollback_failed_change(company_id, cr.task_id, cr.subtask_id,
                                        notes, tasks=tasks)
        if rolled:
            out.append(rolled)
    return out


# ---- the assignment a revision gets ---------------------------------------#
# A change request is a SMALL job: change THIS, in THIS file, leave
# everything else alone. The worker already has the delivered version --
# the kernel puts it in the assignment (``previous_draft``) -- so
# anything that sends it looking for the files is a bug in the
# ASSIGNMENT, not in the worker.
#
# The kernel owns three things, and says so in the assignment:
#
#   * the PATHS -- ONE path: the one the current version is already on;
#   * the PACKAGING -- the kernel builds the archive and the manifest;
#   * the SCOPE -- only the requested change; everything else as it is.
#
# What the brief still says is the CONTENT of the deliverable. That is
# the QC's contract, so it is kept -- labelled as context, and with the
# lines about the kernel's own work removed.

#: The heading that marks the original brief as CONTEXT, so that a
#: worker cannot mistake it for a second work order.
CONTEXT_HEADING = ("ORIGINAL JOB BRIEF -- CONTEXT ONLY (the delivered "
                   "version already satisfies it; it is not a work order)")

#: The key the ORIGINAL brief of a job is kept under, on the spec of
#: a revision.
#:
#: The brief of a job is REPLACED by the assignment of a revision --
#: that is the work order the worker reads. But the brief of the JOB
#: is what the deliverable IS, and the QC measures against it, so it
#: has to survive the replacement. It is captured ONCE, under this
#: key, and read from here afterwards.
ORIGINAL_BRIEF_KEY = "original_brief"

#: The lines that introduce a WORK ORDER: the customer's change and
#: the revision instructions. A text that carries one of them is a
#: revision assignment -- and a revision assignment inside another one
#: is a second work order, which is what the live Tico Coffee job
#: (``fd52ea79``) handed the Programmer: the assignment was 11,030
#: characters long and said the same thing twice, so the worker read
#: files for eighteen model iterations instead of making the one edit
#: it had been asked for.
_REVISION_ANCHORS = (
    "THE CUSTOMER'S CHANGE (in their words",
    "--- REVISION OF THE DELIVERED VERSION ---",
)

#: The lines the KERNEL owns: the paths, the copies and the packaging.
#:
#: A brief that tells a worker to mirror the deliverable into a second
#: directory, to work out of ``workspace/jobs/<task>/`` or to regenerate
#: ``deliverable.zip`` and its manifest is not describing the CONTENT of
#: the deliverable -- it is describing work the kernel does, and a
#: worker that believes it goes looking for a job that does not exist.
#:
#: Narrow on purpose: the paths, the copies, the archive, the manifest.
#: Everything else the brief says about the deliverable is the contract
#: the QC checks, and it stays.
_KERNEL_OWNED = re.compile(
    r"mirror|byte-identical|workspace/jobs|"
    r"deliverable\s*\.\s*zip|\.zip\b|manifest|"
    r"source\s+of\s+truth|required\s+final\s+location",
    re.I)


def _strip_kernel_owned(text: str) -> str:
    """Drop the inherited instructions that describe the kernel's own work.

    The paths, the copies, the archive and the manifest are the
    kernel's. The rules the kernel states in the assignment replace
    them; what is left is what the deliverable IS.

    A bullet goes WHOLE -- the instruction and the lines that continue
    it -- so that no half sentence is left behind to puzzle a reader.

    And then the SECOND path goes: every absolute job path that
    survived the filter is replaced by the one workspace-relative path
    the kernel reads (see ``paths.strip_job_paths``). Live proof: the
    Tico Coffee job ``fd52ea79``. The inherited brief carried the
    ABSOLUTE job path ``/data/companies/companies/<cid>/jobs/<task>/
    index.html``. It matched none of the kernel-owned words above, so
    it SURVIVED into the revision assignment -- and the revision
    worker wrote there three times while the kernel was reading
    ``<company>/workspace/jobs/<task>/index.html``. The job could not
    ship.
    """
    if not text:
        return ""
    lines = str(text).splitlines()
    kept: list[str] = []
    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        if _KERNEL_OWNED.search(line):
            i += 1
            while i < total and lines[i][:1].isspace() and lines[i].strip():
                i += 1
            continue
        kept.append(line)
        i += 1
    return paths.strip_job_paths("\n".join(kept).strip())


def _is_revision_anchor(line: str) -> bool:
    """Is this line one of the markers that introduce a work order?"""
    text = str(line or "").strip()
    if CONTEXT_HEADING and CONTEXT_HEADING in text:
        return True
    for anchor in _REVISION_ANCHORS:
        if anchor in text:
            return True
    return False


def _first_content_line(lines: list[str]) -> int:
    """The index of the first line with something on it, or -1."""
    for i, line in enumerate(lines):
        if line.strip():
            return i
    return -1


def _recover_original_brief(text: str) -> str:
    """The ORIGINAL brief inside a text that may be a revision assignment.

    A revision assignment is a WORK ORDER: the customer's change first,
    then the instructions, and the original brief UNDER the context
    heading, labelled as context. So:

    * a text that carries the context heading is a revision assignment,
      and the original brief is what is under that heading -- the LAST
      one, because a nested assignment carries the heading again;
    * a text with no context heading is already an original brief --
      unless it OPENS with a work order, which is what a revision
      assignment looks like when its context block is missing.

    And the defence in depth: what comes out must not itself be a work
    order. If it still carries the revision markers, the block they
    introduce is cut out, so a second work order can never reach the
    worker.
    """
    raw = str(text or "")
    if not raw.strip():
        return ""
    lines = raw.splitlines()

    cut = -1
    for i, line in enumerate(lines):
        if CONTEXT_HEADING in line:
            cut = i
    if cut >= 0:
        lines = lines[cut + 1:]
    else:
        head = _first_content_line(lines)
        if head < 0 or not _is_revision_anchor(lines[head]):
            return raw.strip()
        lines = lines[head:]

    for i, line in enumerate(lines):
        if _is_revision_anchor(line):
            lines = lines[:i]
            break
    return "\n".join(lines).strip()


def _original_brief_of(spec: dict[str, Any]) -> str:
    """The ORIGINAL brief of a job -- never a revision assignment.

    Read in this order:

    1. the CAPTURED original (``original_brief``), when the spec has
       one -- the brief of the job, captured when the first revision
       replaced it;
    2. otherwise the current brief, RECOVERED: a brief that carries
       the context heading is a revision assignment, and the original
       brief is what is under that heading;
    3. otherwise the current brief, which is already an original brief.

    Live proof that this matters: the Tico Coffee job (``fd52ea79``).
    The first change request replaced the job's brief with the
    revision assignment, so the SECOND change request read that
    assignment as the job's brief and nested it -- the worker was
    handed two work orders and a brief inside the second one.
    """
    captured = spec.get(ORIGINAL_BRIEF_KEY)
    if isinstance(captured, str) and captured.strip():
        return captured.strip()
    return _recover_original_brief(brief_contract.brief_text(spec))


def the_review_brief(spec: Any) -> str:
    """THE BRIEF THE REVIEWER IS SHOWN.

    v2.2.378. ONE reader, so every path that asks for a review shows the
    reviewer the SAME contract.

    For a REVISION it is the CUSTOMER'S CHANGE -- their own words -- plus
    the job's ORIGINAL brief, which is the contract the change must keep.

    It is NOT the worker's assignment. The assignment is the work order
    ("WRITE TO THIS ONE PATH", "the delivered text is in this message as
    `previous_draft`"), and the review request carries NO
    ``previous_draft``: the before-state travels under
    ``deliverable_previous_content``. So a brief that names it sends the
    reviewer looking for a field that is not there -- and it eats the
    window the reviewer needs for the file it has to judge.

    Live proof -- the operator's own Northwind Labs job (``48f3ba8f``),
    round 3, 2026-12-01. The reviewer refused to rule, and it said
    exactly why:

        Cannot judge the revision: this request does not contain
        `previous_draft` (it is empty), so I cannot verify that only the
        requested change was made and the rest of main.py was left
        intact; also the visible content ends mid-line in the body of
        `fetch_quotes_batch`, so the tail of the file could not be
        inspected.

    The assignment was 4,728 characters of work orders; the customer's
    change and the original brief are 1,217. The difference is what the
    window needs.

    For a FIRST DELIVERY it is the job's own brief -- unchanged, because
    a first delivery is judged against the job's brief and there is
    nothing else to judge it against.
    """
    if not isinstance(spec, dict):
        return ""
    current = brief_contract.brief_text(spec)
    change = str(spec.get("qc_feedback") or "").strip()
    if not change:
        # Not a revision: the job's own brief IS the contract.
        return current
    # The contract the change must keep -- the ORIGINAL brief of the job,
    # never an earlier revision's assignment (see ``_original_brief_of``).
    contract = _original_brief_of(spec) or current
    out: list[str] = [
        "THE CUSTOMER'S CHANGE (in their words -- this is what was asked "
        "for):",
        "",
        change,
    ]
    if contract:
        out += [
            "",
            "--- THE CONTRACT THE CHANGE MUST KEEP (the job's original "
            "brief) ---",
            "",
            contract,
        ]
    # v2.2.385. THE CUSTOMER'S CHANGE IS THE CONTRACT FOR THE FILE.
    #
    # A revision is judged against the customer's change, and the change
    # says what the file must be NOW. A requirement that says the
    # opposite is stale -- it was the crew's own note about the thing
    # the customer has just described.
    #
    # Live proof -- the operator's own Northwind Labs job (48f3ba8f),
    # round 3, 2026-12-01: the reviewer failed a CORRECT data layer
    # because a stale requirement said to read "quoteResponse" and the
    # customer had said not to.
    superseded = list(spec.get("requirements_superseded_by_the_change") or [])
    if superseded:
        out += [
            "",
            "--- SUPERSEDED BY THE CUSTOMER'S CHANGE (these requirements "
            "are STALE: the customer's change above wins) ---",
            "",
        ]
        out += [str(item) for item in superseded]
    out += [
        "",
        "THE CUSTOMER'S CHANGE IS THE CONTRACT FOR THIS FILE. Where a "
        "requirement disagrees with it, the requirement is stale and the "
        "change wins.",
    ]
    return "\n".join(out).strip()


def _job_relative(company_id: str, task_id: str, raw: str) -> str:
    """The ONE path of a declared file: ``jobs/<task_id>/<file>``.

    A declared file can be spelled in several ways -- ``index.html``,
    ``jobs/<task_id>/index.html``, ``workspace/jobs/<task_id>/
    index.html``, or an absolute path -- and the assignment must name
    it ONE way. So every spelling is folded into the workspace-relative
    path the kernel reads.
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    norm, error = paths.normalize_write_path(company_id, task_id, text)
    if error:
        # An absolute path outside the job folder: the kernel knows
        # where the file belongs, so use its NAME in the job folder.
        norm = _norm(text).rstrip("/").split("/")[-1]
    rest = norm
    if rest.startswith("jobs/"):
        parts = rest.split("/")
        rest = "/".join(parts[2:]) if len(parts) > 2 else ""
    elif rest.startswith("workspace/"):
        rest = rest[len("workspace/"):]
        if rest.startswith("jobs/"):
            parts = rest.split("/")
            rest = "/".join(parts[2:]) if len(parts) > 2 else ""
    if not rest:
        return ""
    return paths.job_rel_path(task_id, rest)


def _norm(path: str) -> str:
    """A path as text, with forward slashes."""
    return str(path or "").strip().replace("\\", "/")


def _file_name(declared: str) -> str:
    """The NAME of a declared file, from a name or a path."""
    text = _norm(declared)
    if not text:
        return ""
    return text.split("/")[-1]


#: v2.2.385. THE THINGS A CUSTOMER FORBIDS.
#:
#: A customer who says 'do not look for "quoteResponse" anywhere' has
#: named a thing that must NOT be in the file. A requirement that says
#: the opposite is the wrong thing, stated as a rule -- and the reviewer
#: was given both and failed the file for following the customer.
#:
#: The reader is deliberately narrow: only a QUOTED literal in a
#: sentence that NEGATES it counts. A path in prose ("the endpoint
#: /api/quote/{symbol}") is not a forbidden thing, and neither is a
#: file the customer names ("data/fetcher.py is wrong").
#: A negation marker, as a WORD.
#:
#: v2.2.388. THE MARKERS ARE WORDS, NOT SUBSTRINGS.
#:
#: Live proof -- the operator's own Northwind Labs job (``48f3ba8f``),
#: round 3, measured on the deployed v2.2.387 build, 2026-12-01. The
#: customer wrote:
#:
#:     Reading chart.result[0].regularMarketPrice finds NOTHING, because
#:     the number is one level deeper, under the "meta" key.
#:
#: "nothing" CONTAINS "not" -- so the sentence was read as a NEGATION,
#: and "meta" was marked as a thing the customer FORBIDS. The key the
#: customer was telling the crew to USE became a key the crew must not
#: use, and the crew's own stale requirement (which named "meta" inside
#: "quoteResponse") survived for one more round.
#:
#: So a marker is a WORD: "nothing" is not "not", "stopped" is not
#: "stop", and "cannot" is a contraction of its own.
_NEGATIONS: tuple[str, ...] = (
    "not", "never", "don't", "dont", "do not", "no", "stop", "without",
    "instead of", "rather than", "remove", "drop",
)

#: The markers that carry an inflection of their own: "stop" is also
#: "stopped" and "stopping".
_NEGATION_STEMS: tuple[str, ...] = ("stop", "drop", "remove")

#: The markers that hold their words together.
_NEGATION_PHRASES: tuple[str, ...] = ("cannot", "can not")


def _the_negation_pattern() -> "re.Pattern[str]":
    """ONE pattern for the markers, matched as WORDS.

    v2.2.388. A marker may never be a PART of a longer word, and a
    contraction counts as one ("doesn't", "won't", "cannot").

    The list of markers is ``_NEGATIONS`` -- there is ONE list of the
    things that negate, and the pattern is built from it.
    """
    parts: list[str] = []
    for mark in _NEGATIONS:
        if mark in _NEGATION_STEMS:
            parts.append(re.escape(mark) + r"[a-z]*")
        else:
            parts.append(re.escape(mark))
    parts.extend(re.escape(phrase) for phrase in _NEGATION_PHRASES)
    parts.append(r"[A-Za-z]+n't")
    body = "|".join(parts)
    return re.compile(r"(?<![A-Za-z])(?:" + body + r")(?![A-Za-z])")


#: THE pattern the reader uses.
_NEGATION_MARKERS = _the_negation_pattern()

#: A quoted literal: "like this" or 'like this'.
_QUOTED_LITERAL = re.compile(r"[\"`]([^\"`'\n]{2,80})[\"`]")


def the_terms_the_customer_forbids(text: str) -> list[str]:
    """The things the customer's own words forbid.

    THE reader of "what did the customer say must NOT be there?". Only
    a quoted literal in a sentence that negates it counts, so a path in
    prose and a file name are never mistaken for a forbidden thing.
    """
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?;\n])", str(text or "")):
        lowered = sentence.lower()
        # v2.2.388. The markers are WORDS. "nothing" is not "not".
        if not _NEGATION_MARKERS.search(lowered):
            continue
        for match in _QUOTED_LITERAL.finditer(sentence):
            term = match.group(1).strip()
            if term and term not in out:
                out.append(term)
    return out


def _a_requirement_names(requirement: Any, terms: list[str]) -> bool:
    """True when the requirement names one of the forbidden things."""
    text = str(requirement or "")
    if not text:
        return False
    return any(term and term in text for term in terms)


def _named_target_file(change: str, files: list[str]) -> str:
    """Which file of the deliverable the customer's words are about.

    v2.2.105. A customer who says "In styles.css the .hero-cta rule has
    no width rule" is talking about ``styles.css`` -- and the kernel can
    see that, because the declared set is a short list of file names and
    the customer's words are DATA (never a format string; see v2.2.99).

    The file whose name appears EARLIEST in the change is the one the
    change is about. The ones named later are the ones that must NOT
    change: "every line of index.html and every line of app.js must stay
    exactly as they are" mentions two files and asks for neither.

    Empty when the customer's words name no declared file. Then the
    kernel falls back to the entry file and the assignment says which
    file it is reading as the subject of the change -- so a worker that
    believes otherwise can say so in one line instead of rewriting the
    wrong file.
    """
    text = str(change or "").lower()
    best_name = ""
    best_at = -1
    for declared in files or []:
        name = _file_name(declared)
        if not name:
            continue
        at = text.find(name.lower())
        if at < 0:
            continue
        if best_at < 0 or at < best_at:
            best_name, best_at = name, at
    return best_name


#: v2.2.394. THE WORDS THAT PROTECT A FILE INSTEAD OF NAMING IT.
#:
#: A customer who names three files is usually asking for a change in ONE
#: of them and saying the other two must be left alone -- "In styles.css
#: ... change nothing else: every line of index.html and every line of
#: app.js must stay exactly as they are". A customer who names three files
#: and asks for a change in TWO of them is asking for something a single
#: revision cannot do.
#:
#: So the kernel has to tell the two apart, and the difference is in the
#: sentence the name sits in. These are the phrases that make a sentence
#: a PROTECTION. They are deliberately specific: a bare "not" is not one
#: of them ("the photo does not fill its column" protects nothing).
_PROTECTS_A_FILE = re.compile(
    r"do not (?:change|touch|modify|edit|rewrite|alter)"
    r"|don'?t (?:change|touch|modify|edit|rewrite|alter)"
    r"|must (?:stay|remain|not change|not be changed)"
    r"|(?:stay|remain)s? exactly"
    r"|as (?:they|it) (?:are|is)"
    r"|unchanged|untouched|unmodified"
    r"|already (?:correct|right|fine|good|working|done)"
    r"|leave\b[^.!?;]{0,40}\balone",
    re.IGNORECASE)


def _a_name_position(text: str, name: str) -> int:
    """Where ``name`` is mentioned in ``text``, or -1.

    v2.2.394. A NAME, not a substring: a declared ``data/fetcher.py`` is
    not mentioned by a sentence about ``tests/test_fetcher.py``, and a
    reader that thinks it is would refuse a request that names exactly
    one file. ``_named_target_file`` keeps its own plain search -- its
    behaviour is pinned by the suite -- and this reader is the precise
    one the refusal is built on.
    """
    if not name:
        return -1
    pattern = (r"(?<![A-Za-z0-9_])" + re.escape(name.lower())
               + r"(?![A-Za-z0-9_])")
    match = re.search(pattern, str(text or "").lower())
    return match.start() if match else -1


def the_files_the_customer_names(change: str, files: list[str]) -> list[str]:
    """EVERY declared file the customer's words name, earliest mention first.

    v2.2.394. ``_named_target_file`` answers "which file is this about?"
    and answers it with the file named EARLIEST -- which is right when
    the customer leads with the subject and names the others only to
    protect them, and wrong the moment they do not.

    Live proof -- the operator's own Northwind Labs job (``345e8da2``),
    measured on the deployed v2.2.393 build, 2026-12-05. The customer's
    change request said ``frontend/index.html`` was already correct and
    asked for two OTHER files to be fixed. The kernel picked
    ``index.html`` because it was named first, dispatched a revision
    whose brief said "The customer asked for a change in index.html.
    THAT is the file you write", forbade the worker from touching the two
    files that were actually broken, spent four minutes of model time,
    and delivered a package with both defects still in it.

    This reader does not choose. It lists, so the caller can see whether
    there is one answer or several.
    """
    text = str(change or "")
    found: list[tuple[int, str]] = []
    for declared in files or []:
        name = _file_name(declared)
        if not name:
            continue
        at = _a_name_position(text, name)
        if at < 0:
            continue
        found.append((at, name))
    found.sort(key=lambda pair: pair[0])
    out: list[str] = []
    for _at, name in found:
        if name not in out:
            out.append(name)
    return out


def the_files_the_customer_protects(change: str, files: list[str]) -> set[str]:
    """The declared files the customer's words say to LEAVE ALONE.

    v2.2.394. A file named only inside a sentence that protects it is not
    a candidate for the change -- so a request that names three files and
    protects two of them still has exactly one answer, and the request
    that asks for two changes is the one that gets refused.
    """
    protected: set[str] = set()
    names = the_files_the_customer_names(change, files)
    if not names:
        return protected
    # A sentence ends at its punctuation FOLLOWED BY SPACE (or a newline).
    # Splitting on the punctuation alone cuts a file name in half -- the
    # "." in "styles.css" and in ".hero-media" is not the end of a
    # sentence, and a splitter that thinks it is never finds the name in
    # the sentence that protects it.
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", str(change or "")):
        if not _PROTECTS_A_FILE.search(sentence):
            continue
        for name in names:
            if _a_name_position(sentence, name) >= 0:
                protected.add(name)
    return protected


def _resolve_target(change: str, files: list[str], target: str = "") -> str:
    """The file of the deliverable the customer's change is about.

    ONE answer, asked in ONE place: the target the caller gave wins,
    otherwise the file the customer's words name first. Both the brief
    and the spec read it from here, so they cannot disagree about which
    file the change is in.
    """
    name = _file_name(target)
    if name:
        return name
    return _named_target_file(change, files)


def the_target_path(spec: dict[str, Any], task_id: str = "") -> str:
    """The PATH of the file a revision is about, relative to the job folder.

    ONE reader of that question. ``""`` when the file cannot be found.

    v2.2.374. A revision carries its target as a NAME, because the
    customer's words name a file by its name -- and every reader that
    needed the FILE rebuilt the path as ``jobs/<id>/<name>``. That is
    the wrong path for every file that lives in a SUBFOLDER, and it was
    wrong in THREE readers at once:

    * the dispatch gave the worker no current content, because the draft
      path it looked for was not there;
    * the QC's "has the change been made?" check compared a file that is
      not there, and a file that is not there reads as "unchanged" --
      so a revision that had done the work was judged as work not done;
    * the revision's own ``output_path`` was the file of whichever piece
      the fallback picked, so the QC judged one file while the worker
      wrote another.

    Live proof -- the customer's own round-3 job (``48f3ba8f``), whose
    change was about ``data/fetcher.py``: the draft path became
    ``jobs/<id>/fetcher.py``, which does not exist.

    So the path is resolved ONCE, against the DECLARED set -- which
    carries the paths -- and every reader asks this one.
    """
    spec = spec if isinstance(spec, dict) else {}
    target = str(spec.get("target_file") or "").strip()
    declared: list[str] = []
    try:
        contract = spec.get("deliverable_spec") or {}
        if isinstance(contract, dict):
            declared = [str(f) for f in (contract.get("required_files") or [])]
    except Exception:  # noqa: BLE001 -- a reader must never crash
        declared = []
    if not target:
        try:
            target = _named_target_file(str(spec.get("qc_feedback") or ""),
                                        declared)
        except Exception:  # noqa: BLE001
            target = ""
    if not target:
        return ""
    name = _file_name(target)
    if not name:
        return ""
    for declared_file in declared:
        if _file_name(declared_file) != name:
            continue
        for spelling in (str(declared_file),
                         _norm(declared_file)[len("workspace/"):]
                         if _norm(declared_file).startswith("workspace/")
                         else ""):
            if not spelling:
                continue
            rel = paths.job_relative_name(spelling, str(task_id or ""))
            if rel:
                return rel
    return ""


def _revision_brief(change: str, out_path: str, files: list[str],
                    context: str, live: int, company_id: str = "",
                    task_id: str = "", target: str = "") -> str:
    """The assignment a revision worker reads, in the order it reads it.

    1. the customer's change, in their words -- FIRST;
    2. the ONE path to write, and that it is the path the current
       version is already on;
    3. that the current content is already in the message and on disk,
       so the worker does not go looking for it;
    4. that the KERNEL builds the archive and the manifest, so the
       worker writes the deliverable files and nothing else;
    5. that only the requested change is to be made;
    6. what to do when the thing the customer names is NOT there.

    The original brief follows, labelled as context: it is what the
    deliverable is measured against, and the QC reads it too.

    The path is stated ONE way and then, once, in full. Live proof: the
    Tico Coffee job ``fd52ea79``. The revision worker was handed an
    assignment that still carried the absolute job path from the
    inherited brief, wrote there three times, and the job could not
    ship -- the kernel was reading a different folder. So the
    assignment now says, in order: the RELATIVE path the ``write_file``
    tool expects (``jobs/<task_id>/<file>``), the same folder spelled
    out in full (so a worker that resolves it absolutely lands in the
    right place), and that there is no other copy of the files and no
    other path to write to.

    v2.2.105: the ONE path is the file the CUSTOMER NAMED, not the
    entry file. Live proof: the same Tico job, a second time. The
    customer asked for a change in ``styles.css`` ("In styles.css the
    .hero-media rule has no width rule"), the assignment said "WRITE TO
    THIS ONE PATH: jobs/<task>/index.html", and the worker dutifully
    rewrote ``index.html`` -- four times, once per revision attempt --
    and never touched the file the change was about. Three change
    requests failed that way and the customer got nothing.

    So the assignment now says which file the change is about, and it
    no longer contradicts itself: it used to say "WRITE TO THIS ONE
    PATH" and then, a few lines later, "The deliverable is a SET of
    files. Write EVERY one of them". A worker that reads both writes
    the entry file. The other files are now named as the ones that must
    NOT change.
    """
    out: list[str] = []
    out.append("THE CUSTOMER'S CHANGE (in their words -- this is the job):")
    out.append("")
    out.append(str(change or "").strip())
    out.append("")
    out.append("--- REVISION OF THE DELIVERED VERSION ---")
    out.append("")
    target_name = _resolve_target(change, files, target)
    entry = _job_relative(company_id, task_id, out_path)
    if target_name:
        # The path of the file the change is ABOUT, not the entry file.
        for declared in files or []:
            if _file_name(declared) == target_name:
                entry = _job_relative(company_id, task_id, declared) or entry
                break
    if not entry and files:
        entry = _job_relative(company_id, task_id, files[0])
    if target_name:
        out.append("1. WRITE TO THIS ONE PATH -- the file the customer's "
                   "change is about, at the SAME path the current version "
                   "is on:")
    else:
        out.append("1. WRITE TO THIS ONE PATH -- the SAME path the current "
                   "version is on:")
    out.append("")
    if entry:
        out.append("   " + entry)
    else:
        out.append("   jobs/%s/<file> -- the same path the current version "
                   "is on" % (task_id or "<task_id>"))
    if target_name:
        out.append("")
        out.append("   The customer asked for a change in %s. THAT is the "
                   "file you write. It is already on disk at the path "
                   "above -- change it in place and write it back to the "
                   "same path." % target_name)
    out.append("")
    out.append("   That is the path the write_file tool expects: it is "
               "relative to the company's workspace folder, and the "
               "workspace folder is where the files already are.")
    if company_id and task_id:
        out.append("")
        out.append("   The same folder, in full: "
                   + str(paths.job_dir(company_id, task_id)))
    out.append("")
    out.append("   There is NO other copy of these files and NO other path "
               "to write to. The kernel reads exactly this folder and "
               "nothing else, so a file written anywhere else does not "
               "exist as far as the kernel is concerned.")
    if files:
        out.append("")
        out.append("   The deliverable is a SET of files, and the others "
                   "are already on disk. Do NOT rewrite them:")
        for declared in files:
            relative = _job_relative(company_id, task_id, declared)
            if not relative:
                continue
            name = _file_name(declared)
            if target_name and name == target_name:
                out.append("     - %s   <-- THE FILE TO WRITE" % relative)
            else:
                out.append("     - %s   (leave it exactly as it is)"
                           % relative)
        out.append("")
        out.append("   Write ONLY the file named above. Writing the others "
                   "again is not a revision: it is a rewrite the customer "
                   "did not ask for, and it is what made every earlier "
                   "attempt at this change fail.")
    out.append("")
    out.append("2. THE CURRENT CONTENT IS ALREADY IN THIS MESSAGE:")
    out.append("")
    out.append("   - the delivered text is in this message as `previous_draft`;")
    out.append("   - it is already on disk at the path above.")
    out.append("")
    out.append("   Do NOT go looking for it. Do not list directories, hash "
               "files, compare copies or run python to inspect the "
               "workspace: there is nothing to find, and the time spent "
               "looking is time the change does not get written.")
    out.append("")
    out.append("   There is ONE job folder -- the one the path above names. "
               "If you find another copy of these files somewhere else, "
               "ignore it: it is not what the kernel reads, and comparing "
               "the two is time the change does not get written.")
    out.append("")
    out.append("3. THE KERNEL BUILDS THE PACKAGE:")
    out.append("")
    out.append("   The kernel builds deliverable.zip and "
               "deliverable.zip.manifest.json itself, at delivery, from "
               "the files you write. Write ONLY the deliverable files "
               "named above. NEVER write a zip, an archive, a manifest, "
               "or a second copy of the files anywhere else.")
    out.append("")
    out.append("4. MAKE ONLY THE REQUESTED CHANGE:")
    out.append("")
    out.append("   Everything else stays exactly as it is. No rebuild, no "
               "restructure, no rename, no new file, no improvements -- "
               "change what the customer asked for and nothing else.")
    if live:
        out.append("   This is version %d of the deliverable; version %d "
                   "stays downloadable for the customer." % (live + 1, live))
    out.append("")
    out.append("5. IF WHAT THEY NAMED IS NOT THERE:")
    out.append("")
    if target_name:
        out.append("   If the thing the customer named is NOT in %s, it is "
                   "not there. Do NOT go looking for it: do not re-read the "
                   "file, do not read the other files of the set, and do "
                   "not run python to search the workspace for it. Say so "
                   "in ONE line -- that it is not there -- and change "
                   "nothing. Everything else stays exactly as it is."
                   % target_name)
    else:
        out.append("   If the thing the customer named is NOT in the file "
                   "you are given, it is not there. Do NOT go looking for "
                   "it: do not re-read the file, do not read the other "
                   "files of the set, and do not run python to search the "
                   "workspace for it. Say so in ONE line -- that it is not "
                   "there -- and change nothing. Everything else stays "
                   "exactly as it is.")
    if context:
        out.append("")
        out.append(CONTEXT_HEADING)
        out.append("")
        out.append(context)
    return "\n".join(out).strip() + "\n"


def _revision_spec(old_spec: dict[str, Any], change: str, out_path: str,
                   live: int, company_id: str = "",
                   task_id: str = "", target: str = "") -> dict[str, Any]:
    """The spec a revision piece is dispatched with.

    The KEYS other code reads are all still there -- ``revision_of``,
    ``change_request``, ``qc_feedback``, ``output_path``,
    ``deliverable_spec``, ``requirements``, ``shared_brief`` -- and the
    BRIEF is replaced by the focused assignment.

    v2.2.101 adds ONE key: ``base_version``, the delivered version this
    revision was asked against. Nothing else is changed.

    v2.2.105 adds ONE more: ``target_file``, the file of the deliverable
    the customer's change is about. It is what the assignment points the
    worker at, and it is what the QC judges the change against.

    And ONE more still: ``original_brief``, the brief of the JOB,
    captured here before the brief is replaced by the assignment. The
    context of a revision is read from it, so the second change request
    on a job shows the original brief and not the first revision's
    assignment.

    The contract is preserved STRUCTURALLY (the file set, the entry
    point, the required sections), so the QC can still check the
    deliverable against it without the original wording.
    """
    spec = dict(old_spec or {})
    # The ORIGINAL brief -- the job's own brief, never a revision
    # assignment.
    #
    # The brief of a job is REPLACED by the assignment of a revision
    # (that is the work order), so reading the current brief as "the
    # original" reads the LAST revision's assignment once there has
    # been one -- and the assignment is nested inside the assignment.
    # Live proof: the Tico Coffee job (``fd52ea79``). The second
    # change request produced an assignment of 11,030 characters with
    # the customer's change in it TWICE, and the worker spent eighteen
    # model iterations reading files instead of making the one edit.
    original_brief = _original_brief_of(spec)
    contract = brief_contract.contract_for(spec)
    sections = brief_contract.spec_required_sections(spec)

    # What the deliverable IS: context for the QC, with the lines about
    # the kernel's own work -- and every absolute job path -- removed.
    #
    # The CAPTURED original is the stripped brief: the whole spec is
    # dispatched to the worker, so a key that kept the kernel's own
    # instructions ("Mirror the same ...", "workspace/jobs/...") would
    # put them back in front of the worker -- the exact trap
    # ``_strip_kernel_owned`` exists to remove.
    original_brief = _strip_kernel_owned(original_brief)
    context = original_brief
    assignment = _strip_kernel_owned(str(spec.get("assignment") or ""))
    if assignment:
        context = (context + "\n\n" + assignment).strip() if context \
            else assignment

    files: list[str] = []
    if contract:
        files = [str(f) for f in (contract.get("required_files") or [])]

    # v2.2.105: WHICH FILE the change is about.
    #
    # The target the customer named wins. Otherwise the file whose name
    # appears FIRST in the customer's words wins -- the customer's change
    # is the first thing the assignment shows them, so the file they name
    # first is the one they are talking about.
    target_name = _resolve_target(change, files, target)
    if not target_name:
        target_name = _named_target_file(change, files)

    spec["brief"] = _revision_brief(change, out_path, files, context, live,
                                    company_id=company_id, task_id=task_id,
                                    target=target_name)
    # The ORIGINAL brief is captured ONCE, here, under its own key --
    # the moment the brief of the job is replaced by the work order.
    #
    # It is what the deliverable IS, and what the QC measures against,
    # so it has to survive the replacement. And the NEXT change
    # request reads it from here: the context of a revision is always
    # the brief of the JOB, never an earlier revision's assignment.
    if original_brief:
        spec[ORIGINAL_BRIEF_KEY] = original_brief
    if target_name:
        spec["target_file"] = target_name

    # v2.2.101: WHICH delivered version this revision was asked against.
    #
    # The spec said what to change, but not what it was changing FROM --
    # so a later consistency check had nothing to compare the result
    # with. The base version is the version the customer had when they
    # asked: ``version_files(company_id, task_id, base_version)`` is the
    # BEFORE, and the job folder is the AFTER.
    #
    # Live symptom: a customer asked to add ``width: 100%`` to a
    # ``.hero-media`` rule that the delivered page does not have. A check
    # that does not know which version was being changed cannot tell that
    # from a revision that broke a rule the delivered version had.
    try:
        spec["base_version"] = int(live)
    except (TypeError, ValueError):
        spec["base_version"] = 0

    # The inherited brief keys are gone: the new brief replaces them,
    # and a second copy of the old wording is the trap this fixes.
    for key in ("text", "assignment", "prompt"):
        spec.pop(key, None)
    if contract:
        spec["deliverable_spec"] = contract
    if sections and not spec.get("required_sections"):
        spec["required_sections"] = sections
    for key in ("requirements", "shared_brief"):
        value = spec.get(key)
        if isinstance(value, str) and value:
            spec[key] = _strip_kernel_owned(value)

    # v2.2.89: the inherited requirements are the PREVIOUS change's WORK
    # LIST, and the worker read them as a work list.
    #
    # Live proof: the Tico Coffee job (fd52ea79). The customer's change
    # was "the hero image is not centred". The inherited requirements
    # said "apply .container in BOTH index.html and styles.css, rename
    # .primary-nav, ensure .farm-card matches..." -- the class-name
    # fixes the PREVIOUS revision had already made. The worker went
    # looking for mismatches that no longer existed, read the same
    # stylesheet four times, and ran out of budget without writing.
    #
    # The information is worth keeping -- the QC needs to know what the
    # delivered version already satisfies, so a change cannot quietly
    # break it. But it has to be LABELED, because a list of things to
    # preserve and a list of things to do look identical until you are
    # told which one you are reading.
    req = spec.get("requirements")
    if isinstance(req, str) and req.strip():
        spec["requirements"] = (
            paths.REVISION_REQUIREMENTS_LABEL
            + "\n"
            "(These were the previous revision's work; they are DONE. The "
            "work now is ONLY the customer's change, above. The lines "
            "below are what you must NOT break.)\n\n"
            + req.strip())

    # The inherited risks describe the previous revision's failure
    # ("QC failed ONLY on class/selector mismatches", "the two job
    # directories"). Both send the worker looking for something that is
    # not there. So the revision gets risks that are TRUE of it, and the
    # old ones stay available under a labelled key for the QC.
    old_risks = spec.get("risks")
    if isinstance(old_risks, str) and old_risks.strip():
        spec["previous_risks"] = old_risks.strip()
    spec["risks"] = (
        "RISKS FOR THIS REVISION:\n"
        "- The delivered version ALREADY satisfies the previous "
        "requirements. The risk now is BREAKING something while making "
        "the change -- not failing to meet them.\n"
        "- The previous worker on this job ran out of model budget "
        "investigating. Keep the work surgical: edit the files that are "
        "already there, in place, and write them.\n"
        "- There is ONE job folder. Write the files where they already "
        "are. If you find another copy of them somewhere else, ignore it: "
        "it is not what the kernel reads.")
    return spec


def refresh_revision_spec(spec: dict[str, Any], company_id: str = "",
                           task_id: str = "", store: Any = None) -> dict[str, Any]:
    """Re-render a revision's assignment from the contract it was made from.

    v2.2.106. The assignment a revision worker reads is DERIVED: it is
    the customer's words, the declared file set, the delivered version
    and the base version, rendered into one piece of text. The CONTRACT
    is what the customer asked for; the rendering is the kernel's
    current rules for how to say it.

    A revision piece therefore carries a rendering that can go STALE.
    Live proof: the Tico Coffee job (``fd52ea79``). The revision piece
    ``0c62cfaa`` was created before v2.2.105, so its assignment said
    "WRITE TO THIS ONE PATH: index.html" and "Write EVERY one of them"
    -- while the customer had asked for a change in ``styles.css``. The
    stall watchdog re-asked the piece with that SAME stored spec, so
    the worker was told the wrong thing again on every re-ask, and the
    job could neither ship nor fail.

    The re-dispatch republishes the stored spec, so the stale rendering
    was permanent. This function makes the re-dispatch re-render it:
    the CONTRACT (the customer's words, the file set, the base version)
    is unchanged, and only the wording is brought up to date.

    The spec is returned UNCHANGED when it is not a revision, or when
    the pieces it needs are missing -- a re-render that cannot be
    faithful must not guess.
    """
    spec = dict(spec or {})
    if not str(spec.get("revision_of") or ""):
        return spec
    change = str(spec.get("qc_feedback") or "")
    if not change:
        return spec
    out_path = str(spec.get("output_path") or "")
    live = base_version_of(company_id, task_id, spec)
    if live <= 0:
        try:
            live = int(spec.get("base_version") or 0)
        except (TypeError, ValueError):
            live = 0

    # The ORIGINAL spec -- the one the revision was made from. It holds
    # the brief the customer delivered against, which is what the
    # assignment shows as CONTEXT.
    original: dict[str, Any] = {}
    if store is not None:
        try:
            base = store.get_subtask(str(spec.get("revision_of") or ""))
        except Exception:  # noqa: BLE001
            base = None
        base_spec = getattr(base, "spec", None)
        if isinstance(base_spec, dict) and base_spec:
            original = base_spec
    if not original:
        # Without the original there is no brief to show as context, but
        # the contract is still here (``deliverable_spec``). The old
        # assignment is NOT reused as context: it is the thing being
        # replaced.
        original = {k: v for k, v in spec.items() if k != "brief"}

    try:
        fresh = _revision_spec(
            original, change, out_path, live, company_id=company_id,
            task_id=task_id, target=str(spec.get("target_file") or ""))
    except Exception:  # noqa: BLE001
        return spec
    for key in ("revision_of", "change_request", "output_path"):
        if spec.get(key):
            fresh[key] = spec[key]
    fresh["qc_feedback"] = change
    # The CONTRACT is never re-derived from thin air: if the original
    # did not carry one, the revision's own contract stays. A re-render
    # that silently dropped the file set would break the QC.
    for key in ("deliverable_spec", "required_sections"):
        if not fresh.get(key) and spec.get(key):
            fresh[key] = spec[key]
    return fresh


# ---- opening a change -----------------------------------------------------

def _deliverable_subtask(tasks: Any, task_id: str,
                         target: str = "") -> Any:
    """The subtask that produced the deliverable, for a revision.

    The one marked ``final`` and passed is the one the customer
    received. If the customer named a file, the subtask that wrote it
    wins.
    """
    try:
        subs = tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        subs = []
    from .task import SubtaskState

    def _is_passed(s: Any) -> bool:
        state = getattr(s, "state", None)
        if state == SubtaskState.PASSED:
            return True
        return str(getattr(state, "value", state) or "") == "passed"

    passed = [s for s in subs if _is_passed(s)]
    if target:
        want = str(target).replace("\\", "/").lstrip("/")
        for s in passed:
            # v2.2.285. ONE reader: a spec that is not a dict is an
            # empty spec. (The local list used to be named ``paths``
            # and shadowed the module -- so the reader had to be
            # reached another way, which is how the bare ``.get``
            # survived here.)
            owned = [str(getattr(s, "deliverable_path", "") or ""),
                     str(paths.piece_spec(s).get("output_path") or "")]
            for p in owned:
                if p and p.replace("\\", "/").lstrip("/").endswith(want):
                    return s
    finals = [s for s in passed if getattr(s, "final", False)]
    if finals:
        return finals[-1]
    if passed:
        return passed[-1]
    return None


def _the_piece_that_produced(tasks: Any, task_id: str,
                              rel: str) -> Any:
    """THE PIECE THAT PRODUCED A NAMED FILE. v2.2.383.

    The newest piece that named that file -- whatever its state.

    v2.2.374 made a revision carry the PATH of the file the customer
    named. This makes it carry the PIECE that produced that file, so the
    revision is built on the file's own history: its contract and its
    chain.

    Live proof -- the operator's own Northwind Labs job (``48f3ba8f``),
    round 3, measured on the deployed v2.2.382 build on 2026-12-01. The
    customer's data layer (``data/fetcher.py``) shipped WITHOUT the QC
    ever passing it, so it has NO passed piece, and the fallback above
    handed over a piece for ``server/main.py``. The revision was built on
    it: the worker's requirements said "Output:
    jobs/<id>/server/main.py" and "Exposes /api/quote/{symbol}", while
    the brief said to write ``data/fetcher.py``.

    A file that shipped without being certified still has a piece that
    produced it, and a change about that file is a revision OF that
    piece.

    One reader: ``paths.the_pieces_that_named``.
    """
    if not rel:
        return None
    try:
        owners = paths.the_pieces_that_named(tasks, task_id, rel)
    except Exception:  # noqa: BLE001 -- a reader must never crash
        return None
    for owner in owners or []:
        return owner
    return None


async def open_change_request(
    company_id: str,
    task_id: str,
    text: str,
    kind: str = KIND_CHANGE,
    requested_by: str = "OWNER",
    target: str = "",
    tasks: Any = None,
    bus: Any = None,
    store: ChangeRequestStore | None = None,
) -> dict[str, Any]:
    """Record a request against a finished job, and act on it.

    Returns a dict with the change request and what the kernel decided
    to do with it. On refusal it returns ``{"error": ...}`` and changes
    nothing -- a refusal must never look like a delivery.
    """
    body = str(text or "").strip()
    if not body:
        return {"error": "a change request needs a description"}
    kind = str(kind or KIND_CHANGE).strip().lower()
    if kind not in (KIND_CHANGE, KIND_QUESTION):
        return {"error": f"unknown kind: {kind}"}
    if tasks is None:
        return {"error": "no task store"}
    task = tasks.get(task_id)
    if task is None:
        return {"error": f"job {task_id} not found"}

    from .task import TaskState

    if kind == KIND_CHANGE and task.state not in TaskState.terminal():
        return {"error": ("the job is still running -- wait for it to "
                           "ship before asking for a change")}

    st = store or store_for(company_id)
    cr = ChangeRequest(
        id=str(uuid.uuid4()),
        task_id=task_id,
        kind=kind,
        text=body,
        requested_by=str(requested_by or "OWNER"),
        created_at=time.time(),
        status=STATUS_OPEN,
        target=str(target or ""),
    )

    if kind == KIND_QUESTION:
        st.add(cr)
        await _ask_the_ceo(company_id, task, cr, bus)
        cr.status = STATUS_WORKING
        st.save(cr)
        return {"change_request": cr.to_dict(), "action": "asked the CEO",
                "version": 0}

    # ---- a change: version the deliverable and revise it ----
    sub = _deliverable_subtask(tasks, task_id, target)
    if sub is None:
        return {"error": ("this job has no delivered work to change -- "
                           "ask a question instead")}

    # v2.2.100. Reconcile FIRST: the snapshots of failed attempts and the
    # requests that never reached the worker are cleaned up before the
    # version number is read, so the customer is told the version they
    # actually have.
    reconcile_versions(company_id, task_id)

    live = current_version(company_id, task_id)

    # The revision subtask. The kernel creates it -- the customer asked
    # for a change, and making the CEO and the COO agree that a change
    # is a change is how the job used to stall.
    from .task import Subtask, SubtaskState

    old_spec = dict(getattr(sub, "spec", None) or {})
    out_path = (str(old_spec.get("output_path") or "")
                or str(getattr(sub, "deliverable_path", "") or ""))
    # The ONE path. An inherited spec that named an ABSOLUTE path is a
    # second answer to "where does this file live" -- and the pin the
    # kernel writes with would then point outside the folder the kernel
    # reads. So an absolute path is folded into the workspace-relative
    # one; a relative path is left exactly as it was.
    if out_path and paths._is_absolute(out_path):
        out_path = _job_relative(company_id, task_id, out_path) or out_path
    # The spec the worker is dispatched with is FOCUSED: the change
    # first, the one path to write, and nothing that could be mistaken
    # for a job to investigate. The brief's content survives as
    # labelled context (see ``_revision_spec``).
    #
    # v2.2.105: the file the change is ABOUT.
    #
    # The customer names it -- "In styles.css the .hero-cta rule has no
    # width rule" -- and the kernel used to point the worker at the
    # ENTRY file instead, so the worker rewrote index.html and never
    # touched styles.css. Three change requests on the live Tico job
    # failed exactly that way.
    #
    # So: the target the caller gave wins; otherwise the file the
    # customer's words name FIRST wins. The declared set is the list of
    # file names, so the customer's words are matched against it.
    declared: list[str] = []
    try:
        contract = brief_contract.contract_for(old_spec)
        if contract:
            declared = [str(f) for f in (contract.get("required_files") or [])]
    except Exception:  # noqa: BLE001
        declared = []
    target_file = str(target or "").strip()
    if not target_file:
        # v2.2.394. THE KERNEL DOES NOT GUESS WHICH FILE THE CHANGE IS IN.
        #
        # A change request is applied to ONE file, and a revision's brief
        # forbids the worker from touching any other. So when the
        # customer's words name several declared files and more than one
        # of them is a candidate, there is no honest answer: picking one
        # spends the model on a guess, forbids the rest, and delivers a
        # package the customer believes was fixed.
        #
        # Live proof -- the operator's own Northwind Labs job
        # (``345e8da2``), measured on the deployed v2.2.393 build,
        # 2026-12-05: a request naming ``frontend/index.html`` (already
        # correct), ``tests/test_fetcher.py`` and ``packaging/build.py``
        # was applied to ``index.html``, and both real defects shipped
        # again. The same job's next three requests each named ONE file
        # through ``target`` and every one of them landed correctly.
        #
        # A refusal changes nothing and never looks like a delivery: the
        # customer is told which files their words named and asked to name
        # the one to change.
        _named = the_files_the_customer_names(body, declared)
        if len(_named) > 1:
            _protected = the_files_the_customer_protects(body, declared)
            _candidates = [n for n in _named if n not in _protected]
            if len(_candidates) != 1:
                return {
                    "error": (
                        "this change request names %d files of the "
                        "deliverable and a revision changes ONE file: %s. "
                        "Send one change request per file and say which "
                        "file it is about (the 'target' field), so the "
                        "kernel does not have to guess -- a guess rewrites "
                        "a file you did not ask for and leaves the broken "
                        "ones alone."
                        % (len(_named), ", ".join(_named)))
                }
            target_file = _candidates[0]
        else:
            target_file = _named_target_file(body, declared)
    # v2.2.383. The PATH of the file the customer named, when there is
    # one. A request that names no file leaves it empty, and then the
    # fallback piece is the right one.
    rel = ""
    if target_file:
        # The request records it, so the customer's Changes panel shows
        # WHICH file the change was about.
        cr.target = target_file
        # v2.2.374. THE REVISION IS ABOUT THIS FILE, so this is the file
        # it writes and the file the QC judges.
        #
        # The piece the fallback picked may own a DIFFERENT file: a file
        # whose QC never passed has NO passed piece, and the fallback
        # then hands over whichever piece did pass. A revision that
        # writes one file and is judged on another is a change that can
        # never succeed -- and it is the change the customer asked for.
        rel = the_target_path(
            {"target_file": target_file,
             "deliverable_spec": {"required_files": declared},
             "qc_feedback": body},
            str(task_id or ""))
        if rel:
            out_path = paths.job_rel_path(str(task_id or ""), rel)
    # v2.2.383. THE REVISION IS BUILT ON THE PIECE THAT PRODUCED THE FILE
    # THE CUSTOMER NAMED.
    #
    # The path is right (v2.2.374), but the PIECE was not: the fallback
    # above picks a PASSED piece, and a file whose QC never passed it has
    # no passed piece -- so the fallback handed over a piece for ANOTHER
    # file, and the revision inherited that file's contract and that
    # file's chain. The worker was handed "Output:
    # jobs/<id>/server/main.py" and "Exposes /api/quote/{symbol}" in a
    # work order that said to write data/fetcher.py.
    #
    # Live proof -- the operator's own Northwind Labs job (48f3ba8f),
    # round 3, measured on the deployed v2.2.382 build, 2026-12-01: the
    # customer's data layer shipped WITHOUT the QC ever passing it.
    #
    # So the piece that produced the NAMED file is the piece the
    # revision replaces, and the contract of that file is the contract
    # the revision carries.
    if rel:
        owner = _the_piece_that_produced(tasks, task_id, rel)
        if owner is not None:
            sub = owner
            contract = paths.the_contract_of_a_file(tasks, task_id, rel)
            if contract:
                old_spec["requirements"] = list(contract)
    # v2.2.385. THE CUSTOMER'S CHANGE SUPERSEDES THE REQUIREMENT IT
    # CONTRADICTS.
    #
    # The revision carries the file's contract (v2.2.383) -- and that
    # contract is the CREW's statement of what the file must be. When
    # the customer says the file is WRONG, the crew's requirement that
    # says the wrong thing is part of what is wrong.
    #
    # Live proof -- the operator's own Northwind Labs job (48f3ba8f),
    # round 3, measured on the deployed v2.2.384 build, 2026-12-01. The
    # crew wrote a CORRECT data layer: it read Yahoo's answer where
    # Yahoo puts it (chart.result[0].meta), and the kernel's own endpoint
    # check answered 200 with a real price. The reviewer REFUSED it:
    #
    #   "_extract_quote reads from payload["chart"]["result"][0]["meta"],
    #    but requirement Must-have 1 requires nesting under
    #    .get("quoteResponse", {}).get("result")[0]["meta"]"
    #
    # The reviewer was given TWO contracts and failed the file for
    # following the CUSTOMER. The requirement was the crew's own note
    # about the bug the customer had just described -- it was the wrong
    # thing, stated as a rule.
    #
    # So a requirement that names a thing the customer's change forbids
    # is not carried as a requirement: the customer's words are the
    # contract for the file they are about.
    forbidden = the_terms_the_customer_forbids(body)
    if forbidden:
        kept = [r for r in list(old_spec.get("requirements") or [])
                if not _a_requirement_names(r, forbidden)]
        dropped = [r for r in list(old_spec.get("requirements") or [])
                   if _a_requirement_names(r, forbidden)]
        old_spec["requirements"] = kept
        if dropped:
            old_spec["requirements_superseded_by_the_change"] = list(dropped)
    old_spec = _revision_spec(old_spec, body, out_path, live,
                              company_id=company_id, task_id=task_id,
                              target=target_file)
    old_spec["revision_of"] = sub.id
    old_spec["change_request"] = cr.id
    old_spec["qc_feedback"] = body
    old_spec["change_note"] = (
        "The customer asked for a change to the delivered work:\n\n"
        f"{body}\n\n"
        "Make the change and keep everything else that was approved. "
        # v2.2.99: f-strings, NOT %-formatting.
        #
        # The %-formatting was applied to the WHOLE concatenated string --
        # which includes the CUSTOMER'S TEXT. So a customer who asked
        # for "add width: 100%" crashed the request with
        # "ValueError: unsupported format character '''" and the whole
        # Changes area answered 500. The customer's words are data, not
        # a format string.
        f"This is version {live + 1} of the deliverable; version {live} "
        "stays downloadable.")
    if out_path:
        old_spec["output_path"] = out_path

    # v2.2.100: the side effects come AFTER the computation.
    #
    # The snapshot and the request record are what the customer's Changes
    # panel shows and what the version counter counts. If anything above
    # had raised, the request would have existed with no work behind it
    # -- which is exactly the zombie the live Tico job had after the
    # %-format crash: a request the customer could see, that nobody was
    # working on, that consumed a version number.
    #
    # So: build the whole assignment FIRST, then commit to it.
    copied = snapshot_version(company_id, task_id, live)
    cr.version = live + 1
    st.add(cr)

    # v2.2.286. THE PIECE THAT IS BORN HERE MUST BE OWNED BY A ROLE
    # THAT CAN WRITE.
    #
    # This copies the ORIGINAL piece's role onto the revision. When the
    # original was owned by a role that cannot write -- the live
    # LumiGreet job had pieces owned by QC, the REVIEWER -- the
    # revision is owned by it too, and a revision owned by a role that
    # cannot write can never change the file it owns. So the hand-over
    # gate refuses it, the job re-plans it, and the job spins.
    #
    # The role is therefore re-read: the original when it can write, and
    # otherwise a role this company staffs that can.
    try:
        from .tools import writable_role_for
        _live_roles: list[str] = []
        try:
            _live_roles = [str(r) for r in (bus.live_roles() or [])]
        except Exception:  # noqa: BLE001
            _live_roles = []
        _assigned_to = writable_role_for(
            _live_roles, str(getattr(sub, "assigned_to", "") or "Programmer"))
    except Exception:  # noqa: BLE001
        _assigned_to = str(getattr(sub, "assigned_to", "") or "Programmer")

    new_sub = Subtask.new(
        parent_id=task_id,
        assigned_to=_assigned_to,
        title="%s (customer change)" % str(getattr(sub, "title", "") or "the work"),
        spec=old_spec,
        final=bool(getattr(sub, "final", False)),
        supersedes=sub.id,
    )
    new_sub.state = SubtaskState.READY
    new_sub.deliverable_path = out_path
    tasks.save_subtask(new_sub)
    cr.subtask_id = new_sub.id
    cr.status = STATUS_WORKING

    # The job re-opens. This is the EXPLICIT reopening -- force=True,
    # because the job is terminal and this is the one path allowed to
    # say so.
    task.transition(TaskState.IN_PROGRESS, by="OWNER", force=True,
                    note=("re-opened by change request %s (%s)"
                          % (cr.id[:8], body[:80])))
    tasks.save(task)

    # v2.2.388. A CHANGE REQUEST IS A NEW ATTEMPT.
    #
    # The re-plan counter (v2.2.290) is DURABLE, and it must be: a cap
    # that resets on a restart is not a cap. But a durable cap that
    # survives a REVIVE is a cap that has already been spent (v2.2.299
    # says the counter belongs to the ATTEMPT, not to the job's id for
    # ever) -- and a change request IS a new attempt: the customer asked
    # for the work to be done again.
    #
    # Live proof -- the operator's own Northwind Labs job (48f3ba8f),
    # round 3, measured on the deployed v2.2.387 build, 2026-12-01. The
    # gate asked the COO to re-plan three times ("ask 1 of 3" at 09:51:58,
    # "ask 2 of 3" at 09:57:00, "ask 3 of 3" at 10:02:02), the cap ended
    # in a STATE and the job FAILED -- and a change request brought the
    # job back to life with the count still spent. So the NEXT failure
    # produced NO ask at all: the job was alive and mute. It could not
    # ship (the piece was still owed) and it could not be asked about
    # (the count was past the cap).
    #
    # The reset is the SAME one the customer's resume does, and it MUST
    # NOT RAISE: a change request that raises here would lose the
    # customer's request -- the class of bug this project keeps meeting.
    try:
        from .bus import _start_a_new_attempt
        _start_a_new_attempt(bus, task_id)
    except Exception:  # noqa: BLE001
        log.exception("change request %s: could not start a new attempt "
                      "for job %s", cr.id[:8], str(task_id or "")[:12])

    st.save(cr)
    await _dispatch_revision(company_id, task_id, new_sub, sub, body, bus,
                             tasks)
    return {
        "change_request": cr.to_dict(),
        "action": "revision dispatched",
        "version": cr.version,
        "previous_version": live,
        "previous_version_files": copied,
        "subtask_id": new_sub.id,
    }


async def _dispatch_revision(company_id: str, task_id: str, new_sub: Any,
                              old_sub: Any, body: str, bus: Any,
                              tasks: Any) -> None:
    """Wake the worker with the revision.

    It uses the KERNEL'S OWN dispatch (``tools._dispatch``), not a
    second copy of it. The first version of this function published a
    message of its own, and the revision reached the worker with two
    things missing: the subtask never moved to RUNNING (so the
    auto-deliver watchdog saw a READY subtask and skipped the job), and
    the role card's required sections were not in the assignment (so a
    check the worker could not know about could not pass).

    One dispatch, one place that decides what a worker is told.
    """
    if bus is None:
        return
    try:
        from .tools import _dispatch
    except Exception:  # noqa: BLE001
        log.exception("could not load the kernel's dispatch")
        return

    class _Ctx:
        """The minimum a dispatch needs: the company, the store, the bus."""

        def __init__(self) -> None:
            self.company_id = company_id
            self.tasks = tasks
            self.bus = bus
            self.state = None
            self.meter = None
            self.role = "HARNESS"
            self.current_task_id = task_id
            self.current_subtask_id = new_sub.id

    try:
        await _dispatch(new_sub, _Ctx())
    except Exception:  # noqa: BLE001
        log.exception("could not dispatch the revision of %s", task_id[:8])


async def _ask_the_ceo(company_id: str, task: Any, cr: ChangeRequest,
                       bus: Any) -> None:
    """A question goes to the CEO, who answers the customer."""
    if bus is None:
        return
    from .message import Message, MessageKind

    msg = Message.new(
        from_role="OWNER",
        to_role="CEO",
        kind=MessageKind.REQUEST,
        body={
            "change_request_id": cr.id,
            "text": cr.text,
            "question": True,
            "task_id": cr.task_id,
            "job_title": str(getattr(task, "title", "") or ""),
            "note": ("The customer asked about the delivered job. Answer "
                     "them with send_message(to=\"OWNER\", kind=\"response\", "
                     "body={\"text\": \"...\"}). Do not change the "
                     "deliverable -- this is a question."),
        },
        task_id=cr.task_id,
        company_id=company_id,
    )
    try:
        await bus.publish(msg)
    except Exception:  # noqa: BLE001
        pass


def close_shipped_version(company_id: str, task_id: str, version: int) -> None:
    """The version that just shipped closes the request that asked for it.

    Called from ``refresh_task_package`` -- the ONE place that decides
    "the job shipped, here is its package". A request that is still open
    after its version shipped is a request the customer thinks is being
    worked on and is not.
    """
    st = store_for(company_id)
    for cr in st.open_for(task_id, KIND_CHANGE):
        if cr.version and cr.version <= int(version):
            cr.status = STATUS_DONE
            cr.notes = ("version %d shipped" % int(version))
            st.save(cr)


def record_answer(company_id: str, task_id: str, text: str) -> ChangeRequest | None:
    """Record the CEO's answer to an open question.

    Called from the ONE place that decides a message was sent
    (``tools._send_message``), so a reply to the customer cannot be
    lost because another path answered it.
    """
    st = store_for(company_id)
    for cr in st.open_for(task_id, KIND_QUESTION):
        cr.answer = str(text or "")
        cr.status = STATUS_DONE
        cr.notes = "answered"
        st.save(cr)
        return cr
    return None
