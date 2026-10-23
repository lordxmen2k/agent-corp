"""A render must land under the name the JOB declared.

v2.2.124. ``image_generate`` saved every render as ``image-0.png`` -- the
number of renders so far. A job that asked for ``poster.png`` then failed
its OWN contract: the check looks for the DECLARED file, and the
Designer's tools carry no ``run_python``, so the worker could not copy or
rename a binary it did not write.

So the render is saved under the contract's entry file. These tests pin
that, and pin that the rest of the image path did not move: the tool
still returns the saved path, still meters the call, and still fails
when the provider fails.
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

from agentkernel.imagecheck import check_image  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import ModelClient  # noqa: E402
from agentkernel.task import Subtask, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    ToolContext, capability_tools_for,
)


def _png_bytes(width: int = 64, height: int = 64) -> bytes:
    """A real PNG -- the QC refuses bytes that are not one."""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    rows = bytearray()
    for y in range(height):
        rows.append(0)                       # filter: none
        for x in range(width):
            rows += bytes(((x * 7 + y * 13) % 256,
                           (x * 3) % 256,
                           (y * 5) % 256))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(bytes(rows)))
            + _chunk(b"IEND", b""))


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _FakeImageClient(ModelClient):
    """A model client that renders an image without a provider."""

    def __init__(self, error: str = "") -> None:
        super().__init__()
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def image_generate(self, model: str, prompt: str, size: str = "1024x1024",
                             n: int = 1) -> dict[str, Any]:
        self.calls.append({"model": model, "prompt": prompt,
                           "size": size, "n": n})
        if self.error:
            return {"error": self.error}
        return {"url": "https://example.invalid/render.png"}

    async def download_to_file(self, url: str, dest_path: str) -> dict[str, Any]:
        data = _png_bytes()
        Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
        Path(dest_path).write_bytes(data)
        return {"path": dest_path, "bytes": len(data), "error": None}


class TestTheRenderLandsUnderTheDeclaredName(unittest.TestCase):
    """The Designer's render, in a job folder."""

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

    def _job(self, job_spec: dict | None = None,
             subtask_spec: dict | None = None) -> tuple[Task, ToolContext]:
        """A job, its Designer's subtask, and the context that runs them."""
        task = Task.new("a poster", spec=job_spec or {}, created_by="test")
        self.store.save(task)
        sub = Subtask.new(task.id, "Designer", "render the poster",
                          subtask_spec or {})
        self.store.save_subtask(sub)
        ctx = ToolContext(
            role="Designer", company_id="c1", bus=None, tasks=self.store,
            state=_Stub(), meter=self.meter, model_client=self.client,
            current_task_id=task.id, current_subtask_id=sub.id,
            turn_written_paths=set(),
        )
        return task, ctx

    def _job_folder(self, task: Task) -> Path:
        return (self.root / "companies" / "c1" / "workspace" / "jobs" / task.id)

    def _render(self, ctx: ToolContext) -> dict[str, Any]:
        tools = capability_tools_for("Designer", {"image": ["image-01"]})
        tool = next(t for t in tools if t.name == "image_generate")
        return asyncio.run(tool.fn(
            {"prompt": "a poster of a coffee bag on a walnut table"}, ctx))

    # -- the render's NAME ----------------------------------------------

    def test_the_render_is_saved_under_the_name_the_job_declared(self) -> None:
        """A job that asked for poster.png must get poster.png."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["poster.png"], "entry": "poster.png"}})
        out = self._render(ctx)
        self.assertNotIn("error", out, f"the render failed: {out}")
        saved = Path(out["paths"][0])
        self.assertEqual(saved.name, "poster.png",
                         "the render was saved under a name the job did "
                         "not ask for")
        self.assertTrue(saved.is_file(), "the render was not written")

    def test_the_designer_own_contract_names_the_render_too(self) -> None:
        """The subtask's own spec carries the contract as often as the
        job's does, and both must land the same way."""
        task, ctx = self._job(subtask_spec={"deliverable_spec": {
            "required_files": ["hero.png"], "entry": "hero.png"}})
        out = self._render(ctx)
        self.assertNotIn("error", out, f"the render failed: {out}")
        self.assertEqual(Path(out["paths"][0]).name, "hero.png")

    def test_a_single_declared_file_is_the_render(self) -> None:
        """No entry named, one file asked for: that file IS the render."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["banner.png"]}})
        out = self._render(ctx)
        self.assertNotIn("error", out, f"the render failed: {out}")
        self.assertEqual(Path(out["paths"][0]).name, "banner.png")

    def test_without_a_contract_the_old_name_stays(self) -> None:
        """A job that declared nothing keeps the behaviour it had."""
        task, ctx = self._job()
        out = self._render(ctx)
        self.assertNotIn("error", out, f"the render failed: {out}")
        self.assertEqual(Path(out["paths"][0]).name, "image-0.png")

    # -- the render's PLACE ----------------------------------------------

    def test_the_reported_path_is_inside_the_job_folder(self) -> None:
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["poster.png"], "entry": "poster.png"}})
        out = self._render(ctx)
        saved = Path(out["paths"][0])
        self.assertEqual(saved.parent.resolve(), self._job_folder(task).resolve(),
                         "the render must land in the job folder")
        self.assertEqual(saved.name, "poster.png")

    def test_a_name_that_walks_out_of_the_job_folder_is_refused(self) -> None:
        """The declared name is the job's, not the tool's -- it may not
        write outside the job."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["../escape.png"], "entry": "../escape.png"}})
        out = self._render(ctx)
        self.assertNotIn("error", out, f"the render failed: {out}")
        saved = Path(out["paths"][0])
        self.assertEqual(saved.parent.resolve(), self._job_folder(task).resolve(),
                         "a render must never land outside the job folder")

    def test_the_named_file_is_still_a_real_image(self) -> None:
        """The QC refuses bytes that are not an image. Renaming the file
        must not change that."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["poster.png"], "entry": "poster.png"}})
        out = self._render(ctx)
        self.assertEqual(check_image(out["paths"][0]), [],
                         "the renamed render is not an image the QC accepts")

    # -- the rest of the image path did not move -------------------------

    def test_the_tool_still_returns_the_saved_path(self) -> None:
        task, ctx = self._job()
        out = self._render(ctx)
        self.assertIn("paths", out)
        self.assertTrue(Path(out["paths"][0]).is_file())

    def test_the_call_is_still_metered(self) -> None:
        task, ctx = self._job()
        self._render(ctx)
        self.assertGreater(self.meter.snapshot()["credits"], 0.0,
                           "a render that is not metered is a free render")

    def test_a_provider_failure_is_still_a_failure(self) -> None:
        self.client.error = "the provider said no"
        task, ctx = self._job()
        out = self._render(ctx)
        self.assertIn("error", out)
        self.assertIn("the provider said no", str(out["error"]))


if __name__ == "__main__":
    unittest.main()
