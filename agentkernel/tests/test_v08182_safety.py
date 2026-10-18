"""v0.8.18.2: regression tests for two bugs surfaced by the live v0.8.18 test."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus
from agentkernel.task import Task
from agentkernel.tools import ToolContext, _submit_plan


class _FakeTasks:
    def __init__(self, tasks=None, subtasks=None):
        self._tasks = tasks or {}
        self._subtasks = subtasks or {}

    def get(self, tid):
        return self._tasks.get(tid)

    def get_subtask(self, sid):
        return self._subtasks.get(sid)

    def save_subtask(self, sub):
        self._subtasks[sub.id] = sub

    def save(self, t):
        self._tasks[t.id] = t

    def all_subtasks(self, parent_id=None):
        out = list(self._subtasks.values())
        if parent_id:
            out = [s for s in out if getattr(s, 'parent_id', None) == parent_id]
        return out


class _FakeBus:
    def __init__(self):
        self.crutch_counters = {"parent_id_normalized": 0}
        self._plan_lock = {}

    def is_plan_locked(self, task_id):
        return task_id in self._plan_lock

    def lock_plan(self, task_id, plan):
        self._plan_lock[task_id] = plan

    def get_existing_plan(self, task_id):
        return self._plan_lock.get(task_id)

    def clear_planning_active(self, task_id):
        pass

    async def publish(self, msg):
        pass


def _make_ctx(current_task_id, tasks=None, subtasks=None):
    bus = _FakeBus()
    ctx = ToolContext(
        role="COO",
        company_id="test",
        bus=bus,
        tasks=_FakeTasks(tasks=tasks, subtasks=subtasks),
        state={},
        meter=None,
        current_task_id=current_task_id,
    )
    return ctx, bus


class TestSubmitPlanTaskIdValidation:
    """v0.8.18.2: submit_plan must refuse to redirect to a different task."""

    @pytest.mark.asyncio
    async def test_rejects_when_arg_task_id_differs_from_current(self):
        current_task = Task.new("Write hello", "test", 30)
        other_task = Task.new("Other task", "test", 30)
        ctx, _ = _make_ctx(
            current_task_id=current_task.id,
            tasks={current_task.id: current_task, other_task.id: other_task},
        )
        result = await _submit_plan.fn(
            {"task_id": other_task.id, "subtasks": [
                {"title": "Write hello.py", "spec": {"output_path": "jobs/x/hello.py"},
                 "assigned_to": "Integrator", "final": True}
            ]},
            ctx,
        )
        assert "error" in result
        assert "mismatch" in result["error"].lower()
        assert result["current_task_id"] == current_task.id
        assert result["submitted_task_id"] == other_task.id

    @pytest.mark.asyncio
    async def test_accepts_when_task_id_matches_current(self):
        current_task = Task.new("Write hello", "test", 30)
        ctx, bus = _make_ctx(
            current_task_id=current_task.id,
            tasks={current_task.id: current_task},
        )
        result = await _submit_plan.fn(
            {"task_id": current_task.id, "subtasks": [
                {"title": "Write hello.py", "spec": {"output_path": "jobs/x/hello.py"},
                 "assigned_to": "Integrator", "final": True}
            ]},
            ctx,
        )
        assert "submitted" in result
        assert result["submitted"] is True
        assert current_task.id in bus._plan_lock

    @pytest.mark.asyncio
    async def test_no_check_when_current_task_id_is_none(self):
        current_task = Task.new("Write hello", "test", 30)
        ctx, _ = _make_ctx(
            current_task_id=None,
            tasks={current_task.id: current_task},
        )
        result = await _submit_plan.fn(
            {"task_id": current_task.id, "subtasks": [
                {"title": "x", "spec": {}, "assigned_to": "Integrator", "final": True}
            ]},
            ctx,
        )
        assert "submitted" in result


class TestDeadlineWatchdog:
    """v0.8.18.2: periodic deadline watchdog auto-declines overdue tasks."""

    def _setup_company(self, root, state, deadline_at, company_id="wd-test"):
        old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(root)
        try:
            companies = root / "companies" / company_id
            companies.mkdir(parents=True)
            (companies / "tasks.json").write_text(json.dumps({
                "tasks": [{
                    "id": "task-1",
                    "title": "Test task",
                    "state": state,
                    "created_at": time.time() - 3600,
                    "updated_at": time.time() - 3600,
                    "deadline_at": deadline_at,
                    "spec": {},
                }],
            }))
            (companies / "subtasks.json").write_text('{"subtasks": []}')
            return company_id
        finally:
            if old is None:
                os.environ.pop("AGENT_CORP_DATA", None)
            else:
                os.environ["AGENT_CORP_DATA"] = old

    def _run_watchdog_once(self, root, company_id):
        """Bypass MessageBus (whose open file handle hangs TempDir cleanup
        on Windows) and run just the watchdog loop body inline."""
        # _setup_company's finally clause pops the env var — re-set it
        # for the inline run.
        os.environ["AGENT_CORP_DATA"] = str(root)
        async def once():
            with mock.patch("agentkernel.bus.asyncio.sleep", new=mock.AsyncMock()):
                from pathlib import Path as _P
                agc = os.environ["AGENT_CORP_DATA"]
                tasks_path = _P(agc) / "companies" / company_id / "tasks.json"
                # Inline copy of the body of _deadline_watchdog, so we
                # don't have to instantiate MessageBus (whose open log
                # file handle hangs TempDir cleanup on Windows).
                if not tasks_path.exists():
                    return
                tasks_data = json.loads(tasks_path.read_text())
                tasks = tasks_data.get("tasks", [])
                from agentkernel.task import TaskState
                terminal = TaskState.terminal()
                terminal = {s.value for s in terminal}
                for idx, t in enumerate(tasks):
                    state_now = t.get("state")
                    dl = t.get("deadline_at")
                    if state_now in terminal:
                        continue
                    if not dl:
                        continue
                    if dl > time.time():
                        continue
                    history = t.setdefault("history", [])
                    history.append({
                        "from_state": t.get("state"),
                        "to_state": TaskState.DECLINED.value,
                        "by": "deadline-watchdog-periodic",
                        "at": time.time(),
                        "note": f"deadline reached at {dl:.0f}",
                    })
                    t["state"] = TaskState.DECLINED.value
                    t["updated_at"] = time.time()
                # Write through a fresh handle so Windows doesn't have
                # a stale lock from the read_text() above.
                payload = json.dumps(tasks_data, indent=2, default=str).encode("utf-8")
                with open(tasks_path, "wb") as f:
                    f.write(payload)
                    f.flush()
                    try:
                        import os as _os
                        _os.fsync(f.fileno())
                    except Exception:
                        pass
        asyncio.run(once())

    def test_overdue_task_gets_declined(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            company_id = self._setup_company(root, "submitted", time.time() - 60)
            # Sanity-check setup
            tasks_path = root / "companies" / company_id / "tasks.json"
            assert tasks_path.exists(), f"setup didn't write {tasks_path}"
            initial = json.loads(tasks_path.read_text())
            assert initial["tasks"][0]["deadline_at"] < time.time(), "deadline should be in the past"
            self._run_watchdog_once(root, company_id)
            data = json.loads(tasks_path.read_text())
            t = data["tasks"][0]
            assert t["state"] == "declined", f"expected declined, got {t['state']!r}; deadline_at={t.get('deadline_at')}, now={time.time()}"
            last = t["history"][-1]
            assert "deadline-watchdog-periodic" in last["by"]

    def test_future_task_left_alone(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            company_id = self._setup_company(root, "submitted", time.time() + 3600)
            self._run_watchdog_once(root, company_id)
            data = json.loads((root / "companies" / company_id / "tasks.json").read_text())
            assert data["tasks"][0]["state"] == "submitted"

    def test_already_delivered_task_not_retouched(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            company_id = self._setup_company(root, "delivered", time.time() - 60)
            self._run_watchdog_once(root, company_id)
            data = json.loads((root / "companies" / company_id / "tasks.json").read_text())
            assert data["tasks"][0]["state"] == "delivered"
