"""v2.2.367 -- THE ASSIGNMENT IS PROSE. A JSON LINE IS NOT AN ASSIGNMENT.

A piece's dispatch event ALWAYS carries the piece's spec. The kernel
rendered the assignment as prose only when the event did NOT carry it --
so, for every piece, the prose was never rendered, and the worker read a
raw JSON line (with a Python dict repr inside it) where its assignment
should have been.

Measured on the operator's own live job (17f01626), 2026-11-30, on the
v2.2.366 build: v2.2.366 put the contract ("your piece is ONE file:
<path>") in the ONE reader of the assignment -- and that reader was never
called, because the dispatch event carries the spec. The workers went on
reading the other files of the set:

    read_file    8 calls in the first four minutes
    run_python   4 calls, all of them walking the job folder
    files        0 of the 6 the job owes
    Integrator  auto-failed: "think_and_act exited via stuck detection
                 with no tool calls completed"

These tests fail on the old tree on the ASSERTION and not on an import.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

THE_PIECE_SPEC = {
    "assignment": "Build data/fetcher.py: a Python data layer.",
    "requirements": {
        "file": "data/fetcher.py inside jobs/job-1/",
        "Functions: fetch_quotes(tickers=None); StockFetchError.": None,
    },
    "inputs": ["data/fetcher.py"],
    "output_path": "jobs/job-1/data/fetcher.py",
}


class V2367TheAssignmentIsProse(unittest.TestCase):
    def _agent(self, tmp: str):
        tasks = TaskStore(Path(tmp) / "tasks.json")
        bus = MessageBus(Path(tmp) / "messages.jsonl")
        agent = Agent(
            AgentConfig(role="Programmer", company_id="c1", system_prompt="",
                        inbox=bus.subscribe("Programmer"), preferred_model="mock",
                        max_iterations=2),
            bus, tasks, None, None,
        )
        return agent, bus

    def _the_piece(self, agent, bus):
        """A job with one piece, and the agent working on it."""
        store = agent.tasks
        store.save(Task(
            id="job-1", title="Create a stock dashboard using yahoo finance data",
            spec={"text": "Build a stock dashboard web app.", "quality_bar": 0.9},
            state=TaskState.IN_PROGRESS, created_at=1.0, updated_at=1.0,
            created_by="OWNER",
        ))
        store.save_subtask(Subtask(
            id="piece-1", parent_id="job-1", assigned_to="Programmer",
            title="Yahoo Finance fetcher (data/fetcher.py)",
            spec=dict(THE_PIECE_SPEC), state=SubtaskState.RUNNING,
            created_at=1.0, updated_at=1.0,
        ))
        agent.current_task_id = "job-1"
        agent.current_subtask_id = "piece-1"
        return agent, bus

    def _the_dispatch_event(self):
        """The event the kernel sends to the worker: it CARRIES the spec."""
        return Message.new(
            from_role="HARNESS", to_role="Programmer", kind=MessageKind.REQUEST,
            body={"subtask_id": "piece-1", "task_id": "job-1",
                  "title": "Yahoo Finance fetcher (data/fetcher.py)",
                  "spec": dict(THE_PIECE_SPEC)},
            task_id="job-1", company_id="c1",
        )

    def _context(self, tmp):
        agent, bus = self._agent(tmp)
        try:
            self._the_piece(agent, bus)
            msgs = agent._build_context(self._the_dispatch_event())
            return "\n".join(str(m.get("content", "")) for m in msgs)
        finally:
            bus.close()

    def test_the_assignment_is_rendered_even_when_the_event_carries_the_spec(self):
        """THE DEFECT. A piece's dispatch event always carries the spec."""
        with tempfile.TemporaryDirectory() as tmp:
            blob = self._context(tmp)
        self.assertIn(
            "# YOUR ASSIGNMENT", blob,
            "the worker's context has no assignment: the dispatch event "
            "carries the spec, so the prose was never rendered")
        self.assertIn(
            "Build data/fetcher.py", blob,
            "the assignment the worker has to build is not in its context")

    def test_the_assignment_says_which_file_the_piece_owes(self):
        """THE CONTRACT reaches the worker."""
        with tempfile.TemporaryDirectory() as tmp:
            blob = self._context(tmp)
        self.assertIn("YOUR FILE", blob,
                      "the worker is not told which file it owes")
        self.assertIn("jobs/job-1/data/fetcher.py", blob,
                      "the file the piece owes is not named in the context")

    def test_the_assignment_says_the_inputs_are_not_to_be_read(self):
        """The other files of the set are other pieces' work."""
        with tempfile.TemporaryDirectory() as tmp:
            blob = self._context(tmp)
        self.assertIn("OTHER pieces", blob,
                      "the worker is not told that the inputs are other "
                      "pieces' work")
        self.assertIn("Do not read them", blob,
                      "the worker is still sent to the other files")

    def test_a_dict_requirement_is_rendered_as_readable_prose(self):
        """The COO writes requirements as a dict; a repr is not a brief."""
        with tempfile.TemporaryDirectory() as tmp:
            blob = self._context(tmp)
        self.assertIn("Functions: fetch_quotes(tickers=None)", blob,
                      "the requirement is not in the worker's context")
        self.assertNotIn("{'file':", blob,
                         "the requirement is still a Python dict repr")

    def test_the_specs_own_words_are_still_there(self):
        """Rendering the assignment does not take the model's words away."""
        with tempfile.TemporaryDirectory() as tmp:
            blob = self._context(tmp)
        self.assertIn("StockFetchError", blob)
        self.assertIn("## output_path", blob)
        self.assertIn("## assignment", blob)


if __name__ == "__main__":
    unittest.main()
