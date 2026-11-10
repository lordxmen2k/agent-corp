"""The eval rubric: a deterministic, objective score for a deliverable.

Why a rubric
------------
Quality was never given a definition, so "did the company do the job
well?" was answered by a human reading a file and deciding. That does
not scale, does not produce a number, and does not survive a rewrite of
the kernel.

The rubric scores a deliverable on five dimensions, every one of them
objectively checkable:

``contract``     the file is the file the brief asked for (right name,
                 right place). A deliverable with the wrong name is not
                 the deliverable.
``structure``    the required sections are present.
``substance``    it says enough -- the word count clears the minimum.
``fidelity``     it contains no placeholder or banned filler.
``completeness`` every required field or column is there.
``constraints``  the hard promises the brief made are kept: no network
                 call, exactly six sections, the menu and the price list
                 saying the same number.

The content-level rules are the SAME code the kernel uses to decide
whether a deliverable is acceptable (``agentkernel.drafts.check_text``),
so the rubric and the QC can never disagree about what "good" means. A
file the kernel would reject cannot score above the pass threshold on
the matching brief.

``constraints`` is the rubric's own sixth dimension and it is OFF by
default: it carries no weight unless a brief declares constraint checks,
so the briefs that existed before it are scored EXACTLY as they were. A
brief that declares constraints turns it on, and then it is a gate like
the other four: a deliverable that breaks a stated promise does not
pass, however good the rest of it is.

This module is import-safe and dependency-free: CI runs it with no API
key and no network.

Two rules this module keeps, both of them about not guessing
--------------------------------------------------------------------

**A binary file is not text.** A raster image read as UTF-8 comes back as a
run of replacement characters. Scoring that as prose would let a bitmap
satisfy a requirement it never met, so a binary file contributes NOTHING
to the content checks (``is_binary``). The rubric cannot judge an image's
pixels and it says so by finding nothing in the file. Vector artwork
(SVG), subtitle files (SRT), CSV and markdown are text, and the rubric
judges those properly.

**A brief has to be able to fail.** Every brief in the set carries a
``defect`` -- the realistic mistake a competent-but-imperfect deliverable
makes. ``apply_defect`` applies it to the reference deliverable so the
scorer can be shown to REJECT it. A brief whose reference is full marks
and whose defect still passes is a floor check, and
``scripts/eval_benchmark.py`` says so by name.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
_KERNEL = REPO_ROOT / "agentkernel"
if str(_KERNEL) not in sys.path:
    sys.path.insert(0, str(_KERNEL))

from agentkernel.drafts import check_text  # noqa: E402

EVALS_DIR = Path(__file__).resolve().parent
BRIEFS_PATH = EVALS_DIR / "briefs.json"
EXPECTED_DIR = EVALS_DIR / "expected"

# The default weighting. A brief may override any of them.
#
# ``constraints`` is OFF by default (weight 0.0): a brief that does not
# declare constraint checks is scored exactly as it was before the
# dimension existed, and its total does not move by a thousandth.
DEFAULT_WEIGHTS: dict[str, float] = {
    "contract": 0.15,
    "structure": 0.30,
    "substance": 0.25,
    "fidelity": 0.20,
    "completeness": 0.10,
    "constraints": 0.0,
}

DIMENSIONS = tuple(DEFAULT_WEIGHTS)

DEFAULT_PASS_THRESHOLD = 0.80

# The constraint keys a brief may declare. Every one of them is a
# REGEX, so a brief can say "exactly six level-2 headings"
# (``(?m)^##\s``) and not just "the word six appears".
#
#   required_regex     [regex, ...]      every one must match
#   forbidden_regex    [regex, ...]      none may match
#   min_counts         {regex: int}      must match at least int times
#   max_counts         {regex: int}      must match at most int times
#   per_file_required  {file: [regex]}  must match in THAT file
#   per_file_forbidden {file: [regex]}  must not match in THAT file
#   per_file_min_counts{file: {regex: int}}
#   per_file_max_counts{file: {regex: int}}
CONSTRAINT_KEYS = (
    "required_regex",
    "forbidden_regex",
    "min_counts",
    "max_counts",
    "per_file_required",
    "per_file_forbidden",
    "per_file_min_counts",
    "per_file_max_counts",
)


# ---- briefs -------------------------------------------------------------

def load_briefs(path: Path | str | None = None) -> list[dict[str, Any]]:
    """The eval set: 38 briefs, every one of them able to fail."""
    p = Path(path) if path else BRIEFS_PATH
    data = json.loads(p.read_text(encoding="utf-8"))
    briefs = data["briefs"] if isinstance(data, dict) else data
    return list(briefs)


def brief_by_id(brief_id: str,
                briefs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    for b in (briefs if briefs is not None else load_briefs()):
        if b.get("id") == brief_id:
            return b
    raise KeyError(f"no such brief: {brief_id}")


def expected_path(brief: dict[str, Any]) -> Path:
    """Where the reference deliverable for this brief lives.

    v2.2.55: a brief that names the files of a SET deliverable has a
    reference FOLDER -- ``evals/expected/<id>/index.html`` and friends
    -- not a single ``<id>.md``.

    v2.2.256. THE ENTRY POINT IS THE FILE THE BRIEF NAMED.

    The entry used to be "the first file in ``required_files``". For
    every set brief in the set that was also the file the brief named
    in ``output_path`` -- until the LumiGreet brief arrived, whose
    ``output_path`` is ``compose.yaml`` and whose ``required_files``
    list -- the CUSTOMER'S contract, in the order the customer wrote
    it -- starts with ``package.json``.

    The rubric judges the entry file against ``output_path``, so the
    reference deliverable of a delivered job came back with "the file
    is named package.json, the brief asked for compose.yaml", and the
    fixture sat at 37 of 38. The order of a contract is not the
    contract's entry point, and the fix belongs in the one place that
    reads the brief -- not in the customer's file list, whose order
    means something else.
    """
    names = (brief.get("rubric") or {}).get("required_files") or []
    if names:
        clean = [str(n).lstrip("./") for n in names]
        wanted = Path(str(brief.get("output_path") or "")).name
        if wanted:
            for name in clean:
                if name == wanted:
                    return EXPECTED_DIR / str(brief["id"]) / name
            for name in clean:
                if Path(name).name == wanted:
                    return EXPECTED_DIR / str(brief["id"]) / name
        return EXPECTED_DIR / str(brief["id"]) / clean[0]
    return EXPECTED_DIR / f"{brief['id']}.md"


def expected_files(brief: dict[str, Any]) -> dict[str, str] | None:
    """The reference deliverable for a set brief: {name: content}.

    ``None`` for a document brief, which keeps the twenty existing
    briefs exactly as they were.
    """
    names = (brief.get("rubric") or {}).get("required_files") or []
    if not names:
        return None
    folder = EXPECTED_DIR / str(brief["id"])
    out: dict[str, str] = {}
    for name in names:
        p = folder / str(name)
        out[str(name)] = (p.read_text(encoding="utf-8", errors="replace")
                          if p.exists() else "")
    return out


def reference_deliverable(brief: dict[str, Any]) -> dict[str, str]:
    """The reference deliverable as a {name: content} mapping.

    A set brief's reference is a folder; a document brief's is one file.
    The benchmark needs both in the same shape, so this is the ONE
    reader for "what the reference deliverable actually is".
    """
    files = expected_files(brief)
    if files is not None:
        return files
    name = Path(str(brief.get("output_path") or "deliverable.md")).name
    path = EXPECTED_DIR / f"{brief['id']}.md"
    return {name: (path.read_text(encoding="utf-8", errors="replace")
                   if path.exists() else "")}


def is_binary(text: str) -> bool:
    """Is this content text at all?

    A raster image read as UTF-8 with ``errors="replace"`` comes back as
    a run of replacement characters, and a rubric that scored that as
    prose would let a PNG satisfy a requirement it never met -- the
    opposite of what a benchmark is for.

    So a binary file contributes NOTHING to the content checks. The
    rubric cannot judge an image's pixels; it says so by finding
    nothing in the file, and it never guesses. Vector artwork (SVG),
    subtitle files (SRT), CSV and markdown are text, and the rubric
    judges those properly.
    """
    if not text:
        return False
    if "\x00" in text:
        return True
    bad = text.count("\ufffd")
    return bad > 0 and bad * 20 >= len(text)


def _text_only(files: dict[str, str] | None) -> dict[str, str]:
    """The files whose content is text. A binary file contributes nothing."""
    if not files:
        return {}
    return {name: body for name, body in files.items() if not is_binary(body)}


# ---- scoring ------------------------------------------------------------

def _weights(brief: dict[str, Any]) -> dict[str, float]:
    w = dict(DEFAULT_WEIGHTS)
    override = (brief.get("rubric") or {}).get("weights")
    if isinstance(override, dict):
        for k, v in override.items():
            if k in w:
                try:
                    w[k] = float(v)
                except (TypeError, ValueError):
                    pass
    return w


def _package_content(files: dict[str, str] | None) -> str:
    """The whole deliverable as one blob of text.

    v2.2.55. A landing page is not a document, so the checks that ask
    "does it mention pricing" have to look at the WHOLE deliverable: the
    price table may be in the HTML and the copy in the script.

    Binary files (a raster image) contribute nothing: they are not
    text and the rubric does not read pixels.
    """
    text_files = _text_only(files)
    if not text_files:
        return ""
    return "\n".join(text_files.values())


def _contract_score(brief: dict[str, Any], path: str | None,
                    files: dict[str, str] | None = None) -> tuple[float, str]:
    """Did the deliverable land as the file the brief asked for?"""
    expected = str(brief.get("output_path") or "")
    # v2.2.55: a brief that names the files of a set deliverable gets
    # them checked. A file set with a missing member is a failed
    # deliverable, and the kernel's own `required_files` check says so
    # too -- the rubric and the QC must not disagree.
    required = (brief.get("rubric") or {}).get("required_files") or []
    if required:
        names = {str(k).lstrip("./") for k in (files or {})}
        missing = [str(f) for f in required
                   if str(f).lstrip("./") not in names]
        if missing:
            return 0.0, "missing file(s): " + ", ".join(missing)
    if not expected:
        return 1.0, ""
    if not path:
        # Nothing to compare against -- the caller has no file at all.
        return 0.0, f"no deliverable file (expected {expected})"
    got = Path(str(path)).name
    want = Path(expected).name
    if got == want:
        return 1.0, ""
    return 0.0, f"the file is named {got}, the brief asked for {want}"


def _structure_score(brief: dict[str, Any], content: str) -> tuple[float, str]:
    rubric = brief.get("rubric") or {}
    # v2.2.55: "required_elements" is the honest name for a web page --
    # the strings that must appear in the deliverable. It behaves
    # exactly like "required_sections", which stays the name for
    # documents.
    sections = rubric.get("required_elements") or rubric.get("required_sections") or []
    if not sections:
        return 1.0, ""
    found = [s for s in sections if str(s).lower() in content.lower()]
    if len(found) == len(sections):
        return 1.0, ""
    missing = [s for s in sections if s not in found]
    return len(found) / len(sections), "missing section(s): " + ", ".join(missing)


def _substance_score(brief: dict[str, Any], content: str) -> tuple[float, str]:
    rubric = brief.get("rubric") or {}
    # v2.2.55: a set deliverable is measured in BYTES, not words. A
    # landing page is 40 lines of HTML and 200 lines of CSS; counting
    # its words tells you nothing about whether it is real.
    minimum_bytes = int(rubric.get("min_bytes") or 0)
    if minimum_bytes > 0:
        got = len(content.encode("utf-8", errors="replace"))
        if got >= minimum_bytes:
            return 1.0, ""
        return got / minimum_bytes, (
            f"{got} bytes, the brief asked for at least {minimum_bytes}")
    minimum = int(rubric.get("min_words") or 0)
    if minimum <= 0:
        return 1.0, ""
    words = len(content.split())
    if words >= minimum:
        return 1.0, ""
    return words / minimum, f"{words} words, the brief asked for at least {minimum}"


def _fidelity_score(brief: dict[str, Any], content: str) -> tuple[float, str]:
    """No placeholder or banned filler.

    Uses the kernel's own check, so the rubric and the QC agree.
    """
    checks = (brief.get("rubric") or {})
    failures = check_text(content, {
        "no_banned_phrases": checks.get("no_banned_phrases") or [],
    }, path=str(brief.get("output_path") or ""))
    if not failures:
        return 1.0, ""
    return 0.0, "; ".join(failures)


def _completeness_score(brief: dict[str, Any], content: str) -> tuple[float, str]:
    """Every required field or column is present."""
    fields = (brief.get("rubric") or {}).get("required_fields") or []
    if not fields:
        return 1.0, ""
    lowered = content.lower()
    missing = [f for f in fields if str(f).lower() not in lowered]
    if not missing:
        return 1.0, ""
    return (len(fields) - len(missing)) / len(fields), \
        "missing field(s): " + ", ".join(str(m) for m in missing)


# ---- constraints ---------------------------------------------------------
#
# The five dimensions above are the kernel's checks, and they all ask
# the same kind of question: is the file THERE, does it have the right
# SHAPE, is it long enough, is it clean, are the fields filled in.
#
# A brief can promise things that none of those questions can see. The
# poster that must open from a USB stick with no network call. The
# checklist that must have exactly six items, each with an owner. The
# menu and the price list that must say the same number. A deliverable
# that breaks one of those promises is not "a bit less good" -- it is
# the wrong deliverable, and the old rubric scored it 1.000.
#
# So a brief may declare CONSTRAINTS, and the scorer checks them
# against the files themselves. A brief that declares none is scored
# exactly as it was before this existed.

def _has_constraints(brief: dict[str, Any]) -> bool:
    rubric = brief.get("rubric") or {}
    return any(rubric.get(key) for key in CONSTRAINT_KEYS)


def _constraint_files(brief: dict[str, Any], content: str,
                      files: dict[str, str] | None) -> dict[str, str]:
    """The files a per-file constraint is checked against.

    A set deliverable has the mapping it was given. A document brief
    has one file: the one the brief asked for.

    A binary file is not in the map: the rubric cannot check a raster
    image's bytes, and a constraint that names one fails rather than
    passing on a guess.
    """
    if files:
        return {str(name).lstrip("./"): body
                for name, body in _text_only(files).items()}
    name = Path(str(brief.get("output_path") or "deliverable.md")).name
    return {name: content or ""}


def _constraints_score(brief: dict[str, Any], content: str,
                       files: dict[str, str] | None = None
                       ) -> tuple[float, str]:
    """The hard promises the brief made, checked against the files.

    Returns 1.0 when every constraint holds and 0.0 when any of them does
    not, plus a message naming the ones that do not.
    """
    rubric = brief.get("rubric") or {}
    if not _has_constraints(brief):
        return 1.0, ""
    file_map = _constraint_files(brief, content, files)
    package = "\n".join(file_map.values())
    checks: list[tuple[str, bool]] = []

    for pattern in rubric.get("required_regex") or []:
        checks.append((f"must match {pattern!r}",
                       re.search(str(pattern), package) is not None))
    for pattern in rubric.get("forbidden_regex") or []:
        checks.append((f"must not match {pattern!r}",
                       re.search(str(pattern), package) is None))
    for pattern, want in (rubric.get("min_counts") or {}).items():
        found = len(re.findall(str(pattern), package))
        checks.append((f"must match {pattern!r} at least {int(want)} time(s), "
                       f"found {found}", found >= int(want)))
    for pattern, want in (rubric.get("max_counts") or {}).items():
        found = len(re.findall(str(pattern), package))
        checks.append((f"must match {pattern!r} at most {int(want)} time(s), "
                       f"found {found}", found <= int(want)))

    for name, patterns in (rubric.get("per_file_required") or {}).items():
        body = file_map.get(str(name).lstrip("./"))
        for pattern in patterns or []:
            checks.append((
                f"{name} must match {pattern!r}",
                body is not None and re.search(str(pattern), body) is not None))
    for name, patterns in (rubric.get("per_file_forbidden") or {}).items():
        body = file_map.get(str(name).lstrip("./"))
        for pattern in patterns or []:
            checks.append((
                f"{name} must not match {pattern!r}",
                body is None or re.search(str(pattern), body) is None))
    for name, wanted in (rubric.get("per_file_min_counts") or {}).items():
        body = file_map.get(str(name).lstrip("./")) or ""
        for pattern, want in (wanted or {}).items():
            found = len(re.findall(str(pattern), body))
            checks.append((f"{name} must match {pattern!r} at least "
                           f"{int(want)} time(s), found {found}",
                           found >= int(want)))
    for name, wanted in (rubric.get("per_file_max_counts") or {}).items():
        body = file_map.get(str(name).lstrip("./")) or ""
        for pattern, want in (wanted or {}).items():
            found = len(re.findall(str(pattern), body))
            checks.append((f"{name} must match {pattern!r} at most "
                           f"{int(want)} time(s), found {found}",
                           found <= int(want)))

    if not checks:
        return 1.0, ""
    failures = [label for label, ok in checks if not ok]
    if not failures:
        return 1.0, ""
    # BINARY, and deliberately so.
    #
    # A promise is a contract, not a score. A poster that phones home is
    # not "a bit less good" than one that does not -- it is the wrong
    # poster, and a partial credit would put it within a few thousandths
    # of a correct one. That is exactly the floor check this dimension
    # exists to end.
    return 0.0, "; ".join(failures[:6])


# ---- the defect: what a good answer gets wrong -------------------------
#
# A brief that its own reference deliverable passes is SATISFIABLE. That
# is half of a benchmark. The other half is that the brief can FAIL: a
# competent-but-imperfect deliverable -- the one a customer actually
# receives -- has to score below the bar.
#
# So every brief carries a DEFECT: the realistic mistake, named. It is
# data, not code, because a defect that lived in the scorer would be the
# scorer's opinion rather than the brief's contract. The ops self-test
# already proved three briefs could fail by hand; this makes the whole
# set say the same thing, and the benchmark script reads it.
#
DEFECT_OPS = ("replace", "delete", "delete_lines", "replace_lines",
              "delete_section")


def defect_for(brief: dict[str, Any]) -> dict[str, Any]:
    """The defect model of a brief, or an empty dict."""
    defect = brief.get("defect") or {}
    return defect if isinstance(defect, dict) else {}


def _defect_target(brief: dict[str, Any], files: dict[str, str]) -> str:
    """The file the defect lands in: the named one, else the entry point."""
    named = str(defect_for(brief).get("file") or "").strip()
    if named:
        return named
    entry = Path(str(brief.get("output_path") or "")).name
    if entry in files:
        return entry
    return next(iter(files), "")


def _delete_section(body: str, heading: str) -> tuple[str, bool]:
    """Remove a whole section: its heading and its body, up to the next
    heading of the same or a higher level."""
    lines = body.splitlines(keepends=True)
    start = -1
    level = 0
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m and heading.lower() in m.group(2).lower():
            start = i
            level = len(m.group(1))
            break
    if start < 0:
        return body, False
    end = len(lines)
    for j in range(start + 1, len(lines)):
        m = re.match(r"^(#{1,6})\s+", lines[j])
        if m and len(m.group(1)) <= level:
            end = j
            break
    return "".join(lines[:start] + lines[end:]), True


def apply_defect(brief: dict[str, Any],
                 files: dict[str, str] | None) -> tuple[dict[str, str], str]:
    """The broken version of a deliverable, and what was done to it.

    Returns ``(files, note)``. The note is the defect's own summary when
    the defect applied, and an explanation when it could not -- a brief
    whose defect does not match its reference is a broken brief, and the
    benchmark reports it rather than scoring it.
    """
    defect = defect_for(brief)
    out = dict(files or {})
    if not defect:
        return out, "no defect model"
    target = _defect_target(brief, out)
    if target not in out:
        return out, f"the defect names {target!r}, which is not in the deliverable"
    body = out[target]
    op = str(defect.get("op") or "replace")

    if op == "replace":
        find = str(defect.get("find") or "")
        if not find or find not in body:
            return out, f"the defect could not be applied: {find!r} is not in {target}"
        out[target] = body.replace(find, str(defect.get("replace") or ""), 1)
    elif op == "delete":
        find = str(defect.get("find") or "")
        if not find or find not in body:
            return out, f"the defect could not be applied: {find!r} is not in {target}"
        out[target] = body.replace(find, "", 1)
    elif op in ("delete_lines", "replace_lines"):
        pattern = str(defect.get("pattern") or "")
        count = int(defect.get("count") or 1)
        lines = body.splitlines(keepends=True)
        done = 0
        for i, line in enumerate(lines):
            if done >= count or not re.search(pattern, line):
                continue
            if op == "delete_lines":
                lines[i] = ""
            else:
                lines[i] = re.sub(pattern, str(defect.get("replacement") or ""),
                                  line, count=1)
            done += 1
        if not done:
            return out, (f"the defect could not be applied: no line in "
                         f"{target} matches {pattern!r}")
        out[target] = "".join(lines)
    elif op == "delete_section":
        heading = str(defect.get("heading") or "")
        new_body, ok = _delete_section(body, heading)
        if not ok:
            return out, (f"the defect could not be applied: {target} has no "
                         f"section headed {heading!r}")
        out[target] = new_body
    else:
        return out, f"unknown defect op: {op!r}"

    return out, str(defect.get("summary") or op)


# ---- what the brief actually asked for ---------------------------------
#
# A criterion the brief said NOTHING about cannot be measured, and the
# rubric's rule for it was "the brief asked for nothing", which it
# scored as a perfect 1.0. That is how a product job -- whose brief is
# PROSE, and whose rubric brief therefore declares a file name, maybe a
# file set, maybe a couple of strings -- came back with six perfect
# criteria, five of which had nothing behind them at all. The number
# was real and it was misleading: a customer could not tell a perfect
# measurement from five empty ones.
#
# So the rubric now SAYS so, per dimension: a note that says the brief
# asked for nothing. The note is ADDITIVE. The scores, the total, the
# gates and the verdict do not move by a thousandth, so the eval
# numbers are exactly what they were, and a brief that says everything
# has no notes at all.
#
# "Did the brief state something" is decided HERE, in ONE place, from
# the brief and by the same keys the dimension functions read. If the
# two ever disagreed, the note and the score would drift apart -- and a
# note that says "nothing was measured" next to a number that says
# otherwise is worse than no note at all.
NOTHING_STATED = "the brief asked for nothing"


def _int_or_zero(value: Any) -> int:
    """An int, or zero when the brief says something that is not one."""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _stated_dimensions(brief: dict[str, Any]) -> dict[str, bool]:
    """Which dimensions the brief stated something about.

    The keys are the ones the dimension functions read:

      ``contract``      the file the brief named (``output_path``) or
                        the set it declared (``required_files``)
      ``structure``     ``required_elements`` or ``required_sections``
      ``substance``     ``min_bytes`` or ``min_words``
      ``fidelity``      ``no_banned_phrases``
      ``completeness``  ``required_fields``
      ``constraints``   any of the ``CONSTRAINT_KEYS``

    ``fidelity`` deserves a word. The kernel's own check is always on
    -- an unfilled template slot fails a deliverable whatever the brief
    said -- so the DIMENSION always measures something. The note is
    about what the BRIEF stated, and the brief stated no banned
    phrases. The kernel's rule still shows up in ``issues`` when it
    fires; it is not this note's job to repeat it.
    """
    rubric = brief.get("rubric") or {}
    return {
        "contract": bool(str(brief.get("output_path") or "")
                         or rubric.get("required_files")),
        "structure": bool(rubric.get("required_elements")
                          or rubric.get("required_sections")),
        "substance": bool(_int_or_zero(rubric.get("min_bytes"))
                          or _int_or_zero(rubric.get("min_words"))),
        "fidelity": bool(rubric.get("no_banned_phrases")),
        "completeness": bool(rubric.get("required_fields")),
        "constraints": _has_constraints(brief),
    }


def _notes(brief: dict[str, Any]) -> dict[str, str]:
    """What each dimension did NOT measure.

    One note per dimension: "" when the brief stated something for it,
    and the note that says so when it did not.
    """
    stated = _stated_dimensions(brief)
    return {name: ("" if stated.get(name) else NOTHING_STATED)
            for name in DIMENSIONS}


def score(brief: dict[str, Any], content: str,
          path: str | None = None,
          files: dict[str, str] | None = None) -> dict[str, Any]:
    """Score a deliverable against its brief.

    ``files`` is the WHOLE deliverable when it is a set of files (a
    landing page, a web app, a game): a mapping of path to content.
    With no ``files`` the behaviour is exactly what it always was, so
    the twenty document briefs are untouched.

    Returns ``{"scores": {...}, "total": float, "passed": bool,
    "issues": [...], "threshold": float, "notes": {...}}``.

    The ``notes`` map is ADDITIVE: one note per dimension, saying what
    the brief did NOT ask for. It changes nothing that is scored.
    """
    if files:
        content = _package_content(files)
    content = content or ""
    contract, i_contract = _contract_score(brief, path, files)
    structure, i_structure = _structure_score(brief, content)
    substance, i_substance = _substance_score(brief, content)
    fidelity, i_fidelity = _fidelity_score(brief, content)
    completeness, i_completeness = _completeness_score(brief, content)
    constraints, i_constraints = _constraints_score(brief, content, files)

    scores = {
        "contract": contract,
        "structure": structure,
        "substance": substance,
        "fidelity": fidelity,
        "completeness": completeness,
        "constraints": constraints,
    }
    weights = _weights(brief)
    total = sum(scores[k] * weights.get(k, 0.0) for k in scores)
    issues = [i for i in (i_contract, i_structure, i_substance,
                          i_fidelity, i_completeness, i_constraints) if i]
    threshold = float(brief.get("pass_threshold", DEFAULT_PASS_THRESHOLD))

    # GATES.
    #
    # The first four dimensions are exactly the kernel's deterministic
    # checks: the pinned file, the required sections, the minimum word
    # count, the banned phrases. The kernel does not score these, it
    # FAILS the subtask on them -- so the rubric must not score them
    # either. A deliverable that the QC would reject cannot pass here.
    #
    # ``completeness`` is the rubric's own dimension and stays weighted:
    # it says how much of what was asked for is actually there.
    #
    # ``constraints`` is the rubric's own dimension too, and it IS a
    # gate -- but only for a brief that declares constraint checks. A
    # brief that declares none has the same four gates it always had.
    gates = {
        "contract": contract,
        "structure": structure,
        "substance": substance,
        "fidelity": fidelity,
    }
    if _has_constraints(brief):
        gates["constraints"] = constraints
    failed_gates = [k for k, v in gates.items() if v < 1.0]
    return {
        "id": brief.get("id"),
        "title": brief.get("title"),
        "role": brief.get("role"),
        "scores": scores,
        "gates": {k: (v >= 1.0) for k, v in gates.items()},
        "failed_gates": failed_gates,
        "total": round(total, 4),
        "threshold": threshold,
        "passed": (not failed_gates) and total >= threshold,
        "issues": issues,
        "words": len(content.split()),
        "notes": _notes(brief),
    }


def score_file(brief: dict[str, Any], path: Path | str) -> dict[str, Any]:
    """Score a deliverable that is on disk."""
    p = Path(path)
    content = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    return score(brief, content, path=str(p))


def aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    """The overall picture: the mean per dimension and the pass rate."""
    if not results:
        return {"briefs": 0, "passed": 0, "pass_rate": 0.0, "mean_total": 0.0,
                "dimensions": {}}
    dims: dict[str, float] = {}
    for d in DIMENSIONS:
        vals = [r["scores"].get(d, 0.0) for r in results]
        dims[d] = round(sum(vals) / len(vals), 4)
    passed = sum(1 for r in results if r["passed"])
    return {
        "briefs": len(results),
        "passed": passed,
        "pass_rate": round(passed / len(results), 4),
        "mean_total": round(sum(r["total"] for r in results) / len(results), 4),
        "dimensions": dims,
    }


def format_report(results: list[dict[str, Any]],
                  summary: dict[str, Any] | None = None) -> str:
    """A human-readable report."""
    lines = []
    head = (f"{'brief':<32}{'role':<13}{'con':>5}{'str':>5}{'sub':>5}"
            f"{'fid':>5}{'cmp':>5}{'cst':>5}{'total':>8}  ")
    lines.append(head)
    lines.append("-" * len(head))
    for r in results:
        s = r["scores"]
        mark = "ok " if r["passed"] else "FAIL"
        lines.append(
            f"{str(r['id'])[:31]:<32}{str(r['role'])[:12]:<13}"
            f"{s['contract']:>5.2f}{s['structure']:>5.2f}{s['substance']:>5.2f}"
            f"{s['fidelity']:>5.2f}{s['completeness']:>5.2f}"
            f"{s.get('constraints', 1.0):>5.2f}{r['total']:>8.3f}"
            f"  {mark}")
        for issue in r.get("issues", []):
            lines.append(f"      - {issue}")
    summary = summary or aggregate(results)
    lines.append("-" * len(head))
    dims = summary["dimensions"]
    lines.append(
        f"{'MEAN':<32}{'':<13}"
        f"{dims.get('contract', 0):>5.2f}{dims.get('structure', 0):>5.2f}"
        f"{dims.get('substance', 0):>5.2f}{dims.get('fidelity', 0):>5.2f}"
        f"{dims.get('completeness', 0):>5.2f}"
        f"{dims.get('constraints', 1.0):>5.2f}{summary['mean_total']:>8.3f}")
    lines.append(f"pass rate: {summary['passed']}/{summary['briefs']} "
                 f"({summary['pass_rate'] * 100:.0f}%)")
    return "\n".join(lines)
