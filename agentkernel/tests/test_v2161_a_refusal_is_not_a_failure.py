"""A REFUSAL IS NOT A FAILURE (v2.2.161).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web app
(task ``f5c61893``) wrote five of its six declared files and then could
not write the sixth.

WHAT HAPPENED

The Engineer wrote ``index.html``, ``app.js``, ``styles.css``,
``manifest.webmanifest`` and ``sw.js``, and then tried to refine one of
them. The kernel refused that write -- correctly: while the declared
SET is unfinished, a write to a file that is already on disk is
refused, and the refusal names the file that is still owed::

    write_file -> jobs/f5c61893-.../styles.css
    result     -> {"error": "Your deliverable is a SET of 6 files and it is
                    not finished: ...", "refused": "redraft_while_set_incomplete"}

The refusal is an INSTRUCTION. The worker was being told what to do
next.

And it counted as an ERROR. The stuck-on-errors guard breaks a turn
after four results in a row that say "error", because four failures in
a row mean the model is not reading them. So the guard broke the turn
AFTER FOUR REFUSALS -- on the very turn the worker was being
redirected. Twenty-four turns then ended::

    Engineer could not make progress: think_and_act exited via stuck
    detection with no tool calls completed. Auto-failing the request.

The piece failed, the job parked with five of six files on disk, and
the deliverable could not ship -- correctly, because the set was
incomplete, but with no way forward.

THE FIX

A refusal does not count toward the stuck-on-errors guard. The worker
read the refusal and was doing the next thing, which is progress.

A worker that refuses the same thing over and over is still caught, by
the OTHER guard -- the same tool with the same arguments -- which is
the one that is actually about looping.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import _counts_as_stuck_error  # noqa: E402


class TestARefusalIsNotAFailure(unittest.TestCase):
    """The stuck-on-errors guard must not fire on a refusal."""

    def test_a_refusal_does_not_count_as_a_stuck_error(self) -> None:
        refusal = {
            "error": (
                "Your deliverable is a SET of 6 files and it is not "
                "finished: jobs/t/index.html, jobs/t/app.js, ..."
            ),
            "path": "/data/companies/companies/co/workspace/jobs/t/styles.css",
            "refused": "redraft_while_set_incomplete",
            "missing_files": ["README.md"],
            "missing_paths": ["jobs/t/README.md"],
            "note": "write this one: jobs/t/README.md",
        }
        self.assertFalse(
            _counts_as_stuck_error(refusal),
            "a refusal carries an INSTRUCTION -- the worker was being told "
            "what to do next, and counting it as a failure kills the turn "
            "on the very turn it is being corrected",
        )

    def test_a_real_error_still_counts(self) -> None:
        """The guard must still fire on a model that is not reading it."""
        failure = {"error": "IsADirectoryError: jobs/t is a directory"}
        self.assertTrue(
            _counts_as_stuck_error(failure),
            "four failures in a row mean the model is not reading them",
        )

    def test_a_success_is_not_an_error(self) -> None:
        self.assertFalse(_counts_as_stuck_error({"path": "jobs/t/index.html"}))
        self.assertFalse(_counts_as_stuck_error({}))
        self.assertFalse(_counts_as_stuck_error("not a dict"))


if __name__ == "__main__":
    unittest.main()
