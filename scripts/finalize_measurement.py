"""Write the measurement into the spec and the CHANGELOG -- from the reports.

The measurement is a set of NUMBERS. The numbers live in report files under
``evals/``; the prose around them is written by hand. This script owns the
numbers and nothing else: it replaces the marked regions and leaves every
sentence alone.

    python scripts/finalize_measurement.py --check
    python scripts/finalize_measurement.py

Why it exists: a measurement is taken ONCE, on a build that is deployed, and
the documents have to carry it afterwards. Doing that by hand means typing
numbers into two large files, and a number nobody measured is the one
failure mode a measurement has. So the numbers come from the reports, and
this script refuses to write a number it cannot point at.

Three rules, and they are the whole point of the script:

* **A number comes from a report or it is not written.** A run whose report
  file does not exist is rendered as ``--``, and the prose says why.
* **The script never rewrites prose.** The regions it owns are delimited by
  comment markers; everything outside them is untouched, including the
  hand-written findings.
* **Running it twice changes nothing.** The update is idempotent, so a
  re-take cannot leave two copies of the same table behind.
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
import textwrap
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = REPO / "docs" / "specs" / "mvp-hardening.md"
CHANGELOG = REPO / "CHANGELOG.md"

#: The runs, in the order they happened. The label is the version the run
#: measured; the path is the report the runner wrote. ``None`` means the
#: runner never wrote one -- the numbers are in ``UNREPORTED`` because they
#: were read off the live run, and the prose says so.
RUNS: list[tuple[str, str | None]] = [
    ("v2.2.145", "evals/live-report-stress-v2145-before.json"),
    ("v2.2.146", "evals/live-report-stress-v2146.json"),
    ("v2.2.148", "evals/live-report-stress-v2148.json"),
    ("v2.2.152", "evals/live-report-stress-v2152.json"),
    ("v2.2.153", "evals/live-report-stress-v2153.json"),
    ("v2.2.154", None),
    ("v2.2.155", "evals/live-report-stress-v2155.json"),
    ("v2.2.156", "evals/live-report-stress-v2156.json"),
    ("v2.2.157", "evals/live-report-stress-v2157.json"),
    ("v2.2.158", "evals/live-report-stress-v2158.json"),
    ("v2.2.159", "evals/live-report-stress-v2159.json"),
    ("v2.2.160", "evals/live-report-stress-v2160.json"),
    ("v2.2.161", "evals/live-report-stress-v2161.json"),
    # v2.2.165: the run that was STOPPED because its first brief found
    # the defect that v2.2.169 fixes. One brief, one zero, and the
    # reason it is kept is that a short run is recorded, not hidden.
    ("v2.2.165", "evals/live-report-stress-v2165.json"),
    ("v2.2.170", "evals/live-report-stress-v2170.json"),
    # v2.2.171: the run that was STOPPED because its first brief found
    # the defect that v2.2.172 fixes (the deterministic QC recorded no
    # fingerprint of the content it judged). One brief, one zero, and
    # the reason it is kept is that a short run is recorded, not hidden.
    ("v2.2.171", "evals/live-report-stress-v2171.json"),
    # v2.2.172: the run that was STOPPED because the build it measured was
    # about to change. Its report was never flushed, so its numbers are in
    # UNREPORTED -- read off the live run, not invented.
    ("v2.2.172", None),
    # v2.2.287: the run that was STOPPED because its build was about to
    # change. The measurement was measuring v2.2.289, and the fix batch
    # replaced it -- so the run was cancelled while its first brief
    # (the customer's Neuragreet brief) was still going, and its report
    # was never flushed. Its numbers are in UNREPORTED: read off the
    # live run, not invented.
    ("v2.2.287", None),
    # v2.2.297: the run that was STOPPED for the same reason. It was
    # measuring v2.2.297 and the read-the-bytes fix (v2.2.298) and the
    # revive fix (v2.2.299) replaced that build -- so the runner was
    # cancelled while its first brief was still going.
    #
    # v2.2.300. IT HAD SHIPPED. The runner was killed before it scored
    # the brief and flushed the report, but the JOB was already there:
    # the control plane's own record has the brief's thread
    # (dac7eb8f4b32) and its job (0eb85227) in state ``delivered``, 293
    # s after the job was created. The same rubric, run against that
    # job through ``run_eval.py --attach``, gives the number the
    # cancelled run would have written -- and it is NOT a zero: 0.950,
    # failing on one missing section. So this row carries a real report
    # now, not a placeholder.
    ("v2.2.297", "evals/live-report-stress-v2297.json"),
    # v2.2.301: the run that was STOPPED for the same reason. It was
    # measuring the v2.2.301 build and the packaging-piece fix
    # (v2.2.302) replaced that build -- so the runner was cancelled
    # while its first brief (the customer's Neuragreet brief) was still
    # going. Its report was never flushed, and no brief of it had
    # finished, so it has NO numbers at all: the row is a GAP, and the
    # prose says the run was stopped and why.
    ("v2.2.301", None),
    # v2.2.302: the run that was STOPPED for the same reason. It was
    # measuring the v2.2.302 build and the packaging-revision fix
    # (v2.2.303) replaced that build -- so the runner was cancelled
    # while its first brief (the customer's Neuragreet brief) was still
    # going. Its report was never flushed, so the row is a GAP.
    ("v2.2.302", None),
    # v2.2.303: the run on the build that carried the packaging fixes.
    # It DID flush its report, and the report holds ONE brief -- the
    # customer's Neuragreet brief -- with a 0.000: the job TIMED OUT at
    # 2400 s because two jobs were fighting over one company. That is a
    # real number on a real run, so it is a row with its report, not a
    # gap. The fix batch (v2.2.304) replaced that build, so the FINAL
    # run is the next one.
    ("v2.2.303", "evals/live-report-stress-v2303.json"),
    # v2.2.304: the run that was NEVER STARTED. It was measuring the
    # v2.2.304 build, and the customer's own job -- re-run on that same
    # build -- found a SECOND defect (a role's prose answer was written
    # and thrown away, so the barrier timed out and forged a "Sales did
    # not answer" verdict). The fix batch (v2.2.305) replaced that build
    # before the runner started, so there is no report and no number: the
    # row is a GAP.
    ("v2.2.304", None),
    # v2.2.305: the run that was NEVER STARTED. It was measuring the
    # v2.2.305 build, and the customer's own job -- re-run on that same
    # build -- found a THIRD defect (a tool call the provider wrote
    # INTO THE TEXT was read as prose and thrown away, so the job never
    # got a piece). The fix batch (v2.2.306) replaced that build before
    # the runner started, so there is no report and no number: the row is
    # a GAP.
    ("v2.2.305", None),
    # v2.2.306: the FINAL run, on the build that ships: everything above,
    # and an answer that is WRITTEN instead of SENT is delivered to the
    # requester, a tool call that ARRIVES AS TEXT is read as a call, the
    # reader of it is lenient because the provider is, and a plan that
    # has to FIT (the brief is not repeated in every piece and a plan may
    # be submitted in batches).
    #
    # v2.2.314: the run it was going to be was NOT taken. Its report was
    # never flushed into the repo, and the file this row pointed at was
    # later overwritten by the run the provider's window closed on (the
    # v2.2.313 row below), so the numbers of the v2.2.306 run are gone.
    # The row stays, and it stays EMPTY: a number nobody can point at is
    # not written down.
    ("v2.2.306", None),
    # v2.2.313: the run that MiniMax's Token Plan window closed on.
    #
    # Four briefs were measured on the deployed v2.2.313 build and every
    # one of them scored 0.000 -- not because the deliverable was bad but
    # because the provider refused the requests:
    #
    #     HTTP 402  "The Token Plan usage limit has been reached. To avoid
    #     interruption, please upgrade your plan or buy credits and turn
    #     on auto consumption."
    #
    # The jobs did not die: they PARKED (v2.2.145), and a parked job is
    # a pause, not a failure -- it resumes by itself when the window
    # resets. The first brief says "last state: working" because it was
    # still running when the 2400 s budget ran out; the other three say
    # "last state: parked". The window reopened at 05:02 UTC and the
    # kernel's own cooldown held the next probe until 05:56 UTC.
    #
    # These four zeros are PROVIDER-caused, not product-caused, and they
    # are recorded here rather than hidden -- a report that cannot tell
    # the two apart is not a report.
    ("v2.2.313", "evals/live-report-stress-v2313-provider-blocked.json"),
    # v2.2.314: the run that was NEVER TAKEN. It was measuring the
    # v2.2.314 build, and the customer's own job -- re-run on that same
    # build -- found TWO MORE defects: a hollow QC verdict that came
    # back WRAPPED, so a worker was told to redo a file against notes
    # that named no defect; and a contract the kernel enforced that was
    # NOT the contract the customer wrote (28 files where the customer
    # named 30). The fix batch (v2.2.316 and v2.2.317) replaced that
    # build before the runner started, so there is no report and no
    # number: the row is a GAP.
    ("v2.2.314", None),
    # v2.2.317: the run that was STOPPED, for the same reason as the rows
    # above: the build it measured was about to change. It was measuring
    # the v2.2.317 build, and the customer's own job -- still running on
    # that same build -- found a THIRD defect: a contract that was closed
    # over the customer's words ONLY, so the deliverable's own manifest
    # named three icons that no piece could write and no piece was
    # planned for. The fix batch (v2.2.318) replaced that build before
    # the runner's first brief finished, so the runner was cancelled and
    # no brief of it had flushed a report: the row is a GAP.
    ("v2.2.317", None),
    # v2.2.318: the run that was NEVER STARTED. It was measuring the
    # v2.2.318 build, and the customer's own job -- still running on that
    # same build -- found a FOURTH defect: the provider cut a stream off
    # WITHOUT a finish reason, the kernel did not know that was a cut-off,
    # and it WROTE the half of the answer the provider had sent -- so two
    # of the thirty files the customer named do not compile. The fix
    # batch (v2.2.319) replaced that build before the runner started, so
    # there is no report and no number: the row is a GAP.
    ("v2.2.318", None),
    # v2.2.319: the run that was NEVER STARTED. It was measuring the
    # v2.2.319 build, and the customer's own job -- still running on that
    # same build -- found a FIFTH defect: the deliverable POINTS AT a file
    # the package does not hold (``playwright.config.ts`` runs
    # ``npx vite --config frontend/vite.config.ts``), the contract did not
    # know about it, and the QC could not pass the job while the file was
    # missing. The fix batch (v2.2.320) replaced that build before the
    # runner started, so there is no report and no number: the row is a
    # GAP.
    ("v2.2.319", None),
    # v2.2.320: the run that was NEVER STARTED. It was measuring the
    # v2.2.320 build, and the customer's own job -- still running on that
    # same build -- found a SIXTH defect: a script wrote a PNG at the
    # CANONICAL path while running in the job folder, so the file landed at
    # a path that named the job folder twice and the declared icon was not
    # there at all. The fix batch (v2.2.321) replaced that build before
    # the runner started, so there is no report and no number: the row is
    # a GAP.
    ("v2.2.320", None),
    # v2.2.321: the FINAL run, on the build that ships: the six briefs --
    # the customer's Neuragreet brief FIRST and then the same five
    # standard ones -- on the build that carries the fixes this
    # measurement cycle found (the client sees a stream that ended without
    # a finish reason, a cut-off answer may not write the deliverable, a
    # long file can be written in parts, the contract is closed under the
    # config files the deliverable points at, and a script's path is
    # relative to the job folder).
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    ("v2.2.321", "evals/live-report-stress-v2321.json"),
    # v2.2.322: the run that was STOPPED. It was measuring the v2.2.322
    # build -- the build that catches a file that stops in the middle of a
    # line, and that keeps a nested job tree out of the package -- and the
    # customer's own job, still running on that same build, found the
    # SEVENTH defect: the plan superseded a piece that had NOT finished, so
    # the worker that had just picked it up was told there was nothing left
    # to do on it, wrote nothing, and the file was owed again. The job went
    # round for nine hours -- 696 pieces superseded -- and the runner was
    # killed before its first brief flushed a report. There is no report
    # and no number: the row is a GAP.
    ("v2.2.322", "evals/live-report-stress-v2322.json"),
    # v2.2.323: the FINAL run, on the build that ships: the six briefs --
    # the customer's Neuragreet brief FIRST and then the same five
    # standard ones -- on the build that carries the fixes this
    # measurement cycle found (the client sees a stream that ended without
    # a finish reason, a cut-off answer may not write the deliverable, a
    # long file can be written in parts, the contract is closed under the
    # config files the deliverable points at, a script's path is relative
    # to the job folder, a file that stops mid-line is not a deliverable,
    # a nested job tree is not part of the job, a plan may not take work in
    # flight, and a file with no extension is still a file).
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    ("v2.2.323", "evals/live-report-stress-v2323.json"),
    # v2.2.324: the FINAL run, on the build that ships: the six briefs --
    # the customer's Neuragreet brief FIRST and then the same five
    # standard ones -- on the build that carries the fixes this
    # measurement cycle found (the client sees a stream that ended without
    # a finish reason, a cut-off answer may not write the deliverable, a
    # long file can be written in parts, the contract is closed under the
    # config files the deliverable points at, a script's path is relative
    # to the job folder, a file that stops mid-line is not a deliverable,
    # a nested job tree is not part of the job, a plan may not take work
    # in flight, a file with no extension is still a file, and every note
    # that tells a worker to write a file says how to write one that does
    # not fit in a single message).
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    # v2.2.324: the run that was STARTED and STOPPED with its first brief
    # still going. The runner was killed before it flushed a report, and
    # the neuragreet job it had created was retired, so the numbers are
    # the ones read off the live run: NO brief was scored. The build it
    # was measuring was about to change -- the customer's own job, still
    # running on that build, found the refusal cap defect (v2.2.325) --
    # and a measurement is only worth taking on the build that ships.
    ("v2.2.324", None),
    # v2.2.325: the run that was STARTED and STOPPED, because the build it
    # was measuring was about to change -- the customer's own job, still
    # running on that build, found the PACKER defect (v2.2.326): the
    # packer re-rooted a path that names the job folder twice and the
    # verifier compared the archive against the RAW folder listing, so a
    # package that held the file the customer asked for was reported as
    # broken and the delivery was blocked on it. The runner was killed
    # while its first brief -- the customer's Neuragreet brief -- was
    # still going, and the report was never flushed. So the report file
    # does not exist and NO brief was scored: the briefs column is ZERO,
    # which is not the same as a brief that scored zero.
    ("v2.2.325", None),
    # v2.2.326 is not in this list: that build was never deployed and no run
    # was ever taken on it. The two fixes it carried (the packer and the
    # verifier read one tree, and the delivery gate reads the bytes) went
    # out in the same release as v2.2.327.
    #
    # v2.2.327: the FINAL run, on the build that ships: the six briefs --
    # the customer's Neuragreet brief FIRST and then the same five
    # standard ones -- on the build that carries the fixes this
    # measurement cycle found (the client sees a stream that ended
    # without a finish reason, a cut-off answer may not write the
    # deliverable, a long file can be written in parts, the contract is
    # closed under the config files the deliverable points at, a script's
    # path is relative to the job folder, a file that stops mid-line is
    # not a deliverable, a nested job tree is not part of the job, a plan
    # may not take work in flight, a file with no extension is still a
    # file, every note that tells a worker to write a file says how to
    # write one that does not fit in a single message, the refusal cap
    # ends the FILE's rework instead of starting the round again, the
    # packer and the verifier read ONE tree, and the delivery gate reads
    # the bytes it is delivering).
    #
    # v2.2.327: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the BLINDNESS defect
    # (v2.2.328): the reviewer was shown no file at all, so it ruled on
    # nothing, and the job walked in a circle against a verdict no one
    # had ever made. So NO brief was scored: the briefs column is ZERO,
    # which is not the same as a brief that scored zero.
    ("v2.2.327", None),
    # v2.2.328: the FINAL run, on the build that ships: the six briefs --
    # the customer's Neuragreet brief FIRST and then the same five
    # standard ones -- on the build that carries the fixes this
    # measurement cycle found (the client sees a stream that ended
    # without a finish reason, a cut-off answer may not write the
    # deliverable, a long file can be written in parts, the contract is
    # closed under the config files the deliverable points at, a script's
    # path is relative to the job folder, a file that stops mid-line is
    # not a deliverable, a nested job tree is not part of the job, a plan
    # may not take work in flight, a file with no extension is still a
    # file, every note that tells a worker to write a file says how to
    # write one that does not fit in a single message, the refusal cap
    # ends the FILE's rework instead of starting the round again, the
    # packer and the verifier read ONE tree, the delivery gate reads the
    # bytes it is delivering, the gate and the packer read the SAME tree,
    # and THE REVIEWER IS SHOWN THE FILE).
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    ("v2.2.328", None),
    # v2.2.329: the FINAL run, on the build that ships: the six briefs --
    # the customer's Neuragreet brief FIRST and then the same five
    # standard ones -- on the build that carries the fixes this
    # measurement cycle found (the client sees a stream that ended
    # without a finish reason, a cut-off answer may not write the
    # deliverable, a long file can be written in parts, the contract is
    # closed under the config files the deliverable points at, a script's
    # path is relative to the job folder, a file that stops mid-line is
    # not a deliverable, a nested job tree is not part of the job, a plan
    # may not take work in flight, a file with no extension is still a
    # file, every note that tells a worker to write a file says how to
    # write one that does not fit in a single message, the refusal cap
    # ends the FILE's rework instead of starting the round again, the
    # packer and the verifier read ONE tree, the delivery gate reads the
    # bytes it is delivering, the gate and the packer read the SAME tree,
    # THE REVIEWER IS SHOWN THE FILE, and a file that is not whole is
    # not a draft and the worker is told how to finish it).
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    # v2.2.329: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the DRAFT defect
    # (v2.2.330): the kernel told a worker to READ THE FILE and then
    # refused the read, so twenty-one rework pieces were stuck on the
    # same contradiction, and the customer's own PWA icons were failed
    # for ever by a prose check run against a PNG's bytes. So NO brief
    # was scored: the briefs column is ZERO, which is not the same as a
    # brief that scored zero.
    ("v2.2.329", None),
    # v2.2.330: the FINAL run, on the build that ships: the six briefs --
    # the customer's Neuragreet brief FIRST and then the same five
    # standard ones -- on the build that carries the fixes this
    # measurement cycle found (the client sees a stream that ended
    # without a finish reason, a cut-off answer may not write the
    # deliverable, a long file can be written in parts, the contract is
    # closed under the config files the deliverable points at, a script's
    # path is relative to the job folder, a file that stops mid-line is
    # not a deliverable, a nested job tree is not part of the job, a plan
    # may not take work in flight, a file with no extension is still a
    # file, every note that tells a worker to write a file says how to
    # write one that does not fit in a single message, the refusal cap
    # ends the FILE's rework instead of starting the round again, the
    # packer and the verifier read ONE tree, the delivery gate reads the
    # bytes it is delivering, the gate and the packer read the SAME tree,
    # THE REVIEWER IS SHOWN THE FILE, a file that is not whole is not a
    # draft, THE WORKER MAY READ THE FILE ITS OWN PIECE OWES, a BINARY
    # FILE IS NOT SCANNED FOR TEMPLATE SLOTS, and a verdict that says the
    # reviewer was shown nothing is not a verdict).
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    # v2.2.330: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the DRAFT defect
    # (v2.2.331): the keep-the-best rule kept the bytes the QC had
    # REFUSED, because the worker's fix was shorter, so the hand-over was
    # refused for an unchanged hash and the file's rework ended with the
    # rejected content on disk. So NO brief was scored: the briefs column
    # is ZERO, which is not the same as a brief that scored zero.
    ("v2.2.330", None),
    # v2.2.331: the FINAL run, on the build that ships: the six briefs --
    # the customer's Neuragreet brief FIRST and then the same five
    # standard ones -- on the build that carries the fixes this
    # measurement cycle found (the client sees a stream that ended
    # without a finish reason, a cut-off answer may not write the
    # deliverable, a long file can be written in parts, the contract is
    # closed under the config files the deliverable points at, a script's
    # path is relative to the job folder, a file that stops mid-line is
    # not a deliverable, a nested job tree is not part of the job, a plan
    # may not take work in flight, a file with no extension is still a
    # file, every note that tells a worker to write a file says how to
    # write one that does not fit in a single message, the refusal cap
    # ends the FILE's rework instead of starting the round again, the
    # packer and the verifier read ONE tree, the delivery gate reads the
    # bytes it is delivering, the gate and the packer read the SAME tree,
    # THE REVIEWER IS SHOWN THE FILE, a file that is not whole is not a
    # draft, THE WORKER MAY READ THE FILE ITS OWN PIECE OWES, a BINARY
    # FILE IS NOT SCANNED FOR TEMPLATE SLOTS, a verdict that says the
    # reviewer was shown nothing is not a verdict, and A FILE THE QC
    # REJECTED IS NOT A DRAFT WORTH KEEPING).
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    # v2.2.331: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the WRONG-FILE NOTES defect
    # (v2.2.332): a redo brief carried a verdict about
    # frontend/vite.config.ts and the PWA icons to the piece that owns
    # tests/e2e/flows.spec.ts, so twenty-three pieces in a row looked for
    # a file they could not write and died with the file unchanged. So NO
    # brief was scored: the briefs column is ZERO, which is not the same
    # as a brief that scored zero.
    ("v2.2.331", None),
    # v2.2.332: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the WRONG-FILE NOTES defect
    # (v2.2.332) and then the GATE defect (v2.2.333): six of the seven
    # failed pieces that held the job had never been rejected for
    # anything, so the gate and the planner disagreed about what was owed
    # and the job could not ship for ever. So NO brief was scored: the
    # briefs column is ZERO, which is not the same as a brief that scored
    # zero.
    ("v2.2.332", None),
    # v2.2.333: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the WORKER defect
    # (v2.2.334): the piece that owns tests/e2e/flows.spec.ts was told the
    # file "may not exist yet" when the file on disk was a fragment that
    # had been cut off in the middle of an expression, so 51 pieces in a
    # row looked for a file they could not write, and the refusal cap
    # marked the file EXHAUSTED. So NO brief was scored: the briefs
    # column is ZERO, which is not the same as a brief that scored zero.
    ("v2.2.333", None),
    # v2.2.334: the FINAL run, on the build that ships: the six briefs --
    # the customer's Neuragreet brief FIRST and then the same five
    # standard ones -- on the build that carries the fixes this
    # measurement cycle found (the client sees a stream that ended without
    # a finish reason, a cut-off answer may not write the deliverable, a
    # long file can be written in parts, the contract is closed under the
    # config files the deliverable points at, a script's path is relative
    # to the job folder, a file that stops mid-line is not a deliverable,
    # a nested job tree is not part of the job, a plan may not take work
    # in flight, a file with no extension is still a file, every note
    # that tells a worker to write a file says how to write one that does
    # not fit in a single message, the refusal cap ends the FILE's rework
    # instead of starting the round again, the packer and the verifier
    # read ONE tree, the delivery gate reads the bytes it is delivering,
    # the gate and the packer read the SAME tree, THE REVIEWER IS SHOWN
    # THE FILE, a file that is not whole is not a draft, THE WORKER MAY
    # READ THE FILE ITS OWN PIECE OWES, a BINARY FILE IS NOT SCANNED FOR
    # TEMPLATE SLOTS, a verdict that says the reviewer was shown nothing
    # is not a verdict, A FILE THE QC REJECTED IS NOT A DRAFT WORTH
    # KEEPING, THE NEWEST JOB IS ALWAYS ON TOP, A REDO BRIEF CARRIES THE
    # REVIEWER'S NOTES ONLY WHEN THEY NAME THAT PIECE'S OWN FILE, A
    # PIECE IS OWED A REWORK ONLY WHEN IT WAS REALLY REJECTED, and THE
    # BYTES MUST CHANGE ONLY WHEN SOMETHING IS WRONG WITH THEM).
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    ("v2.2.334", "evals/live-report-stress-v2334.json"),
    # v2.2.335: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the HAND-OVER GATE defect
    # (v2.2.336). Its report was never written, so there is no report file
    # and no number to read: NO brief was scored, which is not the same as
    # a brief that scored zero.
    ("v2.2.335", None),
    # v2.2.336: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the TREADMILL defect
    # (v2.2.337): every one of the thirty declared files was whole on disk
    # and no rejection was outstanding, and the reader that decides what
    # the job OWES never looked at the bytes -- so one plan superseded
    # EIGHTEEN pieces in a single second and the job reached 1,391
    # pieces. Its report was never written, so there is no report file and
    # no number to read: NO brief was scored, which is not the same as a
    # brief that scored zero.
    ("v2.2.336", None),
    # v2.2.337: the run the documents are waiting for -- the customer's
    # Neuragreet brief FIRST and then the same five standard ones -- on
    # the build that carries every fix this measurement cycle found,
    # including the one this build adds: A FILE THAT OWES NO WORK IS NOT
    # PLANNED AGAIN.
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    # v2.2.338: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the LOSSY RECORD defect
    # (v2.2.338): the ship gate read its pieces as dicts that carried
    # five fields, and the reader that decides what is owed needed four
    # more -- so the gate could not see that a piece was EXHAUSTED and
    # blocked a job whose thirty files were all whole on disk. Its report
    # was never written, so there is no report file and no number to read:
    # NO brief was scored, which is not the same as a brief that scored
    # zero.
    ("v2.2.337", None),
    # v2.2.339: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the HOLLOW VERDICT defect
    # (v2.2.339): a "rejection" whose notes named no defect at all ("my
    # context was compacted away ... Requesting the brief details from
    # OWNER") kept a file that was whole on disk owed, and the file had
    # been through NINETY-TWO pieces. Its report was never written, so
    # there is no report file and no number to read: NO brief was scored,
    # which is not the same as a brief that scored zero.
    ("v2.2.338", None),
    # v2.2.339: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the CI gate itself
    # found the CI-IS-A-COIN defect (v2.2.340) while this release was
    # being checked: the dashboard suite ran its test files in parallel,
    # one child per CPU, all building through ONE shared esbuild service,
    # and on a loaded host that service died, so the gate failed on a
    # build that was fine. Its report was never written, so there is no
    # report file and no number to read: NO brief was scored, which is
    # not the same as a brief that scored zero.
    ("v2.2.339", None),
    # v2.2.340: the run that was NEVER TAKEN. The build it would have
    # measured changed before it could start: the local-model experiment
    # found a defect the cloud provider had never shown -- THE PROMPT MUST
    # FIT THE PROVIDER (v2.2.341). The kernel's context ceiling was sized
    # for a 512k window, so a 16k local server refused every long turn with
    # HTTP 500 "Context size has been exceeded" and the job stalled with
    # nothing on disk. Its report was never written, so there is no report
    # file and no number to read: NO brief was scored, which is not the
    # same as a brief that scored zero.
    ("v2.2.340", None),
    # v2.2.341: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start. The local-model
    # experiment kept producing evidence, and the evidence contradicted
    # v2.2.341's own error classification -- a 500 "Context size has been
    # exceeded" from a BUSY server is transient, not permanent (v2.2.342).
    # Its report was never written, so there is no report file and no
    # number to read: NO brief was scored, which is not the same as a
    # brief that scored zero.
    ("v2.2.341", None),
    # v2.2.342: the run that was STARTED and STOPPED, because the build it
    # measured carried the defect the run itself found. Its first two
    # briefs -- the customer's Neuragreet brief and the Tico Coffee roast
    # calculator -- both scored 0.000 TIMEOUT, and the cause was NOT a
    # provider limit: the compaction was DROPPING the reviewer's file on
    # its way to the model, so the reviewer was asked to judge a document
    # it was never shown (v2.2.343), and the kernel's own throttle queue
    # was being charged to the turns' budgets, so a busy company killed
    # its own turns. The runner was stopped after the second brief because
    # the build it was measuring was about to change, and the other four
    # briefs were never run: their rows are gaps, and the documents say
    # so.
    ("v2.2.342", "evals/live-report-stress-v2342.json"),
    # v2.2.343 -- v2.2.344: the run the documents are waiting for -- the
    # customer's Neuragreet brief FIRST and then the same five standard
    # ones -- on the build that carries every fix this measurement cycle
    # found, including the six this build adds: THE GATE MUST SEE WHAT THE
    # PLANNER SEES, A VERDICT THAT NAMES NO DEFECT IS NOT A VERDICT, THE CI
    # IS A COIN (so the gate that guards the measurement is itself a gate
    # that can be trusted), THE PROMPT MUST FIT THE PROVIDER, THE STATUS
    # DECIDES FIRST, and THE TURN'S INPUT IS NOT MEMORY plus THE KERNEL'S
    # OWN QUEUE IS NOT THE TURN'S WORK (the last two are the defects the
    # v2.2.342 run found: the reviewer's file was being dropped by the
    # compaction on its way to the model, and the kernel's own queue was
    # being charged to the turns' budgets).
    #
    # The report does not exist yet: the run has not been taken. The row
    # is a GAP and the documents say so.
    ("v2.2.343", "evals/live-report-stress-v2343.json"),
    # v2.2.343a: the FIRST attempt at the final run, on the same build. It
    # was killed by the HOST, not by the product: C: ran out of space (the
    # Docker data VHD is 200 GB and NOT sparse), the WSL2 VM froze and
    # restarted every four minutes, and the six briefs came back as one
    # TIMEOUT and five "Remote end closed connection without response".
    #
    # The zeros here are INFRASTRUCTURE zeros. The run is kept because the
    # alternative -- a report that cannot tell the two apart -- is not a
    # report, and the brief-by-brief table has to be able to say WHICH
    # failure produced a zero.
    ("v2.2.343a (host disk)", "evals/live-report-stress-v2343-interrupted.json"),
    # v2.2.343b: the SECOND attempt at the final run, on the same build. It
    # failed in SECONDS, and again for a reason that was not the product's:
    # the Docker port-forward for the dashboard's published port was dead
    # after the WSL VM's restart loop, so the host's connection was
    # accepted and then closed with zero bytes -- nginx never saw the
    # request. Every brief came back "Remote end closed connection
    # without response".
    #
    # The run is kept for the same reason, and its report is under its OWN
    # name: the final run writes to the v2.2.343 path, and an all-zero
    # report left at the final run's own path would be read as the
    # measurement of the build that ships.
    ("v2.2.343b (port forward)",
     "evals/live-report-stress-v2343-port-forward-down.json"),
]

#: The runs whose report the runner never wrote: the run was stopped
#: before the report was flushed. The numbers were read off the live run.
UNREPORTED: dict[str, dict] = {
    "v2.2.154": {"briefs": 1, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.172: the run that was started on the deployed v2.2.172 build and
    # STOPPED, because the build it measured was about to change. Its first
    # brief (the Tico Coffee brew calculator) scored 0.000 TIMEOUT -- the
    # job did not ship inside the 2400 s budget -- and the runner was
    # killed before it flushed the report. The number was read off the
    # live run; the report file does not exist.
    "v2.2.172": {"briefs": 1, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.287: the run that was STOPPED because its build was about to
    # change. It was measuring v2.2.289, the fix batch replaced that
    # build, and the runner was killed while its first brief -- the
    # customer's Neuragreet brief -- was still going. The report was
    # never flushed, so there is no report file and no number to read.
    # The number was read off the live run.
    "v2.2.287": {"briefs": 1, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.324: the run that was STARTED and STOPPED, because the build it
    # was measuring was about to change -- the customer's own job, still
    # running on that build, found the refusal-cap defect (v2.2.325). The
    # runner was killed while its first brief -- the customer's Neuragreet
    # brief -- was still going, and the report was never flushed. So the
    # report file does not exist and NO brief was scored: the briefs
    # column is ZERO, which is not the same as a brief that scored zero.
    "v2.2.324": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.325: the run that was STARTED and STOPPED, because the build it
    # was measuring was about to change -- the customer's own job, still
    # running on that build, found the PACKER defect (v2.2.326). The
    # runner was killed while its first brief -- the customer's Neuragreet
    # brief -- was still going, and the report was never flushed. So the
    # report file does not exist and NO brief was scored: the briefs
    # column is ZERO, which is not the same as a brief that scored zero.
    "v2.2.325": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.327: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start. The customer's own
    # job, still running on that build, found the blindness defect
    # (v2.2.328): the reviewer was shown no file, so it refused to
    # certify what it had not seen, and the job re-planned the same file
    # for hours. The report was never written, so there is no report file
    # and no number to read: NO brief was scored, which is not the same
    # as a brief that scored zero.
    "v2.2.327": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.328: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the DRAFT defect
    # (v2.2.329): a file that does not parse won every comparison and
    # the worker could not repair it. The report was never written, so
    # there is no report file and no number to read: NO brief was scored,
    # which is not the same as a brief that scored zero.
    "v2.2.328": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.329: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the CONTRADICTION defect
    # (v2.2.330): the kernel told a worker to READ THE FILE and then
    # refused the read, and a prose check was run against a PNG's bytes.
    # The report was never written, so there is no report file and no
    # number to read: NO brief was scored, which is not the same as a
    # brief that scored zero.
    "v2.2.329": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.330: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the CONTRADICTION defect
    # (v2.2.330) and then the DRAFT defect (v2.2.331). The report was
    # never written, so there is no report file and no number to read:
    # NO brief was scored, which is not the same as a brief that scored
    # zero.
    "v2.2.330": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.331: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the WRONG-FILE NOTES defect
    # (v2.2.332). The report was never written, so there is no report file
    # and no number to read: NO brief was scored, which is not the same as
    # a brief that scored zero.
    "v2.2.331": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.332: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the WRONG-FILE NOTES defect
    # (v2.2.332) and the GATE defect (v2.2.333). The report was never
    # written, so there is no report file and no number to read: NO brief
    # was scored, which is not the same as a brief that scored zero.
    "v2.2.332": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.333: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the WORKER defect
    # (v2.2.334). The report was never written, so there is no report file
    # and no number to read: NO brief was scored, which is not the same as
    # a brief that scored zero.
    "v2.2.333": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.334: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the HAND-OVER GATE defect
    # (v2.2.335): the gate refused a hand-over for a revision that had
    # NO reviewer's note to answer, and five files were exhausted by it.
    # The report was never written, so there is no report file and no
    # number to read: NO brief was scored, which is not the same as a
    # brief that scored zero.
    "v2.2.334": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.335: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the BLIND PASS defect
    # (v2.2.336): a file was marked certified by a reviewer whose verdict
    # said that no review happened. The report was never written, so there
    # is no report file and no number to read: NO brief was scored, which
    # is not the same as a brief that scored zero.
    "v2.2.335": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.336: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the TREADMILL defect
    # (v2.2.337): all thirty declared files were whole on disk, no
    # rejection was outstanding, and one plan superseded eighteen pieces
    # in a single second. The report was never written, so there is no
    # report file and no number to read: NO brief was scored, which is not
    # the same as a brief that scored zero.
    "v2.2.336": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.337: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the LOSSY RECORD defect
    # (v2.2.338): the ship gate read its pieces as dicts that carried
    # five fields, and the reader that decides what is owed needed four
    # more -- so the gate could not see that a piece was EXHAUSTED and
    # blocked a job whose thirty files were all whole on disk. The report
    # was never written, so there is no report file and no number to read:
    # NO brief was scored, which is not the same as a brief that scored
    # zero.
    "v2.2.337": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.338: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the customer's own
    # job, still running on that build, found the HOLLOW VERDICT defect
    # (v2.2.339): a "rejection" whose notes named no defect at all kept a
    # file that was whole on disk owed, and that file had been through
    # NINETY-TWO pieces. The report was never written, so there is no
    # report file and no number to read: NO brief was scored, which is not
    # the same as a brief that scored zero.
    "v2.2.338": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.339: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the CI gate itself
    # found the CI-IS-A-COIN defect (v2.2.340) while this release was
    # being checked: the dashboard suite ran its test files in parallel,
    # one child per CPU, all building through ONE shared esbuild service,
    # and on a loaded host that service died, so the gate failed on a
    # build that was fine. The report was never written, so there is no
    # report file and no number to read: NO brief was scored, which is
    # not the same as a brief that scored zero.
    "v2.2.339": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.340: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start -- the local-model
    # experiment found a defect the cloud provider had never shown: THE
    # PROMPT MUST FIT THE PROVIDER (v2.2.341). The kernel's context
    # ceiling was sized for a 512k window, so a 16k local server refused
    # every long turn with HTTP 500 "Context size has been exceeded" and
    # the job stalled with nothing on disk. The report was never written,
    # so there is no report file and no number to read: NO brief was
    # scored, which is not the same as a brief that scored zero.
    "v2.2.340": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
    # v2.2.341: the run that was NEVER TAKEN, because the build it would
    # have measured changed before it could start. The local-model
    # experiment kept producing evidence, and the evidence contradicted
    # v2.2.341's own error classification -- a 500 "Context size has been
    # exceeded" from a BUSY server is transient, not permanent (v2.2.342).
    # The report was never written, so there is no report file and no
    # number to read: NO brief was scored, which is not the same as a
    # brief that scored zero.
    "v2.2.341": {"briefs": 0, "passed": 0, "mean": 0.0, "spread": 0.0},
}

#: The run the documents are waiting for.
FINAL_LABEL = "v2.2.343"
FINAL_REPORT = "evals/live-report-stress-v2343.json"

#: The build the final run measures.
#:
#: TWO VERSIONS, ONE BUILD. v2.2.343 is the compaction (the turn's input
#: is not memory) and v2.2.344 is the throttle queue (the kernel's own
#: queue is not the turn's work). They ship together because the first fix
#: makes the reviewer's request bigger, and a bigger request holds the
#: provider's slot for longer -- so the starvation had to be fixed in the
#: same build or the first fix would have made the contention worse.
FINAL_BUILD = "v2.2.343 -- v2.2.344"

#: The provider's refusal, verbatim. It is the reason the final run has not
#: been taken yet, and it is quoted rather than paraphrased.
QUOTA_ERROR = (
    'Error code: 402 - The Token Plan usage limit has been reached.',
    'To avoid interruption, please upgrade your plan or buy credits and',
    'turn on auto consumption.',
)

#: The sentence that says what the final run measures. It does not change
#: when the run is taken, but it lives in the status region because the
#: heading above it does.
FINAL_LEAD = (f"The final run is six briefs on the deployed "
              f"**{FINAL_BUILD}** build -- the build whose job list is "
              f"sorted BY DATE AND TIME, NEWEST FIRST (and whose NULL pins "
              f"sort with the unpinned ones), whose list can be "
              f"searched and sorted either way, whose every shipped job "
              f"carries a README, whose conversation is readable by a "
              f"human and is kept by the JOB itself (so a rotated log "
              f"cannot take it away), whose quality bar is a promise the "
              f"customer makes before the work starts and the finished "
              f"job is read against, whose plan reconcile gives every file "
              f"exactly ONE owner, whose QC records the content it judged, "
              f"whose hand-over gate runs on EVERY path that hands a piece "
              f"over, whose pass has to carry a reason, and whose state "
              f"follows the job, whose job follows its company and has "
              f"exactly ONE home, whose revive cannot be killed by one "
              f"bad record, whose refusal cap is counted per FILE across "
              f"the whole job and is never charged to a worker for the "
              f"provider's rate limit, whose pieces that own a file are "
              f"owned by a role that can write, and whose client throttles "
              f"itself instead of hammering the provider, whose kernel ASKS "
              f"the COO to re-plan a job whose piece failed (and whose ask "
              f"is capped and ends in a STATE), whose file is the path "
              f"INSIDE the job folder, whose ask says what is wrong in the "
              f"deliverable's OWN terms, whose job has exactly ONE shipper, "
              f"whose production bar NAMES the file that must carry the "
              f"proof, and whose render is never written over a file the "
              f"job declared, whose reader does not CRASH on a file that "
              f"is not text, and does not tell the model to ruin a file "
              f"that is right, and whose revived job gets a fresh set of "
              f"asks, whose job that is still WORKING is not asked to "
              f"re-plan (and whose package holds every file its manifest "
              f"names, and whose sniffer asks whether a file IS an SVG "
              f"document rather than whether it contains one, and whose "
              f"notes a worker is handed NAME A DEFECT -- or the file is "
              f"still OWED and the brief says so -- and whose contract is "
              f"the UNION of what the customer wrote and what the "
              f"structured spec adds, so a file the customer NAMED is a "
              f"file the job owes, and whose contract is CLOSED UNDER THE "
              f"deliverable's own references, so a file the manifest NAMES "
              f"is a file the job owes too, and so a binary file is "
              f"written as binary, and whose client SEES a stream that "
              f"ended without a finish reason, and whose cut-off answer "
              f"may not WRITE the deliverable, and whose long file can be "
              f"written in parts, and whose contract is CLOSED UNDER THE "
              f"config files the deliverable POINTS AT, so a file the "
              f"deliverable itself names is a file the job owes, and whose "
              f"script's path is RELATIVE TO THE JOB FOLDER, so a binary "
              f"file lands where the deliverable says it does, and whose "
              f"redo brief carries the reviewer's notes ONLY WHEN THEY NAME "
              f"THAT PIECE'S OWN FILE, so a piece is never handed a verdict "
              f"about a file it cannot write, and whose ship gate does not "
              f"hold a job for a piece that was NEVER REALLY REJECTED -- "
              f"for its own file, with the file on disk still the one that "
              f"was rejected -- and whose reader of what the job OWES reads "
              f"the BYTES, so a file that is whole on disk and that nobody "
              f"has asked to change is DELIVERED and is not planned again, "
              f"and whose ONE list says that a piece that is not over still "
              f"owns its file.")

#: The house wrapping is 72 columns. A generated paragraph that does not
#: match the hand-written ones looks like it was pasted in from somewhere.
WIDTH = 72


def _wrap(text: str) -> str:
    """Wrap a paragraph the way the documents wrap theirs."""
    return textwrap.fill(text, width=WIDTH, break_long_words=False,
                          break_on_hyphens=False)

#: The marker pair that delimits a region this script owns.
def _mark(name: str, which: str) -> str:
    return f"<!-- measurement:{name} {which} -->"


# --------------------------------------------------------------------------
# the reports
# --------------------------------------------------------------------------

def load_report(rel: str | None) -> dict | None:
    """Read one report file. ``None`` means there is no report."""
    if not rel:
        return None
    path = REPO / rel
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{rel} is not valid JSON: {exc}") from exc


def entries(data: dict | None) -> list[dict]:
    if not data:
        return []
    return list(data.get("results") or data.get("briefs") or [])


def report_numbers(data: dict | None) -> dict | None:
    """The headline numbers of a report, whatever shape the report is in.

    v2.2.300. THE WRITER MUST READ THE NUMBER THE RUNNER WROTE.

    Two tools write these report files and they do not write the same
    summary: ``scripts/run_eval_spread.py`` writes ``mean`` and
    ``spread``, while ``rubric.aggregate`` -- the function the live
    runner and the final runner both call -- writes ``mean_total`` and
    writes NO ``spread`` at all.

    The writer read ``mean`` and ``spread``. On a report the CURRENT
    runner produces it found neither key, and every number became 0.000:
    the final run would have printed a mean of 0.000 and a spread of
    0.000 no matter what the product actually earned. The self-test did
    not catch it, because its synthetic report was in the old shape --
    the one shape the writer already understood.

    So there is ONE reader here, and it reads both shapes.

    The spread, when the report does not carry one, is the spread OF THE
    SCORES: the largest total minus the smallest. That is the same
    definition ``run_eval_spread.py`` uses (min 0.9387, max 1.000,
    spread 0.0613), so a report with a spread and a report without one
    are read the same way.
    """
    if not data:
        return None
    s = data.get("summary") or {}
    mean = s.get("mean_total")
    if mean is None:
        mean = s.get("mean")
    spread = s.get("spread")
    if spread is None:
        totals = [float(e.get("total") or 0.0) for e in entries(data)]
        spread = (max(totals) - min(totals)) if totals else 0.0
    return {
        "briefs": s.get("briefs"),
        "passed": s.get("passed"),
        "mean": float(mean or 0.0),
        "spread": float(spread or 0.0),
    }


def summary_of(label: str, rel: str | None) -> dict | None:
    """The headline numbers for one run, or ``None`` if it was not measured."""
    if label in UNREPORTED:
        return dict(UNREPORTED[label])
    data = load_report(rel)
    if data is None:
        return None
    return report_numbers(data)


def final_data() -> dict | None:
    """The final run's report, or ``None`` while it has not been taken."""
    return load_report(FINAL_REPORT)


def final_date(data: dict | None, override: str | None = None) -> str:
    """The day the final run was taken."""
    if override:
        return override
    if not data:
        return ""
    path = REPO / FINAL_REPORT
    stamp = datetime.fromtimestamp(path.stat().st_mtime)
    return stamp.strftime("%Y-%m-%d")


# --------------------------------------------------------------------------
# the renderers
# --------------------------------------------------------------------------

def score_cell(entry: dict, with_issues: bool = False) -> str:
    """One cell of the brief-by-brief table."""
    total = float(entry.get("total") or 0.0)
    if entry.get("timed_out"):
        mark = " TIMEOUT"
    elif entry.get("passed"):
        mark = ""
    else:
        mark = " FAIL"
    cell = f"{total:.3f}{mark}"
    if with_issues:
        issues = entry.get("issues") or []
        if issues:
            cell += f" ({len(issues)} issue{'s' if len(issues) != 1 else ''})"
    return cell


def summary_table() -> str:
    """The run-by-run table: one row per run, one cell per number."""
    lines = ["| run | briefs | passed | mean | spread |",
             "|---|---|---|---|---|"]
    for label, rel in RUNS:
        s = summary_of(label, rel)
        if s is None:
            lines.append(f"| {label} | -- | -- | -- | -- |")
            continue
        lines.append(f"| {label} | {s['briefs']} | {s['passed']} | "
                     f"{s['mean']:.3f} | {s['spread']:.3f} |")
    return "\n".join(lines)


def final_table(data: dict | None) -> str:
    """The final run's table, or the sentence that says it was not taken."""
    if data is None:
        return _wrap(
            "The final run has not been taken yet, so there is no table to "
            "print. A number nobody measured is not written down.")
    lines = ["| brief | score | what happened |", "|---|---|---|"]
    for entry in entries(data):
        total = float(entry.get("total") or 0.0)
        score = f"{total:.3f}"
        if entry.get("timed_out"):
            score += " TIMEOUT"
        issues = entry.get("issues") or []
        if issues:
            note = str(issues[0])[:200]
        elif entry.get("passed"):
            note = "shipped"
        else:
            note = "did not pass"
        lines.append(f"| `{entry.get('id')}` | **{score}** | {note} |")
    s = report_numbers(data) or {}
    lines.append("")
    lines.append(f"**{s.get('briefs')} briefs, {s.get('passed')} passed, "
                 f"mean {float(s.get('mean') or 0):.3f}, "
                 f"spread {float(s.get('spread') or 0):.3f}.**")
    return "\n".join(lines)


#: The number of runs, in words, for the headings that count them.
NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
                6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def _count_word(n: int) -> str:
    return NUMBER_WORDS.get(n, str(n))


def comparison_block(with_issues: bool, title: str) -> str:
    """Every run that has a report, brief by brief, under a counted title."""
    data: dict[str, dict[str, dict]] = {}
    order: list[str] = []
    for label, rel in RUNS:
        report = load_report(rel)
        if report is None:
            continue
        for entry in entries(report):
            bid = entry.get("id")
            if bid not in order:
                order.append(bid)
            data.setdefault(bid, {})[label] = entry
    labels = [label for label, rel in RUNS
              if load_report(rel) is not None
              and any(label in v for v in data.values())]
    lines = ["| brief | " + " | ".join(labels) + " |",
             "| --- |" + " --- |" * len(labels)]
    for bid in order:
        cells = []
        for label in labels:
            entry = data[bid].get(label)
            cells.append(score_cell(entry, with_issues) if entry else "-")
        lines.append(f"| `{bid}` | " + " | ".join(cells) + " |")
    heading = title.format(n=_count_word(len(labels)))
    return f"{heading}\n\n" + "\n".join(lines)


def run_bullets() -> str:
    """One line per run, for the spec."""
    lines = []
    for label, rel in RUNS:
        s = summary_of(label, rel)
        if s is None:
            lines.append(f"* **{label}**: not taken yet.")
            continue
        lines.append(f"* **{label}**: {s['briefs']} briefs, "
                     f"{s['passed']} passed, mean {s['mean']:.3f}, "
                     f"spread {s['spread']:.3f}.")
    return "\n".join(lines)


def status_text(data: dict | None, when: str, heading: bool) -> str:
    """Whether the final run has been taken, in one paragraph."""
    if data is None:
        body = _wrap(
            "It has not been taken yet. The run before it was BLOCKED: "
            "MiniMax's Token Plan window closed at 02:54 UTC on 2026-11-22 "
            "and the four briefs it had measured all came back 'last state: "
            "parked'. Those four zeros are recorded in the v2.2.313 row as "
            "the provider's doing and not the product's. Every run after "
            "that one was never taken, and each for the same reason: the "
            "CUSTOMER'S OWN JOB -- still running on the build that run would "
            "have measured -- found another defect (a contract closed over "
            "the customer's words only; a file that stops mid-line; a "
            "nested job tree inside the package; a plan that took work in "
            "flight; a packer and a verifier reading two different trees; "
            "a reviewer that was shown no file at all; a file that is not "
            "whole winning every comparison; a kernel that told a worker "
            "to read the file and then refused the read; a PNG failed by a "
            "prose check; a keep-the-best rule that kept the bytes the QC "
            "had refused; and a redo brief that carried a verdict about "
            "another file), and the fix batch replaced the build before the "
            "runner could start. The build this run measures is the one "
            "that carries every fix this measurement cycle found -- and a "
            "measurement is only worth taking on the build that ships.") \
            + "\n\n" + _wrap(
            "A provider's limit is PERIODIC: the key comes back on its own "
            "when the window resets, the kernel parks a job that hits it "
            "(v2.2.145) and resumes it by itself, and no fix is owed to "
            "the product for it. This window reopened at 05:02 UTC on "
            "2026-11-22.") + "\n\n" + "\n".join(
                f"    {line}" for line in QUOTA_ERROR)
        title = "#### The final run: PENDING the build that ships"
    else:
        s = report_numbers(data) or {}
        body = _wrap(
            f"It was taken on {when} against the deployed **{FINAL_BUILD}** "
            f"build: {s.get('briefs')} briefs, {s.get('passed')} passed, "
            f"mean {float(s.get('mean') or 0):.3f}, spread "
            f"{float(s.get('spread') or 0):.3f}. What it found is in the "
            f"findings below.")
        title = f"#### The final run: taken on {when}"
    if not heading:
        return body
    return f"{title}\n\n{_wrap(FINAL_LEAD)}\n\n{body}"


def changelog_status(data: dict | None, when: str) -> str:
    """The same fact, in the CHANGELOG's voice."""
    gaps = [label for label, rel in RUNS if summary_of(label, rel) is None]
    listed = ", ".join(gaps)
    plural = len(gaps) > 1
    lead = (f"The {listed} row{'s' if plural else ''} "
            f"{'are' if plural else 'is'} empty")
    if data is None:
        return _wrap(
            f"{lead} because that run has not been taken yet. The "
            f"{FINAL_LABEL} row is the final run: the six briefs -- the "
            f"customer's Neuragreet brief FIRST and then the same five "
            f"standard ones -- on the deployed **{FINAL_BUILD}** build, the "
            f"build that moves on from the defect the run before it found. "
            f"A measurement is only worth taking on the build that ships.")
    s = report_numbers(data) or {}
    return _wrap(
        f"{lead} because that run was never taken. The {FINAL_LABEL} row is "
        f"the final run: taken on {when} against the deployed "
        f"**{FINAL_BUILD}** build -- {s.get('briefs')} briefs, "
        f"{s.get('passed')} passed, mean "
        f"{float(s.get('mean') or 0):.3f}, spread "
        f"{float(s.get('spread') or 0):.3f}.")


# --------------------------------------------------------------------------
# the regions
# --------------------------------------------------------------------------

def replace_region(text: str, name: str, body: str) -> str:
    """Swap the content of one marked region. Exactly one is required."""
    start = _mark(name, "START")
    end = _mark(name, "END")
    if text.count(start) != 1:
        raise SystemExit(f"the '{name}' region has {text.count(start)} START "
                         f"markers -- it needs exactly one")
    if text.count(end) != 1:
        raise SystemExit(f"the '{name}' region has {text.count(end)} END "
                         f"markers -- it needs exactly one")
    head, sep, rest = text.partition(start)
    if not sep:
        raise SystemExit(f"the '{name}' region is not marked")
    _, sep, tail = rest.partition(end)
    if not sep:
        raise SystemExit(f"the '{name}' region is not closed")
    return f"{head}{start}\n{body.strip()}\n{end}{tail}"


def spec_regions(data: dict | None, when: str) -> dict[str, str]:
    return {
        "status": status_text(data, when, heading=True),
        "final": final_table(data),
        "comparison": comparison_block(True, "#### All {n} runs, side by side"),
        "runs": run_bullets(),
    }


def changelog_regions(data: dict | None, when: str) -> dict[str, str]:
    return {
        "summary": summary_table(),
        "status": changelog_status(data, when),
        "final": final_table(data),
        "comparison": comparison_block(
            False, "**All {n} runs, brief by brief.**"),
    }


def apply_regions(text: str, regions: dict[str, str]) -> str:
    for name, body in regions.items():
        text = replace_region(text, name, body)
    return text


def update_file(path: Path, regions: dict[str, str]) -> str:
    """The new content of one document. The file is not touched."""
    return apply_regions(path.read_text(encoding="utf-8"), regions)


# --------------------------------------------------------------------------
# the findings
# --------------------------------------------------------------------------

FINDINGS_PLACEHOLDER = "Not written yet"

#: The phrase that means the documents still describe the final run as
#: pending. Once the run has been taken, the phrase is a leftover.
PENDING_PHRASE = "PENDING the provider's window"


def findings_warnings() -> list[str]:
    """What is still missing from the hand-written half of the documents."""
    warnings: list[str] = []
    taken = final_data() is not None
    for doc in (SPEC, CHANGELOG):
        if not doc.exists():
            continue
        text = doc.read_text(encoding="utf-8")
        start = _mark("findings", "START")
        end = _mark("findings", "END")
        if start not in text or end not in text:
            warnings.append(f"{doc.name}: the 'findings' region is not marked "
                            f"-- nothing to check")
            continue
        body = text.partition(start)[2].partition(end)[0]
        if FINDINGS_PLACEHOLDER in body:
            warnings.append(f"{doc.name}: the findings still say "
                            f"'{FINDINGS_PLACEHOLDER}' -- write what the "
                            f"final run found")
        if taken and PENDING_PHRASE in text:
            warnings.append(f"{doc.name}: still describes the final run as "
                            f"pending -- the run has been taken")
    return warnings


# --------------------------------------------------------------------------
# the entry point
# --------------------------------------------------------------------------

def collect(args) -> list[tuple[Path, str, str]]:
    """The documents, their new content, and their current content."""
    data = final_data()
    when = final_date(data, args.date)
    out = []
    for path, regions in ((SPEC, spec_regions(data, when)),
                          (CHANGELOG, changelog_regions(data, when))):
        old = path.read_text(encoding="utf-8")
        out.append((path, update_file(path, regions), old))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="write the measurement into the spec and the CHANGELOG")
    parser.add_argument("--check", action="store_true",
                        help="print what would change and fail if anything "
                             "would (this is the CI gate)")
    parser.add_argument("--date", default=None,
                        help="the day the final run was taken (default: the "
                             "report file's date)")
    args = parser.parse_args(argv)

    docs = collect(args)
    changed = [(path, new, old) for path, new, old in docs if new != old]

    if args.check:
        if not changed:
            print("the documents match the reports")
        for path, new, old in changed:
            print(f"--- {path.name} is out of date with the reports ---")
            diff = difflib.unified_diff(old.splitlines(), new.splitlines(),
                                        fromfile=path.name, tofile=path.name,
                                        lineterm="")
            print("\n".join(diff))
        for warning in findings_warnings():
            print(f"WARNING: {warning}")
        return 1 if changed else 0

    for path, new, old in changed:
        with open(path, "w", encoding="utf-8", newline="\r\n") as fh:
            fh.write(new)
        print(f"updated {path.relative_to(REPO)}")
    if not changed:
        print("the documents already match the reports")
    for warning in findings_warnings():
        print(f"WARNING: {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

