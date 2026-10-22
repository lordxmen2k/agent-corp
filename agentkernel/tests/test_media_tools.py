"""A company with a media capability must be able to USE it.

v2.2.60. The platform catalog has a video capability (Sora 2, Veo 3.1,
Runway Gen-4.5, Grok Imagine Video, Seedance 2.0, Kling 3.0, MiniMax
H3/Hailuo) and the kernel could only generate IMAGES -- so a company
configured with a video model had a capability it could never use.

And the TTS tool was a STUB:

    {"status": "queued", "note": "tts_generate stub in v0"}

A model that called it believed it had produced a voice-over and handed
the customer nothing. A tool that cannot do the thing is worse than no
tool: it is a lie the model repeats.

So:
* ``video_generate`` really renders a video and saves it to the job
  folder -- the folder the customer's package is built from.
* ``tts_generate`` really synthesizes speech and saves it.
* The media tools are handed over when -- and only when -- the company
  has the capability.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import ModelClient  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    ToolContext, capability_tools_for,
)


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _FakeVideoClient(ModelClient):
    """A model client that renders video without a provider."""

    def __init__(self, status: str = "Success") -> None:
        super().__init__()
        self.status = status
        self.calls: list[dict[str, Any]] = []

    async def video_generate(self, model: str, prompt: str, duration: int = 6,
                             resolution: str = "768P", task_id: str = "",
                             timeout: float = 300.0) -> dict[str, Any]:
        self.calls.append({"model": model, "prompt": prompt,
                           "duration": duration, "resolution": resolution,
                           "task_id": task_id})
        if self.status == "processing":
            return {"error": None, "url": None, "task_id": "task-123",
                    "status": "processing",
                    "note": "the video is still rendering"}
        return {"error": None, "url": "https://example.invalid/v.mp4",
                "task_id": "task-123", "status": "Success",
                "width": 1366, "height": 768, "bytes": 1024}

    async def download_to_file(self, url: str, dest_path: str) -> dict[str, Any]:
        Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
        Path(dest_path).write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)
        return {"path": dest_path, "bytes": 76, "error": None}


class _FakeTTSClient(ModelClient):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[dict[str, Any]] = []

    async def tts_generate(self, model: str, text: str,
                            voice: str = "English_Graceful_Lady",
                            speed: float = 1.0, vol: float = 1.0,
                            pitch: int = 0) -> dict[str, Any]:
        self.calls.append({"model": model, "text": text, "voice": voice})
        return {"error": None, "audio": b"ID3\x04fake-mp3-bytes",
                "url": None, "duration_ms": 4200, "model": model}


class TestTheVideoToolExists(unittest.TestCase):
    def test_a_company_with_a_video_capability_gets_the_tool(self) -> None:
        tools = capability_tools_for(
            "Designer", {"video": ["MiniMax-Hailuo-2.3"]})
        names = {t.name for t in tools}
        self.assertIn("video_generate", names,
                      "a company configured with a video model had a "
                      "capability it could never use")

    def test_a_company_without_a_video_capability_has_no_tool(self) -> None:
        tools = capability_tools_for("Designer", {"image": ["image-01"]})
        names = {t.name for t in tools}
        self.assertNotIn("video_generate", names)

    def test_the_video_tool_is_not_a_stub(self) -> None:
        """The TTS tool used to return {"status": "queued"} and make no
        sound at all."""
        source = Path(__file__).resolve().parents[1] / "agentkernel" / "tools.py"
        text = source.read_text(encoding="utf-8")
        self.assertNotIn("stub in v0", text,
                         "a tool that cannot do the thing is a lie the "
                         "model repeats")


class _MediaHarness:
    def __init__(self, tmp: str, client: Any):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.client = client

    def close(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="Designer", company_id="c1", bus=None, tasks=self.store,
            state=_Stub(), meter=Meter(self.root / "meter.json"),
            model_client=self.client, current_task_id=self.task.id,
            current_subtask_id=None, turn_written_paths=set(),
        )


class TestTheVideoToolRenders(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.client = _FakeVideoClient()
        self.h = _MediaHarness(self.tmp.name, self.client)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _tool(self):
        tools = capability_tools_for("Designer", {"video": ["MiniMax-Hailuo-2.3"]})
        return next(t for t in tools if t.name == "video_generate")

    def test_the_video_lands_in_the_job_folder(self) -> None:
        """The customer's package is built from the job folder, so a
        file anywhere else is a file the customer never sees."""
        out = asyncio.run(self._tool().fn(
            {"prompt": "a coffee bag sliding onto a walnut table"}, self.h.ctx()))
        self.assertNotIn("error", out, f"the video failed: {out}")
        path = Path(out["path"])
        self.assertTrue(path.is_file(), "the video was not written")
        self.assertIn(str(self.h.task.id), str(path),
                      "the video must land in the job folder")
        self.assertTrue(path.read_bytes().startswith(b"\x00\x00\x00\x18ftyp"))

    def test_a_render_that_is_still_running_returns_its_task_id(self) -> None:
        """The render is asynchronous: the worker must be able to come
        back and collect it."""
        self.client.status = "processing"
        out = asyncio.run(self._tool().fn(
            {"prompt": "steam rising from a cup"}, self.h.ctx()))
        self.assertIsNone(out.get("path"))
        self.assertEqual(out.get("task_id"), "task-123")
        self.assertIn("task_id", str(out.get("note") or ""))

    def test_collecting_a_video_needs_no_new_prompt(self) -> None:
        asyncio.run(self._tool().fn(
            {"task_id": "task-123"}, self.h.ctx()))
        self.assertEqual(self.client.calls[0]["task_id"], "task-123")
        self.assertEqual(self.client.calls[0]["prompt"], "")


class TestTheTTSIsReal(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.client = _FakeTTSClient()
        self.h = _MediaHarness(self.tmp.name, self.client)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _tool(self):
        tools = capability_tools_for("Designer", {"tts": ["speech-2.8-hd"]})
        return next(t for t in tools if t.name == "tts_generate")

    def test_the_voice_over_is_written_to_the_job_folder(self) -> None:
        out = asyncio.run(self._tool().fn(
            {"text": "Fresh from the Volcan Valley."}, self.h.ctx()))
        self.assertNotIn("error", out, f"the speech failed: {out}")
        path = Path(out["path"])
        self.assertTrue(path.is_file(), "no audio file was written")
        self.assertEqual(path.read_bytes(), b"ID3\x04fake-mp3-bytes")
        self.assertIn(str(self.h.task.id), str(path))

    def test_the_model_is_told_the_text_it_synthesized(self) -> None:
        asyncio.run(self._tool().fn(
            {"text": "Fresh from the Volcan Valley."}, self.h.ctx()))
        self.assertEqual(self.client.calls[0]["text"],
                         "Fresh from the Volcan Valley.")


if __name__ == "__main__":
    unittest.main()
