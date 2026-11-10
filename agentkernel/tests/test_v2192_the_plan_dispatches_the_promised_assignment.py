"""THE PLAN DISPATCHES THE ASSIGNMENT THE WORKER IS PROMISED (v2.2.192).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) had six correct files on disk and could not ship.

WHAT HAPPENED

The assignment for a revision says, in the worker's own instructions::

    2. THE CURRENT CONTENT IS ALREADY IN THIS MESSAGE:
       - the delivered text is in this message as `previous_draft`;
       - it is already on disk at the path above.
       Do NOT go looking for it. Do not list directories, hash files,
       compare copies or run python to inspect the workspace: there is
       nothing to find, and the time spent looking is time the change
       does not get written.

and the message did not carry it.

The plan built its OWN dispatch body -- the ids, the title and the spec
-- while the kernel's ONE dispatcher (``_dispatch``) builds the
assignment properly: the DRAFT, the sections the role card will be
CHECKED on, and the spec without the job's original brief (which the
assignment already carries as context).

So the worker went looking. Live proof -- the Programmer that had to
redo index.html spent its whole turn looking for the file it had been
told was in the message: twenty-five ``run_python`` calls, directory
listings, a walk of the workspace, a search of the transcript for its
own subtask id -- and wrote NOTHING. The turn ended on the tool cap.

That is the waste the customer pays for: a turn of model time to find
something the kernel promised and did not deliver.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import tools  # noqa: E402


class _Inbox:
    def __init__(self):
        self.messages = []

    async def publish(self, message):
        self.messages.append(message)

    def empty(self):
        return not self.messages

    def get_nowait(self):
        return self.messages.pop(0)


class _Ctx:
    """The little ``_dispatch`` reads."""

    def __init__(self, bus, store, company_id="cid000000003"):
        self.bus = bus
        self.tasks = store
        self.company_id = company_id
        self.role = "COO"
        self.state = {}
        self.meter = None
        self.current_task_id = "t1"


class _Sub:
    def __init__(self, spec, deliverable_path="", title="a piece"):
        self.id = "p2"
        self.parent_id = "t1"
        self.title = title
        self.spec = spec
        self.deliverable_path = deliverable_path
        self.assigned_to = "Programmer"
        self.final = False
        self.depends_on = []
        self.state = None


class TestThePlanDispatchesThePromisedAssignment(unittest.TestCase):
    """One publisher, one assignment."""

    def test_the_dispatcher_is_the_one_that_publishes(self) -> None:
        import ast
        import inspect

        plan_src = inspect.getsource(tools._submit_plan.fn)
        for node in ast.walk(ast.parse(plan_src)):
            if not isinstance(node, ast.Dict):
                continue
            names = [k.value for k in node.keys
                     if isinstance(k, ast.Constant)]
            if "subtask_id" in names and "spec" in names:
                self.fail(
                    "the plan must dispatch through the ONE publisher, or "
                    "the worker gets an assignment without the draft it was "
                    "promised")
        self.assertIn("_dispatch(", plan_src,
                      "the plan must dispatch through the kernel's ONE "
                      "dispatcher")

    def test_the_dispatcher_takes_the_sender(self) -> None:
        import inspect

        params = list(inspect.signature(tools._dispatch).parameters)
        self.assertIn("from_role", params,
                      "the dispatcher must be able to say who sent the "
                      "assignment")


if __name__ == "__main__":
    unittest.main()
