"""ONE place that knows where a job's files live.

The kernel used to have TWO answers to "where does this file live", and
they disagreed:

  * the kernel resolved a deliverable under
    ``<AGENT_CORP_DATA>/companies/<company_id>/workspace/jobs/<task_id>/``;
  * the worker's working directory was the company root, so a relative
    path ``jobs/<task_id>/index.html`` meant
    ``<company_id>/jobs/<task_id>/index.html`` to the worker.

Worse, ``tools._write_file`` did ``base = <workspace>`` and then
``p = base / path``. With an ABSOLUTE path, pathlib discards ``base``
entirely (``base / "/abs"`` is ``"/abs"``), so an absolute path wrote
OUTSIDE the workspace and the kernel never saw the file.

Live proof: job ``fd52ea79``, the Tico Coffee landing page. The revision
worker was handed an assignment that still carried the absolute job path
``/data/companies/companies/cd08aa95e7e7/jobs/<task_id>/index.html``
from the inherited brief. It wrote there three times -- and the kernel
was reading ``<company>/workspace/jobs/<task_id>/index.html``. The job
could not ship.

So this module exists to make the answer ONE answer:

  * ``data_root``/``company_root``/``workspace_root``/``job_dir`` say
    where the files are, and they read the environment AT CALL TIME so
    a test can point them at a temporary directory;
  * ``normalize_write_path`` turns anything a worker might say into the
    ONE workspace-relative path ``jobs/<task_id>/<file>`` -- or refuses,
    by name, with the correct path in the message;
  * ``strip_job_paths`` removes the SECOND path from inherited text, so
    a stale absolute path cannot survive into an assignment.

Nothing here writes a file or reads its contents. It is arithmetic
about paths -- plus, for ``resolve_company_root``, a check of what is
ALREADY on disk -- so that the kernel and the worker cannot disagree
about where things are.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

#: Where the data lives when the environment says nothing.
DEFAULT_DATA_ROOT = "/tmp/agent-corp-data/control-plane"

#: The oldest layout: each company had its own container, with its
#: volume mounted at ``/tmp/agent-corp-data/<company_id>``.
LEGACY_DATA_ROOT = "/tmp/agent-corp-data"

#: The folder a job's deliverable lives in, relative to the workspace.
JOBS_DIR = "jobs"


# ---- where things live -----------------------------------------------------

def data_root() -> Path:
    """The root of the data area: ``AGENT_CORP_DATA``.

    Read from the environment AT CALL TIME, never at import time: a
    test points ``AGENT_CORP_DATA`` at a temporary directory after the
    module is imported, and a value frozen at import time would send
    every path to the default instead.
    """
    return Path(os.environ.get("AGENT_CORP_DATA", DEFAULT_DATA_ROOT))


def company_root(company_id: str) -> Path:
    """The company's own folder: ``<data_root>/companies/<company_id>``.

    This is the PREFERRED layout. It is the right answer for a company
    that has not written anything yet. Once a company HAS files, use
    ``resolve_company_root`` -- that is the answer that cannot be
    wrong.
    """
    return data_root() / "companies" / str(company_id)


def workspace_root(company_id: str) -> Path:
    """The company's working area: ``<company_root>/workspace``.

    This is the base every workspace-relative path is resolved against,
    and it is the directory a worker's working directory points into.

    v2.2.137: it resolves through ``resolve_company_root``, so the
    folder the kernel reads, the folder the worker writes and the
    folder the containment check measures are ONE folder. They used to
    be computed three different ways, and they did not agree.
    """
    return resolve_company_root(company_id) / "workspace"


def job_rel_dir(task_id: str) -> str:
    """The job folder, relative to the workspace: ``jobs/<task_id>``."""
    tid = str(task_id or "").strip()
    return "%s/%s" % (JOBS_DIR, tid) if tid else JOBS_DIR


def job_dir(company_id: str, task_id: str) -> Path:
    """The ONE folder a job's deliverable lives in.

    ``<data_root>/companies/<company_id>/workspace/jobs/<task_id>``.
    Every read and every write of a deliverable resolves to this
    folder, and nothing else is a deliverable.
    """
    return workspace_root(company_id) / JOBS_DIR / str(task_id)


# ---- where the COMPANY lives -----------------------------------------------

def company_root_candidates(company_id: str) -> list[Path]:
    """Every place a company's own folder may live, best first.

    v2.2.137. The kernel used to answer "where does this company live"
    in TWO ways: from ``AGENT_CORP_DATA``, and from a hard-coded
    ``/tmp/agent-corp-data/<id>`` written into the source. In the
    deployed product the second answer does not exist, so every caller
    of it was reading a file that was never there -- and, worse, TOLD
    the agent that a path which does not exist was where the file
    should be.

    The layouts, in the order they are tried:

    1. ``<AGENT_CORP_DATA>/companies/<cid>`` -- the company's folder
       under the data root (this is what the deployed product uses);
    2. ``<AGENT_CORP_DATA>/companies/companies/<cid>`` -- the control
       plane's own layout, which nests one more ``companies``;
    3. ``<AGENT_CORP_DATA>/<cid>``;
    4. ``/tmp/agent-corp-data/<cid>`` -- the oldest layout, where every
       company had its own container with its volume mounted there.

    Each of them is a layout somebody really deployed, so the resolver
    tries them in order instead of guessing. There is no second copy
    of this list anywhere else in the kernel.
    """
    cid = str(company_id or "").strip()
    if not cid:
        return []
    root = data_root()
    out: list[Path] = []
    for cand in (
        root / "companies" / cid,
        root / "companies" / "companies" / cid,
        root / cid,
        Path(LEGACY_DATA_ROOT) / cid,
    ):
        if cand not in out:
            out.append(cand)
    return out


def resolve_company_root(company_id: str) -> Path:
    """The company folder that actually holds this company's files.

    The first candidate that exists AND looks like a company folder --
    it has a ``company.json``, a ``workspace`` or a ``tasks.json`` --
    wins. A candidate that merely EXISTS is not enough: the legacy
    ``/tmp/agent-corp-data/<cid>`` folder exists in the deployed
    product (the kernel used to create it) and holds nothing but an
    empty ``agents`` directory, so trusting existence alone would
    resurrect the bug this replaces.

    When no candidate holds company files yet -- a brand new company,
    before it has written anything -- the preferred layout
    (``company_root``) is returned, so the caller still writes to ONE
    place.
    """
    candidates = company_root_candidates(company_id)
    if not candidates:
        return company_root(company_id)
    for cand in candidates:
        if _holds_company_files(cand):
            return cand
    return company_root(company_id)


def _holds_company_files(candidate: Path) -> bool:
    """Does this folder hold a company's files?"""
    try:
        return ((candidate / "company.json").exists()
                or (candidate / "workspace").is_dir()
                or (candidate / "tasks.json").exists())
    except OSError:  # pragma: no cover - unreadable mount
        return False


def job_rel_path(task_id: str, rel: str) -> str:
    """The workspace-relative path of a file in the job folder.

    ``jobs/<task_id>/<rel>`` -- the form the ``write_file`` tool
    expects and the form the kernel reads back.
    """
    name = _norm(rel)
    if not name:
        return job_rel_dir(task_id)
    return "%s/%s" % (job_rel_dir(task_id), name)


def job_abs_path(company_id: str, task_id: str, rel: str) -> Path:
    """The absolute path of a file in the job folder."""
    return job_dir(company_id, task_id) / _norm(rel)


# ---- one path, or a refusal ------------------------------------------------

def normalize_write_path(company_id: str, task_id: str,
                         path: str) -> tuple[str, str]:
    """Turn what a worker asked for into the ONE path to write.

    Returns ``(rel_path, error)``. Exactly one of the two is empty:
    a non-empty ``rel_path`` is a workspace-relative path the kernel
    will read (``jobs/<task_id>/<file>``), and a non-empty ``error``
    explains, in the message, the correct path -- and says the file was
    NOT written.

    The rules, in order:

    * an empty path is an error;
    * a RELATIVE path that starts with ``jobs/`` is kept as it is (the
      worker may name its own job folder);
    * a RELATIVE path that starts with ``workspace/`` loses that
      prefix, because the workspace root is implicit;
    * a RELATIVE bare file name (``index.html``) becomes
      ``jobs/<task_id>/index.html``; with no task id it stays bare;
    * an ABSOLUTE path inside this job's folder becomes the relative
      form of the same file -- so a worker that resolves the job folder
      absolutely still lands in the right place;
    * any OTHER absolute path is REFUSED: it is outside the job folder,
      the kernel would never read it, and the message names the correct
      path. The old ``<company>/jobs/<task_id>/`` layout is refused
      here too -- it is a second answer to "where does this file live",
      and it is the one that broke the live job.

    Windows paths (``C:\\...``, ``C:/...``) count as absolute. This
    function never raises: a bad path is an error string.
    """
    raw = str(path or "").strip()
    if not raw:
        return ("", "write_file needs a path -- the deliverable path is "
                      "jobs/%s/<file>." % (str(task_id or "") or "<task_id>"))
    rel = _norm(raw)
    if not rel:
        return ("", "write_file needs a path -- the deliverable path is "
                      "jobs/%s/<file>." % (str(task_id or "") or "<task_id>"))
    if _is_absolute(rel):
        return _absolute_to_rel(company_id, task_id, raw)
    if "/" not in rel:
        # A bare file name: the job folder is where it belongs.
        if task_id:
            return ("%s/%s" % (job_rel_dir(task_id), rel), "")
        return (rel, "")
    if rel.startswith("jobs/"):
        if _climbs_out(resolve_company_root(company_id), rel):
            return ("", _escape_refusal(raw, resolve_company_root(company_id)))
        return (rel, "")
    if rel.startswith("workspace/"):
        stripped = rel[len("workspace/"):]
        if not stripped:
            return ("", "write_file needs a file name -- the deliverable "
                          "path is jobs/%s/<file>."
                          % (str(task_id or "") or "<task_id>"))
        if _climbs_out(resolve_company_root(company_id), stripped):
            return ("", _escape_refusal(raw, resolve_company_root(company_id)))
        return (stripped, "")
    # A relative path with folders that is not under ``jobs/``: it stays
    # where it is, inside the company's workspace -- unless it climbs
    # out of the company, which is refused by name.
    if _climbs_out(resolve_company_root(company_id), rel):
        return ("", _escape_refusal(raw, resolve_company_root(company_id)))
    return (rel, "")


def _absolute_to_rel(company_id: str, task_id: str,
                     raw: str) -> tuple[str, str]:
    """An absolute path: the job folder's own file, or a refusal."""
    resolved = _resolve_dots(_norm(raw))
    folder = _resolve_dots(_norm(str(job_dir(company_id, task_id))))
    if _same_path(resolved, folder):
        return (job_rel_dir(task_id), "")
    prefix = folder + "/"
    if _same_path(resolved[:len(prefix)], prefix):
        rest = resolved[len(prefix):]
        if rest:
            return ("%s/%s" % (job_rel_dir(task_id), rest), "")
    return ("", _refusal(task_id, raw))


def _climbs_out(base: Path, rel: str) -> bool:
    """Does this relative path climb OUT of ``base``?

    v2.2.137. ``base / rel`` does not stop at ``base``: ``..`` walks
    straight out of it. The containment rule (v2.2.90) refused an
    ABSOLUTE path outside the company, but a RELATIVE path was passed
    through unchanged -- so ``../../../../etc/agent-corp/secrets.env``
    was read like any other file.

    The check is textual, because the file may not exist yet and
    ``Path.resolve()`` would touch the filesystem. ``_resolve_dots``
    clamps at the root, so a path that walks above ``base`` lands
    somewhere that no longer starts with ``base`` -- which is exactly
    what this looks for.
    """
    base_text = _norm(str(base))
    if not base_text:
        return False
    resolved = _resolve_dots("%s/%s" % (base_text, _norm(rel)))
    if _same_path(resolved, base_text):
        return False
    return not _same_path(resolved[:len(base_text) + 1], base_text + "/")


def _escape_refusal(raw: str, base: Path) -> str:
    """The message a path that climbs out of the company gets.

    It names the ONE place a file may be written or read, and says
    the file was NOT read and NOT written -- because a refusal nobody
    can act on is just a dead end.
    """
    return ("Refused: %s climbs out of this company's folder, so it is "
            "not a file this job may read or write. Use a path inside "
            "the company workspace (for example jobs/<task_id>/<file>). "
            "Nothing was read and nothing was written." % (raw,))


def _refusal(task_id: str, raw: str) -> str:
    """The message a refused path gets.

    It names the EXACT path to write and says the file was NOT
    written, because a refusal nobody can act on is just a dead end.
    """
    name = _norm(raw).rstrip("/").split("/")[-1]
    correct = ("%s/%s" % (job_rel_dir(task_id), name) if name
               else job_rel_dir(task_id))
    return ("Refused: %s is not inside this job's folder, so the kernel "
            "would never read a file written there. Write it to %s "
            "instead -- that is the only path the kernel reads for this "
            "job. The file was NOT written." % (raw, correct))


def normalize_read_path(company_id: str, task_id: str,
                        path: str) -> tuple[str, str]:
    """Turn what a worker asked to READ into a path inside its company.

    v2.2.90. Reads are contained by the COMPANY, not by the job: a
    worker may read anything in its own company folder -- the
    workspace, the job folders, its own notes -- and nothing outside
    it.

    * a RELATIVE path is unchanged: the reader resolves it against the
      workspace, exactly as before;
    * an ABSOLUTE path inside the company folder becomes the relative
      form of the same file, so a worker that resolved the job folder
      absolutely still reads the right file;
    * an ABSOLUTE path anywhere else is REFUSED. ``read_file`` did
      ``base / path``, and pathlib discards ``base`` for an absolute
      path -- so a worker could name any file on the machine.

    Returns ``(rel_path, error)``; exactly one of the two is empty.
    """
    raw = str(path or "").strip()
    if not raw:
        return ("", "read_file needs a path.")
    rel = _norm(raw)
    if not rel:
        return ("", "read_file needs a path.")
    if not _is_absolute(rel):
        # v2.2.137: a relative path may not climb out of the company.
        # It used to be passed through unchanged, so ``../..`` walked
        # straight out of the company folder -- and out of the
        # container -- and the reader would happily return the content.
        root = resolve_company_root(company_id)
        if _climbs_out(root, rel):
            return ("", _escape_refusal(raw, root))
        return (rel, "")
    resolved = _resolve_dots(rel)
    workspace = _resolve_dots(_norm(str(workspace_root(company_id))))
    prefix = workspace + "/"
    if _same_path(resolved[:len(prefix)], prefix):
        return (resolved[len(prefix):], "")
    company = _resolve_dots(_norm(str(company_root(company_id))))
    prefix = company + "/"
    if _same_path(resolved[:len(prefix)], prefix):
        return (resolved[len(prefix):], "")
    return ("", (
        "Refused: %s is outside this company's folder, so it is not a "
        "file this job may read. Read the file with a path inside the "
        "company workspace (for example jobs/%s/<file>). Nothing was "
        "read." % (raw, str(task_id or "") or "<task_id>")))


# ---- the second path, removed from inherited text --------------------------
#: An absolute path in running text.
#:
#: The look-behind keeps a path inside a URL (``https://host/companies/...``)
#: from being read as a path of ours, and keeps a path from being matched
#: twice: the character before a path is never a separator.
_ABS_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_.:/\\-])"
    r"(?:[A-Za-z]:[\\/]|[\\/]{1,2})"
    r"[^\s\"'<>,;|()\[\]{}]*")

#: The trailing punctuation of a sentence, not part of the path.
_TRAILING = ".,;:!?"


def strip_job_paths(text: str) -> str:
    """Remove the SECOND path from inherited text.

    An inherited brief can carry an absolute job path -- the live job
    carried ``/data/companies/companies/<cid>/jobs/<task>/index.html``
    -- and a worker that follows it writes where the kernel does not
    look. So every absolute path that lies under a company data root
    is replaced:

    * under a ``jobs/<task_id>/`` folder -> the workspace-relative
      form ``jobs/<task_id>/<rest>``, which is the path the kernel
      reads;
    * anywhere else under the company -> ``(the job folder)``, so the
      worker is not sent looking for a second location.

    Ordinary prose, relative paths and text that is not a path pass
    through UNCHANGED. This never raises: inherited text is not worth
    losing a change request over.
    """
    if not text:
        return ""
    try:
        return _ABS_TOKEN.sub(_replace_path, str(text))
    except Exception:  # noqa: BLE001
        return str(text)


def _replace_path(match: "re.Match[str]") -> str:
    """One absolute path in inherited text, replaced."""
    token = match.group(0)
    core = token.rstrip(_TRAILING)
    tail = token[len(core):]
    relative = _company_relative(core)
    if relative is None:
        return token
    return relative + tail


def _company_relative(token: str) -> str | None:
    """The workspace-relative form of a company path, or ``None``.

    ``None`` means "this is not a path of ours" and the text is left
    alone. A path of ours is ``.../companies/<company_id>/...`` -- the
    company's folder holds the workspace, and the workspace holds the
    job folders.
    """
    parts = _norm(token).split("/")
    for i, segment in enumerate(parts):
        if segment != "companies":
            continue
        if i + 2 >= len(parts):
            continue
        rest = parts[i + 3:]
        # ``<company_id>/workspace/jobs/<task_id>/...``
        if parts[i + 2] == "workspace":
            if rest and rest[0] == "jobs":
                return _job_form(rest[1:])
            return "(the job folder)"
        # ``<company_id>/jobs/<task_id>/...`` -- the OLD layout. It is
        # still a job folder, so it gets the same relative form.
        if parts[i + 2] == "jobs":
            return _job_form(rest)
    return None


def _job_form(rest: list[str]) -> str:
    """``jobs/<task_id>/<rest>`` -- or ``(the job folder)``."""
    if not rest or not rest[0]:
        return "(the job folder)"
    tail = "/".join(rest[1:])
    return "jobs/%s%s" % (rest[0], ("/" + tail) if tail else "")


# ---- small helpers ---------------------------------------------------------

def _norm(path: str) -> str:
    """A path as text, with forward slashes and no leading noise."""
    text = str(path or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _is_absolute(path: str) -> bool:
    """Is this path absolute -- POSIX, Windows or UNC?

    Checked as TEXT, not with ``Path.is_absolute``: on Windows
    ``Path("/data/companies/x").is_absolute()`` is False, and the
    kernel runs on Linux, where it is True. The answer must not depend
    on the machine the test happens to run on.
    """
    text = _norm(path)
    if not text:
        return False
    if text.startswith("/"):
        return True
    return bool(re.match(r"^[A-Za-z]:/", text))


def _resolve_dots(path: str) -> str:
    """Resolve ``.`` and ``..`` in a path, as text.

    Textual on purpose: ``Path.resolve()`` touches the filesystem and
    follows symlinks, and this has to work for a path that does not
    exist yet -- and for a POSIX path read on a Windows machine.
    """
    drive = ""
    rest = path
    match = re.match(r"^([A-Za-z]:)(/.*)?$", path)
    if match:
        drive = match.group(1)
        rest = match.group(2) or "/"
    out: list[str] = []
    for segment in rest.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if out:
                out.pop()
            continue
        out.append(segment)
    joined = "/".join(out)
    if drive:
        return "%s/%s" % (drive, joined)
    return "/%s" % joined


def piece_output_path(spec: Any, deliverable_path: str = "") -> str:
    """The FILE a piece owns. ONE reader.

    v2.2.153. A plan puts a piece's output path in ONE of TWO places:
    ``spec.output_path`` (the template the prompt shows) or
    ``spec.requirements.output_path`` (where the model actually writes
    it). Every reader used to look at the FIRST one only, so a piece
    whose path landed in the second one was INVISIBLE to the kernel --
    and a piece that is invisible owns nothing, which means somebody
    ELSE is asked for its files.

    Live, on the deployed product (task cfc2db7b, the Tico Coffee brew
    calculator). The plan's Copywriter piece carried::

        spec.requirements.output_path = jobs/cfc2db7b-.../tips-copy.md
        spec.output_path              = (absent)

    and the plan's Programmer piece carried::

        spec.output_path              = jobs/cfc2db7b-.../index.html

    The brief's contract declares THREE files: index.html, styles.css
    and app.js. The kernel could see only the Programmer's claim, so
    the two files of the declared set that no piece claimed fell onto
    the Copywriter -- and the Copywriter wrote styles.css and app.js,
    and the QC then failed the COPY for contradicting the app it sat
    next to. The job never shipped, and the deliverable on disk was
    four files of which three were written by the wrong role.

    The same thing happened on the Drip Dash job (task e7aafdc6): the
    Copywriter AND the Designer were both asked for styles.css and
    game.js.

    So the reader is ONE place, and it reads every place the path is
    really written. A path is the path; where it was typed is not part
    of the contract.

    It lives HERE, and not in ``tools``, because ``tools`` imports
    ``bus`` and ``bus`` needs this answer: the two modules cannot
    import each other, and a contract that two modules need cannot
    live in one of them.
    """
    if isinstance(spec, dict):
        path = str(spec.get("output_path") or "").strip()
        if path:
            return path
        requirements = spec.get("requirements")
        if isinstance(requirements, dict):
            path = str(requirements.get("output_path") or "").strip()
            if path:
                return path
    return str(deliverable_path or "").strip()


def failed_piece_replacements(tasks: Any, task_id: str) -> list[dict[str, Any]]:
    """The replacement pieces the FAILED pieces of a job owe.

    v2.2.159. ONE reader of "what does a failed piece owe a
    replacement": its own role, its own FILE (read by
    ``piece_output_path``, the one reader of that) and its own failure
    note.

    Why this exists. The live Tico Coffee brew calculator (job
    ``db281b55``, measured on the v2.2.158 build) had its deliverable
    piece failed twice. The COO is the role that plans a revision, and
    the COO could not plan one: its ``submit_plan`` call came back with
    a bare ``requires non-empty 'subtasks' list``, and the COO's own
    report said it concluded there was "no edit path to an existing
    subtask". The kernel KNEW the way out -- the failed piece's role,
    its file and the QC notes that killed it -- and never said it out
    loud. The job then sat in ``qc_review`` until the eval gave up on
    it.

    So the way out is now a VALUE, not a sentence the agent has to
    reconstruct: the refusal that ends a dead plan carries this list,
    and the agent can copy it.

    A piece can be failed by the QC, by the deterministic check, by the
    model-time budget or by the COO -- so the rule is "a FAILED piece
    owes a revision", whatever failed it (v2.2.80).

    It lives HERE, and not in ``tools`` or ``bus``, for the same reason
    ``piece_output_path`` does: both modules need this answer, and the
    two modules cannot import each other.
    """
    out: list[dict[str, Any]] = []
    if tasks is None:
        return out
    try:
        subs = tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        return out
    for s in subs:
        state = getattr(s, "state", None)
        state = getattr(state, "value", state)
        if str(state) != "failed":
            continue
        spec = getattr(s, "spec", None) or {}
        out.append({
            "subtask_id": str(getattr(s, "id", "") or ""),
            "title": str(getattr(s, "title", "") or ""),
            "role": str(getattr(s, "assigned_to", "") or ""),
            "output_path": piece_output_path(
                spec, str(getattr(s, "deliverable_path", "") or "")),
            "qc_feedback": str(getattr(s, "last_notes", "") or ""),
            "final": bool(getattr(s, "final", False)),
        })
    return out


def replacement_plan_payload(replacements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The plan items that REPLACE these failed pieces.

    v2.2.159. ONE shape for a replacement piece, so the refusal that
    ends a dead plan and the request that asks for a revision hand the
    agent the SAME thing.

    A replacement keeps the failed piece's role and its FILE (a
    replacement that writes a different file is a different job), and
    it carries ``spec.revision_of`` -- the piece it replaces -- and
    ``spec.qc_feedback`` -- the notes that failed it, verbatim. Those
    two fields are what make the plan a REVISION, and a revision is
    accepted even when the task's plan is already locked.
    """
    payload: list[dict[str, Any]] = []
    for r in replacements or []:
        payload.append({
            "title": r.get("title") or ("Revision of %s" %
                                        str(r.get("subtask_id") or "")[:8]),
            "assigned_to": r.get("role") or "",
            "final": bool(r.get("final")),
            "output_path": r.get("output_path") or "",
            "spec": {
                "revision_of": r.get("subtask_id") or "",
                "qc_feedback": str(r.get("qc_feedback") or "")[:4000],
            },
        })
    return payload


def _same_path(left: str, right: str) -> bool:
    """Are these the same path?

    Case-insensitively on Windows, where the filesystem is; exactly
    everywhere else, because a Linux path is case-sensitive and
    ``/data/Companies`` is NOT ``/data/companies``.
    """
    if os.name == "nt":
        return str(left).lower() == str(right).lower()
    return str(left) == str(right)
