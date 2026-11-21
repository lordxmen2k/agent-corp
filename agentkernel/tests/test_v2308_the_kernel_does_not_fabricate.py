"""v2.2.308: THE KERNEL DOES NOT FABRICATE A DELIVERABLE IT CANNOT PRODUCE.

Found LIVE, on the customer's own job, on the build that ships.

THE JOB'S ENTRY WAS A MARKDOWN DRAFT.

The customer's LumiGreet job (44c4247c) on the deployed v2.2.307 build.
The Integrator stalled, the force-progress gate took over, and the kernel
composed a deliverable -- and wrote it into the job's ENTRY:

    > **Kernel note:** the Integrator iterated without producing a
    > deliverable, so the orchestrator's force-progress gate composed this
    > structured draft from the brief. ...
    ## Draft
    <Draft the integrator deliverable here. Expand the brief above into
    the requested artifact.>

``compose.yaml``. A file whose NAME promises YAML and whose content is
markdown with a placeholder in it.

THE RULES.

1. v2.2.70 ALREADY SAID IT: "a kernel-written 'app.js' is a fake
   deliverable, and a fake deliverable is worse than no deliverable,
   because it ships." But the rule was keyed on the ROLE (Programmer,
   Engineer) and not on the ARTIFACT -- and the Integrator is not a code
   worker, so the rule did not apply to it.
2. THE KERNEL COMPOSES MARKDOWN, SO IT MAY WRITE MARKDOWN INTO A PROSE
   DELIVERABLE AND INTO NOTHING ELSE. A ``.yaml``, ``.ts``, ``.html``,
   ``.sql``, ``.json`` or ``.svg`` file gets no draft.
3. THE ENTRY IS NOT THE KERNEL'S TO WRITE. v2.2.302: the shipper of a
   packaged job owns the PACKAGE, and the entry belongs to the piece
   that WRITES it. So the fallback does not fall back to the job's
   declared entry.
4. THE KERNEL DOES THE TWO THINGS IT CAN DO HONESTLY: the work is on
   disk -> hand it to the reviewer; the work is NOT on disk -> say so
   plainly, with the exact path, and let the worker's next turn do the
   work.

THE OLD CASES MUST KEEP WORKING.

* A PROSE deliverable still gets the kernel's speculative draft.
* A worker whose file IS on disk still has it handed to the QC.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.model_client import ModelResponse  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _Usage:
    input_tokens = 1
    output_tokens = 1
    total_tokens = 2


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""

    def is_over_budget(self):
        return False

    def summary(self):
        return {}


class _ProseModel:
    """A model that answers with prose and never calls a tool.

    The worker does no work, so the force-progress gate concludes the
    worker is stuck and takes over.
    """

    def __init__(self) -> None:
        self.calls: list = []

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        return ModelResponse(
            text='{"action": "respond", "message": "I looked at it."}',
            model="m", usage=_Usage(),
        )


class _V2308Base(unittest.TestCase):
    ROLE = "Integrator"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_dir = self.base / "workspace" / "jobs" / "job-1"
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self._old_cap = os.environ.get("AGENT_MAX_JOB_TAKEOVERS")
        os.environ["AGENT_MAX_JOB_TAKEOVERS"] = "3"

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id="job-1", title="t",
            spec={"output_path": "jobs/job-1/out.md", "brief": "write the thing"},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id="job-1", assigned_to=self.ROLE, title="t",
            spec={"output_path": "jobs/job-1/out.md"}, final=True)
        self.store.save_subtask(self.sub)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        if self._old_cap is None:
            os.environ.pop("AGENT_MAX_JOB_TAKEOVERS", None)
        else:
            os.environ["AGENT_MAX_JOB_TAKEOVERS"] = self._old_cap
        self.tmp.cleanup()

    # -- helpers -------------------------------------------------------
    def _piece_file(self, path: str) -> None:
        self.sub.spec = {"output_path": path}
        self.store.save_subtask(self.sub)

    def _job_spec(self, **spec) -> None:
        base = {"output_path": "jobs/job-1/out.md",
                "brief": "write the thing"}
        base.update(spec)
        self.task.spec = base
        self.store.save(self.task)

    def _drive(self, model=None, iters: int = 6):
        from agentkernel.bus import MessageBus

        model = model or _ProseModel()
        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        cfg = AgentConfig(
            role=self.ROLE, company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="m")
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=_Meter(), model_client=model)
        ag.current_task_id = "job-1"
        ag.current_subtask_id = self.sub.id
        ag._model_iters_on_task = iters
        event = Message.new(
            from_role="HARNESS", to_role=self.ROLE, kind=MessageKind.REQUEST,
            body={"text": "do the work", "task_id": "job-1",
                  "subtask_id": self.sub.id},
            task_id="job-1", company_id=self.cid)
        result = asyncio.run(ag.think_and_act(event))
        return ag, result, bus

    def _on_disk(self, name: str) -> bool:
        return (self.job_dir / name).exists()

    def _read(self, name: str) -> str:
        p = self.job_dir / name
        if not p.exists():
            return ""
        return p.read_text(encoding="utf-8", errors="replace")


class TestTheFormatDecides(_V2308Base):
    """Rule 2: the kernel composes markdown, so it writes prose only."""

    def test_the_reader_knows_prose_from_the_rest(self):
        import agentkernel.agent as agent_mod
        # The reader is looked up with ``getattr`` on purpose: this file
        # must fail on ASSERTIONS on the tree that predates the fix, not on
        # an import.
        may = getattr(agent_mod, "_may_fabricate_a_deliverable", None)
        self.assertIsNotNone(
            may,
            "the kernel has no reader of 'may the kernel write a draft "
            "here' -- agent._may_fabricate_a_deliverable is missing")
        for prose in ("jobs/job-1/out.md", "jobs/job-1/out.txt",
                      "jobs/job-1/out.markdown"):
            self.assertTrue(may(prose), prose)
        for not_prose in ("jobs/job-1/compose.yaml", "jobs/job-1/server.ts",
                          "jobs/job-1/index.html", "jobs/job-1/001_initial.sql",
                          "jobs/job-1/package.json", "jobs/job-1/logo.svg",
                          "jobs/job-1/Makefile", "jobs/job-1/"):
            self.assertFalse(may(not_prose), not_prose)

    def test_a_yaml_deliverable_gets_no_draft(self):
        """THE FIX. The live failure, exactly."""
        self._piece_file("jobs/job-1/compose.yaml")
        self._job_spec(output_path="jobs/job-1/compose.yaml")
        self._drive()
        self.assertFalse(
            self._on_disk("compose.yaml"),
            "the kernel wrote a markdown draft into compose.yaml: %r"
            % self._read("compose.yaml")[:200])

    def test_a_code_deliverable_gets_no_draft(self):
        self._piece_file("jobs/job-1/backend/src/server.ts")
        self._job_spec(output_path="jobs/job-1/backend/src/server.ts")
        self._drive()
        # The path is NESTED, so the file would land under backend/src/ --
        # the assertion has to look there, or it passes for the wrong
        # reason.
        self.assertFalse(self._on_disk("backend/src/server.ts"),
                         "the kernel wrote a draft into a source file")
        self.assertEqual("", self._read("backend/src/server.ts"),
                         "the kernel wrote a draft into a source file")

    def test_the_worker_is_told_to_write_it_itself(self):
        """Rule 4: the kernel says so plainly, with the exact path."""
        self._piece_file("jobs/job-1/compose.yaml")
        self._job_spec(output_path="jobs/job-1/compose.yaml")
        _ag, result, _bus = self._drive()
        asks = [m for m in (result.new_messages or [])
                if getattr(m, "to_role", "") == self.ROLE]
        self.assertTrue(asks, "the worker must be asked to write the file")
        body = getattr(asks[-1], "body", {}) or {}
        self.assertIn("compose.yaml", str(body.get("text") or ""))


class TestTheEntryIsNotTheKernelsToWrite(_V2308Base):
    """Rule 3: the entry belongs to the piece that WRITES it."""

    def test_the_job_entry_is_not_written_by_the_kernel(self):
        """THE LIVE FAILURE. The Integrator had no file of its own, so the
        fallback reached for the job's declared entry -- ``compose.yaml``
        -- and wrote a markdown draft into it."""
        self._piece_file("")
        self._job_spec(
            output_path="",
            deliverable_spec={"required_files": ["compose.yaml",
                                                 "backend/src/server.ts"],
                              "entry": "compose.yaml"})
        self._drive()
        self.assertFalse(
            self._on_disk("compose.yaml"),
            "the kernel wrote the job's ENTRY: %r"
            % self._read("compose.yaml")[:200])

    def test_a_piece_with_no_file_writes_nothing_at_all(self):
        self._piece_file("")
        self._job_spec(output_path="",
                       deliverable_spec={"required_files": ["out.md"],
                                         "entry": "out.md"})
        self._drive()
        self.assertFalse(self._on_disk("out.md"),
                         "the kernel wrote a file nobody asked for")


class TestTheShapeOfTheJobDecidesTheOwner(_V2308Base):
    """v2.2.125 vs v2.2.302: ONE deliverable, or a SET with an entry.

    The two rules collided and both were right, about DIFFERENT jobs:

      * v2.2.125 -- a job that declares ONE file has no set and no other
        owner, so that file is the piece that delivers the job, and the
        fallback may write it;
      * v2.2.302 -- a job that declares a SET has an entry, and the entry
        belongs to the piece that WRITES it, so no other piece (and not
        the kernel) may write it.
    """

    def test_the_reader_tells_a_package_from_a_single_deliverable(self):
        import agentkernel.tools as tools_mod
        # ``getattr`` on purpose: this file must fail on ASSERTIONS on the
        # tree that predates the fix, not on an import.
        is_package = getattr(tools_mod, "job_declares_a_package", None)
        self.assertIsNotNone(
            is_package,
            "the kernel has no reader of 'is this job a package' -- "
            "tools.job_declares_a_package is missing")
        self.assertFalse(
            is_package({"deliverable_filename": "kestrel-scope-proposal.md"}),
            "a job that declares ONE file is a single deliverable")
        self.assertFalse(is_package({}),
                         "a job that declares nothing is not a package")
        self.assertTrue(
            is_package({"deliverable_spec": {
                "required_files": ["a.md", "b.md"], "entry": "a.md"}}),
            "a job that declares a SET is a package")
        self.assertTrue(
            is_package({"deliverable_spec": {
                "required_files": ["a.md"], "entry": "a.md"}}),
            "a job with an ENTRY is a package, even with one file")

    def test_a_single_deliverable_job_still_gets_the_rescue(self):
        """v2.2.125 MUST KEEP WORKING. The old case, exactly."""
        self._piece_file("")
        self._job_spec(output_path="",
                       deliverable_filename="kestrel-scope-proposal.md")
        self._drive()
        self.assertTrue(
            self._on_disk("kestrel-scope-proposal.md"),
            "the kernel must still rescue a job that declares ONE file: "
            "the declared file is the piece that delivers the job")
        self.assertFalse(self._on_disk("deliverable.md"),
                         "the kernel must never invent deliverable.md")

    def test_the_customers_own_shape_writes_nothing(self):
        """THE LIVE SHAPE: 28 files, entry ``compose.yaml``."""
        self._piece_file("")
        self._job_spec(
            output_path="",
            deliverable_filename="compose.yaml",
            deliverable_spec={"required_files": ["compose.yaml",
                                                 "backend/src/server.ts",
                                                 "README.md"],
                              "entry": "compose.yaml"})
        self._drive()
        self.assertFalse(
            self._on_disk("compose.yaml"),
            "the kernel wrote the job's ENTRY: %r"
            % self._read("compose.yaml")[:200])
        self.assertFalse(self._on_disk("README.md"),
                         "the kernel wrote a file nobody owns")


class TestTheOldCasesStillHold(_V2308Base):
    """A PROSE deliverable still gets the kernel's speculative draft."""

    def test_a_prose_deliverable_still_gets_a_draft(self):
        self._piece_file("jobs/job-1/out.md")
        self._job_spec(output_path="jobs/job-1/out.md")
        self._drive()
        self.assertTrue(self._on_disk("out.md"),
                        "the prose draft is the old rescue and it must stay")
        text = self._read("out.md")
        self.assertIn("Kernel note", text,
                      "the draft must say that the kernel wrote it")

    def test_a_prose_deliverable_that_is_on_disk_is_handed_to_the_qc(self):
        """v2.2.70: never write over work that already exists."""
        (self.job_dir / "out.md").write_text("the real work\n",
                                             encoding="utf-8")
        self._piece_file("jobs/job-1/out.md")
        self._job_spec(output_path="jobs/job-1/out.md")
        self._drive()
        self.assertEqual(self._read("out.md"), "the real work\n",
                         "the kernel replaced the worker's real file")
        # The hand-over is published to the BUS, and the REVIEWER's answer
        # is the observable proof that the file reached it.
        sent = []
        log = self.root / "messages.jsonl"
        if log.exists():
            for line in log.read_text(encoding="utf-8",
                                      errors="replace").splitlines():
                try:
                    sent.append(json.loads(line))
                except Exception:
                    continue
        ruled = [m for m in sent
                 if str(m.get("from_role") or "") == "QC"
                 and "out.md" in json.dumps(m, default=str)]
        self.assertTrue(ruled,
                        "the file must reach the reviewer: %s" % sent[:3])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
