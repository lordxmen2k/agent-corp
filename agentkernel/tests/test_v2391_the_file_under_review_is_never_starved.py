"""THE FILE UNDER REVIEW IS NEVER STARVED BY THE HISTORY (v2.2.391).

The customer ruled on this in v2.2.244: "ZERO HUMAN IN THE LOOP EVER" --
and the whole point of a job that runs to completion on its own is that
the reviewer can JUDGE the work it is asked about. A reviewer that is
handed a request with no file in it cannot judge anything, and the job
that depends on that judgement cannot finish.

Live proof -- the operator's own Northwind Labs job
(``0fafa94f-dd64-4cc9-8537-5dad8a6401c4``), the customer's own brief, run
again from scratch with NO human help on the deployed v2.2.390 build on
2026-12-01. The job FAILED on its own, in 26 minutes, and the reviewer's
own words were::

    "Cannot review: the CSS file content for
     jobs/0fafa94f/.../frontend/styles.css was not included in this
     review request. The message body contained only the assignment
     text, no deliverable_content field, so there is nothing to judge
     against the brief"

It said that three times. The refusal cap fired, the piece failed, and
the package the customer would have downloaded had a server that answered
404. The same message appeared 28 times on round 3 and 7 times on round 4,
so this is not a one-off.

The cause is one line of arithmetic: the room left for the file under
review was the window MINUS the history, so a reviewer that had been in
the job a long time left the file with nothing.

These tests fail on the old tree on the ASSERTION: the file the reviewer
was asked to judge did not arrive.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402


#: A file the size of a real stylesheet, with a marker at the END so the
#: test can tell "the whole file arrived" from "a fragment of it".
FILE = ("/* BEGIN */\n"
        + "".join(".r%d { color: #2563eb; }\n" % i for i in range(300))
        + "/* END */\n")

#: The reviewer's window. The provider's own limit is the hard one; this
#: is the kernel's ceiling for a review event.
WINDOW = 120000


def _agent() -> Agent:
    cfg = AgentConfig(role="QC", company_id="co-v2391", system_prompt="",
                      inbox=None,
                      preferred_model="custom:ternary-bonsai-2.5-27b",
                      max_iterations=2)
    return Agent(config=cfg, bus=None, tasks=None, meter=None,
                 model_client=object())


def _review(history_chars: int, file_text: str = FILE):
    """Run the kernel's own turn-input trim over a review request."""
    agent = _agent()
    body = {
        "text": "Judge this file against the brief.",
        "deliverable_path": "jobs/t1/frontend/styles.css",
        "deliverable_content": file_text,
        "brief": "a stylesheet for the dashboard",
        "subtask_id": "sub-1",
        "set_state": "complete",
    }
    agent._turn_event = Message.new(
        from_role="HARNESS", to_role="QC", kind=MessageKind.REQUEST,
        body=body, task_id="t1", company_id="co-v2391")
    turn_input = ([{"role": "user", "content": "the review request"}]
                   + [{"role": "assistant", "content": "x" * history_chars}
                      for _ in range(4)])
    return agent._trim_the_turn_input(turn_input, WINDOW)


def _text_of(out) -> str:
    return str((out[0] or {}).get("content") or "")


class TestTheFileUnderReviewIsNotStarved(unittest.TestCase):
    """THE RULE. The history gives way, not the file."""

    def test_a_long_history_does_not_starve_the_file(self) -> None:
        """THE MEASUREMENT. The reviewer gets the file it must judge."""
        text = _text_of(_review(40000))
        self.assertIn(
            "/* END */", text,
            "the reviewer is asked to judge a file it cannot see: the "
            "history took the room the file needed")

    def test_the_request_still_fits_the_window(self) -> None:
        """THE CONSEQUENCE. The provider refuses a prompt over its window."""
        out = _review(40000)
        total = sum(len(str(m.get("content") or "")) for m in out)
        self.assertLessEqual(
            total, WINDOW,
            "the request must still fit the window: the fix may not trade "
            "one failure for another")

    def test_the_brief_is_still_there(self) -> None:
        """THE CONSEQUENCE. The reviewer still knows what to judge against."""
        text = _text_of(_review(40000))
        self.assertIn(
            "a stylesheet for the dashboard", text,
            "the brief is the reviewer's other half: the file alone is not "
            "a review")

    def test_a_short_history_changes_nothing(self) -> None:
        """THE KEPT INVARIANT. A reviewer with room gets the whole file."""
        text = _text_of(_review(500))
        self.assertIn("/* END */", text)
        self.assertIn(".r299 { color: #2563eb; }", text)

    def test_a_file_bigger_than_the_window_is_still_a_marked_fragment(self) -> None:
        """THE KEPT INVARIANT. A file that cannot fit says that it cannot.

        The kernel may not hand the reviewer a file it cannot judge, and
        it may not hand it a whole file that does not fit either: the
        fragment says what it is, so the reviewer knows it is judging a
        part of the file.
        """
        huge = "".join("/* %d */\n" % i for i in range(20000)) + FILE
        text = _text_of(_review(500, huge))
        self.assertIn(
            "CUT BY THE KERNEL", text,
            "a file that does not fit must arrive as a marked fragment: "
            "the reviewer has to know it is judging a part of it")
        self.assertNotIn(
            "/* END */", text,
            "the file does not fit the window, and the request says so")


if __name__ == "__main__":
    unittest.main()
