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

# v2.2.316. THE READER OF "DO THESE NOTES NAME A DEFECT". It lives in
# ``verdicts`` so that the plan payload, the brief and the qc_fail event
# all ask the same question of the same notes.
from .verdicts import actionable_notes

#: Where the data lives when the environment says nothing.
DEFAULT_DATA_ROOT = "/tmp/agent-corp-data/control-plane"

#: The oldest layout: each company had its own container, with its
#: volume mounted at ``/tmp/agent-corp-data/<company_id>``.
LEGACY_DATA_ROOT = "/tmp/agent-corp-data"

#: The folder a job's deliverable lives in, relative to the workspace.
JOBS_DIR = "jobs"

#: v2.2.325. THE RULE THE REFUSAL COUNT IS MEASURED UNDER.
#:
#: A refusal is a count of what the WORKER did not do, and what the worker
#: does depends on what the kernel TOLD it to do. v2.2.324 told a worker
#: that a 96 KB file is written "in ONE call" (it is not: ``write_file``
#: has an ``append`` flag), and the owed-file brief never said the file
#: was written in parts at all. Every refusal the old guidance produced
#: was a refusal of an impossible instruction, and counting it against
#: the worker is the same mistake v2.2.286 made when it moved the count
#: from the piece to the job.
#:
#: So every refusal carries the rule that produced it, and the count only
#: counts refusals made under the CURRENT rule. A refusal recorded under
#: an older rule is history, not debt.
#:
#: v2.2.328. THE RULE MOVED AGAIN, AND THE DEBT MOVED WITH IT.
#:
#: Live proof -- the customer's LumiGreet job (44c4247c), measured on the
#: deployed v2.2.327 build, 2026-11-22. The refusals of v2.2.325 were
#: made under a rule the WORKER COULD NOT SATISFY:
#:
#:   * the reviewer was shown NO file at all (the piece named no
#:     deliverable_path), and the reviewer said so in its verdict: "in
#:     this QC session I cannot open the file (no read access in this
#:     lane), so I will not certify content I have not seen";
#:   * the redo brief told the worker to answer EVERY point of that
#:     verdict -- including "frontend/vite.config.ts DOES NOT EXIST on
#:     disk", about a file that DOES exist (7,610 bytes, verified on the
#:     same build).
#:
#: So the worker was charged for the kernel's blindness and for a stale
#: defect it was told to fix. The same principle that made the older
#: refusals history -- "a refusal counts what the WORKER did not do, and
#: what the worker does depends on what the kernel TOLD it to do" -- says
#: the v2.2.325 refusals are history too, now that the file is attached
#: and the verdict is read by ONE reader.
#:
#: The rule string is the mechanism: every refusal and every exhaustion
#: mark carries the rule that produced it, and only the CURRENT rule
#: counts. Nothing is deleted, and the history stays on the piece.
#:
#: v2.2.329. The rule moves again, and the v2.2.328 refusals become
#: history -- for the same reason the v2.2.325 refusals did.
#:
#: Live proof -- the customer's LumiGreet job (44c4247c), measured on the
#: deployed v2.2.328 build, 2026-11-22. The refusals counted under
#: v2.2.328 were not the worker's failure to do the work. They were the
#: kernel's:
#:
#:   * the file on disk was tests/e2e/flows.spec.ts, 35,672 bytes, cut off
#:     in the middle of an expression -- eight unclosed brackets;
#:   * the Programmer wrote it again, and the keep-the-best rule REFUSED
#:     the rewrite ("the candidate was worse -- it was shorter than the
#:     draft already on disk"), because with no deterministic checks the
#:     only signal is SIZE and a truncated file is a big file;
#:   * so the bytes on disk did not change, the hand-over was refused
#:     because the content hash was UNCHANGED, and the refusal counted.
#:
#: That is the whole chain: a rule about DRAFTS kept a file that does not
#: parse, and the file's UNCHANGED HASH was then read as the worker
#: having done nothing. v2.2.329 removes the first link (a file that is
#: not whole is not a draft worth keeping, and may be written again in
#: the same turn), so the hash changes and the hand-over is not refused.
#:
#: So the debt the v2.2.328 rule produced is history under v2.2.329, and
#: the file is worked on again. The cap is NOT lost: it re-arms under the
#: current rule, so a hand-over that is genuinely refused -- the bytes
#: really did not change -- still ends the file's rework in a state.
#:
#: v2.2.330. The rule moves again, and the v2.2.329 refusals become
#: history -- for the same reason, and for the same three files.
#:
#: Live proof -- the customer's LumiGreet job (44c4247c), measured on the
#: deployed v2.2.329 build, 2026-11-22. The job re-planned, and the
#: re-plan produced TWENTY-ONE pieces -- every one of them a Programmer,
#: every one of them re-working a file that was already whole. Three of
#: them spent their cap, and every one of the three spent it on a
#: refusal the KERNEL caused:
#:
#:   * README.md and .github/workflows/deploy.yml -- the worker's read of
#:     the file it was told to read was REFUSED ("Read the file FIRST",
#:     said the kernel; "a read cannot produce it", said the kernel), so
#:     it tried a script, that was refused too, and the turn ended with
#:     the file unchanged;
#:   * frontend/public/icons/icon-maskable-512.png -- the deterministic
#:     check failed the customer's REAL 512x512 PNG for "unfilled
#:     template slot(s): [WR]", which are the PNG's own bytes;
#:   * infra/compose.production.yaml -- the review request carried no
#:     file at all, and the reviewer said so: "NO FILE IN THE REQUEST ...
#:     it did not arrive".
#:
#: All three causes are fixed in v2.2.330, so the debt they produced is
#: history under v2.2.330 -- and the files are worked on again. The cap
#: is NOT lost: it re-arms under the current rule.
#:
#: v2.2.331. The rule moves again, and the v2.2.330 refusals become
#: history -- for the same reason, and for the same file.
#:
#: Live proof -- the customer's LumiGreet job (44c4247c), measured on the
#: deployed v2.2.330 build, 2026-11-22. v2.2.330 fixed the read
#: contradiction and the fix WORKED: the worker read the file the kernel
#: told it to read, and wrote a new version of it. And then the
#: keep-the-best rule refused the new version, because it was SHORTER
#: than the draft on disk -- and the draft on disk was the version the
#: QC REFUSED:
#:
#:     kept the best draft for jobs/44c4247c-.../README.md: the
#:         candidate was worse (it is shorter than the draft already on
#:         disk (2155 words < 5614 words))
#:     hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did
#:         not redo the work the QC asked for after 3 refusals -- failing
#:         the piece and ENDING this file's rework: it is not planned
#:         again
#:
#: So the refusal was caused by a rule about DRAFTS keeping the bytes
#: the reviewer had refused. v2.2.331 removes that link, so the debt the
#: v2.2.330 rule produced is history under v2.2.331 -- and the file is
#: worked on again. The cap is NOT lost: it re-arms under the current
#: rule, so a hand-over that is genuinely refused -- the bytes really
#: did not change -- still ends the file's rework in a state.
#:
#: v2.2.332. The rule moves again, and the v2.2.331 refusals become
#: history -- for the same reason, and for the file the customer is
#: waiting for.
#:
#: Live proof -- the customer's LumiGreet job (44c4247c), measured on the
#: deployed v2.2.331 build, 2026-11-22. The job re-planned, and the
#: re-plan produced TWENTY-THREE pieces -- every one of them a Programmer,
#: every one of them re-working tests/e2e/flows.spec.ts, the one file
#: the customer was waiting for. The file did not move: 35,672 bytes and
#: 8 unclosed brackets, twenty-three pieces in a row.
#:
#: Every one of them spent its refusal on the same cause, and the cause
#: was the KERNEL's: the brief handed the worker a verdict about
#: frontend/vite.config.ts and the PWA icons -- files the worker owns
#: nothing of and cannot write. The worker went to read the file the
#: note named, the kernel refused the read ("a read cannot produce your
#: file"), the worker found nothing it could write, and the hand-over
#: was refused for an UNCHANGED hash.
#:
#: v2.2.332 removes that link -- the notes go in only when they name the
#: piece's OWN file -- so the debt the v2.2.331 rule produced is history
#: under v2.2.332, and the file is worked on again. The cap is NOT lost:
#: it re-arms under the current rule.
#:
#: v2.2.333. The rule moves again, and the v2.2.332 refusals become
#: history -- for the same reason, and for the same job.
#:
#: The v2.2.332 rule fixed the BRIEF: the notes a worker is handed name
#: that piece's own file. But the PIECE was still FAILED by the same
#: notes -- a verdict about frontend/vite.config.ts failed the piece that
#: owns tests/e2e/flows.spec.ts -- and the ship gate still held the job
#: for it. v2.2.333 fixes the gate: a piece is owed a rework only when
#: it was really rejected, for its own file, and the file on disk is
#: still the one that was rejected.
#:
#: So the debt the v2.2.332 rule produced is history under v2.2.333, and
#: the file is worked on again. The cap is NOT lost: it re-arms under the
#: current rule.
#:
#: v2.2.334. The rule moves a third time, for the same job, and for the
#: same reason: the v2.2.333 rule fixed the GATE, and the WORKER was
#: still told the wrong thing.
#:
#: The customer LumiGreet job (44c4247c), measured on the deployed
#: v2.2.333 build: ``tests/e2e/flows.spec.ts`` had been claimed by 51
#: pieces. Every one of them was handed the same two briefs, and every
#: one of them ended the same way -- the worker never wrote the file, the
#: hand-over was refused three times, and the file was marked EXHAUSTED.
#:
#: The worker never wrote it because the kernel told it two things that
#: cannot both be true:
#:
#:   1. the BRIEF said "there is no reviewer's verdict on it that names a
#:      defect, so there is nothing to answer and no notes to follow" --
#:      and the file on disk was 35,672 bytes with 8 unclosed brackets,
#:      cut off in the middle of an expression;
#:   2. the NOTE said "the file on disk is the OLD version of the file
#:      your piece owes ... the bytes must CHANGE".
#:
#: So the kernel demanded a rewrite of a file it had never told the
#: worker was BROKEN, on a file the reviewer had never rejected -- and the
#: worker, told to produce a NEW version of a file it was told did not
#: exist ("the file may not exist yet: that is why you are writing it, so
#: do not read it first"), kept looking for what to fix, kept reading
#: files the guard refused, and never wrote.
#:
#: v2.2.334. THE BYTES MUST CHANGE ONLY WHEN SOMETHING IS WRONG WITH
#: THEM. The state of the file on disk decides what the worker is told,
#: and it has THREE states:
#:
#:   * the file is NOT on disk -- write it;
#:   * the file is on disk and INCOMPLETE -- it is not a deliverable, so
#:     write it WHOLE, and say plainly that it was cut off;
#:   * the file is on disk, whole, and nothing is wrong with it -- hand
#:     it over. The kernel does NOT tell the worker "the bytes must
#:     CHANGE", because that is how a good file is rewritten for no
#:     reason and a whole file set is made worse.
#:
#: So the debt the v2.2.333 rule produced is history under v2.2.334, and
#: the file is worked on again. The cap is NOT lost: it re-arms under the
#: current rule.
#:
#: v2.2.335. A REVISION WITH NOTHING TO ANSWER IS NOT OWED A REWORK.
#:
#: v2.2.334 gave the BRIEF four states and the note it builds says the
#: truth. But the HAND-OVER GATE was a THIRD reader, and it still held the
#: old rule: it refused the hand-over of ANY revision whose worker wrote
#: nothing this turn, and of ANY revision whose file was still the
#: rejected bytes -- even when the reviewer had named no defect at all.
#:
#: Live proof -- the customer's LumiGreet job (44c4247c), measured on the
#: deployed v2.2.334 build, 2026-11-23. FIVE pieces were exhausted by that
#: gate -- README.md, the maskable icon, the Caddyfile,
#: compose.production.yaml and the Dockerfile -- and NOT ONE of them had a
#: reviewer's note to answer. The gate said:
#:
#:     hand-off on disk REFUSED for 44c4247c: the piece e0560f67 is a
#:     revision and the worker wrote nothing this turn, so the file at
#:     .../Dockerfile is the old one.
#:
#: The worker had nothing to fix and could not fix it. The piece failed,
#: the file was planned again, and the job reached 1,314 pieces.
#:
#: So the refusal now asks ONE question -- "is there something for this
#: worker to ANSWER?" -- and it asks it with the SAME reader the brief
#: uses (``piece_has_work_to_answer``). A revision with nothing to answer
#: is not owed a rework, so NOTHING may refuse its hand-over.
#:
#: The cap is NOT lost either: it re-arms under the current rule.
REVISION_REFUSAL_RULE = "v2.2.335"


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


def is_in_the_job_tree(rel: str) -> bool:
    """True when the path is INSIDE the job's own tree.

    v2.2.323. THE NESTED JOB TREE IS NOT PART OF THE JOB.

    A job's deliverable is the job's own tree. A path whose FIRST segment
    is ``jobs`` names a job FOLDER, and a job folder inside the job folder
    is a copy of the job -- not a file of the job.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.322 build, 2026-11-22. One of the three PWA icons was
    written to::

        <job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png

    and the piece that owned it -- the piece whose ``output_path`` said
    ``jobs/44c4247c-.../jobs/44c4247c-.../frontend/public/icons/icon-512.png``
    -- owned nothing the customer would ever receive. So the icon was owed,
    and owed again, and again: the job's own tree grew a second copy of
    itself.

    The rule already existed in ``manifestcheck`` (v2.2.322), but "is this
    path part of the job" is a question about PATHS, and this is the one
    module that answers questions about paths -- so the rule lives HERE and
    ``manifestcheck`` asks it.
    """
    parts = str(rel or "").replace("\\", "/").split("/")
    return bool(parts) and parts[0] != JOBS_DIR


#: The file names that are ARCHIVES -- a package, not a source file.
#:
#: v2.2.369. THE KERNEL BUILDS THE PACKAGE.
#:
#: The kernel packs the job folder into ONE archive at delivery, and that
#: archive is the KERNEL's. A source file whose NAME is an archive is a
#: different thing: a package inside a package, that the customer cannot
#: use and the kernel will pack again on top of.
ARCHIVE_FILE_SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2")


def is_an_archive_file(name: str) -> bool:
    """True when the name is an ARCHIVE and not a source file.

    v2.2.369. ONE reader, so the plan that refuses an archive and the
    packer that skips one cannot disagree about what an archive is.
    """
    text = str(name or "").strip().lower()
    return text.endswith(ARCHIVE_FILE_SUFFIXES)


def job_relative_name(name: str, parent_id: str = "") -> str:
    """The name of a file RELATIVE TO THE JOB FOLDER.

    v2.2.242. ONE key for "the same file".

    "jobs need to finnish there is no getting stuck unless its something
    like the API key stops working bots dont get to decide the completion
    of the job."

    A declared file is a PATH inside the job folder
    ("backend/src/config.ts") and a piece's claim is that same path with
    the folder in front ("jobs/<job>/backend/src/config.ts"). The kernel
    compared the two by BASENAME, so "backend/src/config.ts" was never
    the same file as "config.ts" -- and a piece that wrote one of them
    owned NOTHING.

    Live proof -- the LumiGreet job (8d350c8a), measured on the
    v2.2.241 build. Three readers were broken by it at once:

    * the WRITE GATE built the set of paths from the pinned file's
      DIRECTORY, so every declared name was joined onto the wrong root;
    * the OWNERSHIP reader compared a piece's basename with the
      contract's names, so a piece that had written a file owned
      nothing, the missing-file check was empty, and the reviewer's
      request carried no text;
    * the OWED reader did the same, so every declared file whose piece
      had failed was reported as owed -- and the rescue plan named the
      same files TWICE, which the planner refused as "duplicate title",
      so the job's rescue produced nothing at all.

    So the key is the PATH inside the job folder, and this is the one
    place that computes it. A path that belongs to ANOTHER job's folder
    is not this job's file at all, and reads as nothing -- and neither is
    the job's own NESTED tree (v2.2.323): ``jobs/<job>/jobs/<job>/x`` is a
    copy of the job inside the job, not a file of it.

    It lives HERE, and not in ``tools``, because ``tools`` imports
    ``paths`` and the two cannot import each other: a contract that both
    modules need cannot live in only one of them.
    """
    rel = _norm(name)
    if not rel:
        return ""
    if rel.startswith(JOBS_DIR + "/"):
        parts = rel.split("/", 2)
        if len(parts) < 3:
            return ""
        if parent_id and parts[1] != str(parent_id):
            return ""
        rest = parts[2]
        # v2.2.323. THE NESTED JOB TREE IS NOT PART OF THE JOB.
        #
        # ``jobs/<job>/jobs/<job>/frontend/public/icons/icon-512.png`` is a
        # copy of the job inside the job. It is not a file of this job, so
        # it reads as nothing -- and a piece that owns it owns NOTHING,
        # which is what lets the job plan the REAL file again.
        if not is_in_the_job_tree(rest):
            return ""
        return rest
    return rel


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
    # v2.2.210. THE REFUSAL NAMES WHERE THE FILE MAY GO.
    #
    # ``run_python`` CAN write outside the company; ``read_file`` cannot
    # read outside it. A worker that wrote a scratch file with one and
    # read it back with the other was trapped: the refusal named no path
    # that WOULD work, so the role read the same refused path over and
    # over. Live, 2026-10-27: the LumiGreet Engineer burned its turn
    # that way and hit the tool cap with five of six files written.
    #
    # So the refusal names the company's OWN scratch folder -- ``tmp/``,
    # inside the company, where run_python writes and read_file reads.
    return ("Refused: %s climbs out of this company's folder, so it is "
            "not a file this job may read or write. Use a path inside "
            "the company workspace (for example jobs/<task_id>/<file>), "
            "and for scratch files the company's own tmp/ folder "
            "(tmp/<file>) -- run_python writes there and read_file reads "
            "there. Nothing was read and nothing was written." % (raw,))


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


def _provider_path_list(value: Any) -> list[str]:
    """The paths in whatever the provider wrote for a file field.

    v2.2.307. A piece can own SEVERAL files, and the provider writes
    them as a LIST. Two shapes arrive:

    * a real list -- ``["jobs/<id>/a.ts", "jobs/<id>/b.ts"]``;
    * the provider's own list encoding -- ``{"item": [...]}`` -- which is
      what MiniMax writes inside a structured tool call (see
      ``model_client._provider_lists``).

    Both are read here, so a reader of a piece's files does not have to
    know which channel the plan arrived on.
    """
    out: list[str] = []
    if isinstance(value, dict):
        if list(value.keys()) == ["item"]:
            return _provider_path_list(value["item"])
        return out
    if isinstance(value, (list, tuple)):
        for item in value:
            out.extend(_provider_path_list(item))
        return out
    text = str(value or "").strip()
    if text:
        out.append(text)
    return out


def piece_output_paths(spec: Any, deliverable_path: str = "") -> list[str]:
    """The FILES a piece owns. ONE reader.

    v2.2.307. ``piece_output_path`` is the reader of ONE file, and the
    kernel is built around one file per piece -- the worker is told one
    path, the QC rules on one file, the hand-over gates one file. So the
    PLANNER has to give the kernel one file per piece, and this reader
    is how it learns that a plan item named SEVERAL.

    Live proof -- the customer's LumiGreet job (76197000), measured on
    the deployed v2.2.306 build. The COO's plan arrived with::

        spec.output_path = {"item": ["jobs/76197000-.../backend/src/domain.ts",
                                     "jobs/76197000-.../backend/src/config.ts",
                                     "jobs/76197000-.../backend/src/db.ts"]}

    The old reader did ``str(spec.get("output_path") or "")`` and got
    the dict's REPR -- ``{'item': [...]}`` -- as the name of a file. So
    the worker was told to write a file called
    ``jobs/76197000-.../{'item': [...]}`` (which cannot exist), the
    piece could never finish, and the batch that carried the REST of
    the plan was refused as a duplicate because the plan lock could not
    see that those files were still owed. The job reached eight of its
    twenty-eight files.

    So the reader reads the LIST, and the planner splits the item into
    one piece per file. The list is the provider's truth; the kernel
    reads it.
    """
    if isinstance(spec, dict):
        requirements = spec.get("requirements")
        raw = spec.get("output_path")
        if not raw and isinstance(requirements, dict):
            raw = requirements.get("output_path")
        paths = _provider_path_list(raw)
        if paths:
            return paths
    return _provider_path_list(deliverable_path)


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

    v2.2.307. It is the FIRST of ``piece_output_paths`` -- the reader of
    ALL the files a piece owns. A piece that names several files is
    split by the planner into one piece per file, so the kernel's
    one-file-per-piece contract holds; but a piece that survived with a
    list (a plan made before the fix) must still be seen as owning
    EVERY file it names, and that is what the plural reader is for.
    """
    paths = piece_output_paths(spec, deliverable_path)
    return paths[0] if paths else ""


#: v2.2.358. THE FILE NAMES THAT CARRY NO EXTENSION.
#:
#: A path whose last segment has no extension is USUALLY a folder -- but a
#: few real files carry no extension, and a rule that refused them dropped
#: the pieces that would have written them. v2.2.350 learned that the hard
#: way, with ``Dockerfile`` and ``infra/Caddyfile``: the rule that caught
#: them "dropped the pieces that would have fixed them".
#:
#: So the names that carry no extension are named HERE, once, and the
#: reader below asks this list instead of guessing.
EXTENSIONLESS_FILE_NAMES = frozenset({
    "Dockerfile", "Containerfile", "Makefile", "GNUmakefile", "Rakefile",
    "Gemfile", "Brewfile", "Procfile", "Caddyfile", "Jenkinsfile",
    "Pipfile", "Justfile", "Vagrantfile", "CODEOWNERS",
    "LICENSE", "LICENCE", "NOTICE", "AUTHORS", "CONTRIBUTORS",
    "README", "TODO", "VERSION",
    ".gitignore", ".gitattributes", ".dockerignore", ".editorconfig",
    ".env", ".env.example", ".env.local", ".env.sample",
    ".eslintrc", ".prettierrc", ".babelrc", ".npmrc", ".nvmrc",
    ".node-version", ".python-version", ".ruby-version", ".gitkeep",
    ".htaccess", ".npmignore",
})


def piece_output_path_names_a_folder(spec: Any, deliverable_path: str = "",
                                     task_id: str = "") -> bool:
    """Does this piece's path name a FOLDER rather than a FILE? (v2.2.358)

    THE RULE (v2.2.358): A PIECE OWNS ONE FILE, AND THE PLAN SAYS WHICH
    FILE. The kernel is built around one file per piece -- the worker is
    told ONE path, the QC rules on ONE file, the hand-over gates ONE
    file -- so a piece whose path names a FOLDER is a piece that nobody
    can finish.

    A path names a folder when its LAST SEGMENT carries no extension and
    is not one of the file names that carry no extension
    (``EXTENSIONLESS_FILE_NAMES``). Two shapes are NOT folder shapes:

    * a path that ends with a separator -- it says "folder" out loud, and
      the packaging piece owns the job folder while the kernel builds the
      package itself;
    * the job folder itself -- ``jobs/<task_id>`` -- for the same reason.

    WHY IT IS A NEW READER AND NOT A CHANGE TO ``piece_owns_a_folder``:
    that reader answers "is this a folder ON DISK", which is a different
    question. It is true for the packaging piece's job folder and false
    for a file the worker has not written yet. This one answers "does
    this path LOOK like a folder", which is true BEFORE anything is on
    disk -- which is the whole point: the plan is refused at plan time.
    Two questions, two readers, one answer each.

    LIVE PROOF -- the Northwind Labs stock-dashboard job (``04c16867``),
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
    named ``frontend`` -- and that page loads ``styles.css``,
    ``app.js`` and ``vendor/plotly.min.js``: three files no piece owned
    and no worker would ever write. The job produced a page that cannot
    render.
    """
    path = piece_output_path(spec, deliverable_path)
    if not path:
        return False
    rel = str(path).replace("\\", "/").strip()
    if not rel:
        return False
    if rel.endswith("/"):
        # It says "folder" out loud. The packaging piece owns the job
        # folder and the kernel builds the package itself.
        return False
    job = str(task_id or "").strip()
    if job and rel.rstrip("/") == "%s/%s" % (JOBS_DIR, job):
        return False
    name = rel.rsplit("/", 1)[-1].strip()
    if not name:
        return False
    if name in EXTENSIONLESS_FILE_NAMES:
        return False
    _stem, ext = os.path.splitext(name)
    if ext:
        return False
    return True


def piece_is_exhausted(sub: Any) -> bool:
    """Has this piece's file had its chances? (v2.2.325) ONE reader.

    v2.2.325. THE CAP ENDS THE FILE'S REWORK, NOT ONLY THE PIECE.

    Live proof -- the customer's LumiGreet job (``44c4247c``), measured
    on the deployed v2.2.324 build, 2026-11-22. The job had 859 pieces,
    823 of them SUPERSEDED, and 203 lines in the company's own log read::

        hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did
        not redo the work the QC asked for after 3 refusals ... -- failing
        the piece so the COO can re-plan it

    Every file of the job sat at the cap: the count is read across the
    whole job for the same file, and the piece the COO re-plans is BORN
    at the cap -- so it dies on its FIRST refusal, the COO re-plans it
    again, and the round repeats. ``tests/e2e/flows.spec.ts`` had been
    re-planned thirty-three times in eighteen hours.

    So the cap now ends in a STATE. When a file has had its chances the
    piece is marked EXHAUSTED, the replacement planner does not plan that
    file again, and the job ends with the file named -- instead of
    spending the customer's money on a loop that cannot converge.

    The mark lives on the PIECE, because a piece is APPENDED to and a
    job's spec is rewritten: a note on the piece cannot be lost by a
    concurrent write of the job.

    v2.2.327. THE READER READS A DICT TOO.

    The ship gate reads its pieces as DICTS (they come off the store as
    plain rows), and a reader that only understands objects answers
    "False" for every dict -- so the gate would never see the cap. Two
    readers of one fact is how the two copies drift.
    """
    notes = getattr(sub, "notes", None)
    if notes is None and isinstance(sub, dict):
        notes = sub.get("notes")
    if not isinstance(notes, list):
        return False
    for n in notes:
        if not (isinstance(n, dict)
                and n.get("kind") == "revision_exhausted"):
            continue
        # v2.2.328. THE MARK IS READ UNDER THE CURRENT RULE.
        #
        # The exhaustion mark carries the rule that produced it, exactly
        # like the refusal does. A mark made under a rule that has been
        # superseded is HISTORY, not debt: the cap it recorded was
        # reached under guidance the worker could not follow, so it must
        # not keep the file from being worked on again.
        #
        # The mark with no rule at all is kept, because a mark the kernel
        # cannot attribute to a rule is not history.
        rule = str(n.get("rule") or "")
        if rule and rule != REVISION_REFUSAL_RULE:
            continue
        return True
    return False


def exhausted_files_for_a_job(tasks: Any, task_id: str) -> list[str]:
    """The files of a job that have had their chances. (v2.2.325) ONE reader.

    The customer reads the job's failure reason, so the file that could
    not be produced has to be NAMED in it. This is the one place that
    answers "which files of this job are finished being worked on?".
    """
    out: list[str] = []
    if tasks is None:
        return out
    try:
        subs = tasks.all_subtasks(parent_id=str(task_id or ""))
    except Exception:  # noqa: BLE001
        return out
    seen: set[str] = set()
    for s in subs:
        if not piece_is_exhausted(s):
            continue
        spec = piece_spec(s)
        path = piece_output_path(
            spec, str(getattr(s, "deliverable_path", "") or ""))
        if not path:
            continue
        try:
            name = job_relative_name(path, str(task_id or ""))
        except Exception:  # noqa: BLE001
            name = ""
        if not name:
            name = path.rstrip("/").rsplit("/", 1)[-1]
        key = name.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(name.strip())
    return out


def failed_piece_replacements(tasks: Any, task_id: str,
                              hash_reader: Any = None,
                              company_id: str = "") -> list[dict[str, Any]]:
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
    # v2.2.204. THE NOTES ARE READ DOWN THE WHOLE CHAIN.
    #
    # The piece's own notes are the notes of the LAST thing that
    # happened to it -- and for a revision that failed on a refusal,
    # that is the refusal, not the reviewer's verdict. The reviewer's
    # verdict is on the piece it revises, and on the one before that.
    #
    # Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    # 2026-10-27: the notes were gone by the third revision, so the
    # worker was asked to fix notes nobody could see, and it spent its
    # turn looking for them instead of writing the file.
    by_id = {str(getattr(s, "id", "") or ""): s for s in subs}
    for s in subs:
        state = getattr(s, "state", None)
        state = getattr(state, "value", state)
        if str(state) != "failed":
            continue
        # v2.2.325. A FILE THAT HAS HAD ITS CHANCES IS NOT PLANNED AGAIN.
        #
        # The replacement planner is the loop generator: the piece fails,
        # the COO is asked to re-plan it, the new piece is born at the
        # refusal cap and dies on its first refusal, and the round
        # repeats. So a piece whose file has had its chances is not in
        # this list -- and because this is the ONE reader every planner
        # goes through, the loop stops everywhere at once.
        if piece_is_exhausted(s):
            continue
        # v2.2.251. A FAILED PIECE ASSIGNED TO A REVIEWER IS NOT A
        # REPLACEMENT.
        #
        # The reviewer is not a worker: the kernel sends every finished
        # piece to it BY ITSELF, so a piece assigned to the reviewer would
        # sit and wait for a verdict on itself. And a plan that carries
        # one is REFUSED AS A WHOLE -- which took the kernel's own rescue
        # plan down with it, and with it the job.
        #
        # Live proof -- the LumiGreet job (8d350c8a), 2026-10-28 21:19:17,
        # the kernel's own log:
        #
        #   the kernel could not plan the replacement for 8d350c8a: 1
        #   piece(s) in this plan are assigned to an orchestrator: 'QC'
        #   (subtask 4). The reviewer is not a worker -- the kernel sends
        #   every finished piece to it by itself, so a piece assigned to
        #   it would wait for a verdict on itself.
        #
        #   stall watchdog: giving up on task 8d350c8a -- the piece(s)
        #   3776772c (.env.example), 82e00698 (backend/src/worker.ts)
        #   failed and no replacement was planned after 3 re-asks
        #
        # So the job had 27 of its 28 files on disk, two pieces with ONE
        # actionable defect each, and it DIED -- because the rescue plan
        # carried a piece for the REVIEWER.
        #
        # "jobs need to finnish there is no getting stuck unless its
        # something like the API key stops working bots dont get to decide
        # the completion of the job."
        try:
            from .roster import ORCHESTRATOR_ROLES
        except Exception:  # noqa: BLE001
            ORCHESTRATOR_ROLES = ("CEO", "CFO", "Sales", "COO", "QC")
        if str(getattr(s, "assigned_to", "") or "").strip() in ORCHESTRATOR_ROLES:
            # Not work a worker owes: there is nothing to replace.
            continue
        # v2.2.266. One reader: a spec that is not a dict is empty.
        spec = piece_spec(s)
        # v2.2.337. A FILE THAT IS NOT OWED IS NOT PLANNED AGAIN.
        #
        # This reader is the ONE the COO is told to follow: the "way out"
        # request names these pieces and their files, and the kernel's own
        # rescue plan is built from them. So a piece whose file is whole on
        # disk and that nobody has rejected is work nobody asked for, and
        # planning it again is what made the customer's LumiGreet job
        # (44c4247c) reach 1,391 pieces without one of them changing.
        #
        # The company id is what lets the reader LOOK at the bytes. Without
        # it the reader cannot see the disk, so it keeps every piece -- a
        # caller that only wants the list of failed pieces (the customer's
        # failure reason) asks for exactly that.
        if company_id:
            try:
                _path = piece_output_path(
                    spec, str(getattr(s, "deliverable_path", "") or ""))
                _name = job_relative_name(str(_path or ""),
                                          str(task_id or "")) or ""
            except Exception:  # noqa: BLE001
                _name = ""
            if _name and not file_owes_work(tasks, task_id, _name,
                                            company_id=company_id,
                                            hash_reader=hash_reader):
                continue
        out.append({
            "subtask_id": str(getattr(s, "id", "") or ""),
            "title": str(getattr(s, "title", "") or ""),
            "role": str(getattr(s, "assigned_to", "") or ""),
            "output_path": _replacement_output_path(
                spec, str(getattr(s, "deliverable_path", "") or ""),
                tasks, task_id),
            "qc_feedback": _notes_about_the_file_on_disk(
                subs, s, by_id, hash_reader),
            "final": bool(getattr(s, "final", False)),
        })
    return out


def _declared_files_of(tasks: Any, task_id: str) -> list[str]:
    """The files the JOB declared. ONE reader.

    v2.2.303. A piece cannot know whether it is the shipper of a package
    without knowing what the job asked for, and the job's declared list
    is the one answer.
    """
    try:
        parent = tasks.get(str(task_id or ""))
    except Exception:  # noqa: BLE001
        return []
    spec = getattr(parent, "spec", None)
    if not isinstance(spec, dict):
        return []
    try:
        from .brief import contract_for
    except Exception:  # noqa: BLE001
        return []
    try:
        contract = contract_for(spec) or {}
    except Exception:  # noqa: BLE001
        return []
    return [str(f) for f in (contract.get("required_files") or []) if str(f)]


def _replacement_output_path(spec: Any, deliverable_path: str, tasks: Any,
                             task_id: str) -> str:
    """The FILE a REPLACEMENT piece owns.

    v2.2.303. A REVISION OF A PACKAGING PIECE DOES NOT OWN THE ENTRY.

    The replacement carries the failed piece's own file -- a replacement
    that writes a different file is a different job. That is right for
    every piece EXCEPT the one that ships the package: the packaging
    piece owns the JOB FOLDER (v2.2.181, v2.2.182), and the kernel
    builds the package at delivery.

    Live proof -- the customer's LumiGreet job (8d350c8a), measured on
    the deployed v2.2.302 build: the plan the COO made carried the
    packaging piece with ``output_path: jobs/<task>/compose.yaml``, so
    the ENTRY was owned by the shipper of the package again -- the one
    piece in the job whose own brief says "do not rewrite another
    piece's source file". v2.2.302 fixed the NEW plan; the REVISION
    path carried the old path, and the revision is the path a job
    takes when a piece fails.

    So a replacement of a packaging piece owns the JOB FOLDER, and the
    entry -- which nobody owns -- is OWED (v2.2.224), and the kernel
    plans a piece that writes it.
    """
    path = piece_output_path(spec, deliverable_path)
    declared = _declared_files_of(tasks, task_id)
    if not declared:
        return path
    try:
        if not piece_is_a_packaging_piece(spec, declared):
            return path
    except Exception:  # noqa: BLE001
        return path
    job = str(task_id or "").strip()
    return "jobs/%s/" % job if job else path


#: v2.2.237. THE WARNING THAT GOES BEFORE THE NOTES.
#:
#: The reviewer's notes are about a VERSION of the file. When the file on
#: disk has been rewritten since, the notes are still the best thing the
#: kernel has -- but they are not the whole truth, and a worker that reads
#: them as the whole truth will either re-fix what is already fixed or
#: (worse) conclude that the file on disk is not the file it was asked
#: about, and go looking for the truth instead of writing.
_STALE_NOTES_WARNING = (
    "THE FILE ON DISK IS NOT THE VERSION THESE NOTES WERE WRITTEN "
    "ABOUT -- it has been rewritten since the reviewer wrote them, so "
    "some of the points below may already be fixed. Read the file FIRST. "
    "Make sure every point below is really addressed in the file you are "
    "about to write, then write it and hand it to the QC.\n\n"
)


#: The head of the warning, so a builder can tell whether the notes carry
#: it without repeating the whole sentence.
_STALE_NOTES_HEAD = _STALE_NOTES_WARNING[:40]

#: The marker the kernel writes when it carries the reviewer's notes on.
#:
#: v2.2.258. The kernel's own sentence about a file is NOT the reviewer's
#: feedback, and it must never be carried forward as if it were.
_REVIEWER_NOTES_MARKER = "The reviewer's notes on the last version:"

#: The kernel's own sentence about a file whose rejection still stands.
#:
#: v2.2.258. It is a FACT about the file, and the reviewer's notes are
#: what sits under it. It is named here so the reader that separates the
#: two can recognise it -- and so the sentence is written in ONE place.
REJECTION_STILL_OWES = (
    "the reviewer rejected this file and the file on disk is still the "
    "version that was rejected")


def piece_spec(piece: Any) -> dict[str, Any]:
    """The piece's spec, as a dict -- ALWAYS a dict.

    v2.2.266. A SPEC THAT IS NOT A DICT IS AN EMPTY SPEC.

    The model can write a string into a plan item's "spec" field -- it
    did: "URGENT - the manifest still on disk is the OLD rejected
    revision. Overwrite it now with write_file..." -- and the piece was
    stored with that string as its spec.

    Every reader that expected a dict then raised, and the exception
    reached the CUSTOMER, on the dashboard, with the job working and
    30 of 30 files on disk:

        Live work is unavailable: 500 Internal Server Error:
        'str' object has no attribute 'get'

        The reviewer's verdicts could not be read. 500 Internal Server
        Error: 'str' object has no attribute 'get'

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29, piece
    f128b7ae.

    So: ONE reader, and it never raises. A spec that is not a dict is an
    EMPTY spec -- the piece still has its id, its role, its state and
    its notes; it just declares no file. One bad record must not close
    a door for the customer.
    """
    spec = piece.get("spec") if isinstance(piece, dict) \
        else getattr(piece, "spec", None)
    return spec if isinstance(spec, dict) else {}


#: v2.2.338. THE FACTS A PIECE'S RECORD MUST CARRY.
#:
#: The ship gate reads its pieces as DICTS, and the reader that answers "is
#: this piece's rejection still owed" needs every one of these. A record
#: without them answers a DIFFERENT question -- and the gate and the planner
#: then disagree about what the job owes.
PIECE_RECORD_FIELDS = (
    "id",              # who it is
    "state",           # where it is
    "spec",            # which file it owns
    "deliverable_path",
    "title",
    "created_at",      # was a LATER piece its replacement?
    "last_verdict",    # did the REVIEWER fail it?
    "last_notes",      # what did the reviewer say?
    "qc_file_hash",    # which BYTES did the reviewer judge?
    "notes",           # the refusal cap: has the file had its chances?
)


def piece_record(piece: Any) -> dict[str, Any]:
    """The record of a piece that the kernel's own readers use. (v2.2.338)

    ONE builder, so the shape of the record is written down in ONE place
    and a reader cannot be handed a piece that is missing a fact.

    WHY THIS EXISTS

    Live proof -- the customer's LumiGreet job (``44c4247c``), measured on
    the deployed v2.2.337 build, 2026-11-23. The job had ALL THIRTY
    declared files whole on disk, no outstanding rejection anywhere, and
    the v2.2.337 reader said it owed NOTHING. And the ship gate said the
    job had a FAILED subtask and skipped it -- every fifteen seconds.

    The two readers disagreed because they read DIFFERENT DATA. The gate
    built each piece as a dict with five fields::

        id, state, deliverable_path, spec, title

    and the reader of "is this rejection still owed" needs four more:

    * ``notes`` -- where the refusal cap is recorded. Without it the gate
      cannot see that the file spent its chances (v2.2.327), so an
      EXHAUSTED piece reads as a live debt;
    * ``last_verdict`` -- whether the REVIEWER failed it. Without it the
      reader takes the branch "it was not the reviewer who failed it", and
      says the work is still owed;
    * ``last_notes`` and ``qc_file_hash`` -- what the reviewer said, and
      which BYTES they judged (the v2.2.235 hash test).

    Measured on that job, piece ``5db1921d`` (README.md):

        THE GATE'S DICT  -> still owed: True   (the job is blocked)
        THE REAL OBJECT  -> still owed: False  (the file spent its cap)

    So the record is built HERE, and it carries every fact the readers
    read. The reader of a piece and the record of a piece are ONE pair.
    """
    def _get(name: str, default: Any = "") -> Any:
        if isinstance(piece, dict):
            return piece.get(name, default)
        return getattr(piece, name, default)

    state = _get("state", "")
    record: dict[str, Any] = {
        "id": str(_get("id", "") or ""),
        "state": str(getattr(state, "value", state) or ""),
        "spec": piece_spec(piece),
        "deliverable_path": str(_get("deliverable_path", "") or ""),
        "title": str(_get("title", "") or ""),
        "created_at": float(_get("created_at", 0) or 0),
        "last_verdict": str(_get("last_verdict", "") or ""),
        "last_notes": str(_get("last_notes", "") or ""),
        "qc_file_hash": str(_get("qc_file_hash", "") or ""),
        "notes": _get("notes", []) or [],
    }
    return record


def reviewer_notes_only(notes: str) -> str:
    """The REVIEWER's notes inside a note, and nothing else. ONE reader.

    v2.2.258. THE KERNEL'S OWN SENTENCE IS NOT THE REVIEWER'S FEEDBACK.

    The kernel's fact about a file -- "the reviewer rejected this file
    and the file on disk is still the version that was rejected" -- was
    carried forward together with the reviewer's notes, because a
    piece's ``last_notes`` holds the WHOLE note and the next round
    wrapped the whole thing again. So the note grew one level per
    round::

        the reviewer rejected this file and the file on disk is still
        the version that was rejected

        The reviewer's notes on the last version:
        the reviewer rejected this file and the file on disk is still
        the version that was rejected

        The reviewer's notes on the last version:
        <the reviewer's actual defect list>

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the worker
    for ``backend/src/routes.ts`` was told to "address EVERY point in
    the QC feedback", and the feedback was the kernel's own sentence
    twice over, with the real defects at the bottom of it. The brief
    said "the notes below say why" and then "There are no reviewer
    notes for this file", in the same paragraph.

    So the reviewer's notes are read OUT of the note: everything after
    the LAST marker. A piece whose notes are a plain verdict keeps them
    whole, and the warning about a file that has moved on stays in
    front.
    """
    text = str(notes or "")
    if not text:
        return ""
    head = ""
    if text.startswith(_STALE_NOTES_HEAD):
        head = _STALE_NOTES_WARNING
        text = text[len(_STALE_NOTES_WARNING):].strip()
    idx = text.rfind(_REVIEWER_NOTES_MARKER)
    if idx >= 0:
        text = text[idx + len(_REVIEWER_NOTES_MARKER):].strip()
    if text.startswith(REJECTION_STILL_OWES):
        # The kernel's own fact about the file, and nothing else under
        # it: the reviewer said nothing, so there are no notes.
        text = text[len(REJECTION_STILL_OWES):].strip()
    return (head + text).strip()

def _piece_file_name_of(piece: Any) -> str:
    """The FILE a piece owns, by name. ONE reader for a piece."""
    if isinstance(piece, dict):
        spec = piece.get("spec") or {}
        path = str(piece.get("deliverable_path") or "")
    else:
        spec = getattr(piece, "spec", None) or {}
        path = str(getattr(piece, "deliverable_path", "") or "")
    if not path and isinstance(spec, dict):
        path = str(spec.get("output_path") or "")
    name = path.rsplit("/", 1)[-1].strip() if path else ""
    return name


def _piece_field(piece: Any, name: str, default: Any = "") -> Any:
    """One field of a piece, in either shape."""
    if isinstance(piece, dict):
        return piece.get(name, default)
    return getattr(piece, name, default)


def _piece_path_of(piece: Any) -> str:
    """The workspace-relative path of the file a piece owns."""
    if isinstance(piece, dict):
        spec = piece.get("spec") or {}
        path = str(piece.get("deliverable_path") or "")
    else:
        spec = getattr(piece, "spec", None) or {}
        path = str(getattr(piece, "deliverable_path", "") or "")
    if not path and isinstance(spec, dict):
        path = str(spec.get("output_path") or "")
    return path


def _reviewer_verdict_for_a_file(pieces: list[Any],
                                  file_name: str) -> tuple[str, str]:
    """The reviewer's OWN last verdict on a file, and the bytes it judged.

    v2.2.237. THE REVIEWER'S VERDICT IS ABOUT THE REVIEWER'S BYTES.

    A piece's ``spec.qc_feedback`` is INHERITED: it is the verdict on the
    version that piece REVISES. So a chain of revisions carries one
    verdict down every generation -- and it describes a version of the
    file that stopped existing generations ago.

    Live proof -- the Neuragreet web-app job (13f6a6c9), measured on the
    v2.2.236 build. The Programmer was asked to redo ``app.js`` with the
    reviewer's notes "1) app.js IS MISSING FROM THE JOB FOLDER" -- while
    app.js sat on disk with seventeen thousand bytes, and the notes came
    from a review of a set that had no app.js in it at all. The worker
    could not reconcile the notes with the disk, so it spent a whole turn
    LOOKING for the truth (fourteen reads: the verdict file, the brief
    extract, the package manifest, the stylesheet twice, the script in
    three slices, the conversation log) and wrote nothing. The job could
    neither ship nor fail.

    So the notes for a file are the reviewer's OWN last verdict on that
    file -- the newest piece the reviewer actually rejected, read from
    its ``last_notes`` -- and not a verdict inherited down a chain of
    revisions.

    Returns ``(notes, judged_hash)``. The hash is the bytes the reviewer
    judged, so the caller can say whether the file on disk is still those
    bytes.

    v2.2.339. TWO READERS, TWO CONTRACTS.

    This reader UNWRAPS: it hands back what the reviewer SAID, with the
    kernel's own sentence about the file taken off (the v2.2.258 and
    v2.2.316 rule). It does not JUDGE. The question "does this verdict
    name a defect?" belongs to the reader that DECIDES -- the one that
    says what the job owes -- and it is asked with the ONE reader of
    that question, ``actionable_notes``.

    The first draft of v2.2.339 put the judgement INSIDE this reader, so
    a hollow verdict came back as "". That broke the shipped v2.2.316
    contract -- the reader must hand back the reviewer's own text -- and
    the two contracts were fighting over one function. The rule is now
    split where the CONSEQUENCES split: the unwrapper unwraps, and the
    decider decides.

    What this reader DOES do with a hollow verdict is not return it as
    the answer: a note that names no defect is not a rejection, so it is
    not the piece the reviewer actually rejected, and the reader moves
    on to the one that is.
    """
    best_notes = ""
    best_hash = ""
    best_at = -1.0
    hollow_notes = ""
    hollow_at = -1.0
    for piece in pieces or []:
        if _piece_file_name_of(piece) != file_name:
            continue
        if str(_piece_field(piece, "last_verdict", "") or "") != "fail":
            continue
        # v2.2.258. The reviewer's VERDICT, without the kernel's own
        # sentence wrapped around it.
        notes = reviewer_notes_only(
            str(_piece_field(piece, "last_notes", "") or ""))
        try:
            at = float(_piece_field(piece, "created_at", 0) or 0)
        except (TypeError, ValueError):
            at = 0.0
        if not actionable_notes(notes):
            # v2.2.339. A VERDICT THAT NAMES NO DEFECT IS NOT A VERDICT.
            #
            # So this is NOT the piece the reviewer actually rejected, and
            # the reader keeps looking for the one that is. But the
            # reviewer's own words are the reviewer's own words: they are
            # kept, and handed back if nothing else named a defect --
            # the v2.2.316 contract is that the reader gives the worker
            # what the reviewer SAID, not the kernel's sentence about it.
            #
            # Live proof -- the customer's LumiGreet job (44c4247c),
            # measured on the deployed v2.2.338 build, 2026-11-23. The
            # note on the piece for ``infra/compose.production.yaml`` was
            # the writer's own words ("Context for job 44c4247c-... was
            # compacted away and I cannot see the brief ... Requesting
            # the brief details ... from OWNER before writing
            # infra/compose.production.yaml"). The file on disk was
            # 16,157 bytes and WHOLE, it had been through NINETY-TWO
            # pieces, and the job could not ship because of it.
            if at >= hollow_at:
                hollow_at = at
                hollow_notes = notes
            continue
        if at >= best_at:
            best_at = at
            best_notes = notes
            best_hash = str(_piece_field(piece, "qc_file_hash", "") or "")
    if best_notes:
        return best_notes, best_hash
    # Nothing named a defect. The reviewer's own words are handed back --
    # unwrapped, as the v2.2.316 contract says -- and NO judged bytes,
    # because a verdict that names no defect judged nothing.
    #
    # Whether that verdict IS a verdict is the CALLER's question, and it
    # is asked with the ONE reader of it: ``actionable_notes``.
    return hollow_notes, ""


def _notes_about_the_file_on_disk(pieces: list[Any], piece: Any,
                                   by_id: dict[str, Any],
                                   hash_reader: Any = None) -> str:
    """The notes for a piece's FILE, and the warning when they are old.

    v2.2.316. THE NOTES THAT GO OUT NAME A DEFECT, OR THEY ARE "".

    This is the reader the plan payload is built from: its answer
    becomes ``spec.qc_feedback`` on the replacement piece, and the COO
    is told to copy it VERBATIM. So whatever comes out of here is what
    a worker is told to repair.

    The reader used to hand over whatever was in the notes -- including
    a verdict that named no defect at all ("placeholder - not a real
    review", "Not a deliverable review -- placeholder pending file
    write."). The worker was then told "the notes below say why" and
    the notes below said nothing, so it rewrote the file, the kernel
    saw the same bytes, refused the hand-off, and the piece failed.

    "" is the honest answer. It is what makes the revision brief say
    the file is OWED and that there is no verdict naming a defect,
    which is the truth.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the deployed v2.2.315 build, 2026-11-22: seven pieces failed with
    feedback that named no defect, and three of them were handed a
    wrapped hollow verdict and told to redo the file.
    """
    file_name = _piece_file_name_of(piece)
    notes = ""
    judged = ""
    if file_name:
        notes, judged = _reviewer_verdict_for_a_file(pieces, file_name)
    if not notes:
        # No reviewer has ruled on this file since: fall back to the chain,
        # which is the v2.2.204 rule and still the best thing the kernel
        # has.
        notes = _notes_down_the_chain(piece, by_id)
    notes = actionable_notes(notes)
    if not notes:
        return ""
    if hash_reader is not None and judged:
        path = _piece_path_of(piece)
        try:
            current = str(hash_reader(path) or "") if path else ""
        except Exception:  # noqa: BLE001
            current = ""
        if current and current != judged:
            notes = _STALE_NOTES_WARNING + notes
    return notes


def _piece_id(piece: Any) -> str:
    """The id of a piece, in either shape."""
    if isinstance(piece, dict):
        return str(piece.get("id") or "")
    return str(getattr(piece, "id", "") or "")


def _piece_notes(piece: Any) -> tuple[str, str]:
    """The notes a piece carries, and the piece it revises.

    The notes are the piece's OWN ``spec.qc_feedback`` first -- that is
    the reviewer's verdict on the version it revises -- and then its
    ``last_notes``. A piece in EITHER shape answers the same way, so the
    kernel and the control plane cannot give two different answers about
    the same file.
    """
    # v2.2.258. The reviewer's notes, and not the kernel's wrapper.
    #
    # v2.2.261. A SPEC THAT IS NOT A DICT IS NOT A CRASH.
    #
    # A piece's spec is a dict -- but the MODEL can write a string into
    # the field (it did: "URGENT - the manifest still on disk is the OLD
    # rejected revision. Overwrite it now with write_file..."), and the
    # piece was stored with that string as its spec. The reader below
    # called ``spec.get`` on it and raised, and the exception came out of
    # the rescue planner -- so the plan was EMPTY, the resume said "the
    # kernel could not plan a replacement for this job", and the job sat
    # parked with every route into it closed.
    #
    # Live proof -- the LumiGreet job (8d350c8a), 2026-10-29, piece
    # f128b7ae: "could not read the failed pieces of 8d350c8a" /
    # AttributeError: 'str' object has no attribute 'get'.
    if isinstance(piece, dict):
        spec = piece_spec(piece)
        notes = reviewer_notes_only(str(spec.get("qc_feedback") or ""))
        if not notes:
            notes = reviewer_notes_only(str(piece.get("last_notes") or ""))
        return notes, str(spec.get("revision_of") or "")
    spec = piece_spec(piece)
    notes = reviewer_notes_only(str(spec.get("qc_feedback") or ""))
    if not notes:
        notes = reviewer_notes_only(str(getattr(piece, "last_notes", "") or ""))
    return notes, str(spec.get("revision_of") or "")


def _notes_down_the_chain(piece: Any, by_id: dict[str, Any]) -> str:
    """The notes for a piece, from the piece or from the chain it revises.

    v2.2.204. The chain is walked through ``spec.revision_of``. The
    piece's OWN spec comes first (that is the QC's verdict on the
    version it revises), then its notes, and then the piece it revises,
    and so on.

    v2.2.205. The walk itself moved into ``_piece_notes`` so the
    control plane -- which reads the store's plain dicts -- and the
    kernel -- which reads its own objects -- walk the chain the SAME
    way. One walk, one answer.
    """
    seen: set[str] = set()
    cur: Any = piece
    while cur is not None:
        cid = _piece_id(cur)
        if cid in seen:
            return ""
        seen.add(cid)
        notes, rev = _piece_notes(cur)
        if notes:
            return notes
        cur = by_id.get(rev) if rev else None
    return ""


def notes_for_piece(pieces: Any, subtask_id: str,
                    current_hash: str = "") -> str:
    """The notes a piece carries, read down the WHOLE revision chain.

    v2.2.205. WHY THIS IS PUBLIC.

    The customer asked: "do rejections come with explanations so they
    can be fixed?" The answer has to be shown IN THE PRODUCT, and the
    product reads the legacy store -- the plain dicts of
    ``subtasks.json`` -- not the kernel's objects.

    So this is the same reader the kernel uses, pointed at a list of
    pieces in EITHER shape. One walk of the chain, one answer: what the
    customer is shown and what the worker was told cannot disagree.

    ``pieces`` is a list of pieces -- dicts from the store, or the
    kernel's own objects.
    """
    if not pieces or not subtask_id:
        return ""
    by_id: dict[str, Any] = {}
    for piece in pieces:
        cid = _piece_id(piece)
        if cid:
            by_id[cid] = piece
    piece = by_id.get(str(subtask_id))
    if piece is None:
        return ""
    notes = _notes_about_the_file_on_disk(list(by_id.values()), piece, by_id)
    if current_hash:
        file_name = _piece_file_name_of(piece)
        judged = ""
        if file_name:
            _, judged = _reviewer_verdict_for_a_file(
                list(by_id.values()), file_name)
        if judged and judged != current_hash:
            notes = _STALE_NOTES_WARNING + notes
    return notes


def piece_redo_notes(tasks: Any, task_id: str, subtask_id: str,
                     current_hash: str = "") -> str:
    """The notes a worker needs to REDO this file.

    v2.2.204. THE NOTES MUST SURVIVE THE CHAIN.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. The reviewer rejected index.html with three must-fix
    items. The piece that carried the notes was superseded by a
    revision; the revision carried them in its spec; the piece after
    that carried nothing, and neither did the next eleven. So the
    worker was asked to "address every point in the QC's feedback" with
    no feedback to address, and it spent its turn looking for the notes
    instead of writing the file. The kernel called that a failure and
    replaced the piece -- with the notes already lost.

    So the notes are read from the WHOLE chain: the piece's own spec
    first, then the piece it revises, and so on.

    One reader, so the message that asks for the redo and the
    replacement brief cannot give the worker two different sets of
    notes.
    """
    if tasks is None or not subtask_id:
        return ""
    try:
        subs = tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        return ""
    by_id = {str(getattr(s, "id", "") or ""): s for s in subs}
    piece = by_id.get(str(subtask_id))
    if piece is None:
        return ""
    return notes_for_piece(subs, str(subtask_id), current_hash)


def write_it_in_parts(path: str = "") -> str:
    """The sentence that tells a worker HOW to write a file that is longer
    than one message can carry.

    v2.2.324. ONE BUILDER, SO THE TWO NOTES CANNOT DISAGREE.

    ``write_file`` takes an ``append`` flag, and its OWN description says:

        To write a file that is longer than one message can carry, write
        the first part with this tool and every part after it with
        append=true.

    And the note the kernel sends when the provider CUTS THE ANSWER OFF
    says it too (v2.2.319). The note that asks the worker to REDO the
    reviewer's rejected work -- the one the worker reads when it is about
    to write the file -- did not say it, and neither did the piece's
    brief.

    Live proof -- the customer's LumiGreet job (``44c4247c``), measured on
    the deployed v2.2.322 build, 2026-11-22. The three biggest files the
    customer named --

        backend/src/routes.ts       96,478 bytes
        backend/src/worker.ts       47,021 bytes
        tests/e2e/flows.spec.ts     35,672 bytes

    -- all failed with the same words: "the worker wrote nothing this
    turn, so the file at ... is the old one", and then "the worker did not
    redo the work the QC asked for after 3 refusals".

    And the kernel is why the worker wrote nothing. A revision piece whose
    file has not moved is told to WRITE it, and every other tool is
    refused first:

        piece file not written: refusing read_file for Copywriter (piece
        8b601ae2) -- the file is jobs/.../frontend/src/App.tsx and a read
        cannot produce it

        piece file not written: refusing run_python for Programmer (piece
        0da25e44) -- the file is .../tests/integration/api.test.ts and a
        script cannot produce it

    So the only way to satisfy the kernel is ``write_file`` with the whole
    file -- and the note said exactly that, in one call:

        Write it now: write_file(path="jobs/.../backend/src/routes.ts",
        content=...) with the finished file

    A 96 KB file does not fit in one message. The worker wrote it, the
    provider cut the answer off, the kernel refused the cut-off write
    (v2.2.319), the worker tried again, and the piece died. The mechanism
    that would have carried the file was one sentence away.
    """
    raw = str(path or "").strip()
    where = '"%s"' % raw if raw else '"<the path in your assignment>"'
    return (
        " If the file is longer than one message can carry, write it in "
        "parts: the first part with write_file(path=%s, content=...) and "
        "every part after it with write_file(path=%s, content=..., "
        "append=true)." % (where, where)
    )


def _the_notes_to_answer(piece: Any, tasks: Any, task_id: str) -> str:
    """The reviewer's notes for this piece's FILE. ONE reader. (v2.2.335)

    The rejection lives on the piece the reviewer RULED ON, and a revision
    only NAMES that piece (``spec.revision_of``). So the notes are read
    the way the replacement plan reads them --
    ``_notes_about_the_file_on_disk`` -- which is the reader the
    replacement piece's ``spec.qc_feedback`` is built from. The piece's
    OWN notes are the fallback, so a piece that carries them works the
    same way with or without the store.

    v2.2.335. MEASURED ON THE LIVE JOB, BOTH READINGS AGREE.

    The customer's LumiGreet job (44c4247c), measured on the deployed
    v2.2.334 build: eleven live pieces were read BOTH ways -- the piece's
    own notes, and the chain -- and the two readings gave the SAME
    answer for every one of them. So this reader adds the chain without
    changing what the live job is told.

    Why it matters: the pieces whose rejection lives on an ANCESTOR would
    otherwise read as "nothing to answer", and the hand-over gate would
    hand the rejected bytes to the reviewer -- which is the defect
    v2.2.129 closed.
    """
    if tasks is not None and task_id:
        try:
            subs = list(tasks.all_subtasks(parent_id=task_id))
        except Exception:  # noqa: BLE001
            subs = []
        if subs:
            by_id = {_piece_id(s): s for s in subs}
            try:
                notes = _notes_about_the_file_on_disk(subs, piece, by_id)
            except Exception:  # noqa: BLE001 -- a reader must never crash
                notes = ""
            if notes:
                return str(notes)
    spec = piece_spec(piece)
    raw = "%s\n%s" % (str(spec.get("qc_feedback") or ""),
                      str(_piece_field(piece, "last_notes", "") or ""))
    return actionable_notes(reviewer_notes_only(raw))


def piece_has_work_to_answer(piece: Any, tasks: Any = None,
                              task_id: str = "", name: str = "") -> bool:
    """Is there something for this worker to ANSWER? (v2.2.335)

    ONE reader, and it answers for the NOTE, the auto hand-over gate and
    the message-path hand-over gate alike -- so the three cannot disagree
    about what the worker is being asked to fix.

    v2.2.334. THE BYTES MUST CHANGE ONLY WHEN SOMETHING IS WRONG WITH
    THEM. "Something" is the reviewer's verdict naming a defect FOR THIS
    PIECE'S OWN FILE: the notes name a defect (``actionable_notes``), and
    they are about this file (``notes_are_about_this_file`` -- the reader
    the brief uses, so the brief and the gate cannot disagree).

    A piece with nothing to answer has no rewrite to do: the file on disk
    is the deliverable and the hand-over owns it.

    v2.2.335. AND A REVISION WITH NOTHING TO ANSWER IS NOT OWED A REWORK,
    SO NOTHING MAY REFUSE ITS HAND-OVER.

    This reader is what the hand-over gate asks now. Before, the gate had
    its own rule -- "a revision whose worker wrote nothing this turn" --
    and it refused the hand-over of files nobody had asked to be redone.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.334 build, 2026-11-23. FIVE pieces were exhausted by
    that gate -- README.md, the maskable icon, the Caddyfile,
    compose.production.yaml and the Dockerfile -- and NOT ONE of them
    carried a reviewer's note. The log said, for the Dockerfile::

        hand-off on disk REFUSED for 44c4247c: the piece e0560f67 is a
        revision and the worker wrote nothing this turn, so the file at
        .../Dockerfile is the old one.

    The worker had nothing to fix and could not fix it. The piece failed,
    the file was planned again, and the job reached 1,314 pieces.

    The three answers this reader gives, and they are the three states of
    a revision:

    * it is a revision AND the notes name a defect for THIS file --
      there IS work to answer;
    * it is a revision and the notes name NO defect -- there is nothing
      to answer, so no gate may refuse it;
    * it is a revision and the notes name a defect for ANOTHER file --
      this piece owns ONE file, and it is not the one that was rejected,
      so again there is nothing to answer HERE.
    """
    spec = piece_spec(piece)
    if not str(spec.get("revision_of") or ""):
        # Not a revision: it was planned to WRITE the file, so there is
        # no rejection to answer.
        return False
    verdict = str(_piece_field(piece, "last_verdict", "") or "")
    if verdict and verdict not in ("fail", "pass"):
        # It was not the REVIEWER who failed it, and it did not pass
        # either: the deterministic check, the model-time budget or the
        # COO was. Something is wrong with the work, and it is not a
        # reviewer's notes -- so there is still work to do.
        return True
    notes = _the_notes_to_answer(piece, tasks, str(task_id or ""))
    if not notes:
        # Nothing named a defect: there is no rejection to answer.
        return False
    if not name:
        path = _piece_path_of(piece)
        try:
            name = job_relative_name(str(path or ""), str(task_id or ""))
        except Exception:  # noqa: BLE001
            name = ""
    if not name:
        # The kernel does not know which file this piece owns. Do not
        # guess: keep the work.
        return True
    return bool(notes_are_about_this_file(notes, name))


def file_state_on_disk(company_id: str, task_id: str, name: str) -> dict:
    """What the file on disk IS. ONE reader, so every caller agrees.

    v2.2.334. The state of the file decides what the kernel tells the
    worker, and the kernel tells the worker in three different places:
    the BRIEF, the NOTE in the tool result, and the hand-over. Three
    places, one fact -- they must ask ONE question the same way, or the
    worker is told two things that cannot both be true.

    The answer is a dict:

    * ``"exists"`` -- the file is on disk;
    * ``"whole"``  -- the file on disk is a WHOLE file, so it is a
      deliverable and nothing has to change;
    * ``"reason"`` -- why it is not whole ("" when it is).

    The reader of "is this file whole" is ``complete.file_incomplete_reason``
    -- the SAME reader the delivery gate, the write gate and the
    owed-file reader ask, so a file cannot be whole for one of them and
    cut off for another.
    """
    out: dict[str, Any] = {"exists": False, "whole": False, "reason": ""}
    if not company_id or not task_id or not name:
        return out
    try:
        p = job_abs_path(company_id, task_id, name)
    except Exception:  # noqa: BLE001 -- a reader must never crash
        return out
    try:
        if not p.is_file():
            return out
    except OSError:
        return out
    out["exists"] = True
    try:
        # Imported HERE, not at the top: ``complete`` reads this module.
        from .complete import file_incomplete_reason
        reason = str(file_incomplete_reason(p) or "")
    except Exception:  # noqa: BLE001 -- a reader must never crash
        reason = ""
    out["reason"] = reason
    out["whole"] = not reason
    # v2.2.373. A FILE THAT CANNOT BE IMPORTED IS NOT A DELIVERABLE.
    #
    # "Whole" and "runs" are different questions, and the round-3 package
    # the customer has is WHOLE and does not run: its ``server/main.py``
    # raises on import. So the state of the file carries both.
    #
    # The reader is ``importable.the_file_cannot_be_imported`` -- the SAME
    # reader the QC's deterministic check and the delivery gate ask, so they
    # cannot disagree about which files cannot run.
    try:
        from .importable import the_file_cannot_be_imported
        import_reason = str(the_file_cannot_be_imported(
            p, job_dir(company_id, str(task_id or ""))) or "")
    except Exception:  # noqa: BLE001 -- a reader must never crash
        import_reason = ""
    out["import_reason"] = import_reason
    out["importable"] = not import_reason
    return out


def file_owes_work(tasks: Any, task_id: str, name: str,
                   company_id: str = "", hash_reader: Any = None) -> bool:
    """Does this file still OWE work? ONE reader. (v2.2.337)

    A file owes work when EITHER

    1. the bytes on disk are not a whole file -- the file is missing, or it
       was cut off, so the work is to write it whole (``file_state_on_disk``,
       the reader the brief and the write gate use); OR
    2. the reviewer has an OUTSTANDING rejection of it: the reviewer's own
       last verdict on that FILE is a fail, the notes name a defect for THAT
       file, and the bytes on disk are STILL the ones it judged (the
       v2.2.235 hash test).

    Anything else is DONE. The file is a deliverable, nobody has asked for
    it to change, and a plan that writes it is work nobody asked for.

    THE NARROWING, STATED PLAINLY

    The old rule was "declared, and no piece owns it". This rule is
    NARROWER in one direction and WIDER in another, and both matter:

    * NARROWER: a whole file that no piece owns is DELIVERED. It used to
      be owed for ever, and that is what made the customer's job reach
      1,391 pieces (see WHY THIS EXISTS below).
    * WIDER: a file that is NOT on disk is owed, whoever owns it. A
      missing declared file is a hole in the customer's set, and the
      packer does not look for holes -- it checks that the archive
      matches the manifest.

    So the doubt is resolved in the SAFE direction: a file the kernel
    cannot judge (no company, no readable store, an unreadable file) is
    KEPT as owed, because an extra plan item costs one worker turn and
    a hole in the deliverable costs the customer the whole job.

    WHY THIS EXISTS

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.335 build, 2026-11-23. The job had 1,391 pieces, ALL
    THIRTY declared files whole on disk, and no outstanding rejection
    anywhere -- and it could not finish.

    The reader that decided what the job OWED said a file was owed when no
    piece owned it. A file whose every piece was superseded is owned by
    nobody, so it was owed, so:

        * the plan's completeness gate told the COO "the brief still owes
          N files -- call submit_plan again with a piece for each of them";
        * the COO planned a piece for each of them;
        * the new piece superseded the failed one, which left the file owned
          by nobody again;
        * and the round repeated.

    The plan said "replaced by a revision" eighteen times in one second and
    the job reached 1,391 pieces. The bytes on disk never changed.

    So the reader that decides what is owed has to look at the BYTES, the
    way the reader that decides what is on disk does. A file that is whole
    and that nobody has rejected is DELIVERED, whoever owns it.

    The two halves are the two rules the kernel already had: v2.2.322 (a
    file whose bytes are not whole is owed, even when a piece owns it) and
    v2.2.333 (a rejection survives only while the bytes are the ones that
    were rejected). This reader is both of them, in one place.
    """
    rel = job_relative_name(str(name or ""), str(task_id or ""))
    if not rel:
        return False
    key = rel.lower()
    subs: list[Any] = []
    readable = False
    if tasks is not None:
        try:
            subs = list(tasks.all_subtasks(parent_id=str(task_id or "")))
            readable = True
        except Exception:  # noqa: BLE001
            subs = []
    if not readable:
        # The kernel cannot see the pieces, so it cannot see what happened.
        # Do not guess: the work is kept.
        return True
    # 1. THE OWNERS. A piece that is NOT OVER owns its file; a piece that is
    #    over still owns it until it is SUPERSEDED -- and a superseded piece
    #    owns NOTHING (v2.2.57).
    #
    # v2.2.337. ONLY THE LIVE SET MATTERS HERE. A piece that is OVER does not
    # own anything that can excuse a missing file: the file is either there
    # and whole (delivered) or it is not there and the work is to write it.
    live: set[str] = set()
    for s in subs:
        state = getattr(s, "state", None)
        state = str(getattr(state, "value", state) or "")
        spec = piece_spec(s)
        for p in piece_output_paths(
                spec, str(getattr(s, "deliverable_path", "") or "")):
            nm = job_relative_name(p, str(task_id or ""))
            if not nm:
                continue
            if state == "superseded":
                continue
            if piece_is_not_over(state):
                live.add(nm.lower())
    # 2. A PIECE THAT IS NOT OVER OWNS ITS FILE: the work is IN FLIGHT.
    if key in live:
        return False
    reader = hash_reader
    if reader is None and company_id:
        reader = _hash_reader_for_a_job(company_id, str(task_id or ""))
    # 3. THE FAILED PIECES OF THIS FILE. The ship gate's rule, asked here
    #    so the gate and the planner cannot disagree about what is owed.
    for s in subs:
        state = getattr(s, "state", None)
        if str(getattr(state, "value", state) or "") != "failed":
            continue
        spec = piece_spec(s)
        mine = {
            job_relative_name(p, str(task_id or "")).lower()
            for p in piece_output_paths(
                spec, str(getattr(s, "deliverable_path", "") or ""))}
        if key not in mine:
            continue
        if failed_piece_is_still_owed(
                s, str(task_id or ""), hash_reader=reader,
                company_id=company_id):
            return True
    # 4. THE BYTES ON DISK.
    if company_id:
        try:
            state = file_state_on_disk(company_id, str(task_id or ""), rel)
        except Exception:  # noqa: BLE001 -- a reader must never crash
            state = {"exists": False, "whole": False, "reason": ""}
        if state.get("exists"):
            if not state.get("whole"):
                # INCOMPLETE: it was cut off, so it is not a deliverable.
                return True
            # v2.2.373. A file that cannot be IMPORTED is not a deliverable
            # either -- and it is OWED, even when a piece owns it, so a
            # replacement piece is planned for it. The round-3 package the
            # customer has is whole and does not run: its
            # ``server/main.py`` raises on import.
            if state.get("import_reason"):
                return True
        else:
            # NOT ON DISK: the file was never written, so the work is to
            # write it.
            #
            # v2.2.337. A MISSING FILE IS OWED WHOSEVER OWNS IT. The
            # first draft of this rule said "not on disk AND no piece
            # owns it", and that let a missing DECLARED file through: the
            # piece that owned it had failed, the piece was over, and
            # nothing planned the file again. The packer does not check
            # that the declared files are in the archive -- it checks that
            # the archive matches the manifest -- so the job would have
            # shipped a set with a hole in it and said nothing.
            #
            # The live proof is the customer's own job (44c4247c): the
            # declared set is THIRTY files and the packer is the kernel's,
            # so the reader that decides what is owed is the only thing
            # between the customer and a set that is missing a file.
            return True
    # 5. THE REVIEWER'S OWN LAST VERDICT ON THIS FILE.
    base = rel.rsplit("/", 1)[-1]
    try:
        notes, judged = _reviewer_verdict_for_a_file(subs, base)
    except Exception:  # noqa: BLE001
        notes, judged = "", ""
    # v2.2.339. A VERDICT THAT NAMES NO DEFECT IS NOT A VERDICT.
    #
    # The reader above hands back the reviewer's OWN words (the v2.2.316
    # contract), so the question "does this verdict name a defect?" is
    # asked HERE -- by the reader that DECIDES what is owed -- and it is
    # asked with the ONE reader of that question: ``actionable_notes``.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c): the note on
    # the piece for ``infra/compose.production.yaml`` was the writer's own
    # words about its lost context. The file was whole on disk (16,157
    # bytes) and had been through ninety-two pieces, and NOTHING had asked
    # for that file to change. So it owed nothing, and the job waited for
    # ever for a rework nobody had asked for.
    notes = actionable_notes(notes)
    if not notes:
        # Nothing named a defect for this file: there is no rejection to
        # answer, so there is no work owed.
        return False
    if not notes_are_about_this_file(notes, rel):
        # The verdict is about ANOTHER file. This one is not it.
        return False
    # 6. THE BYTES ARE STILL THE ONES THAT WERE JUDGED.
    if judged and reader is not None:
        try:
            current = str(reader(job_rel_path(task_id, rel)) or "")
        except Exception:  # noqa: BLE001
            current = ""
        if current and current != judged:
            # The file has been rewritten since the reviewer ruled on
            # it: the rejection is history, so the file is done.
            return False
    return True


def the_rejection_of_a_piece(failed: Any, task_id: str = "") -> tuple[str, str]:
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

    v2.2.337. It lives HERE, next to the other file readers, so the
    ship gate and the planner ask ONE implementation. ``bus`` imports it
    (the module that cannot import this one).
    """
    def _get(name: str, default: Any = "") -> Any:
        if isinstance(failed, dict):
            return failed.get(name, default)
        return getattr(failed, name, default)

    spec = _get("spec", None) or {}
    if not isinstance(spec, dict):
        spec = {}
    path = str(spec.get("output_path") or _get("deliverable_path", "") or "")
    name = job_relative_name(path, str(task_id or "")) or path
    raw = "%s\n%s" % (str(spec.get("qc_feedback") or ""),
                      str(_get("last_notes", "") or ""))
    notes = reviewer_notes_only(raw)
    if notes.startswith(_STALE_NOTES_HEAD):
        # v2.2.333. THE FILE ON DISK HAS MOVED SINCE THESE NOTES WERE
        # WRITTEN. That is the kernel's own statement, and it means the
        # rejection is about a version that is no longer there.
        return "", name
    return actionable_notes(notes), name


def failed_piece_is_still_owed(failed: Any, task_id: str = "",
                               hash_reader: Any = None,
                               company_id: str = "") -> bool:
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

    v2.2.327. A PIECE THAT SPENT THE CAP IS NOT A BLOCKER.

    v2.2.333. A PIECE IS OWED A REWORK ONLY WHEN IT WAS REALLY REJECTED,
    FOR ITS OWN FILE, AND THE FILE ON DISK IS STILL THE ONE THAT WAS
    REJECTED.

    So a failed piece holds the job only when ALL of these are true:

    1. the notes NAME A DEFECT (``actionable_notes`` is not empty);
    2. the notes are ABOUT THIS PIECE'S OWN FILE
       (``notes_are_about_this_file`` -- the same reader the brief
       uses, so the two cannot disagree);
    3. the file on disk has NOT been rewritten since the notes were
       written; and
    4. the file on disk is still the version that was rejected (the
       v2.2.235 hash test).

    v2.2.337. It lives HERE, so the ship gate and the PLANNER ask one
    implementation -- and a plan may not plan work the gate does not
    think is owed.
    """
    def _get(name: str, default: Any = "") -> Any:
        if isinstance(failed, dict):
            return failed.get(name, default)
        return getattr(failed, name, default)

    # v2.2.327. THE CAP SPENT THE FILE'S CHANCES.
    if piece_is_exhausted(failed):
        return False

    # v2.2.333. WAS THIS PIECE REALLY REJECTED, FOR ITS OWN FILE?
    notes, name = the_rejection_of_a_piece(failed, str(task_id or ""))
    if not notes:
        # Nothing named a defect: there is no rejection to answer, so
        # the job is not waiting for one.
        return False
    if not notes_are_about_this_file(notes, name):
        # The rejection is about ANOTHER file. This piece owns one file,
        # and the file it owns is not the one that was rejected.
        return False

    if str(_get("last_verdict", "") or "") != "fail":
        # It was not the reviewer who failed it: the deterministic check,
        # the model-time budget or the COO was. Those are not a rejection
        # of a file, so this rule does not apply.
        return True
    rejected = str(_get("qc_file_hash", "") or "")
    if not rejected or not task_id:
        return True
    reader = hash_reader
    if reader is None:
        cid = str(company_id or "")
        if not cid:
            return True
        reader = _hash_reader_for_a_job(cid, str(task_id or ""))
    try:
        spec = _get("spec", None) or {}
        path = piece_output_path(
            spec, str(_get("deliverable_path", "") or ""))
        if not path or path.endswith("/"):
            return True
        current = str(reader(str(path)) or "")
    except Exception:  # noqa: BLE001
        log.exception("could not read the file of a failed piece")
        return True
    if not current:
        # The file is gone: the work is still owed.
        return True
    return current == rejected



def _hash_reader_for_a_job(company_id: str, task_id: str) -> Any:
    """The reader that answers "are these the same bytes?" for a job.

    v2.2.237. ``tools`` is imported lazily inside, because ``tools`` imports
    ``bus`` and ``bus`` imports this module.
    """
    cid = str(company_id or "")
    tid = str(task_id or "")

    def _reader(rel_path: str) -> str:
        if not cid or not rel_path:
            return ""
        try:
            from .tools import _file_content_hash
            return _file_content_hash(cid, tid, str(rel_path))
        except Exception:  # noqa: BLE001
            return ""

    return _reader


def owed_file_state_sentence(company_id: str, task_id: str, name: str,
                             path: str = "") -> str:
    """THE ONE SENTENCE that says what the file on disk is.

    v2.2.334. THE BRIEF MUST SAY WHAT THE FILE IS.

    The brief used to say, for every owed file:

        The file may not exist yet: that is why you are writing it, so do
        not read it first.

    That sentence is TRUE for a file that is not there and FALSE for a
    file that is on disk and was cut off in the middle of an expression.
    And a worker that reads it does the only sensible thing: it looks for
    the file, finds a fragment, has no idea the fragment is a fragment,
    and goes looking for what to fix.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the deployed v2.2.333 build: ``tests/e2e/flows.spec.ts`` was 35,672
    bytes with 8 unclosed brackets, and the brief for all 51 pieces that
    claimed it said the file "may not exist yet". Not one of them wrote
    it.

    So the sentence is built from the file's REAL state:

    * not on disk  -- "it is not on disk yet, that is why you are writing
      it";
    * on disk and INCOMPLETE -- "it was cut off: <why>. Write the WHOLE
      file. The first write_file overwrites what is there and every part
      after it carries append=true";
    * on disk and whole -- "it is already there and it is a whole file.
      You own it now."
    """
    state = file_state_on_disk(company_id, task_id, name)
    where = str(path or "") or job_rel_path(task_id, name)
    if not state["exists"]:
        return ("The file is not on disk yet: that is why you are writing "
                "it, so do not read it first.")
    if not state["whole"]:
        return (
            f"The file on disk at {where} is INCOMPLETE: "
            f"{state['reason']}. It was cut off, so it is not a "
            "deliverable. Write the WHOLE file to that exact path, "
            "starting from its first line -- the first write_file to that "
            "path overwrites what is there, and every part after it "
            "carries append=true. An append is not a re-draft: it is the "
            "only way to finish a file that does not fit in one message."
        )
    return (
        f"The file on disk at {where} is already there and it is a whole "
        "file. You own it now: read it, and if you do rewrite it, the "
        "bytes must be at least as good as what is there. If it is right, "
        "hand it to the QC as it is."
    )


def notes_are_about_this_file(notes: str, rel_path: str) -> bool:
    """Are the reviewer's notes about THIS file? (v2.2.332)

    v2.2.256 already said a brief must not assert a rejection that did
    not happen. This is the same rule for a reviewer's notes that ARE
    real but are about a DIFFERENT file.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the deployed v2.2.331 build, 2026-11-22. The piece for
    ``tests/e2e/flows.spec.ts`` was handed this brief:

        Redo tests/e2e/flows.spec.ts at jobs/.../tests/e2e/flows.spec.ts.
        The reviewer rejected the last version of this file and the
        notes below say why. Address EVERY point in the QC feedback ...

        THE REVIEWER'S NOTES:
        FAIL -- 2 must-fix defects in the delivered file set for job
        44c4247c. (1) frontend/vite.config.ts DOES NOT EXIST on disk ...

    Two things are wrong with that. The notes are about
    ``frontend/vite.config.ts`` and the icons -- NOT about
    ``flows.spec.ts`` -- and ``frontend/vite.config.ts`` DOES exist
    (7,610 bytes, verified on the same build). And the worker cannot
    act on a note about another file: it owns ONE file.

    So the worker read the file the note named (the kernel refused the
    read: "a read cannot produce your file"), looked for what to fix,
    found nothing it could write, and gave up without writing. The file
    never changed, the hand-over was refused for an unchanged hash, the
    cap was spent, and the piece failed.

    So: the notes belong to this file if they NAME it. Notes that name
    other files are not this piece's notes, and the brief must say what
    is TRUE -- "there are no reviewer notes for this file; redo it from
    the deliverable's own requirements" -- which is a thing the worker
    CAN act on.
    """
    text = str(notes or "").strip()
    if not text:
        return False
    wanted = str(rel_path or "").strip().replace("\\", "/")
    if not wanted:
        # The kernel does not know which file this piece owns. Do not
        # guess: keep the notes.
        return True
    # The job-relative name and the bare name.
    names = {wanted}
    if "/" in wanted:
        names.add(wanted.rsplit("/", 1)[-1])
    for name in list(names):
        for mentioned in _PATH_LIKE.findall(text):
            mentioned = mentioned.strip().strip("`'\"(),:;")
            if not mentioned:
                continue
            if (mentioned == name or mentioned.endswith("/" + name)
                    or mentioned.endswith(name)):
                return True
    # v2.2.393. A FILE NAMED WITHOUT ITS FOLDER IS STILL NAMED.
    #
    # The scan above only sees PATH-LIKE mentions -- a folder and an
    # extension -- because that is what the regex matches. A reviewer who
    # writes about ``frontend/index.html`` says "index.html" all the way
    # through, and that bare name is not path-like, so the scan does not
    # see it. The notes then named ANOTHER file by its full path, the
    # reader concluded the verdict was about that other file, and the
    # planner dropped the rework the reviewer had asked for.
    #
    # Live proof -- the operator's Northwind Labs job 345e8da2, measured
    # on the deployed v2.2.392 build, 2026-12-05. The QC rejected
    # ``frontend/index.html`` with 1,592 characters of notes that name
    # "index.html" SIX times, and the reader found exactly one path-like
    # mention in them: ``frontend/styles.css``. So
    # ``notes_are_about_this_file`` answered False, ``file_owes_work``
    # answered False, and the COO's plan -- which the CEO had asked for,
    # with the failed piece's id in ``revision_of`` -- was dropped three
    # times in a row while the job sat in qc_review.
    #
    # So the bare name of the piece's OWN file is looked for in what is
    # left of the notes once the path-like mentions are taken out: a
    # mention of ``other-styles.css`` must not be read as a mention of
    # ``styles.css``, and a mention inside a path has already been
    # answered above.
    bare = wanted.rsplit("/", 1)[-1]
    if bare:
        try:
            rest = _PATH_LIKE.sub(" ", text)
        except Exception:  # noqa: BLE001 -- a reader must never crash
            rest = text
        if re.search(r"(?<![A-Za-z0-9_./-])" + re.escape(bare)
                     + r"(?![A-Za-z0-9_-])", rest):
            return True
    # No file named at all: the notes are about this one in general.
    if not _PATH_LIKE.findall(text):
        return True
    # The notes name OTHER files. They are not this piece's notes.
    return False


#: A path that LOOKS like a file path: it has a folder and an extension.
_PATH_LIKE = re.compile(r"[A-Za-z0-9_.@/-]*[A-Za-z0-9_]/[A-Za-z0-9_./@-]*\."
                        r"[A-Za-z0-9]+")


def revision_redo_note(notes: str, wrote_nothing: bool = False,
                        path: str = "") -> str:
    """THE MESSAGE THAT ASKS FOR THE REDO -- with the notes in it.

    v2.2.204. One builder, so the refusal in the worker and the note
    from the watchdog cannot tell the worker two different things about
    the same file. And the notes ARE IN IT: a worker told to address
    notes it cannot see cannot address them.

    v2.2.253. AND IT IS TRUE.

    The message used to say "the file at that path is still the version
    the QC REJECTED" -- for EVERY refused hand-over. But a hand-over is
    also refused when the worker simply has not written the file yet,
    and then the QC rejected nothing at all: there is no verdict, no
    notes, and no "the version you must replace".

    Live proof -- the LumiGreet job (8d350c8a), the Programmer's own
    inbox, 21:19 (the customer's paste), fifteen times in two minutes:

        This is a REVISION. The file at that path is still the version
        the QC REJECTED -- it has not changed since the QC ruled on it.
        ...
        There are no reviewer notes for this file. Redo it from the
        deliverable's own requirements.

    The file was ``tests/integration/api.test.ts``: it was never on
    disk, and the QC never ruled on it. A worker told to replace a
    verdict that does not exist has nothing to replace -- and it reads
    the same impossible instruction fifteen times.

    So the message now says what is true: either the QC rejected THIS
    file (and here are its notes), or the worker has not written the
    file yet (and here is the path to write).
    """
    where = str(path or "").strip()
    # v2.2.332. THE NOTES MUST BE ABOUT THIS FILE.
    #
    # The notes are the reviewer's, and they are real -- but they are
    # real about SOMETHING ELSE. A piece owns ONE file, so notes that
    # name other files are not this piece's notes, and the message must
    # say what is TRUE: there are no reviewer notes for this file, and
    # the work is to redo it from the deliverable's own requirements.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured on
    # the deployed v2.2.331 build, 2026-11-22. The piece for
    # ``tests/e2e/flows.spec.ts`` was handed a verdict about
    # ``frontend/vite.config.ts`` and the PWA icons. The worker went to
    # read the file the note named, the kernel refused the read ("a read
    # cannot produce your file"), the worker found nothing it could
    # write, and the piece died with the file unchanged.
    notes = str(notes or "").strip()
    if notes and not notes_are_about_this_file(notes, where):
        notes = ""
    # v2.2.256. THE PATH AND THE ACTION ARE IN EVERY VARIANT.
    #
    # The message used to say "the file at THAT PATH" -- a dangling
    # reference, in a message sent to a worker that has to write one
    # exact file -- and the variant that talks about a rejected file
    # never named ``write_file`` at all. A worker told to "write the file
    # again" without the path guesses, and the guess lands outside the
    # job folder (v2.2.242).
    #
    # And the "no verdict on it" line was FALSE whenever the chain DID
    # carry the reviewer's notes: the reviewer had ruled on the version
    # on disk, and those notes are exactly what the worker needs. So the
    # notes go in, and the line says what is true -- the reviewer has no
    # verdict on THIS attempt.
    if wrote_nothing:
        text = (
            "Your piece is a revision and the file has NOT been written "
            "yet"
            + (f" -- the file at {where} is still the old version."
               if where else ".")
            + " The reviewer has no verdict on THIS attempt, because you "
            "have not written anything yet. Write it now: write_file(path="
            + (f'"{where}"' if where else '"<the path in your assignment>"')
            + ", content=...) with the finished file, and only then hand "
            "it to the QC. Do not hand over the file that is already "
            "there: it is the old one."
            # v2.2.324. A FILE LONGER THAN ONE MESSAGE IS WRITTEN IN PARTS.
            + write_it_in_parts(where))
        if notes:
            text += ("\n\nTHE REVIEWER'S NOTES ON THE VERSION YOU MUST "
                     "REPLACE:\n" + notes)
        else:
            text += ("\n\nThere are no reviewer notes for this file. "
                     "Redo it from the deliverable's own requirements.")
        return text
    text = (
        "This is a REVISION. The file at "
        + (where if where else "that path")
        + " is still the version the QC REJECTED -- it has not changed "
        "since the QC ruled on it. Redo the work: address every point in "
        "the QC's feedback and write a DIFFERENT file now: write_file(path="
        + (f'"{where}"' if where else '"<the path in your assignment>"')
        + ", content=...) with the finished file, and only then send it to "
        "the QC. Do not hand over the file that is already there; it is "
        "the one that was rejected."
        # v2.2.324. A FILE LONGER THAN ONE MESSAGE IS WRITTEN IN PARTS.
        + write_it_in_parts(where))
    if notes:
        text += ("\n\nTHE REVIEWER'S NOTES ON THE VERSION YOU MUST REPLACE:\n"
                 + notes)
    else:
        text += ("\n\nThere are no reviewer notes for this file. Redo it "
                 "from the deliverable's own requirements.")
    return text


def revision_target_id(tasks: Any, task_id: str, spec: Any) -> str:
    """The piece a spec says it replaces -- or "" when it names none.

    v2.2.353. A REVISION NAMES A PIECE. IF THE NAME IS NOT A PIECE, IT IS
    NOT A REVISION.

    WHY THIS EXISTS

    Every reader of ``spec.revision_of`` did the same thing::

        rev = str(spec.get("revision_of") or "")

    and then treated a TRUTHY value as a piece id. The value comes from
    the MODEL, and the model writes "null" when it means "no revision" --
    and it writes it as the STRING "null", as ": null", as "False", and
    once as the empty DICT {}. Every one of those is truthy to
    ``str(...)``, so every one of them said "this piece replaces
    something", and the kernel acted on it:

    * the plan was accepted as a REVISION plan, and a revision plan is
      exempt from the plan lock (``tools.py``, ``is_revision``);
    * the pin was skipped, so the piece kept whatever path the model
      invented (``tools.py``, ``_pin_deliverable_filename``);
    * the inheritance looked for a piece to inherit from and found none
      (``tools.py``, ``_inherit_the_replaced_piece_path``);
    * the worker was told it had a rejection to answer (``paths.py``,
      ``piece_redo_notes``).

    None of that was true: there was no piece to replace.

    So the name is checked ONCE, here: a name that does not name a piece
    OF THIS JOB is not a revision, and the reader says so by returning
    "".

    Live proof -- the Beacon & Form eval job (0a446352) and the
    NimbusDesk eval job (318b03cc), measured on the v2.2.352 build,
    2026-11-25: EVERY piece of the Beacon & Form job carried
    ``revision_of: "null"``, and four of the NimbusDesk job's pieces
    carried ``": null"``. Both jobs were planned as revisions of pieces
    that do not exist.
    """
    if not isinstance(spec, dict):
        return ""
    raw = spec.get("revision_of")
    if not isinstance(raw, str):
        # A dict, a list, a number: not the id of a piece.
        return ""
    name = raw.strip()
    if not name or tasks is None:
        return ""
    try:
        sub = tasks.get_subtask(name)
    except Exception:  # noqa: BLE001 -- a reader must never crash
        return ""
    if sub is None:
        return ""
    parent = str(getattr(sub, "parent_id", "") or "")
    if parent and str(task_id or "") and parent != str(task_id):
        # A piece of ANOTHER job is not a piece of this one.
        return ""
    return name


#: v2.2.337. THE STATES OF A PIECE THAT IS NOT OVER.
#:
#: A piece that is not over still OWNS its file: it is either working on it
#: (READY, RUNNING), it is with the reviewer (IN_QC), or it is waiting for
#: something (BLOCKED). One list, so the kernel's own rescue planner and the
#: model's plan path cannot disagree about which files are in flight.
PIECE_IS_NOT_OVER = ("ready", "running", "in_qc", "blocked")


def piece_is_not_over(state: Any) -> bool:
    """Is this piece still working? A piece that is not over owns its file.

    v2.2.337. ONE list (``PIECE_IS_NOT_OVER``), read here.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.335 build, 2026-11-23. The KERNEL's rescue planner read
    only "running" (``live_piece_files``) while the MODEL's plan path read
    "ready, running, in_qc, blocked" (``tools``). Two readers of one
    contract: the kernel planned a replacement for a file that was already
    with the reviewer, or waiting for a worker, and the file got a second
    owner.
    """
    return str(getattr(state, "value", state) or "").strip().lower() in PIECE_IS_NOT_OVER


def pieces_still_working(tasks: Any, task_id: str,
                         company_id: str = "") -> int:
    """How many pieces of this job are STILL WORKING on it.

    v2.2.351. ONE reader for the ONE list (``PIECE_IS_NOT_OVER``), plus
    the v2.2.350 truth that a piece which owns a FOLDER is not a worker
    piece at all.

    WHY THIS EXISTS

    The kernel's force-progress rescue submits a NEW plan for a job whose
    planning did not go through. It exists for the ORPHAN: a planner
    whose submit_plan failed leaves the job with no pieces, and an
    orphan ships nothing. But a job whose pieces are still working is NOT
    an orphan -- it is a job in progress -- and planning it again gives
    its files a second owner.

    Live proof -- the Bolt brand-voice eval job (18b30851), measured on
    the deployed v2.2.349 build, 2026-11-25: the kernel planned the job a
    second time while three of its pieces were still working, and the job
    reached EIGHT pieces for ONE file. The last QC verdict said the
    deliverable was "byte-identical to the version QC already rejected",
    because the fixes went to the other files.

    So the question is asked about the JOB, not about one tool call: how
    many of its pieces are really in flight. A piece that is not over owns
    its file (v2.2.337), and a piece that owns a folder owns no file a
    worker can produce (v2.2.350), so neither counts.
    """
    try:
        subs = list(tasks.all_subtasks(parent_id=str(task_id or "")))
    except Exception:  # noqa: BLE001
        return 0
    count = 0
    for sub in subs:
        if not piece_is_not_over(getattr(sub, "state", None)):
            continue
        spec = getattr(sub, "spec", None) or {}
        if piece_owns_a_folder(
                spec, str(getattr(sub, "deliverable_path", "") or ""),
                company_id=company_id, task_id=str(task_id or "")):
            continue
        count += 1
    return count


def live_piece_files(tasks: Any, task_id: str) -> dict[str, str]:
    """The files the LIVE pieces of a job own, and the piece that owns each.

    v2.2.202. A file a RUNNING piece owns is IN FLIGHT: the job does not
    owe that file again, so a replacement must not be planned for it.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. The stall watchdog resumed the job in place every thirty
    seconds and each resume planned a replacement for the pieces that
    had failed. A replacement for a file is a NEW piece for that file,
    so a worker that was already writing it ended up with two owners --
    and the plan lock superseded one of them, which ended the worker's
    turn with "your subtask is superseded; ending turn" and threw the
    work away. 412 pieces in one afternoon; not one file changed.

    v2.2.337. AND A PIECE THAT IS NOT OVER OWNS ITS FILE. This reader used
    to count "running" only, while the model's plan path counted "ready,
    running, in_qc, blocked". So a file whose piece was with the reviewer,
    or waiting for a worker, was planned a second time.

    It lives HERE, next to the other file readers, so the rescue planner
    and the reader cannot disagree.
    """
    out: dict[str, str] = {}
    if tasks is None:
        return out
    try:
        subs = tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        return out
    for s in subs:
        state = getattr(s, "state", None)
        state = getattr(state, "value", state)
        if not piece_is_not_over(state):
            continue
        spec = getattr(s, "spec", None) or {}
        # v2.2.307. A piece may OWN SEVERAL files -- the plan can name
        # them as a list -- and it owns every one of them.
        paths = piece_output_paths(
            spec, str(getattr(s, "deliverable_path", "") or ""))
        if not paths:
            continue
        for path in paths:
            # v2.2.242. The key is the PATH inside the job folder, so a
            # piece writing "frontend/index.html" does not look like the
            # owner of "backend/index.html".
            name = job_relative_name(path, task_id).lower()
            if name and name not in out:
                out[name] = str(getattr(s, "id", "") or "")
    return out


def manifest_owed_files(company_id: str, task_id: str,
                         declared: Any) -> list[str]:
    """The files the job's OWN manifests name, as paths inside the job folder.

    v2.2.318. THE CONTRACT IS CLOSED UNDER THE DELIVERABLE'S OWN REFERENCES.

    WHY THIS EXISTS

    The contract is what the customer named. On its own it is not closed:
    a deliverable can NAME a file the contract never mentioned, and then
    the job owes a file nobody may write.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.317 build, 2026-11-22. The customer's brief names thirty
    files, and ``frontend/public/manifest.webmanifest`` is one of them.
    That manifest names three icons::

        "icons": [
          {"src": "/icons/icon-192.png",         "sizes": "192x192"},
          {"src": "/icons/icon-512.png",         "sizes": "512x512"},
          {"src": "/icons/icon-maskable-512.png","sizes": "512x512"}
        ]

    NONE of the three was in the package. The worker had written
    ``frontend/vite/generate-icons.mjs`` -- a rasteriser it never ran --
    and a 370 KB ``image-0.png`` at the job root, unreferenced. So the
    app the customer installs has no icon at all.

    And the job COULD NOT fix it. The write gate allows the paths the
    contract names (``tools._declared_set``), so the three icons were
    outside the set and every attempt to write them was REFUSED. No piece
    owned them, so no piece was planned for them
    (``paths.owed_declared_files``). The package check (v2.2.314) failed
    the package for exactly those three, the failure reached a piece that
    could not act on it, and the job could never ship.

    THE RULE

    A file the deliverable's own manifest names is a file the job owes.
    The contract is closed under the deliverable's references.

    Only the DECLARED manifests are read -- the contract stays bounded --
    and only the assets that are LOCAL (no http, no data URI) count: a
    remote icon is the browser's problem, not the package's.
    """
    out: list[str] = []
    names: list[str] = []
    for raw in (declared or []):
        name = job_relative_name(str(raw or ""), str(task_id or ""))
        if name:
            names.append(name)
    if not names:
        return out
    try:
        folder = job_dir(company_id, str(task_id or ""))
    except Exception:  # noqa: BLE001 -- a missing volume is not a crash
        return out
    try:
        if not folder.is_dir():
            return out
    except OSError:  # pragma: no cover -- unreadable mount
        return out
    try:
        from . import manifestcheck
    except Exception:  # noqa: BLE001
        return out
    known = {n.lower() for n in names}
    for name in names:
        if not manifestcheck.is_manifest(name):
            continue
        try:
            content = (folder / name).read_text(encoding="utf-8",
                                                errors="replace")
        except OSError:
            continue
        try:
            assets = manifestcheck.referenced_asset_paths(
                folder, name, content)
        except Exception:  # noqa: BLE001
            continue
        for asset in assets:
            key = str(asset or "").replace("\\", "/").strip("/")
            if not key or key.lower() in known:
                continue
            known.add(key.lower())
            out.append(key)
    return out


def config_owed_files(company_id: str, task_id: str,
                      declared: Any) -> list[str]:
    """The config files the job's OWN files point at, as paths inside the job folder.

    v2.2.320. THE CONTRACT IS CLOSED UNDER THE DELIVERABLE'S OWN POINTERS.

    WHY THIS EXISTS

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.319 build, 2026-11-22. The customer's brief names thirty
    files and one of them is ``playwright.config.ts``. The Programmer wrote
    it, and line 216 of the file says::

        return 'npx vite --config frontend/vite.config.ts';

    So the deliverable POINTS AT ``frontend/vite.config.ts`` and the package
    does not hold it. The QC failed the job on exactly that, and the job
    could not fix it: the write gate did not allow the path, no piece was
    planned for it, and the QC could not pass a job whose own test config
    names a file that is not there.

    THE RULE

    A file the deliverable POINTS AT is a file the job owes.

    The pointer is a TOOL'S CONFIG FLAG (``--config <path>``), and it is
    read out of the deliverable's own bytes -- not out of a model's opinion
    about what the tool might want. Only the CONFIG files are read (a
    README may mention anything), and only a value that carries a config
    file's suffix counts (a Playwright ``--project=desktop-chrome`` names a
    project, not a file).
    """
    out: list[str] = []
    names: list[str] = []
    for raw in (declared or []):
        name = job_relative_name(str(raw or ""), str(task_id or ""))
        if name:
            names.append(name)
    if not names:
        return out
    try:
        folder = job_dir(company_id, str(task_id or ""))
    except Exception:  # noqa: BLE001 -- a missing volume is not a crash
        return out
    try:
        if not folder.is_dir():
            return out
    except OSError:  # pragma: no cover -- unreadable mount
        return out
    try:
        from . import configcheck
    except Exception:  # noqa: BLE001
        return out
    known = {n.lower() for n in names}
    for name in names:
        if not configcheck.is_config_file(name):
            continue
        try:
            path = folder / name
            if not path.is_file():
                continue
            if path.stat().st_size > configcheck.MAX_CONFIG_BYTES:
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            refs = configcheck.referenced_config_paths(folder, name, content)
        except Exception:  # noqa: BLE001
            continue
        for ref in refs:
            key = str(ref or "").replace("\\", "/").strip("/")
            if not key or key.lower() in known:
                continue
            known.add(key.lower())
            out.append(key)
    return out


def closure_owed_files(company_id: str, task_id: str,
                       declared: Any) -> list[str]:
    """THE ONE READER of the files the deliverable OWES beyond the customer's words.

    v2.2.320. The contract is closed under the deliverable's own references:
    the assets its manifests name (v2.2.318) AND the config files its own
    files point at (v2.2.320).

    ONE reader, because the write gate, the plan and the batch check must
    all ask the SAME question. A reader that the plan knows about and the
    write gate does not is a job that owes a file nobody may write -- which
    is exactly the deadlock v2.2.318 and v2.2.320 were both about.
    """
    out: list[str] = []
    seen: set[str] = set()
    for reader in (manifest_owed_files, config_owed_files):
        try:
            got = reader(company_id, task_id, declared)
        except Exception:  # noqa: BLE001 -- a missing volume is not a crash
            continue
        for name in (got or []):
            key = str(name or "").replace("\\", "/").strip("/")
            if not key or key.lower() in seen:
                continue
            seen.add(key.lower())
            out.append(key)
    return out


def owed_declared_files(tasks: Any, task_id: str, declared: Any,
                        company_id: str = "") -> list[dict[str, Any]]:
    """The DECLARED files that no live piece owns. ONE reader.

    v2.2.224. WHY THIS EXISTS.

    Live proof -- the LumiGreet job (69d124c5), measured on the v2.2.223
    build. The job declared six files. Five of them had a live owner
    (passed, failed or running). ``app.js`` had SEVENTEEN pieces over the
    job's life and EVERY one of them was SUPERSEDED, so no piece owned it
    any more.

    The kernel's rescue plan replaces the FAILED pieces
    (``failed_piece_replacements``), so ``app.js`` was never in it: the
    file was never written, and the customer saw a set that was missing a
    file with nobody on the hook for it.

    So OWED is its own question: "declared, and no piece owns it". A piece
    owns its file while it is NOT superseded -- running, ready, blocked,
    failed or passed. A FAILED piece still owns its file: the rescue
    planner replaces that one. A SUPERSEDED piece owns nothing.

    Each owed file is reported with the role that last wrote it -- so the
    replacement goes to the same kind of worker -- and with that piece's
    id, so the replacement can carry ``spec.revision_of`` and the plan lock
    knows the plan is a revision and not a duplicate.

    v2.2.322. A PIECE THAT OWNS A BROKEN FILE OWNS NO DELIVERABLE.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.321 build, 2026-11-22. ``frontend/src/App.tsx`` was
    written by a provider response that was cut off in the middle of an
    expression, and the QC PASSED those exact bytes::

        ON DISK  sha256=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22
        passed   qc_file_hash=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22

    A PASSED piece owns its file, so the file was not owed, so no piece
    was planned for it, so the job was ready to ship a file that does not
    compile. The reader that answers "what does this job still owe?" has
    to look at the BYTES, not only at the piece's state.

    So: a declared file whose bytes on disk are not a whole file is still
    OWED, and the piece that owns it is the one the replacement revises.
    """
    out: list[dict[str, Any]] = []
    if tasks is None:
        return out
    names = [str(n).strip() for n in (declared or []) if str(n).strip()]
    if not names:
        return out
    try:
        subs = tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        return out
    owned: set[str] = set()
    last_piece: dict[str, Any] = {}
    for s in subs:
        state = getattr(s, "state", None)
        state = getattr(state, "value", state)
        spec = getattr(s, "spec", None) or {}
        # v2.2.302. A PIECE THAT DELIVERS THE PACKAGE OWNS NO FILE OF THE
        # SET. It owns the archive and the manifest, and the kernel
        # builds both at delivery. So it cannot be the owner of the
        # job's ENTRY, and a file it does not own is OWED -- which is
        # how the kernel knows to plan a piece that writes it.
        #
        # Live proof -- the customer's LumiGreet job (8d350c8a): the
        # entry, compose.yaml, was owned by the packaging piece, whose
        # own brief forbade it to rewrite another piece's source file.
        # The file was owed, nobody was on the hook for it, and the job
        # could not ship.
        if piece_is_a_packaging_piece(spec, names):
            continue
        # v2.2.307. A piece may OWN SEVERAL files -- the plan can name
        # them as a list -- and every one of them is owned by it. Reading
        # only the FIRST is how a piece that owned three files had two of
        # them reported as OWED, which sent the rescue planner to plan a
        # SECOND piece for a file the first piece was already writing.
        paths = piece_output_paths(
            spec, str(getattr(s, "deliverable_path", "") or ""))
        if not paths:
            continue
        for path in paths:
            # v2.2.242. The key is the PATH inside the job folder. A
            # basename comparison said "frontend/src/App.tsx" was not the
            # file "App.tsx", so every declared file whose piece had
            # failed was ALSO reported as owed -- and the rescue plan
            # named it twice.
            name = job_relative_name(path, task_id)
            if not name:
                continue
            key = name.lower()
            if str(state) != "superseded":
                owned.add(key)
            # The MOST RECENT piece that named the file is the one whose
            # role the replacement copies and whose id the replacement
            # revises.
            prev = last_piece.get(key)
            if prev is None or float(getattr(s, "updated_at", 0) or 0) >= float(
                    getattr(prev, "updated_at", 0) or 0):
                last_piece[key] = s
    # v2.2.327. A FILE THAT SPENT ITS CAP IS REPORTED, NOT OWED.
    #
    # The cap ends the file's rework (v2.2.325): the replacement planner
    # does not plan it again, and the plan may not revive it. So the file
    # is not going to be worked on -- and a file that is not going to be
    # worked on must not be reported as OWED, because "owed" is what the
    # job WAITS for.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured on
    # the deployed v2.2.325 build, 2026-11-22. Six files had spent their
    # cap. Two of them -- ``frontend/src/App.tsx`` and
    # ``backend/src/server.ts`` -- were WHOLE on disk and owned by no
    # live piece, so the owed reader reported them, and the ship gate
    # read the FAILED piece that owned them as "still owed" and refused to
    # ship a job with twenty-eight of its thirty files finished. The job
    # waited for a piece that could not be planned, and the waiting was
    # the whole problem: "jobs need to finnish there is no getting stuck".
    #
    # So the cap's promise is kept in full: the file is not planned
    # again, and the job says so -- in the failure reason (the stall
    # watchdog names the exhausted files) and in the delivery gate's own
    # reading of the bytes.
    exhausted = {e.strip().lower()
                 for e in exhausted_files_for_a_job(tasks, task_id)}
    for name in names:
        key = job_relative_name(name, task_id).lower()
        if not key:
            continue
        if key in exhausted:
            continue
        piece = last_piece.get(key)
        # v2.2.337. THE FILE OWES WORK OR IT DOES NOT. ONE reader.
        #
        # The old rule was "declared, and no piece owns it". A file whose
        # every piece was SUPERSEDED is owned by nobody, so it was owed for
        # ever -- and the plan's completeness gate kept telling the COO
        # "the brief still owes N files, call submit_plan again with a piece
        # for each of them". The COO planned them; the new pieces superseded
        # the failed ones; the files were owned by nobody again; and the
        # round repeated.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), measured on
        # the deployed v2.2.335 build, 2026-11-23: all THIRTY declared files
        # were whole on disk, no rejection was outstanding, and the job
        # reached 1,391 pieces because the reader that decides what is owed
        # never looked at the bytes.
        #
        # So the reader reads the bytes now: a file that is whole on disk
        # and that nobody has rejected is DELIVERED, whoever owns it.
        if company_id:
            if not file_owes_work(tasks, task_id, name,
                                  company_id=company_id):
                continue
        elif key in owned and not _the_file_is_not_a_whole_file(
                company_id, task_id, name, task_id):
            # No company: the bytes cannot be read, so the old rule stands.
            continue
        out.append({
            "file": name.strip(),
            "role": str(getattr(piece, "assigned_to", "") or "") if piece else "",
            "subtask_id": str(getattr(piece, "id", "") or "") if piece else "",
        })
    return out


def _the_file_is_not_a_whole_file(company_id: str, task_id: str, name: str,
                                   parent_id: str = "") -> bool:
    """True when the file on disk is not a whole file (v2.2.322).

    The ONE reader of that question is ``complete.file_incomplete_reason``;
    this only says WHERE the file is. An unreadable file, a file that is
    not there and a file that is not source code all answer False: the
    reader has nothing to say about them, and the job must not be told
    that a file it cannot read is broken.
    """
    if not company_id or not task_id:
        return False
    try:
        from .complete import file_incomplete_reason
        rel = job_relative_name(name, parent_id or task_id)
        if not rel:
            return False
        return bool(file_incomplete_reason(job_abs_path(company_id, task_id,
                                                         rel)))
    except Exception:  # noqa: BLE001 -- a missing volume is not a crash
        return False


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


#: v2.2.213. The words that start an OWNERSHIP claim in a piece's
#: brief. A piece that REFERENCES a file ("it must serve index.html")
#: does not own it; a piece that says "you own ..." does.
_OWNERSHIP_CLAIM = re.compile(
    r"\byou(?:\s+also)?\s+(?:own|are\s+responsible\s+for|write|produce)\b"
    r"|\bthis\s+piece\s+(?:owns|delivers|writes)\b"
    r"|\byour\s+(?:file|deliverable|output)\b",
    re.IGNORECASE,
)

#: v2.2.302. A name that LOOKS like a file: something with an extension.
#:
#: It is used to tell a PIECE THAT DELIVERS A FILE from a piece that
#: delivers a PACKAGE: the packaging piece names the archive and the
#: manifest, and neither of those is a file of the set the customer
#: asked for.
_FILE_LIKE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*\.[A-Za-z0-9]{1,8}\b")

#: v2.2.381. THE KERNEL'S OWN WORDS ARE NOT A CLAIM.
#:
#: This paragraph is appended to EVERY piece's brief::
#:
#:     The kernel builds deliverable.zip and deliverable.zip.manifest.json
#:     itself, at delivery, from the files you write. Write ONLY the
#:     deliverable files named above. NEVER write a zip, an archive, a
#:     manifest, or a second copy of the files anywhere else.
#:
#: It names two file-like things, so a reader that counts it as a claim
#: makes EVERY piece in the job look like the piece that ships the
#: package -- including the piece that was told "NEVER write a zip".
_KERNEL_SPEAKS = re.compile(
    r"\bthe\s+kernel\s+(?:builds|creates|writes|packs|ships|makes)\b",
    re.IGNORECASE,
)

#: v2.2.381. A sentence that gives the file to SOMEBODY ELSE. The claim
#: belongs to that worker, not to this piece -- "You own app.js. Another
#: worker owns styles.css." claims app.js and nothing else.
_ANOTHER_OWNS = re.compile(
    r"\b(?:another|some\s+other|the\s+other|each|every|other)\s+"
    r"(?:worker|piece|agent|role|team|one)\b[^.!?]*"
    r"\b(?:owns?|writes?|produces?|delivers?|handles?|builds?)\b",
    re.IGNORECASE,
)

#: v2.2.302. A line of a LIST: "- deliverable.zip", "* README.md",
#: "1. app.js". The ownership claim is very often the HEAD of a list
#: ("Deliverables you own (you may write these, and only these):") and
#: the names are the items under it, so a reader that stops at the end
#: of the claim's line cannot see WHAT is claimed.
_LIST_ITEM = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+")


def _ownership_sentences(spec: Any) -> list[str]:
    """The CLAIMS a piece makes about what it owns. ONE reader.

    v2.2.302. The ASSIGNMENT is read as well as the brief: a piece is
    very often told what it owns in the assignment ("Deliverables you
    own (you may write these, and only these): ...") and not in the
    brief, and a reader that only looks at the brief cannot see it.

    A claim is a LINE that says "you own ..." -- and the things it
    claims are the LIST ITEMS UNDER IT. So a claim is read as the line
    plus the list items that follow it, because the claim and its
    names are one thought written on two lines::

        Deliverables you own (you may write these, and only these):
        - deliverable.zip at the job root.
        - deliverable.zip.manifest.json at the job root.

    Reading the claim alone would find no file in it, and the piece
    that ships the package would look like a piece that owns nothing.
    """
    if not isinstance(spec, dict):
        return []
    out: list[str] = []
    for key in ("brief", "assignment"):
        text = str(spec.get(key) or "")
        if not text:
            continue
        lines = text.splitlines()
        i = 0
        while i < len(lines):
            if not _OWNERSHIP_CLAIM.search(lines[i]):
                i += 1
                continue
            block = [lines[i]]
            j = i + 1
            while j < len(lines) and _LIST_ITEM.match(lines[j]):
                block.append(lines[j])
                j += 1
            out.append("\n".join(block))
            i = j
    return out


def piece_owns_a_folder(spec: Any, deliverable_path: str = "",
                        company_id: str = "", task_id: str = "") -> bool:
    """Does this piece's file name a FOLDER rather than a file?

    v2.2.350. ONE reader.

    THE RULE (v2.2.323): a path is a folder when it ends with a
    separator, when it IS the job folder, or when it names a directory
    that is on disk. Everything else is a file, whatever it is called --
    ``Dockerfile`` and ``infra/Caddyfile`` are files, and a rule that
    caught them dropped the pieces that would have fixed them.

    WHY IT IS ONE READER, AND WHY IT LIVES HERE

    The rule lived in two places -- ``agent._the_path_is_a_folder``
    (v2.2.323) and ``bus._piece_owns_a_folder`` (v2.2.182) -- and they
    DISAGREED. The bus one used the old PROXY ("the last segment of
    the path has no dot in it"), so a piece that owned ``Dockerfile``
    was read as a folder piece. Both are now this reader.

    Live proof -- the NimbusDesk eval job (``bfbd7daa``), measured on
    the deployed v2.2.349 build, 2026-11-25. The plan's packaging
    piece owned the JOB FOLDER: ``jobs/bfbd7daa-.../``. It is a
    directory, no worker can produce it, and the kernel refused the
    worker's eleven attempts to write it::

        piece file not written: refusing run_python for Programmer
        (piece 6c36c88c) -- the file is jobs/bfbd7daa-.../ and a script
        cannot produce it

    The piece stayed ``running`` for fifty minutes, and a running
    piece counts as "still working", so the QC's re-plan ask waited for
    it for ever::

        qc_fail for task bfbd7daa is DEFERRED: 1 piece(s) are still
        working; the re-plan ask waits for them

    So the reader lives here, next to the other file readers, and every
    door asks it.
    """
    path = piece_output_path(spec, deliverable_path)
    if not path:
        return False
    rel = str(path).replace("\\", "/").strip()
    if not rel:
        return False
    if rel.endswith("/"):
        return True
    job = str(task_id or "").strip()
    if job and rel.rstrip("/") == "%s/%s" % (JOBS_DIR, job):
        return True
    if not (company_id and job):
        return False
    try:
        name = job_relative_name(rel, job)
        if not name:
            return False
        return job_dir(company_id, job).joinpath(name).is_dir()
    except Exception:  # noqa: BLE001 -- a missing volume is not a folder
        return False


#: The heading that marks a revision's inherited requirements as the
#: PREVIOUS change's work list -- already done, and not to be redone.
#:
#: v2.2.379. It lives here because the reader of a file's CONTRACT has
#: to recognise it: a labelled work list is not the contract of the
#: file, and a rescue that carries it is told to preserve work that is
#: already gone.
REVISION_REQUIREMENTS_LABEL = (
    "WHAT THE DELIVERED VERSION ALREADY SATISFIES -- PRESERVE IT, "
    "DO NOT RE-DO IT.")


def _the_requirements_of(spec: Any) -> list[str]:
    """The requirements a piece carries, whichever shape they are in."""
    raw = (spec or {}).get("requirements") if isinstance(spec, dict) else None
    if isinstance(raw, str):
        text = raw.strip()
        return [text] if text else []
    if isinstance(raw, (list, tuple)):
        return [str(r).strip() for r in raw if str(r).strip()]
    return []


def _the_real_requirements(req: Any, name: str) -> list[str]:
    """The requirements that are NOT the rescue planner's placeholder.

    The rescue planner writes ``"<file> produced"`` -- a statement that
    a file exists, not what the file IS. A piece that carries only that
    carries no contract, and a contract has to be recovered from further
    back in the file's history.
    """
    base = str(name or "").replace("\\", "/").split("/")[-1].strip().lower()
    whole = str(name or "").replace("\\", "/").strip().lower()
    out: list[str] = []
    for text in req or []:
        low = str(text).strip().lower()
        if not low:
            continue
        if low in ("%s produced" % base, "%s produced" % whole):
            continue
        if low.startswith(REVISION_REQUIREMENTS_LABEL.lower()):
            # The PREVIOUS change's work list -- already done. It is not
            # the contract of the file.
            continue
        out.append(str(text).strip())
    return out


def the_pieces_that_named(tasks: Any, task_id: str, name: str) -> list[Any]:
    """THE PIECES THAT NAMED A FILE, newest first. ONE reader.

    v2.2.383. A piece names a file by its output path -- in
    ``spec.output_path`` and in ``deliverable_path``. Every reader that
    asks "which pieces are about this file?" asks THIS one, so the
    contract of a file and the piece a revision is built on cannot
    disagree about which pieces are about it.

    Live proof -- the operator's own Northwind Labs job (``48f3ba8f``),
    round 3, measured on the deployed v2.2.382 build on 2026-12-01. The
    customer's data layer (``data/fetcher.py``) was shipped WITHOUT the
    QC ever passing it -- its pieces were all superseded -- so a change
    request about that file had no PASSED piece to pick and fell back to
    a piece for ``server/main.py``. The revision was then built on that
    piece: the worker's requirements said "Output:
    jobs/<id>/server/main.py" and "Exposes /api/quote/{symbol}", while
    the brief said to write ``data/fetcher.py``. TWO file paths and TWO
    contracts in one work order, and the contract was about another file.

    A file that was shipped without being certified still has a piece
    that produced it, and a change about that file is a revision OF that
    piece.
    """
    if tasks is None:
        return []
    want = str(name or "").replace("\\", "/").strip("/").lower()
    if not want:
        return []
    try:
        subs = list(tasks.all_subtasks(parent_id=task_id))
    except Exception:  # noqa: BLE001 -- a reader must never crash
        return []
    owners: list[Any] = []
    for s in subs or []:
        spec = getattr(s, "spec", None) or {}
        for path in piece_output_paths(
                spec, str(getattr(s, "deliverable_path", "") or "")):
            rel = job_relative_name(path, task_id)
            if rel and rel.replace("\\", "/").strip("/").lower() == want:
                owners.append(s)
                break
    owners.sort(key=lambda s: (float(getattr(s, "created_at", 0) or 0),
                               float(getattr(s, "updated_at", 0) or 0)),
                reverse=True)
    return owners


def the_contract_of_a_file(tasks: Any, task_id: str, name: str) -> list[str]:
    """THE CONTRACT OF A FILE -- what the job asked that file to be.

    v2.2.379. ONE reader.

    The piece that OWNED a file carried the requirements -- the contract.
    The rescue pieces that replaced it carry the PLACEHOLDER the rescue
    planner writes ("<file> produced"), so the contract has to be
    recovered through the chain of ``revision_of``: the newest piece in
    the file's history that carries a real requirement.

    Live proof -- the operator's own Northwind Labs job (``0e411279``),
    round 4, 2026-12-01. The job's ``server/main.py`` was owned by a
    piece whose requirements were the contract::

        Exposes /api/quote/{symbol} returning {"symbol", "price",
        "previousClose"}.

    Every rescue that touched the file after that carried the
    placeholder, so the worker that rebuilt the file was told "build it
    to the job's own requirements -- the brief, the acceptance rules and
    the other files of the set" and was given NONE of them. It wrote a
    server with ``/health``, ``/api/quotes`` and ``/favicon.ico`` -- no
    ``/api/quote/{symbol}`` -- and the reviewer passed it, because the
    reviewer judges its own piece (v2.2.376). The customer's package
    answers 404 for the quote route.

    Empty when no piece ever planned the file: then the job has no
    contract for it, and the kernel says so rather than inventing one.
    """
    if tasks is None:
        return []
    want = str(name or "").replace("\\", "/").strip("/").lower()
    if not want:
        return []
    try:
        subs = tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001 -- a reader must never crash
        return []
    by_id: dict[str, Any] = {}
    for s in subs or []:
        sid = str(getattr(s, "id", "") or "")
        if sid:
            by_id[sid] = s
    # The pieces that NAMED this file, newest first. ONE reader (v2.2.383).
    owners = the_pieces_that_named(tasks, task_id, want)
    # The chain: a piece's ``revision_of`` is the piece it replaces.
    seen: set[str] = set()
    for owner in owners:
        current: Any = owner
        while current is not None:
            cid = str(getattr(current, "id", "") or "")
            if cid in seen:
                break
            seen.add(cid)
            spec = getattr(current, "spec", None) or {}
            real = _the_real_requirements(_the_requirements_of(spec), want)
            if real:
                return real
            prev = str(spec.get("revision_of") or "") if isinstance(spec, dict) \
                else ""
            current = by_id.get(prev) if prev else None
    return []


def the_claims_of(spec: Any) -> list[str]:
    """The CLAIMS this piece makes about what it owns. ONE reader.

    v2.2.381. A claim is a sentence of a piece's brief (or of its
    assignment) that says what the piece owns. Two sentences are NOT
    claims of this piece:

    * the KERNEL's own paragraph about the package, which is appended to
      EVERY piece ("The kernel builds deliverable.zip ... from the files
      you write. Write ONLY the deliverable files named above. NEVER
      write a zip, an archive, a manifest ..."). The kernel is not the
      piece, and the file-like things in that paragraph are the ones the
      piece was told NOT to write;
    * a sentence that gives the file to somebody ELSE ("Another worker
      owns styles.css").

    Live proof -- the Northwind Labs job 48f3ba8f, measured on the
    deployed v2.2.380 build. The revision piece for ``server/main.py``
    says "The customer asked for a change in main.py. THAT is the file
    you write." -- that is the piece's claim. The kernel's paragraph
    follows it. The old reader counted BOTH as claims, and the piece
    came out as the piece that ships the PACKAGE.
    """
    out: list[str] = []
    for block in _ownership_sentences(spec):
        for sentence in re.split(r"(?<=[.!?])\s+", block):
            text = str(sentence).strip()
            if not text:
                continue
            if _KERNEL_SPEAKS.search(text):
                continue
            if _ANOTHER_OWNS.search(text):
                continue
            out.append(text)
    return out


def _the_claim_names_the_file(claim: str, declared_path: str) -> bool:
    """Does this claim name this declared file?

    v2.2.381. The PATH first, then the file's own NAME.

    The customer says "main.py" and the deliverable holds
    "server/main.py", so a reader that looks for the PATH only does not
    see the file the customer is talking about. The same rule as
    ``tools._the_target_rel`` (v2.2.377): the path, then the name.

    A BARE name has to BE the token, so "app.json" is not a claim on
    "app.js". And a claim that names a DIFFERENT path with the same
    name ("tests/main.py") is a claim on that file, not on this one.
    """
    text = str(claim or "").lower().replace("\\", "/")
    want = str(declared_path or "").replace("\\", "/").strip("/").lower()
    if not text or not want:
        return False
    base = want.split("/")[-1]
    tokens = [t.strip("./") for t in re.findall(r"[a-z0-9_./-]+", text)]
    if "/" in want:
        if want in text:
            return True
        for tok in tokens:
            if "/" in tok and tok.split("/")[-1] == base:
                return False
    return base in tokens


def _the_claimed_declared_files(claims: list[str], declared: Any) -> list[str]:
    """The declared files these claims name. ONE reader."""
    names = [str(d) for d in (declared or []) if str(d)]
    out: list[str] = []
    for name in names:
        for claim in claims:
            if _the_claim_names_the_file(claim, name):
                out.append(name)
                break
    return out


def piece_is_a_packaging_piece(spec: Any, declared: Any) -> bool:
    """Does this piece deliver the PACKAGE instead of a file of the set?

    v2.2.302. THE SHIPPER OF A PACKAGED JOB DOES NOT OWN THE ENTRY.

    A piece that says "you own X" owns X. A piece that says "you own
    deliverable.zip, deliverable.zip.manifest.json and a package report"
    owns the PACKAGE -- and the kernel builds the package itself, at
    delivery, from the files the other pieces wrote. So it owns NO file
    of the set the customer asked for, and the job's ENTRY belongs to
    the piece that WRITES it.

    The answer has THREE states, and the reader returns the one that
    matters:

    * the piece claims a DECLARED file -- it owns that file;
    * the piece claims files and NONE of them is declared -- it owns the
      PACKAGE;
    * the piece claims no file at all -- it owns the file its
      ``output_path`` names, which is what the kernel has always
      believed.

    v2.2.381. THE CLAIM NAMES THE FILE BY ITS PATH OR BY ITS NAME, and
    the kernel's own paragraph is not a claim. Before this, the claim
    was read as the declared PATH only, so a piece that said "the
    customer asked for a change in main.py" -- about the file
    "server/main.py" -- claimed NOTHING, and the reader's second branch
    made it the packager. The replacement for that piece was then handed
    the JOB FOLDER instead of the file.

    Live proof -- the customer's LumiGreet job (8d350c8a), measured on
    the deployed build. The job declared 28 files and 27 of them were on
    disk and correct. The 28th -- the ENTRY, ``compose.yaml`` -- was
    owned by the packaging piece, whose own brief said "Do not rewrite
    another piece's source file" and "a non-YAML compose.yaml ... is a
    defect [to be] listed, not papered over". The kernel asked that
    piece for the file three times, the piece failed, and the job could
    not ship: the entry was owned by the one piece in the job that was
    forbidden to write it.
    """
    claims = the_claims_of(spec)
    if not claims:
        return False
    if _the_claimed_declared_files(claims, declared):
        return False
    # It claims SOMETHING. If what it claims is not a file at all, the
    # claim is too vague to take a file away from anybody else.
    return any(_FILE_LIKE.search(claim) for claim in claims)


def piece_claimed_files(spec: Any, declared: Any) -> list[str]:
    """The declared files a piece CLAIMS to own.

    v2.2.213. ONE reader, so the plan's check and the worker's own
    view of the world cannot disagree.

    The claim is in the piece's brief, and it is an OWNERSHIP claim
    ("you own app.js, index.html, sw.js, manifest.webmanifest"), not a
    mention ("it must serve index.html, styles.css"). So the reader
    looks at the OWNERSHIP sentences of the brief and counts the
    declared files named in them.

    A piece that claims nothing owns only the file its ``output_path``
    names -- which is what the kernel already believed.

    ``declared`` is the job's list of files it must deliver. A file
    that is not declared is not counted: naming it is not a claim on
    the deliverable.

    v2.2.381. The reader now reads the CLAIMS (the brief AND the
    assignment, minus the kernel's own paragraph, minus the sentences
    that give a file to somebody else) and matches a declared file by
    its PATH or by its NAME. It is the same reader that
    ``piece_is_a_packaging_piece`` uses, so the two cannot disagree
    about what a piece owns.
    """
    return _the_claimed_declared_files(the_claims_of(spec), declared)
