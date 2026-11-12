"""v2.2.294 -- ONE SHIPPER.

THE LIVE DEFECT
---------------
The customer's LumiGreet job (8d350c8a) had 27 pieces marked ``final``
-- every revision inherited the flag -- and TWO of them were live:
1ae1ff7a (backend/src/worker.ts) and c10bc214
(infra/compose.production.yaml).

The rule that reads "the piece the plan marked final is the piece that
ships the set" therefore said BOTH of them ship the set. So both owned
all 28 declared files, so a problem with the set was reported to BOTH
of them, and neither of them was the shipper anybody could name.

WHAT THIS TEST PROVES
---------------------
* With ONE live final piece, nothing changes: it is the shipper.
* With SEVERAL live final pieces, exactly ONE of them ships -- the last
  live claimant, because the shipper assembles last (v2.2.160).
* A plan with NO final piece behaves as before: the claim rule decides.
* The dead pieces (superseded, failed) are not claimants.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import tools  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402

JOB = "job-000000001"
DECLARED = ["backend/src/worker.ts", "infra/compose.production.yaml",
            "backend/src/routes.ts", "compose.yaml"]


class _Ctx:
    """The little the shipper reader needs: the pieces of the job."""

    def __init__(self, subs: list[Subtask]) -> None:
        self._subs = subs
        self.tasks = self

    def all_subtasks(self, parent_id: str | None = None) -> list[Subtask]:
        if parent_id is None:
            return list(self._subs)
        return [s for s in self._subs if s.parent_id == parent_id]


def _piece(sub_id: str, path: str, final: bool,
           state: SubtaskState = SubtaskState.RUNNING,
           created_at: float = 10.0) -> Subtask:
    return Subtask(
        id=sub_id, parent_id=JOB, assigned_to="Programmer", title=sub_id,
        spec={"output_path": "jobs/%s/%s" % (JOB, path),
              "brief": "Write %s." % path},
        state=state, created_at=created_at, updated_at=created_at,
        final=final, deliverable_path="jobs/%s/%s" % (JOB, path),
    )


def _ships(ctx: _Ctx, sub: Subtask) -> bool:
    return tools._delivers_the_whole_set(ctx, sub, JOB, list(DECLARED))


class TestOneShipper(unittest.TestCase):
    """THE FIX. Exactly one piece ships the set."""

    def test_two_live_final_pieces_produce_one_shipper(self) -> None:
        """THE LIVE DEFECT. The customer's job, exactly."""
        a = _piece("piece-0000001", "backend/src/worker.ts", final=True)
        b = _piece("piece-0000002", "infra/compose.production.yaml",
                   final=True, created_at=20.0)
        ctx = _Ctx([a, b])

        shippers = [s for s in (a, b) if _ships(ctx, s)]

        self.assertEqual(1, len(shippers),
                         "exactly one piece ships the set: %d"
                         % len(shippers))
        self.assertEqual(b.id, shippers[0].id,
                         "the LAST live claimant ships -- the shipper "
                         "assembles last")

    def test_three_live_final_pieces_produce_one_shipper(self) -> None:
        subs = [
            _piece("piece-0000001", "backend/src/worker.ts", final=True),
            _piece("piece-0000002", "backend/src/routes.ts", final=True,
                   created_at=20.0),
            _piece("piece-0000003", "compose.yaml", final=True,
                   created_at=30.0),
        ]
        ctx = _Ctx(subs)

        shippers = [s for s in subs if _ships(ctx, s)]

        self.assertEqual(1, len(shippers),
                         "exactly one piece ships the set: %d"
                         % len(shippers))
        self.assertEqual("piece-0000003", shippers[0].id)

    def test_a_dead_piece_is_not_a_claimant(self) -> None:
        """A superseded or failed piece cannot ship anything."""
        live = _piece("piece-0000002", "infra/compose.production.yaml",
                      final=True, created_at=20.0)
        dead = _piece("piece-0000001", "backend/src/worker.ts", final=True,
                      state=SubtaskState.SUPERSEDED)
        ctx = _Ctx([dead, live])

        shippers = [s for s in (dead, live) if _ships(ctx, s)]

        self.assertEqual([live.id], [s.id for s in shippers])


class TestTheOldCaseStillWorks(unittest.TestCase):
    """A change that widens a feature must prove the old case still works."""

    def test_one_live_final_piece_is_the_shipper(self) -> None:
        """The ordinary case: the plan marks one piece final."""
        only = _piece("piece-0000001", "backend/src/worker.ts", final=True)
        ctx = _Ctx([only])

        self.assertTrue(_ships(ctx, only),
                        "the piece the plan marked final ships the set")

    def test_a_plan_with_no_final_piece_uses_the_claim_rule(self) -> None:
        """No final piece: the LAST live claimant ships."""
        a = _piece("piece-0000001", "backend/src/worker.ts", final=False)
        b = _piece("piece-0000002", "infra/compose.production.yaml",
                   final=False, created_at=20.0)
        ctx = _Ctx([a, b])

        shippers = [s for s in (a, b) if _ships(ctx, s)]

        self.assertEqual([b.id], [s.id for s in shippers])

    def test_a_job_with_no_pieces_ships_the_set(self) -> None:
        """No pieces at all: the old answer stands."""
        ctx = _Ctx([])
        ghost = _piece("piece-0000001", "backend/src/worker.ts", final=True)

        self.assertTrue(_ships(ctx, ghost))


if __name__ == "__main__":
    unittest.main()
