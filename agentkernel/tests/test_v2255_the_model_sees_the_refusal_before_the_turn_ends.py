"""v2.2.255: THE MODEL MUST SEE THE REFUSAL BEFORE THE TURN ENDS.

v2.2.247 refused a script that cannot produce the worker's file, and
ended the turn on the SECOND refusal -- inside the tool loop, BEFORE the
refusal was appended to the history. So the model saw the first refusal
and never got to act on it, and the second refusal was never in its
context at all.

The kernel already knows this rule. v2.2.153, on the plan-lock refusal:
"ending the turn on the same tool call that delivered it means the model
never gets to act on it."

Live proof -- the LumiGreet job (8d350c8a), the piece for
tests/integration/api.test.ts, the kernel's own log:

    piece file not written: refusing run_python for Programmer (piece
    0da25e44) -- the file is .../tests/integration/api.test.ts and a
    script cannot produce it

...four times in one turn, no write_file, and the worker's turn ended
with the refusal in the kernel's hand and not in the model's.

So the turn ends after a whole RESPONSE in which the model saw a
refusal and still ran a script.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _NeverModel:
    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2255"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        root.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new("LumiGreet", spec={"brief": "build it"},
                             created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        cfg = AgentConfig(role="Programmer", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("Programmer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old


class TestTheModelSeesTheRefusalBeforeTheTurnEnds(_Harness):
    def test_one_response_of_refusals_does_not_end_the_turn(self) -> None:
        """THE FIX. The model sees the refusal and gets a response."""
        self.agent._piece_explore_refusals_in_response = 3
        stop = self.agent._piece_explore_response_end()
        self.assertFalse(stop,
                         "the turn ended on the response that delivered the "
                         "refusal: the model never got to act on it")

    def test_two_responses_of_refusals_end_the_turn(self) -> None:
        """THE FIX. The loop is still bounded."""
        self.agent._piece_explore_refusals_in_response = 2
        self.assertFalse(self.agent._piece_explore_response_end())
        self.agent._piece_explore_refusals_in_response = 1
        self.assertTrue(self.agent._piece_explore_response_end(),
                        "the turn never ends: the worker runs scripts for "
                        "ever")

    def test_a_response_that_writes_the_file_ends_the_pressure(self) -> None:
        """THE FIX. The model that acts is not punished."""
        self.agent._piece_explore_refusals_in_response = 2
        self.assertFalse(self.agent._piece_explore_response_end())
        # The next response has no refusal: the model wrote the file.
        self.assertFalse(self.agent._piece_explore_response_end())
        # ...and a refusal now does not end the turn either.
        self.agent._piece_explore_refusals_in_response = 1
        self.assertFalse(self.agent._piece_explore_response_end())


if __name__ == "__main__":
    unittest.main()
