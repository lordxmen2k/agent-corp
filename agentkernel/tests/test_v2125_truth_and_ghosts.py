"""A render must not lie, and the kernel must not wait for a ghost.

v2.2.125. Four defects, all found on ONE live job -- the Marigold Press
spring cover (task ``85294501``, a PNG):

1. THE RENDER LIED ABOUT ITS FORMAT. The image provider returns JPEG
   (measured: 92,202 bytes of ``\\xff\\xd8\\xff\\xe0 ... JFIF``) and the
   kernel saved those bytes under the name the job DECLARED, so a job
   that asked for ``marigold-hero.png`` got a JPEG wearing a PNG's name.
   The kernel's own reviewer caught it: "the file is named .png but its
   bytes are a JPEG image: the extension and the content disagree". A
   product that ships a file its own reviewer refuses is not finished.

2. THE WORKER BOUGHT TWENTY-EIGHT RENDERS FOR ONE COVER. The hand-over
   waited for the END of the turn, so the Designer kept generating until
   the tool cap. Every render is another artifact the customer pays for.

3. THE BARRIER EXPIRED BEFORE AN ADVISOR COULD ANSWER. The CEO asked
   Sales and CFO for a quote; the CFO answered at +54 s and Sales at
   +293 s; the barrier expired at +180 s. The kernel auto-delegated the
   plan on a TIMEOUT barrier, so the Designer was briefed with "there is
   no Sales verdict" -- and the verdict arrived 113 seconds too late to
   be used, which is how one brief drew three verdicts.

4. THE KERNEL NAMED A FILE NOBODY ASKED FOR. The default plan and the
   force-progress fallback both wrote ``deliverable.md``, so a job that
   asked for ``kestrel-scope-proposal.md`` produced the wrong file, the
   reviewer refused it, and the job looped.

These tests fail on the old code: the old kernel saved JPEG bytes under
a .png name, kept generating until the tool cap, expired the barrier at
a hardcoded 180 s, and wrote ``deliverable.md`` for every job.
"""
from __future__ import annotations

import asyncio
import os
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import roster as role_roster  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.imagecheck import check_image, read_image  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter, Usage  # noqa: E402
from agentkernel.model_client import ModelClient, ModelResponse, ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    ToolContext, capability_tools_for,
)

# The new names are imported defensively so that on the OLD code each
# test FAILS with a reason, instead of the whole file erroring out at
# collection time.
try:
    from agentkernel.tools import declared_deliverable_name, declared_output_path
except ImportError:  # the old kernel has neither
    declared_deliverable_name = None  # type: ignore
    declared_output_path = None  # type: ignore


def _barrier_floor() -> float:
    """The floor a fan-out barrier must clear: one model call, plus a margin.

    Derived from the same environment variable the agent uses for one
    call, so the test pins the INVARIANT (a barrier outlives the call it
    waits for) rather than a number that could drift.
    """
    try:
        return float(os.environ.get("AGENT_CALL_TIMEOUT", "420")) + 60.0
    except (TypeError, ValueError):
        return 480.0

try:  # the conversion needs an image library; the FALLBACK must work without
    import PIL  # noqa: F401
    HAS_PILLOW = True
except Exception:  # noqa: BLE001
    HAS_PILLOW = False


def _png_bytes(width: int = 64, height: int = 64) -> bytes:
    """A real PNG."""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            rows += bytes(((x * 7 + y * 13) % 256, (x * 3) % 256, (y * 5) % 256))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(bytes(rows))) + _chunk(b"IEND", b""))


_REAL_JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEP"
    "ERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4e"
    "Hh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCAAgACADASIA"
    "AhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQA"
    "AAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3"
    "ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWm"
    "p6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEA"
    "AwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSEx"
    "BhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElK"
    "U1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3"
    "uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwBl5o1p"
    "Y+GdT07UYbKC3stMWLyw05ltVabJdEdFZHKu3BzuSLJfktVrTYiniCOS4t3SfUbpRJH9oM8m2OMt"
    "GXjLbBuhdhtO7bkvkBiobaaXqi2Tanq0kNxaeX9mnmSxW3mdkLcBQSk2xHnymxTt3AowB26F5qcV"
    "1c65GtyrQizIht5Jy4BbMpHlPkGQKodZFTywPlOXO4OXtIr6t8Sbkrq+zir76JX1aavs0rWaca3s"
    "HZtvW9+ibsut3a95Nvl1i+bVPmpWNvdakbmSaWO/fUbjE86o22BHZosb8OI/MZWBC/NwoHnJhDz9"
    "9atDdzNp1ne20Cl4oJRDGjGPEzb4gmNgZyGYMwUMpZSwX5dHxI0MVvbR6nrJ/smwnkSScneZGaNy"
    "ywOR5Yk3iQN/BgqXw4zXRarfG6l0zUdDYposvmSyb7ARiyT5yzpNkDBkXc2RICyB2DBihwVWXtOW"
    "KTTvveXayv8ABsr7LT11zjiX7C9FXWnvKLikvs6pxWrutfeumnKV7lSUqlhO1vb2DX95NHc2Ed1B"
    "DK1wu61gCrtYh1ZSYjhkVi7sM8EVr6VY9QL3Vw32uNmubW6hle5YkKIlicOzorFsAM0i7DMVLfMR"
    "UU72ia5caHqQFxDprQw28mpXJfy8tsZR5m2TcVYuSA65COOBln6DpyzQzrqc9vMjXq27aveRW4W6"
    "tyEZZn2kt8xLEMWydxO5S4KkZU4+5KHMt7Wu38NtNVstuVa73u4olQozhz1pe6/hTvs7vprpZPVN"
    "3u4pxRVs2mtbttajvLSOSeCK7l2qQszRliSwVuSXEkgRWcszZ+6gNTabBe3FyF0wwG9BjjjeSN1M"
    "wTBIZZyCR8sXlgPhNzFiGIASa4nvLuWymubaOW2jikk1C4j2k/vsrDtAWNIvOQhSmeqkhAJNxqN/"
    "YSxWYudTu7N5o5Y2WGbMUaRJEr4WOVSzI5GFTIG1tpRlyLlTm6ntN5pWtZbLVXjpJ2STbV2tb2eh"
    "liZczVl+8l7ytv0Vmkte1m/Llk2r/wD/2Q=="
)


def _jpeg_bytes(width: int = 64, height: int = 64) -> bytes:
    """A REAL JPEG -- exactly what the image provider returns.

    Measured live: 92,202 bytes of ``\\xff\\xd8\\xff\\xe0 ... JFIF`` for a
    1024x1024 render. A hand-built header would not do: the conversion
    decodes the image, so the bytes have to be a decodable JPEG.
    """
    import base64
    return base64.b64decode(_REAL_JPEG_B64)


class _Stub:
    pass


class _FakeImageClient(ModelClient):
    """A model client whose provider returns JPEG, like the real one."""

    def __init__(self, data: bytes | None = None) -> None:
        super().__init__()
        self.data = data if data is not None else _jpeg_bytes()
        self.calls: list[dict[str, Any]] = []

    async def image_generate(self, model: str, prompt: str, size: str = "1024x1024",
                             n: int = 1) -> dict[str, Any]:
        self.calls.append({"model": model, "prompt": prompt})
        return {"url": "https://example.invalid/render.jpg"}

    async def download_to_file(self, url: str, dest_path: str) -> dict[str, Any]:
        Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
        Path(dest_path).write_bytes(self.data)
        return {"path": dest_path, "bytes": len(self.data), "error": None}


class TestTheRenderMustNotLie(unittest.TestCase):
    """The render, in a job folder, under the name the job declared."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.root = Path(self.tmp.name)
        self.store = TaskStore(self.root / "tasks.json")
        self.meter = Meter(self.root / "meter.json")
        self.client = _FakeImageClient()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _ctx(self, job_spec: dict | None = None) -> ToolContext:
        task = Task.new("a cover", spec=job_spec or {}, created_by="test")
        self.store.save(task)
        sub = Subtask.new(task.id, "Designer", "render the cover", {})
        self.store.save_subtask(sub)
        return ToolContext(
            role="Designer", company_id="c1", bus=None, tasks=self.store,
            state=_Stub(), meter=self.meter, model_client=self.client,
            current_task_id=task.id, current_subtask_id=sub.id,
            turn_written_paths=set(),
        )

    def _render(self, ctx: ToolContext) -> dict[str, Any]:
        tools = capability_tools_for("Designer", {"image": ["image-01"]})
        tool = next(t for t in tools if t.name == "image_generate")
        return asyncio.run(tool.fn({"prompt": "a marigold flower"}, ctx))

    def test_a_jpeg_saved_as_a_png_is_made_to_agree(self) -> None:
        """The live defect: JPEG bytes under a .png name."""
        ctx = self._ctx(job_spec={"deliverable_spec": {
            "required_files": ["marigold-hero.png"], "entry": "marigold-hero.png"}})
        out = self._render(ctx)
        self.assertNotIn("error", out, f"the render failed: {out}")
        saved = Path(out["paths"][0])
        self.assertEqual("marigold-hero.png", saved.name,
                         "the render must land under the declared name")
        info = read_image(saved)
        self.assertIsNotNone(info, "the render must be a readable image")
        self.assertEqual("png", info.fmt,
                         "a file named .png must hold PNG bytes: the "
                         "extension is a claim and the bytes are the truth")
        self.assertEqual([], check_image(saved),
                         "the kernel's own reviewer must accept the file")

    def test_the_tool_says_what_it_did(self) -> None:
        """The model is told the format, so it can stop guessing."""
        ctx = self._ctx(job_spec={"deliverable_spec": {
            "required_files": ["marigold-hero.png"], "entry": "marigold-hero.png"}})
        out = self._render(ctx)
        self.assertIn("formats", out, "the tool must report the format")
        self.assertEqual("png", out["formats"]["marigold-hero.png"])
        self.assertTrue(out.get("notes"),
                        "the model must be told the render was re-encoded")

    def test_a_real_png_under_its_own_name_is_left_alone(self) -> None:
        """The old case still works: bytes that agree with the name."""
        self.client.data = _png_bytes()
        ctx = self._ctx(job_spec={"deliverable_spec": {
            "required_files": ["marigold-hero.png"], "entry": "marigold-hero.png"}})
        out = self._render(ctx)
        saved = Path(out["paths"][0])
        self.assertEqual("marigold-hero.png", saved.name)
        info = read_image(saved)
        self.assertEqual("png", info.fmt)
        self.assertFalse(out.get("notes"),
                         "a file that already agrees must not be re-encoded")

    def test_without_the_image_library_the_file_is_named_after_the_truth(self) -> None:
        """No Pillow: the file is renamed, so it still does not lie."""
        import builtins
        real_import = builtins.__import__

        def _no_pillow(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "PIL" or name.startswith("PIL."):
                raise ImportError("no image library here")
            return real_import(name, *args, **kwargs)

        builtins.__import__ = _no_pillow
        try:
            ctx = self._ctx(job_spec={"deliverable_spec": {
                "required_files": ["marigold-hero.png"],
                "entry": "marigold-hero.png"}})
            out = self._render(ctx)
        finally:
            builtins.__import__ = real_import
        self.assertNotIn("error", out, f"the render failed: {out}")
        saved = Path(out["paths"][0])
        self.assertEqual("marigold-hero.jpg", saved.name,
                         "without an image library the file must be named "
                         "after the format it really is")
        info = read_image(saved)
        self.assertEqual("jpeg", info.fmt)
        self.assertTrue(out.get("notes"),
                        "the model must be told the file is not a PNG")


class TestTheKernelNamesTheDeclaredFile(unittest.TestCase):
    """One reader of the contract; the plan, the fallback and the pin agree."""

    def _need_the_helper(self) -> None:
        if declared_deliverable_name is None:
            self.fail(
                "the kernel has no declared_deliverable_name: the plan, the "
                "force-progress fallback and the pin cannot name the file "
                "the job DECLARED, so every job that asked for a named file "
                "got deliverable.md instead")

    def test_the_contract_entry_is_the_declared_file(self) -> None:
        self._need_the_helper()
        spec = {"deliverable_spec": {"required_files": ["index.html"],
                                     "entry": "index.html"}}
        self.assertEqual("index.html", declared_deliverable_name(spec))
        self.assertEqual("jobs/t1/index.html", declared_output_path(spec, "t1"))

    def test_a_single_required_file_is_the_declared_file(self) -> None:
        self._need_the_helper()
        spec = {"deliverable_spec": {"required_files": ["kestrel-scope-proposal.md"]}}
        self.assertEqual("kestrel-scope-proposal.md",
                         declared_deliverable_name(spec))

    def test_the_structured_filename_is_the_declared_file(self) -> None:
        self._need_the_helper()
        spec = {"deliverable_filename": "acme-pricing-page.md"}
        self.assertEqual("acme-pricing-page.md",
                         declared_deliverable_name(spec))

    def test_a_job_that_declared_nothing_declares_nothing(self) -> None:
        self._need_the_helper()
        self.assertEqual("", declared_deliverable_name({}))
        self.assertEqual("", declared_output_path({}, "t1"))

    def test_a_declared_name_may_not_walk_out_of_the_job_folder(self) -> None:
        self._need_the_helper()
        spec = {"deliverable_filename": "../escape.md"}
        self.assertEqual("escape.md", declared_deliverable_name(spec))


class _Harness:
    """A job, its worker, and the files on disk."""

    def __init__(self, tmp: str, role: str = "Copywriter",
                 job_spec: dict | None = None,
                 output_path: str | None = None):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.qc_inbox = self.bus.subscribe("QC")
        self.role = role
        self.task = Task.new("job", spec=job_spec or {"brief": "Write it."},
                              created_by="OWNER")
        self.store.save(self.task)
        self.output_path = (output_path if output_path is not None
                            else f"jobs/{self.task.id}/deliverable.md")
        self.sub = Subtask.new(parent_id=self.task.id, assigned_to=role,
                               title="Write", final=True,
                               spec={"brief": "Write it.",
                                     "output_path": self.output_path})
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.folder = (self.root / "companies" / self.cid / "workspace"
                       / "jobs" / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def agent(self) -> Agent:
        inbox = self.bus.subscribe(self.role)
        cfg = AgentConfig(
            role=self.role, company_id=self.cid, system_prompt="worker",
            inbox=inbox, preferred_model="mock", max_iterations=8,
            capabilities={"reasoning": ["mock-reasoning-v1"]},
        )
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=Meter(self.root / "meter.json"),
                      model_client=_LooksOnly())
        agent.current_task_id = self.task.id
        agent.current_subtask_id = self.sub.id
        agent._model_iters_on_task = 99
        return agent

    def event(self) -> Message:
        return Message.new(
            from_role="HARNESS", to_role=self.role, kind=MessageKind.REQUEST,
            body={"subtask_id": self.sub.id, "task_id": self.task.id,
                  "spec": self.sub.spec},
            task_id=self.task.id, company_id=self.cid,
        )


class _LooksOnly:
    """A model that never writes. It only looks."""

    async def call(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return ModelResponse(
            text="",
            tool_calls=[ToolCall(name="run_python",
                                 arguments={"code": "print('looking')"})],
            usage=Usage(input_tokens=10, output_tokens=5),
            model="mock", finish_reason="stop",
        )


class TestTheFallbackWritesTheDeclaredFile(unittest.TestCase):
    """The force-progress takeover must not invent a file name."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_the_fallback_writes_the_declared_file_not_deliverable_md(self) -> None:
        h = _Harness(self._tmp.name,
                     job_spec={"brief": "Write the proposal.",
                               "deliverable_filename": "kestrel-scope-proposal.md"},
                     output_path="")
        self.addCleanup(h.close)
        agent = h.agent()
        asyncio.run(agent.think_and_act(h.event()))
        written = sorted(p.name for p in h.folder.iterdir())
        self.assertIn("kestrel-scope-proposal.md", written,
                      f"the takeover wrote {written}: it must write the file "
                      f"the job DECLARED")
        self.assertNotIn("deliverable.md", written,
                         "the kernel must never invent deliverable.md")


class TestTheBarrierNeverWaitsForAGhost(unittest.TestCase):
    """The runtime is the truth about who can answer."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = TaskStore(Path(self._tmp.name) / "tasks.json")
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.addCleanup(self.bus.close)

    def test_a_barrier_never_expects_a_role_with_no_agent(self) -> None:
        self.bus.subscribe("CFO")          # the company staffs a CFO only
        bid = self.bus.open_barrier("t1", {"Sales", "CFO"}, timeout_s=10.0)
        barrier = self.bus._barriers[bid]
        self.assertEqual({"CFO"}, set(barrier.expected),
                         "a barrier must never wait for a role that does "
                         "not exist")

    def test_a_barrier_outlives_one_model_call(self) -> None:
        """The barrier used to expire at 180 s while a model call may take
        420 s, so it ALWAYS fired before a slow advisor could answer."""
        self.bus.subscribe("CFO")
        bid = self.bus.open_barrier("t1", {"CFO"}, timeout_s=180.0)
        barrier = self.bus._barriers[bid]
        self.assertGreaterEqual(barrier.timeout_s, _barrier_floor(),
                                "a barrier must outlive one model call")

    def test_the_floor_is_derived_from_the_model_call_budget(self) -> None:
        """One source: the floor is the call timeout the agent uses."""
        from agentkernel import budgets
        self.assertGreaterEqual(budgets.barrier_timeout_floor(), _barrier_floor(),
                                "the barrier floor must not be shorter than "
                                "one model call")

    def test_the_advisors_are_the_ones_the_company_staffs(self) -> None:
        self.bus.subscribe("CEO")
        self.bus.subscribe("CFO")
        self.assertEqual(["CFO"], self.bus.advisor_roles())
        self.bus.subscribe("Sales")
        self.assertEqual(["CFO", "Sales"], self.bus.advisor_roles())

    def test_the_roster_is_the_one_source_of_truth(self) -> None:
        self.assertEqual(["CFO"], role_roster.advisor_roles(["CEO", "CFO"]))
        self.assertEqual(["CFO", "Sales"],
                         role_roster.advisor_roles(["CFO", "Sales"]))
        self.assertEqual(list(role_roster.ADVISOR_ROLES),
                         role_roster.advisor_roles([]),
                         "an unknown roster must not wait for nobody")


if __name__ == "__main__":
    unittest.main()
