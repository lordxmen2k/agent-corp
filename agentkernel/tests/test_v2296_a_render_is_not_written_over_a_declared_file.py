"""A render must never be written over a file the job declared.

v2.2.296 and v2.2.297. The customer's LumiGreet job (8d350c8a) could not
ship, and the reason was in its own front door.

The job's deliverable contract declares 28 files, and its ENTRY is
``compose.yaml``. ``compose.yaml`` on disk is 96,114 bytes of JPEG --
the image provider's own AIGC metadata is inside it -- and it has been
that way since the job's FIRST shipped version (``.versions/v1/
compose.yaml``, 85,242 bytes of JPEG). Every existence check passed:
the file was there, and it was not empty. The QC read the entry, found
a photograph, and told the owner:

    Blocked: no write_file/read_file tool exposed to this worker;
    cannot author the compose.yaml deliverable.

The mechanism, read off the live build:

  * ``image_generate`` saves its render under ``_declared_render_name``
    -- the contract's name, which is the job's ENTRY;
  * the job's ENTRY is ``compose.yaml``, which is CODE, so a picture
    was written over the job's front door;
  * ``_conform_render`` -- the step that exists precisely to make a
    file agree with its name -- read ``EXTENSION_FORMATS.get(".yaml")``,
    found nothing, and concluded that there was nothing to do. So the
    JPEG kept the YAML's name;
  * the declared-file check asked "is the file on disk?" and not "is
    the file on disk the file the job declared?".

The rule, one sentence: THE NAME IS A CLAIM AND THE BYTES ARE THE
TRUTH -- and a render must never be written over a file the job
declared for something else.

These tests fail on the pre-fix tree on the ASSERTION and not on an
import: every function they touch exists on both trees.
"""
from __future__ import annotations

import asyncio
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.imagecheck import check_image  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import ModelClient  # noqa: E402
from agentkernel.task import Subtask, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel import tools as kernel_tools  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    ToolContext, capability_tools_for,
)


def _jpeg_bytes(width: int = 120, height: int = 100) -> bytes:
    """A real JPEG. The kernel reads the bytes, not the name."""
    sof = (b"\xff\xc0" + struct.pack(">H", 9) + b"\x08"
           + struct.pack(">HH", height, width)
           + b"\x01\x01\x11\x00")
    return b"\xff\xd8" + sof + b"\xff\xd9"


def _png_bytes(width: int = 64, height: int = 64) -> bytes:
    """A real PNG -- the QC refuses bytes that are not one."""
    import zlib

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    rows = bytearray()
    for y in range(height):
        rows.append(0)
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
    """A model client that renders an image without a provider.

    The BYTES are what the provider really returned -- the live provider
    returns JPEG -- and the URL's extension is what the kernel names the
    file from. They are two different things, and the tests below need
    both.
    """

    def __init__(self, data: bytes | None = None) -> None:
        super().__init__()
        self.data = data if data is not None else _png_bytes()
        self.calls: list[dict[str, Any]] = []

    async def image_generate(self, model: str, prompt: str, size: str = "1024x1024",
                             n: int = 1) -> dict[str, Any]:
        self.calls.append({"model": model, "prompt": prompt,
                           "size": size, "n": n})
        return {"url": "https://example.invalid/render.png"}

    async def download_to_file(self, url: str, dest_path: str) -> dict[str, Any]:
        Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
        Path(dest_path).write_bytes(self.data)
        return {"path": dest_path, "bytes": len(self.data), "error": None}


class TestTheRenderIsNotWrittenOverADeclaredFile(unittest.TestCase):
    """The image tool, in a job folder."""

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
        task = Task.new("a web app", spec=job_spec or {}, created_by="test")
        self.store.save(task)
        sub = Subtask.new(task.id, "Designer", "render the icon",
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
        return asyncio.run(tool.fn({"prompt": "an app icon"}, ctx))

    # -- v2.2.296: the render's NAME ------------------------------------

    def test_the_render_does_not_land_on_a_declared_code_file(self) -> None:
        """The bug itself: the job's ENTRY is compose.yaml, and a picture
        was written there."""
        # The live provider returns JPEG bytes. The name the kernel gives
        # the file comes from the contract, so the bytes and the name
        # are two separate facts -- and the old tree put the bytes under
        # the contract's name.
        self.client.data = _jpeg_bytes()
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["compose.yaml", "backend/src/server.ts"],
            "entry": "compose.yaml"}})
        out = self._render(ctx)
        self.assertNotIn("error", out, f"the render failed: {out}")
        entry = self._job_folder(task) / "compose.yaml"
        self.assertFalse(
            entry.exists(),
            "the render was written over the file the job declared: the "
            "job's entry point is now a picture")
        saved = Path(out["paths"][0])
        self.assertTrue(saved.is_file(), "the render was not written at all")
        self.assertNotEqual(saved.name, "compose.yaml")

    def test_the_model_is_told_why_the_render_did_not_land_in_the_file(self) -> None:
        """A model that is not told will look for its render in the
        declared file and ask the kernel to write a file that is already
        there."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["compose.yaml"], "entry": "compose.yaml"}})
        out = self._render(ctx)
        notes = " ".join(str(n) for n in (out.get("notes") or []))
        self.assertIn("compose.yaml", notes,
                      "the model was not told which file the render did "
                      "not land in")

    def test_a_job_that_declared_a_picture_still_gets_that_name(self) -> None:
        """The old case, and it must not move: v2.2.124's render lands
        under the contract's name."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["poster.png"], "entry": "poster.png"}})
        out = self._render(ctx)
        self.assertNotIn("error", out, f"the render failed: {out}")
        self.assertEqual(Path(out["paths"][0]).name, "poster.png")
        self.assertTrue(Path(out["paths"][0]).is_file())

    def test_a_single_declared_picture_is_still_the_render(self) -> None:
        """No entry named, one PICTURE asked for: that file IS the
        render."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["banner.png"]}})
        out = self._render(ctx)
        self.assertEqual(Path(out["paths"][0]).name, "banner.png")

    def test_without_a_contract_the_old_name_stays(self) -> None:
        """A job that declared nothing keeps the behaviour it had."""
        task, ctx = self._job()
        out = self._render(ctx)
        self.assertEqual(Path(out["paths"][0]).name, "image-0.png")

    # -- v2.2.296: the conform step -------------------------------------

    def test_a_render_wearing_a_code_name_is_renamed_after_the_truth(self) -> None:
        """The conform step is the one that makes a file agree with its
        name. It had no rule for the other direction."""
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        target = Path(tmp.name) / "compose.yaml"
        target.write_bytes(_jpeg_bytes())
        fixed, note = kernel_tools._conform_render(target)
        self.assertFalse(
            target.exists(),
            "the picture is still wearing the name of a code file")
        self.assertEqual(Path(fixed).name, "compose.jpg")
        self.assertTrue(Path(fixed).is_file())
        self.assertTrue(note, "the rename was not reported")

    def test_a_render_under_its_own_image_name_is_not_moved(self) -> None:
        """The old case: a PNG named .png stays where it is."""
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        target = Path(tmp.name) / "poster.png"
        target.write_bytes(_png_bytes())
        fixed, note = kernel_tools._conform_render(target)
        self.assertEqual(Path(fixed).name, "poster.png")
        self.assertTrue(target.is_file())
        self.assertEqual(note, "")
        self.assertEqual(check_image(fixed), [])

    # -- v2.2.297: the declared-file check reads the BYTES --------------

    def test_a_declared_file_that_is_a_picture_is_still_owed(self) -> None:
        """The file is on disk. It is not the file the job declared."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["compose.yaml"], "entry": "compose.yaml"}})
        folder = self._job_folder(task)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "compose.yaml").write_bytes(_jpeg_bytes())
        spec = {"deliverable_spec": {
            "required_files": ["compose.yaml"], "entry": "compose.yaml"}}
        missing = kernel_tools._missing_declared_files(ctx, task.id, spec)
        self.assertIn(
            "compose.yaml", missing,
            "a picture wearing the name of a code file was accepted as the "
            "declared file")

    def test_a_declared_text_file_is_not_owed(self) -> None:
        """The old case: a real file is not owed."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["compose.yaml"], "entry": "compose.yaml"}})
        folder = self._job_folder(task)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "compose.yaml").write_text(
            "services:\n  api:\n    image: app\n", encoding="utf-8")
        spec = {"deliverable_spec": {
            "required_files": ["compose.yaml"], "entry": "compose.yaml"}}
        missing = kernel_tools._missing_declared_files(ctx, task.id, spec)
        self.assertEqual(missing, [],
                         "a real compose.yaml was reported as missing")

    def test_a_declared_picture_is_not_owed(self) -> None:
        """The old case: a real PNG under its own name is not owed."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["icon.png"], "entry": "icon.png"}})
        folder = self._job_folder(task)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "icon.png").write_bytes(_png_bytes())
        spec = {"deliverable_spec": {
            "required_files": ["icon.png"], "entry": "icon.png"}}
        missing = kernel_tools._missing_declared_files(ctx, task.id, spec)
        self.assertEqual(missing, [],
                         "a real PNG was reported as missing")

    def test_a_file_that_is_missing_is_still_missing(self) -> None:
        """The old case: absent is absent."""
        task, ctx = self._job(job_spec={"deliverable_spec": {
            "required_files": ["compose.yaml"], "entry": "compose.yaml"}})
        spec = {"deliverable_spec": {
            "required_files": ["compose.yaml"], "entry": "compose.yaml"}}
        missing = kernel_tools._missing_declared_files(ctx, task.id, spec)
        self.assertEqual(missing, ["compose.yaml"])


if __name__ == "__main__":
    unittest.main()
