"""v2.2.304: A PLAN THAT CANNOT FIT MUST NOT BE ASKED FOR.

Found LIVE on the deployed v2.2.303 build, on the customer's own job.

THE LIVE JOB. LumiGreet (thread ``027ce8afc2bc``, job
``3f32a037-69d7-46e7-a3ca-e19aa165bfc4``), fresh run on v2.2.303. The CEO
asked the CFO and Sales for a view, the barrier completed, and the HARNESS
auto-delegated to the COO. The delegation said::

    The original brief is included below in the `brief` field. Call
    `submit_plan(task_id, subtasks=[...])` ONCE with the full graph -- that
    atomic tool creates all subtasks and dispatches them to workers in one
    shot.

and the COO's card said the same thing, with a shape::

    "spec": {"brief": <full brief>, "shared_brief": <identical in every
             subtask>, "assignment": ..., "requirements": ..., ...}

THE ARITHMETIC THAT KILLED THE JOB. The brief is 5,936 characters and the
brief declares TWENTY-EIGHT files. So the plan the COO was told to send was
one tool call carrying the brief twenty-eight times and the shared brief
twenty-eight times -- about 240 KB of JSON in a single tool call.

THE MODEL TRIED. The COO's model call took 117.8 seconds (the trace:
``MiniMax-M3.1-Flash``, 1795289570 -> 1795289688) and came back with a
tool call whose arguments were EMPTY::

    {"tool": "submit_plan", "args": {},
     "result": {"error": "submit_plan requires a non-empty 'subtasks' list",
                "note": "This task has no failed piece, so there is no
                         replacement to plan. Call submit_plan with the
                         pieces the brief needs."}}

THE KERNEL LOST THE ARGUMENTS. Every tool-call parser in the kernel reads
the provider's arguments string with ``json.loads`` inside a bare
``except: arguments = {}``. A call whose arguments did not survive as JSON
became an EMPTY DICT -- indistinguishable from a call that never carried
anything -- and the raw text was thrown away, so nothing downstream could
say what had actually arrived.

THE REFUSAL LIED. It said "This task has no failed piece, so there is no
replacement to plan." The job owed TWENTY-EIGHT files. There was a great
deal to plan, and the refusal named none of it. So the COO read the answer
as "there is nothing to do here" and did the only thing left: it read
files. Seven ``read_file`` calls, four of them errors (``.`` is a folder,
``README.md`` is not there, ``scratch/`` is a folder, ``jobs/`` is a
folder), and the stuck detector ended the turn::

    v3 stuck-on-errors: 4 consecutive error results
    (COO could not make progress: think_and_act exited via stuck detection
     with no tool calls completed. Auto-failing the request.)

THE JOB NEVER STARTED. ``3f32a037`` is still ``coo_assigned`` with ZERO
pieces, an empty workspace, and no deliverable. The customer paid for a
job that never began.

THE RULES.

1. A refusal that says HOW TO FIX IT is a CORRECTION, not a dead end
   (v2.2.153). The empty-arguments refusal said neither what had happened
   nor what to do -- it named a dead end that was not there.
2. THE KERNEL OWNS WHAT IT ALREADY KNOWS. The job carries the brief. The
   COO does not have to type it twenty-eight times, and the kernel must
   not ask it to.
3. A PLAN IS THE CREW'S WORK DIVIDED UP (v2.2.232). Twenty-eight files is
   twenty-eight pieces' worth of work, and the COO must be able to plan it
   -- in one call or in several.

THE OLD CASES MUST KEEP WORKING.

* A job that declares NO files is locked after one call, and a second call
  is still refused as a duplicate (test_submit_plan_idempotent,
  test_turn_stop).
* A failed piece still gets its named replacement (v2.2.159).
* A plan that covers the brief in one call still locks the plan.
* A piece that carries its OWN brief keeps it.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

#: The twenty-eight files the LumiGreet brief declares. The live job's
#: contract, verbatim.
LUMIGREET_FILES = [
    "package.json", "package-lock.json",
    "frontend/index.html", "frontend/src/main.tsx", "frontend/src/App.tsx",
    "frontend/public/manifest.webmanifest", "frontend/public/sw.js",
    "backend/src/server.ts", "backend/src/routes.ts", "backend/src/domain.ts",
    "backend/src/config.ts", "backend/src/db.ts", "backend/src/worker.ts",
    "backend/src/scheduler.ts", "backend/src/push.ts",
    "backend/migrations/001_initial.sql", "infra/compose.production.yaml",
    "compose.yaml", ".env.example",
    "tests/unit/rules.test.ts", "tests/integration/api.test.ts",
    "tests/e2e/flows.spec.ts", "playwright.config.ts",
    ".github/workflows/ci.yml", ".github/workflows/deploy.yml",
    "README.md", "prompts/first-30.md", "docs/tone-guide.md",
]

#: The live brief, long enough that repeating it twenty-eight times is
#: what breaks the call.
LIVE_BRIEF = (
    "LumiGreet is a production web app.\n\n"
    "WHAT TO BUILD\nA React/Vite PWA front end, a Fastify API, PostgreSQL "
    "with migrations, a Docker compose stack, a test suite and CI.\n\n"
    "QUALITY BAR\n0.90. The deliverable is judged against it.\n\n"
    + ("The customer asked for a real product with a real backend, a real "
       "database and real tests. " * 120)
)


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _V2304Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "LumiGreet: build the working web app",
            spec={"text": LIVE_BRIEF,
                  "deliverable_spec": {
                      "required_files": list(LUMIGREET_FILES),
                      "entry": "compose.yaml",
                  },
                  "quality_bar": 0.9},
            created_by="OWNER")
        self.task.transition(TaskState.COO_ASSIGNED, by="kernel")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = "c1"
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get
        for role in ("OWNER", "COO", "Programmer", "Writer", "Integrator",
                     "Copywriter", "Designer"):
            self.bus.subscribe(role)
        self.ctx = ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None,
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    # -- helpers -------------------------------------------------------
    def _plan_raw(self, args: dict) -> dict:
        """submit_plan with EXACTLY these arguments -- no more."""
        from agentkernel.tools import _submit_plan
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_submit_plan.fn(args, self.ctx))
        finally:
            loop.close()

    def _plan(self, items: list) -> dict:
        return self._plan_raw({"task_id": self.task.id, "subtasks": items})

    def _item(self, name: str, role: str = "Programmer",
              final: bool = False, brief: str = "",
              shared_brief: str = "") -> dict:
        spec = {"assignment": "write %s" % name,
                "output_path": "jobs/%s/%s" % (self.task.id, name)}
        if brief:
            spec["brief"] = brief
        if shared_brief:
            spec["shared_brief"] = shared_brief
        return {"title": "Build %s" % name, "assigned_to": role,
                "depends_on": [], "final": final, "spec": spec}

    def _pieces(self) -> list:
        return list(self.store.all_subtasks(parent_id=self.task.id))

    def _piece_for(self, name: str):
        for s in self._pieces():
            path = str((s.spec or {}).get("output_path") or "")
            if path.endswith("/" + name):
                return s
        return None


class TestTheRefusalTellsTheTruth(_V2304Base):
    """THE live defect: the refusal said there was nothing to plan."""

    def test_a_call_with_no_arguments_at_all_is_refused_by_saying_so(self):
        """The live call was `submit_plan` with `args: {}`.

        The refusal must say the arguments were EMPTY. It must not say the
        job has nothing to plan -- the job declares twenty-eight files.
        """
        out = self._plan_raw({})

        self.assertEqual(out.get("refused"), "no_arguments",
                         "the refusal must name what actually happened "
                         "(got: %r)" % (out,))
        blob = "%s %s" % (out.get("error") or "", out.get("note") or "")
        self.assertIn("no arguments", blob.lower(),
                      "the refusal must SAY the arguments were empty "
                      "(got: %r)" % (out,))
        self.assertNotIn("no failed piece", blob.lower(),
                         "the refusal must not blame a failed piece that "
                         "does not exist (got: %r)" % (out,))

    def test_a_call_with_no_subtasks_key_is_not_the_same_as_no_arguments(self):
        """`{}` and `{"task_id": ...}` are different facts."""
        out = self._plan_raw({"task_id": self.task.id})

        self.assertEqual(out.get("refused"), "no_subtasks",
                         "the refusal must name what actually happened "
                         "(got: %r)" % (out,))
        blob = "%s %s" % (out.get("error") or "", out.get("note") or "")
        self.assertNotIn("no arguments", blob.lower(),
                         "arguments DID arrive (got: %r)" % (out,))

    def test_an_empty_subtasks_list_is_its_own_refusal(self):
        """An empty list is not an empty call."""
        out = self._plan_raw({"task_id": self.task.id, "subtasks": []})

        self.assertEqual(out.get("refused"), "empty_subtasks",
                         "the refusal must name what actually happened "
                         "(got: %r)" % (out,))

    def test_the_refusal_names_the_files_the_brief_declares(self):
        """The way out must carry the SIZE of the job."""
        out = self._plan_raw({})

        blob = "%s %s" % (out.get("error") or "", out.get("note") or "")
        self.assertIn("28", blob,
                      "the refusal must name how many files the brief "
                      "declares (got: %r)" % (out,))

    def test_the_refusal_says_the_brief_is_already_in_the_job(self):
        """The COO must not type the brief twenty-eight times."""
        out = self._plan_raw({})

        blob = "%s %s" % (out.get("error") or "", out.get("note") or "")
        self.assertIn("brief", blob.lower(),
                      "the refusal must talk about the brief (got: %r)"
                      % (out,))
        self.assertTrue(
            "already" in blob.lower() or "kernel" in blob.lower(),
            "the refusal must say the kernel already holds the brief "
            "(got: %r)" % (out,))


class TestThePlanHasToFit(_V2304Base):
    """THE KERNEL OWNS WHAT IT ALREADY KNOWS."""

    def test_the_kernel_gives_every_piece_the_jobs_brief(self):
        """The piece's worker must still see the brief.

        The COO does not have to write it -- the job carries it, and the
        kernel hands it to every piece. That is the difference between a
        20 KB plan and a 240 KB one.
        """
        self._plan([self._item("package.json"), self._item("README.md")])

        for name in ("package.json", "README.md"):
            piece = self._piece_for(name)
            self.assertIsNotNone(piece, "the piece for %s must exist" % name)
            self.assertEqual(
                (piece.spec or {}).get("brief"), LIVE_BRIEF.strip(),
                "the kernel must give the piece the job's brief -- the COO "
                "must not have to repeat it")

    def test_a_piece_that_carries_its_own_brief_keeps_it(self):
        """The old case: a piece that says its own brief keeps it."""
        mine = "MY OWN BRIEF for this one piece"
        self._plan([self._item("package.json", brief=mine)])

        piece = self._piece_for("package.json")
        self.assertEqual((piece.spec or {}).get("brief"), mine,
                         "a piece that carries its own brief keeps it")

    def test_the_shared_brief_is_written_once_and_reaches_every_piece(self):
        """The shared brief is ONE thing, written once.

        The COO was told to repeat it in every subtask; the kernel copies
        it into every piece instead.
        """
        shared = "One voice, one terminology, one set of facts."
        self._plan([
            self._item("package.json", shared_brief=shared),
            self._item("README.md"),
            self._item("compose.yaml"),
        ])

        for name in ("package.json", "README.md", "compose.yaml"):
            piece = self._piece_for(name)
            self.assertIsNotNone(piece, "the piece for %s must exist" % name)
            self.assertEqual((piece.spec or {}).get("shared_brief"), shared,
                             "the shared brief must reach EVERY piece -- it "
                             "is written once")


class TestThePlanMayBeSubmittedInBatches(_V2304Base):
    """A plan of twenty-eight files must be plannable."""

    def test_a_second_call_may_add_the_files_the_first_call_left_out(self):
        """The plan lock waits for the plan that COVERS the brief."""
        first = self._plan([self._item("package.json")])
        self.assertTrue(first.get("submitted"),
                        "the first batch must be accepted (got: %r)" % (first,))

        second = self._plan([self._item("package-lock.json")])

        self.assertFalse(second.get("already_submitted"),
                         "a call that adds a file the brief still owes is a "
                         "BATCH, not a duplicate (got: %r)" % (second,))
        self.assertIsNotNone(self._piece_for("package-lock.json"),
                             "the second batch must create its piece "
                             "(got: %r)" % (second,))

    def test_a_second_call_with_the_same_files_does_not_duplicate_them(self):
        """A batch may only add files. It may not repeat one."""
        self._plan([self._item("package.json")])

        second = self._plan([self._item("package.json")])

        self.assertTrue(second.get("already_submitted"),
                        "the same file twice is a duplicate, not a batch "
                        "(got: %r)" % (second,))
        self.assertEqual(len(self._pieces()), 1,
                         "the duplicate call must not create a second owner "
                         "for the same file")

    def test_the_result_says_how_many_files_are_still_owed(self):
        """The COO must know the plan is not finished."""
        out = self._plan([self._item("package.json")])

        owed = out.get("owed_files")
        self.assertIsNotNone(owed,
                             "the result must say what the brief still owes "
                             "(got: %r)" % (out,))
        self.assertEqual(len(owed), 27,
                         "27 of the 28 files are still owed after one piece "
                         "(got: %r)" % (out,))
        self.assertIn("compose.yaml", owed,
                      "the owed files must be named (got: %r)" % (out,))

    def test_the_turn_is_not_over_while_the_brief_is_not_covered(self):
        """The kernel must not end the COO's turn on a partial plan."""
        out = self._plan([self._item("package.json")])

        self.assertIs(out.get("plan_complete"), False,
                      "the plan is NOT complete -- the turn must go on "
                      "(got: %r)" % (out,))

    def test_the_shipper_may_come_in_a_batch_of_its_own(self) -> None:
        """The shipper owns no file of the set, so it comes last.

        It may be planned on its own once every file is owned -- and it
        must be, or the job has no shippable piece at all.
        """
        items = [self._item(name) for name in LUMIGREET_FILES]
        first = self._plan(items)
        self.assertTrue(first.get("submitted"),
                        "the first plan must be accepted (got: %r)" % (first,))

        shipper = {
            "title": "Package the customer set",
            "assigned_to": "Integrator",
            "depends_on": [],
            "final": True,
            "spec": {"assignment": "package the set",
                     "output_path": "jobs/%s/" % self.task.id},
        }
        second = self._plan([shipper])

        self.assertFalse(second.get("already_submitted"),
                         "the shipper may come in a batch of its own once "
                         "every file is owned (got: %r)" % (second,))
        self.assertIsNotNone(self._piece_for("compose.yaml"),
                             "the entry must still have its own owner")

    def test_a_plan_that_covers_the_brief_is_complete(self):
        """One call that covers everything is still one call."""
        items = [self._item(name) for name in LUMIGREET_FILES[:-1]]
        items.append(self._item(LUMIGREET_FILES[-1], final=True))
        out = self._plan(items)

        self.assertTrue(out.get("submitted"), "the plan must be accepted")
        self.assertTrue(out.get("plan_complete"),
                        "a plan that covers the brief is complete "
                        "(got: %r)" % (out,))


class TestTheRawArgumentsSurvive(_V2304Base):
    """THE ARGUMENTS MUST NOT BE THROWN AWAY."""

    def test_an_empty_object_is_not_an_action(self) -> None:
        """v2.2.155 must still hold: an empty call is not an answer.

        A cut-off answer that produced a call with no arguments must
        make the chain move on, not be accepted as an answer.
        """
        from agentkernel.model_client import (ModelResponse, ToolCall,
                                              _has_usable_action)
        call = ToolCall(name="submit_plan", arguments={})
        setattr(call, "raw_arguments", "{}")
        resp = ModelResponse(text="", tool_calls=[call])

        self.assertFalse(
            _has_usable_action(resp),
            "a call whose arguments are an empty object carries nothing "
            "(got: %r)" % (resp,))

    def test_arguments_that_did_not_parse_are_still_an_action(self) -> None:
        """The model TRIED to act. The refusal must be able to say so."""
        from agentkernel.model_client import (ModelResponse, ToolCall,
                                              _has_usable_action)
        call = ToolCall(name="submit_plan", arguments={})
        setattr(call, "raw_arguments",
                '{"subtasks": [{"title": "Build it"')
        resp = ModelResponse(text="", tool_calls=[call])

        self.assertTrue(
            _has_usable_action(resp),
            "arguments that arrived and did not parse are an ACTION -- the "
            "model tried to act (got: %r)" % (resp,))

    def test_the_parser_keeps_the_text_it_could_not_read(self) -> None:
        """The raw text is the evidence."""
        from agentkernel import model_client
        parse = getattr(model_client, "_parse_tool_arguments", None)
        self.assertIsNotNone(
            parse,
            "the kernel must have a parser that KEEPS the text it could "
            "not read (got: %r)" % (getattr(model_client,
                                             "_parse_tool_arguments", None),))
        raw = '{"subtasks": [{"title": "Build it"'

        parsed, kept = parse(raw)

        self.assertEqual(parsed, {},
                         "text that is not JSON carries no arguments")
        self.assertEqual(kept, raw,
                         "the text the kernel could not read must be kept")

    def test_the_refusal_does_not_count_against_the_model(self) -> None:
        """THE PROTECTION. The refusal is not a failure of the model.

        Live, on the deployed v2.2.303 build: the COO's empty call was
        refused, the COO read files instead, four errors in a row, and
        the stuck detector ended the turn -- "could not make progress".
        The refusal must carry the marker that keeps it out of the
        stuck-on-errors count.
        """
        from agentkernel.agent import _counts_as_stuck_error
        out = self._plan_raw({})

        self.assertTrue(out.get("refused"),
                        "the refusal must carry the refused marker "
                        "(got: %r)" % (out,))
        self.assertFalse(
            _counts_as_stuck_error(out),
            "a refusal that says what to do is not the model being stuck "
            "(got: %r)" % (out,))


class TestTheOldCasesStillHold(_V2304Base):
    """A change that widens a feature must also prove the old case works."""

    def test_a_job_with_no_declared_files_is_locked_after_one_call(self):
        """The plan lock still locks a job that declares nothing.

        This is the old behaviour that test_submit_plan_idempotent and
        test_turn_stop depend on.
        """
        self.task.spec = {"brief": "b"}
        self.store.save(self.task)

        first = self._plan([self._item("package.json")])
        self.assertTrue(first.get("submitted"))
        self.assertTrue(self.bus.is_plan_locked(self.task.id))

        second = self._plan([self._item("package-lock.json")])
        self.assertTrue(second.get("already_submitted"),
                        "a job with nothing owed is locked after one call "
                        "(got: %r)" % (second,))
        self.assertEqual(len(self._pieces()), 1,
                         "the refused call must not create a piece")

    def test_a_failed_piece_still_gets_its_named_replacement(self):
        """v2.2.159: the empty-plan refusal still carries the way out."""
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build index.html (revision 3)",
            spec={"brief": "b", "assignment": "a",
                  "output_path": "jobs/%s/index.html" % self.task.id},
            final=True)
        sub.transition(SubtaskState.RUNNING, by="COO")
        sub.transition(SubtaskState.IN_QC, by="worker")
        sub.transition(SubtaskState.FAILED, by="QC", note="REAL DEFECT")
        sub.last_verdict = "fail"
        sub.last_notes = "REAL DEFECT"
        self.store.save_subtask(sub)

        out = self._plan_raw({"task_id": self.task.id, "subtasks": []})

        self.assertTrue(out.get("correctable"),
                        "a failed piece must still make the refusal a "
                        "CORRECTION (got: %r)" % (out,))
        self.assertEqual(out.get("failed_subtask_ids"), [sub.id],
                         "the refusal must still name the failed piece")
        self.assertTrue(out.get("replacements"),
                        "the refusal must still carry the replacement")

    def test_a_plan_with_a_bad_role_is_still_refused_by_role(self):
        """v2.2.163: the refusal names the roles the company staffs."""
        out = self._plan([{"title": "Build it", "assigned_to": "Architect",
                           "depends_on": [], "final": False,
                           "spec": {"assignment": "x"}}])

        self.assertEqual(out.get("refused"), "plan_role_no_agent",
                         "the refusal must still name the missing role "
                         "(got: %r)" % (out,))
        self.assertIn("Architect", str(out.get("error") or ""),
                      "the refusal must still name the role that has no "
                      "agent (got: %r)" % (out,))


if __name__ == "__main__":
    unittest.main()
