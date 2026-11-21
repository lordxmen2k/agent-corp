"""v2.2.306: A TOOL CALL THAT ARRIVES AS TEXT IS A TOOL CALL.

Found LIVE, on the customer's own job, on the build that ships.

THE PLAN WAS NEVER WRONG. IT WAS NEVER READ.

The COO was asked to plan the twenty-eight files of the LumiGreet
deliverable. The provider answered with a **COMPLETE** plan -- twenty-four
pieces, each with its title, its assignment, its requirements, its risks,
its inputs, its output path, the role that owns it, its dependencies and
its final flag -- and it wrote it **INTO THE TEXT**, in the provider's own
XML-ish shape::

    <invoke name="submit_plan"><task_id>ab67168c-...</task_id>
    <subtasks><item><title>Scaffold: ...</title><spec>...</spec>
    <assigned_to>Programmer</assigned_to><final>false</final></item>
    ...</subtasks></invoke>

with the provider's marker between every tag::

    ]<]\u200bminimax[>[

The kernel had no reader for that shape, so the whole plan was parsed as
PROSE and thrown away: the turn ended, **no piece was created**, and the
job sat at ZERO pieces for ever.

This is the THIRD time this family of defect has cost the customer a job:
v2.2.304 (the plan was too big to arrive), v2.2.305 (the answer was written
instead of sent), v2.2.306 (the plan arrived in a shape nobody read).

THE RULES.

1. A CALL THAT ARRIVES AS TEXT IS A CALL.
2. THE TOOL'S OWN SCHEMA SAYS WHAT A FIELD IS. ``<final>true</final>``
   arrives as the STRING ``"true"``; the schema says it is a boolean, so
   it becomes one. A field the schema does not describe is left alone.
3. A CALL TO A TOOL THE MODEL WAS NEVER OFFERED IS NOT A CALL.
4. THE FIRST ERROR IS THE ERROR THAT HAPPENED. A stream whose body could
   not be read is CONSUMED, so asking for it again raises a second error
   that hides the first.
"""
from __future__ import annotations

import asyncio
import unittest

#: The provider's marker between its inline tags.
MARK = "]<]\u200bminimax[>["

#: A plan in the provider's inline shape, in the shape the live one came:
#: a list of pieces, a nested spec, a role, dependencies and a final flag.
INLINE_PLAN = (
    '<invoke name="submit_plan">' + MARK
    + '<task_id>ab67168c-fad3-455c-9b35-9bea6540d59e</task_id>' + MARK
    + '<subtasks>' + MARK
    + '<item>' + MARK
    + '<title>Scaffold: root package manifests</title>' + MARK
    + '<spec>' + MARK
    + '<assignment>Write package.json and the lockfile.</assignment>' + MARK
    + '<requirements>One root package.json. node >= 22 & npm 10.</requirements>' + MARK
    + '<risks>The script names are a contract.</risks>' + MARK
    + '<inputs></inputs>' + MARK
    + '<output_path>package.json</output_path>' + MARK
    + '</spec>' + MARK
    + '<assigned_to>Programmer</assigned_to>' + MARK
    + '<depends_on>' + MARK
    + '<item>API: Fastify server</item>' + MARK
    + '</depends_on>' + MARK
    + '<final>false</final>' + MARK
    + '</item>' + MARK
    + '<item>' + MARK
    + '<title>API: Fastify server and REST routes</title>' + MARK
    + '<spec>' + MARK
    + '<assignment>Write the server.</assignment>' + MARK
    + '</spec>' + MARK
    + '<assigned_to>Programmer</assigned_to>' + MARK
    + '<final>true</final>' + MARK
    + '</item>' + MARK
    + '</subtasks>' + MARK
    + '</invoke>'
)

#: The tools the model was offered, in the OpenAI shape the kernel sends.
TOOLS = [{
    "type": "function",
    "function": {
        "name": "submit_plan",
        "description": "Submit a plan.",
        "parameters": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "subtasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "spec": {"type": "object"},
                            "assigned_to": {"type": "string"},
                            "depends_on": {"type": "array",
                                           "items": {"type": "string"}},
                            "final": {"type": "boolean"},
                        },
                    },
                },
            },
        },
    },
}]


def _reader():
    """The reader, or a FAILURE that says why there is not one."""
    import agentkernel.model_client as mc
    fn = getattr(mc, "_inline_tool_call", None)
    if not callable(fn):
        raise AssertionError(
            "the kernel cannot read a tool call that arrives as text, so a "
            "plan the provider wrote into the answer is read as prose and "
            "thrown away -- the job never gets a piece")
    return fn


class TestTheInlineCallIsRead(unittest.TestCase):
    """THE FIX."""

    def test_the_call_is_read(self) -> None:
        read = _reader()
        call, prose = read(INLINE_PLAN, TOOLS)
        self.assertIsNotNone(call, "the inline call was NOT read")
        self.assertEqual("submit_plan", call.name)
        self.assertEqual("ab67168c-fad3-455c-9b35-9bea6540d59e",
                         call.arguments.get("task_id"))

    def test_the_pieces_are_a_list(self) -> None:
        read = _reader()
        call, _prose = read(INLINE_PLAN, TOOLS)
        subtasks = call.arguments.get("subtasks")
        self.assertIsInstance(subtasks, list,
                              "the pieces did not arrive as a list")
        self.assertEqual(2, len(subtasks))
        self.assertEqual("Scaffold: root package manifests",
                         subtasks[0].get("title"))
        self.assertEqual("Programmer", subtasks[0].get("assigned_to"))
        self.assertIsInstance(subtasks[0].get("spec"), dict,
                              "the piece's spec did not arrive as an object")
        self.assertIn("Write package.json and the lockfile.",
                      subtasks[0]["spec"].get("assignment", ""))

    def test_the_final_flag_is_a_boolean(self) -> None:
        """THE SCHEMA SAYS WHAT A FIELD IS."""
        read = _reader()
        call, _prose = read(INLINE_PLAN, TOOLS)
        subtasks = call.arguments.get("subtasks") or []
        self.assertIs(subtasks[0].get("final"), False,
                      "the final flag arrived as a STRING, so 'false' would "
                      "have been TRUE: every piece would have shipped")
        self.assertIs(subtasks[1].get("final"), True)

    def test_the_dependencies_are_a_list_of_names(self) -> None:
        read = _reader()
        call, _prose = read(INLINE_PLAN, TOOLS)
        subtasks = call.arguments.get("subtasks") or []
        deps = subtasks[0].get("depends_on")
        self.assertIsInstance(deps, list,
                              "the dependencies did not arrive as a list")
        self.assertEqual(["API: Fastify server"], deps)

    def test_the_words_that_look_like_markup_survive(self) -> None:
        """A plan says 'node >= 22 & npm 10'. That must not break it."""
        read = _reader()
        call, _prose = read(INLINE_PLAN, TOOLS)
        subtasks = call.arguments.get("subtasks") or []
        req = subtasks[0]["spec"].get("requirements", "")
        self.assertIn(">=", req)
        self.assertIn("&", req)

    def test_the_raw_text_is_kept(self) -> None:
        """v2.2.304's rule still holds: the text is never thrown away."""
        read = _reader()
        call, _prose = read(INLINE_PLAN, TOOLS)
        self.assertTrue(call.raw_arguments,
                        "the raw text the provider sent was thrown away")

    def test_a_call_to_a_tool_the_model_was_never_offered_is_not_a_call(self) -> None:
        """A call to a tool that does not exist is not a call."""
        read = _reader()
        text = ('<invoke name="rm_minus_rf">' + MARK
                + '<path>/etc/passwd</path>' + MARK + '</invoke>')
        call, prose = read(text, TOOLS)
        self.assertIsNone(call,
                          "a call to a tool the model was never offered was "
                          "read as a call")
        self.assertIn("rm_minus_rf", prose)

    def test_text_without_a_call_is_left_alone(self) -> None:
        """THE OLD CASE. Prose is prose."""
        read = _reader()
        text = "## SALES REVIEW\n\n**Verdict: YELLOW** -- build it."
        call, prose = read(text, TOOLS)
        self.assertIsNone(call)
        self.assertEqual(text, prose)

    def test_the_prose_around_the_call_is_kept(self) -> None:
        read = _reader()
        text = "I will plan this now. " + INLINE_PLAN + " That is the plan."
        call, prose = read(text, TOOLS)
        self.assertIsNotNone(call)
        self.assertIn("I will plan this now.", prose)
        self.assertIn("That is the plan.", prose)
        self.assertNotIn("invoke", prose)

    def test_a_mismatched_closing_tag_does_not_lose_the_plan(self) -> None:
        """THE LIVE SHAPE. The provider does not always close a tag with
        the tag it opened.

        The customer's own plan closed a ``<requirements>`` element with
        ``</assignment>``. A strict parser rejects the WHOLE plan over one
        mismatched name -- and the plan is the job.
        """
        read = _reader()
        text = (
            '<invoke name="submit_plan">' + MARK
            + '<task_id>job-1</task_id>' + MARK
            + '<subtasks>' + MARK
            + '<item>' + MARK
            + '<title>The one piece</title>' + MARK
            + '<spec>' + MARK
            + '<assignment>Write it.</assignment>' + MARK
            + '<requirements>It must compile.</assignment>' + MARK   # <-- wrong
            + '<risks>None.</risks>' + MARK
            + '</spec>' + MARK
            + '<assigned_to>Programmer</assigned_to>' + MARK
            + '<final>true</final>' + MARK
            + '</item>' + MARK
            + '</subtasks>' + MARK
            + '</invoke>'
        )
        call, _prose = read(text, TOOLS)
        self.assertIsNotNone(
            call,
            "the plan was lost over ONE mismatched closing tag")
        subs = call.arguments.get("subtasks") or []
        self.assertEqual(1, len(subs))
        self.assertEqual("The one piece", subs[0].get("title"))
        self.assertEqual("Programmer", subs[0].get("assigned_to"))
        self.assertIs(subs[0].get("final"), True)
        spec = subs[0].get("spec") or {}
        self.assertEqual("Write it.", spec.get("assignment"))
        self.assertIn("compile", str(spec.get("requirements")))

    def test_a_plan_with_no_closing_tag_is_still_read(self) -> None:
        """The provider may stop mid-call. The content it wrote is content."""
        read = _reader()
        text = (
            '<invoke name="submit_plan">' + MARK
            + '<task_id>job-1</task_id>' + MARK
            + '<subtasks>' + MARK
            + '<item>' + MARK
            + '<title>The one piece</title>' + MARK
            + '<assigned_to>Programmer</assigned_to>' + MARK
            + '</item>' + MARK
            + '</subtasks>'
        )
        call, _prose = read(text, TOOLS)
        self.assertIsNotNone(call)
        self.assertEqual("job-1", call.arguments.get("task_id"))
        subs = call.arguments.get("subtasks") or []
        self.assertEqual(1, len(subs))
        self.assertEqual("The one piece", subs[0].get("title"))


class TestTheFirstErrorIsTheErrorThatHappened(unittest.TestCase):
    """THE FIX, in the stream."""

    def test_the_first_error_is_raised(self) -> None:
        """THE FIRST ERROR IS THE ERROR THAT HAPPENED.

        The connection dropped after 280 seconds of generation. httpx had
        marked the response as consumed, so the iterator raises a SECOND
        error ("the content has already been streamed"). That second
        error is what the kernel used to report -- and it hid the real
        failure.
        """
        from agentkernel.model_client import RealModelClient

        class _Response:
            async def aread(self):
                raise ConnectionResetError("the connection dropped")

        class _Stream:
            def __init__(self):
                self.response = _Response()

            def __aiter__(self):
                return self._gen()

            async def _gen(self):
                raise RuntimeError(
                    "Attempted to read or stream some content, but the "
                    "content has already been streamed.")
                yield  # pragma: no cover

        async def go():
            await RealModelClient._read_stream_frames(_Stream())

        try:
            asyncio.run(go())
        except Exception as exc:  # noqa: BLE001 -- the point is WHICH one
            self.assertIsInstance(
                exc, ConnectionResetError,
                "the kernel reported a %s, which hides the connection that "
                "died: the first error is the one that happened"
                % type(exc).__name__)
            return
        self.fail("the body could not be read and the kernel reported "
                  "nothing at all")

    def test_the_iterator_is_still_the_way_out(self) -> None:
        """THE OLD CASE (v2.2.161). A body that cannot be read directly is
        read through the SDK's iterator, and the answer still arrives."""
        from agentkernel.model_client import RealModelClient

        class _Response:
            async def aread(self):
                raise RuntimeError("the content has already been streamed")

        class _Stream:
            def __init__(self):
                self.response = _Response()

            def __aiter__(self):
                return self._gen()

            async def _gen(self):
                yield {"choices": [{"delta": {"content": "hi"}}]}

        async def go():
            return await RealModelClient._read_stream_frames(_Stream())

        frames = asyncio.run(go())
        self.assertEqual(1, len(frames))
        self.assertEqual("hi", frames[0]["choices"][0]["delta"]["content"])


if __name__ == "__main__":
    unittest.main()
