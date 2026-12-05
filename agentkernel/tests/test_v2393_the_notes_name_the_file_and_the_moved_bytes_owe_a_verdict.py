"""v2.2.393 -- THE NOTES NAME THE FILE.

One rule in ``agentkernel.paths``, measured on the operator's own Northwind
Labs job 345e8da2 against the deployed v2.2.392 build, 2026-12-05.

WHAT HAPPENED

The QC rejected two pieces with real, specific defects. The CEO asked the
COO for one replacement piece per failed piece -- the right instruction --
and the COO obeyed it three times. The kernel dropped both items from the
plan every time, with the same sentence:

    submit_plan: the plan drops Revise frontend/index.html to match
    styles.css -- the file frontend/index.html is whole on disk and
    nobody has asked for it to change, so it owes no work

THE RULE: A FILE NAMED WITHOUT ITS FOLDER IS STILL NAMED.

``notes_are_about_this_file`` looks for the piece's own file among the
PATH-LIKE mentions in the notes -- a folder and an extension. The QC wrote
about ``frontend/index.html`` by its bare name, six times, and the only
path-like mention in those 1,592 characters was ``frontend/styles.css``.
So the reader answered False, the planner answered "owes no work", and a
reviewer's LIVE rejection -- the file on disk is still the rejected bytes,
``67e11949`` against ``67e11949`` -- was read as a verdict about somebody
else's file.

THE RULE THAT WAS MEASURED AND REVERTED

The same job carried a second, different cause: ``packaging/build.py`` was
rejected on ``ae947be0`` and the bytes on disk are now ``445c5290``, with
no verdict on them since. A first version of this release made the planner
keep that work. The full suite refused it:

    test_v2337_a_file_that_owes_no_work_is_not_planned_again
      ::test_a_rejection_of_bytes_that_are_gone_owes_no_work
      AssertionError: True is not false : the file has been rewritten
      since the reviewer ruled on it, so the rejection is history

That rule is DELIBERATE and has its own live proof: a job where the worker
did exactly what the reviewer asked for, the file moved, and the gate would
otherwise have held the job for ever with six correct files on disk. There
is no measured difference between "rewritten correctly" and "rewritten and
never judged" -- both are a failed piece whose file moved after the
rejection -- so overturning the default for every such case is not
supported by the measurement. The rule was REMOVED rather than kept, and
the test that pins it was not touched.

This file therefore PINS v2.2.337's answer for moved bytes instead of
reversing it, so the next reader sees what the kernel actually does.

WHAT THIS TEST PINS

* notes that name the piece's own file by its BARE name are about that
  file -- even when they also name another file by its full path;
* notes that name only ANOTHER file are still not this piece's notes;
* notes that name no file are still about this one;
* the sibling piece still gets its own notes;
* bytes that are still the rejected ones are still owed (the gate's rule,
  unweakened);
* bytes that MOVED after the rejection owe nothing -- v2.2.337, kept;
* notes about another file still owe nothing here.

The cap is NOT pinned here: ``file_owes_work`` does not consult it, because
the planner asks ``exhausted_files_for_a_job`` separately. An assertion
that the cap is enforced by the wrong reader would pin a claim the kernel
does not make.
"""
from __future__ import annotations

from agentkernel.paths import file_owes_work, notes_are_about_this_file

TASK = "345e8da2-f204-4221-ba61-8fca5af8ebc6"

#: The QC's real words about frontend/index.html, in the shape they take
#: on the piece: the file named by its BARE name, the sibling named by its
#: full path.
NOTES_INDEX = (
    "index.html's markup does not match the sibling frontend/styles.css, "
    "so large parts of the page render unstyled. Specific mismatches and "
    "fixes (edit index.html to the class names the stylesheet actually "
    "defines): (1) the stylesheet lays the page out via a `.dashboard` "
    "wrapper (max-width 1080px, centered, flex column) -- index.html has "
    "no element with class=\"dashboard\"; wrap header/main in "
    "<div class=\"dashboard\">. (2) The chart panel is styled via "
    "`.panel`; index.html uses class=\"chart-panel\" -- change it to "
    "class=\"panel\"."
)

#: Notes that name ONLY another file. These are not this piece's notes.
NOTES_OTHER_ONLY = (
    "The reviewer rejected frontend/styles.css: the `.panel` rule carries "
    "no border and the error colour is missing."
)

#: Notes that name no file at all: they are about this one in general.
NOTES_NO_FILE = (
    "The chart does not draw the min and max labels, and the axes have no "
    "gridlines."
)

#: The QC's real words about packaging/build.py.
NOTES_BUILD = (
    "packaging/build.py is nearly complete (stdlib-only, pre-zip "
    "verification, named missing files, inline README/requirements with "
    "real run steps, dist/stock-dashboard.zip), but the manifest step is "
    "defective: in build_archive() the return line contains a dead "
    "`if False` conditional and leftover edit comment, and the returned "
    "manifest lists only the 5 REQUIRED_SOURCES -- the generated "
    "requirements.txt and README.md, which are actually written into the "
    "archive, are omitted."
)

REJECTED_INDEX = "67e11949b1498331b6a5fbb9a06898b1d23f7636549ee301a0b3128fbca29d50"
REJECTED_BUILD = "ae947be0bcea5a6866a03b779289c775e2e06d64e9fdc7de842641cca33278e6"
MOVED_BUILD = "445c529021365ccc47540fb6289208a0047c55cedf10f8250fd601ac4c9c05de"


class _Piece:
    """A row that also answers getattr -- the shape the readers use."""

    def __init__(self, data):
        self._d = dict(data)

    def __getattr__(self, name):
        return self._d.get(name)

    def get(self, name, default=""):
        return self._d.get(name, default)


class _Store:
    def __init__(self, rows):
        self._rows = [dict(r) for r in rows]

    def all_subtasks(self, parent_id=""):
        return [_Piece(r) for r in self._rows
                if str(r.get("parent_id")) == str(parent_id)]


def _failed_piece(name, *, notes, rejected, current,
                  verdict="fail", exhausted=False):
    """One failed piece that owns ``name``, judged on ``rejected`` bytes."""
    path = "jobs/%s/%s" % (TASK, name)
    return {
        "id": "piece-%s" % name.replace("/", "-"),
        "parent_id": TASK,
        "state": "failed",
        "assigned_to": "Programmer",
        "deliverable_path": path,
        "spec": {"output_path": path, "qc_feedback": None,
                 "revision_of": None},
        "last_verdict": verdict,
        "last_notes": notes,
        "qc_file_hash": rejected,
        "revision_count": 1,
        "notes": ([{"kind": "revision_exhausted"}] if exhausted else []),
    }, (lambda _rel, value=current: value)


def _owes(row, reader, name):
    return file_owes_work(_Store([row]), TASK, name, company_id="",
                          hash_reader=reader)


def test_the_notes_that_name_the_file_by_its_bare_name_are_about_it():
    assert notes_are_about_this_file(NOTES_INDEX, "frontend/index.html") is True, (
        "the QC's notes name index.html six times and the reader said they "
        "are about another file: the planner then dropped the rework the "
        "reviewer asked for")


def test_the_notes_that_name_only_another_file_are_still_not_ours():
    assert notes_are_about_this_file(
        NOTES_OTHER_ONLY, "frontend/index.html") is False, (
        "notes about frontend/styles.css are not notes about "
        "frontend/index.html, and a piece owns ONE file")


def test_the_notes_that_name_no_file_are_about_this_one():
    assert notes_are_about_this_file(NOTES_NO_FILE, "frontend/index.html") is True, (
        "notes that name no file at all are about this piece in general")


def test_the_sibling_piece_still_gets_its_own_notes():
    assert notes_are_about_this_file(NOTES_INDEX, "frontend/styles.css") is True, (
        "the same notes ARE about frontend/styles.css for the piece that "
        "owns it: one reader, and it names the file either way")


def test_the_bytes_that_are_still_the_rejected_ones_are_still_owed():
    row, reader = _failed_piece("packaging/build.py", notes=NOTES_BUILD,
                                rejected=REJECTED_BUILD,
                                current=REJECTED_BUILD)
    assert _owes(row, reader, "packaging/build.py") is True, (
        "the rejection is live: the file on disk is the version the "
        "reviewer rejected")


def test_a_rejection_of_bytes_that_are_gone_owes_no_work():
    row, reader = _failed_piece("packaging/build.py", notes=NOTES_BUILD,
                                rejected=REJECTED_BUILD, current=MOVED_BUILD)
    assert _owes(row, reader, "packaging/build.py") is False, (
        "v2.2.337, kept: the file has been rewritten since the reviewer "
        "ruled on it, so the rejection is history. This release tried to "
        "reverse that default and the suite refused it -- the rule is "
        "deliberate and has its own live proof")


def test_notes_about_another_file_owe_nothing_here():
    row, reader = _failed_piece("packaging/build.py", notes=NOTES_OTHER_ONLY,
                                rejected=REJECTED_BUILD, current=REJECTED_BUILD)
    assert _owes(row, reader, "packaging/build.py") is False, (
        "a verdict about frontend/styles.css is not a rejection of "
        "packaging/build.py")
