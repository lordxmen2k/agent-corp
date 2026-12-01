"""WHAT A WORKER IS TOLD TO FIX, AND WHETHER IT IS ANYTHING.

v2.2.316. This module is the ONE reader of "do these notes name a defect
that the worker can repair?".

WHY IT LIVES HERE
-----------------

v2.2.312 put the reader in ``tools`` and applied it where a QC verdict
is RECORDED. That was right, and it was not enough: the notes a worker
is finally handed are not the notes the reviewer wrote. They are the
kernel's own sentence ABOUT the file, with the reviewer's notes under
it::

    the reviewer rejected this file and the file on disk is still the
    version that was rejected

    The reviewer's notes on the last version:
    placeholder - not a real review

and the reviewer's verdict had already been refused -- on a build that
still had the old rule, or through a path that does not go through the
verdict handler. The hollow verdict came BACK, wrapped, and the worker
was told "Redo <file>. The reviewer rejected the last version of this
file and the notes below say why. Address EVERY point in the QC
feedback."

There were no points. The worker rewrote the file, the kernel saw the
same bytes (the content hash did not move), refused the hand-off, and
after three refusals the piece failed. The job walked in a circle
against a verdict nobody had ever made.

Live proof -- the customer's LumiGreet job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), on the deployed v2.2.315
build, 2026-11-22. Seven pieces failed with NO notes of their own, and
three of them were told to redo a file against feedback that named no
defect at all::

    placeholder - not a real review
    Not a deliverable review -- placeholder pending file write.
    Not yet written -- I have not received the brief for job 44c4247c-...

THE RULE
--------

A note that names the REVIEWER's own trouble names nothing about the
file, and a worker cannot fix any of it. So:

* ``fail_names_no_defect(notes)`` -- True when the notes name NOTHING
  the worker can act on. The mirror of the v2.2.280 pass rule.
* ``actionable_notes(notes)`` -- the notes a worker can act on, or ""
  when there are none. "" is the honest answer, and it is what makes
  the revision brief say what is true: the file is OWED and there is no
  verdict on it that names a defect.
"""

from __future__ import annotations

#: A FAIL whose notes are only these says nothing about the file.
FAIL_NOTES_THAT_NAME_NO_DEFECT = frozenset({
    "", "-", "--", "...", "n/a", "na", "n.a.", "none", "nil", "null",
    "nothing", "placeholder", "todo", "tbd", "fixme", "xxx", "ok", "okay",
    "k", "fine", "good", "yes", "y", "no", "n", "fail", "failed", "reject",
    "rejected", "not ready", "no notes", "no comment", "no comments",
    "nothing to add", "see above", "as above", "same as above", "done",
    "changes requested", "needs work", "not good", "not good enough",
    "no good", "nope", "incorrect", "wrong", "not sure", "unsure",
    "cannot judge", "could not judge", "unable to judge",
})

#: A note that names the REVIEWER'S OWN trouble, not the deliverable's.
#:
#: These are the sentences a reviewer writes when it cannot review: its
#: context was compacted, the brief never reached it, the file never
#: arrived. A worker cannot fix any of them -- the worker did nothing
#: wrong -- and a verdict built on one sends the job round for ever.
#:
#: The reviewer's OWN verdict about a real defect may well contain the
#: word "placeholder" -- "contains banned phrase: 'placeholder'" -- so
#: the marker list never contains a bare word that can also be a real
#: finding.
NOTES_THAT_NAME_THE_REVIEWERS_OWN_TROUBLE = (
    "not a real review",
    # v2.2.316. The same sentence with a different noun. A reviewer that
    # says it is not a DELIVERABLE review has not reviewed the
    # deliverable either.
    "not a deliverable review",
    "my working context was compacted",
    "my context was compacted",
    "context was compacted",
    "i no longer hold",
    "i do not hold",
    "i don't hold",
    "i no longer have",
    "i have not received",
    "i have not been given",
    "i was not given",
    "i have not been sent",
    "not received the brief",
    "no brief",
    "nothing to review",
    "there is nothing to review",
    "no deliverable_content",
    "no deliverable content",
    "i cannot review",
    "i can't review",
    "unable to review",
    "cannot review",
    "re-requesting them",
    # v2.2.336. Three more, and every one of them is a sentence the
    # REVIEWER used on the customer's LumiGreet job (44c4247c) on the
    # deployed v2.2.335 build, 2026-11-23:
    #
    #   "No deliverable received to review yet - worker piece
    #    (backend/src/domain.ts) is still being written; nothing to
    #    evaluate."
    #
    #   "NOT A FINAL VERDICT - informational only, ignore until the file
    #    is confirmed on disk."
    #
    # The first is a reviewer that had nothing to evaluate. The second is
    # a reviewer that could not confirm the file. Both are reports about
    # the REVIEW, not about the deliverable -- and the second says so in
    # as many words.
    "not a final verdict",
    "nothing to evaluate",
    "no deliverable received",
    # v2.2.339. Three more, and every one of them is a word the PROVIDER
    # used on the customer's LumiGreet job (44c4247c) on the deployed
    # v2.2.338 build, 2026-11-23. The note was this:
    #
    #   "Context for job 44c4247c-... was compacted away and I cannot see
    #   the brief or the referenced images (URLs only). Requesting the
    #   brief details (service name, image tag, ports, env/secrets,
    #   datastores, proxy/TLS) from OWNER before writing
    #   infra/compose.production.yaml, to avoid shipping a placeholder
    #   compose file."
    #
    # It says NOTHING about what is wrong with the file. It says the
    # WRITER lost its context and is asking for the brief -- and the
    # kernel recorded it as a reviewer's rejection, so the job waited for
    # a rework that nobody had asked for, on a file that was whole on
    # disk (16,157 bytes) and had been through NINETY-TWO pieces.
    #
    # The existing markers missed it because they are the sentences the
    # provider used BEFORE ("my working context was compacted", "I have
    # not received the brief"). A rule that only knows the wordings it
    # was written with is a rule that misses the next wording -- so these
    # are the STEMS, and they are the wordings the provider actually
    # used.
    "compacted away",
    "cannot see the brief",
    "requesting the brief",
)

#: A note that says the REVIEWER COULD NOT SEE THE DELIVERABLE.
#:
#: v2.2.328. The reviewer has no read_file (v2.2.15) -- the kernel hands
#: it the bytes to judge. When the kernel handed it NOTHING, the
#: reviewer said so, and the sentence was RECORDED as a verdict:
#:
#:   "in this QC session I cannot open the file (no read access in this
#:    lane), so I will not certify content I have not seen"
#:
#: That is not a finding about the deliverable. It is a report that the
#: REVIEW did not happen, and a worker cannot fix the reviewer's lane.
#: The job spent eighteen hours re-planning the same file against it.
#:
#: The markers are the reviewer's own words about its own SIGHT of the
#: deliverable. A finding about the deliverable ("the picker cannot see
#: the file") does not match one of them.
#:
#: v2.2.330. Three more, and every one of them is a phrase a reviewer
#: used on the customer's LumiGreet job (44c4247c) on the deployed
#: v2.2.329 build, 2026-11-22, when the request carried no file:
#:
#:   "FAIL -- there is no file to certify, and the summary describes a
#:    different product than this repo."
#:
#:   "(1) NO FILE IN THE REQUEST. The handover carries a design summary
#:    and says the file content 'follows in the next message'; it did not
#:    arrive. The full text of the file at jobs/... must be pasted inline
#:    in the review request, in full, unelided. A summary cannot be
#:    certified."
#:
#:   "Blocked on file persistence, not on content. ... this worker's
#:    toolset exposes only send_message/update_task/qc_verdict - no
#:    write_file - so the file is not on disk."
#:
#: The first two are the v2.2.328 blindness in a new wording: the
#: reviewer was shown NOTHING and said so. The third is the reviewer
#: confusing its own lane for the worker's -- it is complaining that it
#: cannot WRITE, when it was asked to JUDGE.
NOTES_THAT_NAME_THE_REVIEWERS_OWN_BLINDNESS = (
    "no read access",
    "will not certify",
    "cannot certify",
    "could not certify",
    "not certify content",
    "cannot see the file",
    "could not see the file",
    "cannot see the deliverable",
    "could not see the deliverable",
    "have not seen the file",
    "have not seen the deliverable",
    # v2.2.330. The request carried no file and the reviewer said so.
    "no file to certify",
    "no file in the request",
    "did not arrive",
    "no write_file",
    "no longer hold",
    # v2.2.369. The reviewer was shown NOTHING and said so, in a new
    # wording. The live job (48f3ba8f) produced this sentence on the
    # deployed v2.2.368 build:
    #
    #   "FAIL: the required deliverable could not be judged because its
    #    content was not in my request body. ... I received only partial
    #    recon reads of the sibling files and broadcasts -- no text or
    #    manifest for packaging/build.py. FIX: paste the full contents of
    #    .../packaging/build.py so QC can check it against the
    #    requirements"
    #
    # The kernel ACCEPTED that verdict, failed the piece, and told the
    # WORKER to paste 18 KB of its own file into a message -- a job the
    # worker cannot do, because the REVIEWER is the one that cannot read
    # the disk. The file was on disk, and it was correct.
    #
    # So the wording joins the others: the review did not happen, and the
    # reviewer is asked again WITH the file attached.
    "not in my request",
    "no text or manifest",
)

#: The words that mean the note SAYS WHAT IS WRONG with the file.
#:
#: Used only to keep a real finding from being refused: "the lockfile is
#: hand-written and not installable" names a defect even though it opens
#: with the word "FAIL".
WORDS_THAT_NAME_A_DEFECT = (
    "contains", "missing", "must ", "should ", "banned", "expected",
    "actual", "wrong", "error", "invalid", "broken", "typo",
    "inconsistent", "violat", "exceed", "installable", "cannot",
    "can't", "unable", "does not", "doesn't", "is not", "isn't",
    "are not", "aren't", "there is no", "there are no", "add ",
    "remove ", "replace ", "rename ", "rewrite", "regenerate",
    "fix ", "correct ", "hand-written", "requirement", "file",
)


def fail_names_no_defect(notes: str) -> bool:
    """True when a FAIL names NOTHING that is wrong with the deliverable.

    v2.2.312. ONE reader, so the tool path and the message path agree.

    The question is NOT "are the notes long enough". It is "do the notes
    name something the WORKER can act on". A note that names the
    reviewer's own trouble names nothing about the file, and the mirror
    of the v2.2.280 pass rule applies to it: a verdict with nothing in
    it cannot tell a finished piece from a rubber stamp.

    v2.2.316: the reader is applied to the notes the WORKER is handed,
    which are the kernel's own sentence about the file with the
    reviewer's notes under it. The markers are looked for ANYWHERE in
    the text, so a hollow verdict cannot come back wrapped and be
    mistaken for feedback.
    """
    text = str(notes or "").strip()
    if not text:
        return True
    low = text.lower()
    # (1) The note is about the REVIEWER, not about the file.
    for marker in NOTES_THAT_NAME_THE_REVIEWERS_OWN_TROUBLE:
        if marker in low:
            return True
    # (1a) v2.2.328. The reviewer was shown NOTHING and said so. That is
    # a report that the review did not happen, not a finding about the
    # deliverable -- so it is refused, and the reviewer is asked again
    # with the file attached.
    for marker in NOTES_THAT_NAME_THE_REVIEWERS_OWN_BLINDNESS:
        if marker in low:
            return True
    # (2) The note is a bare word with nothing in it.
    flat = " ".join(low.split())
    if flat in FAIL_NOTES_THAT_NAME_NO_DEFECT:
        return True
    # (3) The note OPENS with a word that means nothing was checked, and
    #     never says what is wrong with the file. A note that opens with
    #     "FAIL" and then names the defect is a real finding.
    first = flat.split(" ", 1)[0].strip(".,:;!-")
    if first in ("placeholder", "todo", "tbd", "fixme", "none", "nil",
                 "sorry", "hmm", "hm", "idk"):
        for word in WORDS_THAT_NAME_A_DEFECT:
            if word in low:
                return False
        return True
    return False


#: A verdict that says THE FILE DOES NOT START.
#:
#: v2.2.380. The reviewer reads bytes; the kernel RUNS them. So a
#: verdict that says the file cannot be imported is a claim about
#: something the reviewer cannot know -- and the kernel's own gate
#: knows it.
#:
#: Live proof -- the operator's own Northwind Labs job (``48f3ba8f``),
#: round 3, 2026-12-01. The Engineer repaired the file that raised on
#: import and handed it over. The reviewer said:
#:
#:   server/main.py does not start: the route /api/quotes/{symbols}
#:   declares 'symbols' as a plain string, but FastAPI 0.115 resolves
#:   that name to a path parameter and rejects it ...
#:
#: And the kernel's gate, run on the VERY BYTES the reviewer judged,
#: said the file imports cleanly:
#:
#:   IMPORTED OK
#:   routes: ['/', '/api/quote/{symbol}', '/api/quotes/{symbols}', ...]
#:
#: The repair was RIGHT. The verdict was refused, the piece failed
#: anyway, the change was rolled back -- and the customer kept the
#: version that does not start.
NOTES_THAT_SAY_THE_FILE_DOES_NOT_START = (
    "does not start",
    "doesn't start",
    "does not startup",
    "cannot start",
    "can't start",
    "will not start",
    "won't start",
    "fails to start",
    "failed to start",
    "does not import",
    "doesn't import",
    "cannot import",
    "can't import",
    "will not import",
    "cannot be imported",
    "can't be imported",
    "fails to import",
    "failed to import",
    "raises on import",
    "raises at import",
    "does not run",
    "doesn't run",
    "cannot be run",
    "cannot run",
    "assertionerror: cannot use",
)


def the_verdict_says_the_file_does_not_start(notes: str) -> bool:
    """True when the verdict says the deliverable does not START.

    v2.2.380. ONE reader of that question, so the kernel and the
    reviewer cannot disagree about what the verdict is about.

    It is deliberately about the FILE'S OWN ability to run. A note that
    says "the response body has no price" is a finding about the
    content and is not one of these.
    """
    low = str(notes or "").strip().lower()
    if not low:
        return False
    return any(marker in low for marker in NOTES_THAT_SAY_THE_FILE_DOES_NOT_START)


def actionable_notes(notes: str) -> str:
    """The notes a worker can act on, or "" when there are none.

    v2.2.316. "" is not a gap and it is not a failure: it is the honest
    answer, and it is what makes the revision brief say what is true
    ("this file is OWED and there is no reviewer's verdict on it that
    names a defect") instead of inventing a rejection the worker cannot
    act on.
    """
    text = str(notes or "").strip()
    if not text:
        return ""
    if fail_names_no_defect(text):
        return ""
    return text


def pass_says_the_review_did_not_happen(notes: str) -> bool:
    """True when a PASS says the review did NOT happen. (v2.2.336)

    v2.2.280 asked a pass to carry a REASON. v2.2.312 asked a fail to name
    a DEFECT. Neither asked the other question: **did a review happen at
    all?**

    A pass whose notes say "NOT A FINAL VERDICT" or "nothing to evaluate"
    is not a pass. It is a report that the reviewer did not look at the
    file -- and the file is marked certified anyway.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.335 build, 2026-11-23. Two of the THIRTY declared files
    were PASSED on such a verdict:

        backend/src/domain.ts   "No deliverable received to review yet --
                                 worker piece (backend/src/domain.ts) is
                                 still being written; nothing to evaluate."
        package.json            "NOT A FINAL VERDICT - informational only,
                                 ignore until the file is confirmed on
                                 disk."

    The first file had been through FIFTY-SIX pieces. It ended with a
    verdict that says nothing was evaluated, and the job called it done.

    ONE reader, and the markers are the ones the FAIL path already uses: a
    sentence that names the reviewer's own trouble names nothing about the
    deliverable, whichever verdict it is attached to.

    Two markers are NOT read on a PASS, because a pass note can carry
    them in a harmless way: "no brief" ("no brief change was required")
    and "did not arrive".
    """
    text = str(notes or "").strip()
    if not text:
        return True
    low = text.lower()
    for marker in NOTES_THAT_NAME_THE_REVIEWERS_OWN_TROUBLE:
        if marker == "no brief":
            continue
        if marker in low:
            return True
    for marker in NOTES_THAT_NAME_THE_REVIEWERS_OWN_BLINDNESS:
        if marker == "did not arrive":
            continue
        if marker in low:
            return True
    return False
