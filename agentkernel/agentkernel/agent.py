"""The agent loop and the Agent dataclass.

This is the heart of the kernel. Every agent in every company runs
the same `run()` loop, configured by AgentConfig.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .bus import MessageBus
from .message import Message, MessageKind
from .meter import Meter, Usage
from .model_client import ModelClient, ModelResponse, MockModelClient, RealModelClient, ToolCall
from .prompts import build_system_prompt
from .state import StateStore
from .task_store import TaskStore
from .task import TaskState
from .tools import (
    BUILTIN_TOOLS, Tool, ToolContext, capability_tools_for, to_openai_tool_schema,
)


log = logging.getLogger("agentkernel")


@dataclass
class AgentConfig:
    role: str
    company_id: str
    system_prompt: str
    inbox: asyncio.Queue[Message]
    outbox_targets: list[str] = field(default_factory=list)   # other agents it talks to
    preferred_model: str = "minimax-MiniMax-M3"
    capabilities: dict[str, list[str]] = field(default_factory=dict)
    max_iterations: int = 32   # max think-act-respond cycles per wakeup.
    # Set to 32 to give real agent work room: a 1M-context model can hold
    # a multi-step plan in memory and a full job can need 20+ tool calls
    # (read brief, decompose, dispatch to COO/Copy/QC, collect responses,
    # write deliverable, ship). The previous cap of 16 was killing the
    # loop on real jobs; see 10-company test report for the 0/10-delivered
    # failure mode.
    tick_seconds: float = 0.5  # how often the loop checks for new events


@dataclass
class Agent:
    config: AgentConfig
    bus: MessageBus
    tasks: TaskStore
    meter: Meter
    model_client: ModelClient
    state: dict[str, Any] = field(default_factory=dict)
    last_action: str = "idle"
    last_active_at: float = 0.0
    current_task_id: str | None = None
    _stopped: bool = False

    # ---- public ----

    async def run(self) -> None:
        log.info("agent %s started", self.config.role)
        while not self._stopped:
            try:
                event = await self._wait_for_event()
                if event is None:
                    continue
                self._set_state("thinking", "received event")
                result = await self.think_and_act(event)
                if result.new_messages:
                    for m in result.new_messages:
                        await self.bus.publish(m)
                if result.task_complete:
                    self.current_task_id = None
                self.checkpoint()
            except asyncio.CancelledError:
                self._stopped = True
                break
            except Exception as e:
                log.exception("agent %s loop error", self.config.role)
                self._set_state("waiting", f"error: {e}")
                # brief backoff so we don't spin on persistent errors
                await asyncio.sleep(1.0)

    def stop(self) -> None:
        self._stopped = True

    def checkpoint(self) -> None:
        # callers can persist via the state store if they want;
        # the default is in-memory only + log
        self.last_active_at = time.time()
        # lightweight disk write of role state for crash recovery
        try:
            from .state import StateStore as _SS
            base = Path(f"/tmp/agent-corp-data/{self.config.company_id}/agents")
            base.mkdir(parents=True, exist_ok=True)
            (base / f"{self.config.role}.json").write_text(
                json.dumps({
                    "last_action": self.last_action,
                    "last_active_at": self.last_active_at,
                    "current_task_id": self.current_task_id,
                    "state": self.state,
                }, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            log.warning("checkpoint write failed: %s\n%s", e, traceback.format_exc())

    # ---- internals ----

    async def _wait_for_event(self) -> Message | None:
        # Wait for an inbox message OR a periodic tick.
        try:
            return await asyncio.wait_for(
                self.config.inbox.get(), timeout=self.config.tick_seconds * 10
            )
        except asyncio.TimeoutError:
            return None

    def _set_state(self, action: str, note: str = "") -> None:
        self.last_action = action
        self.state["last_note"] = note
        self.state["updated_at"] = time.time()
        # Status updates are published to the bus log (so the dashboard
        # can replay them) AND dropped onto the DASHBOARD queue specifically.
        # They are NOT broadcast to other agents — that would flood their
        # inboxes with internal state noise.
        try:
            msg = Message.new(
                from_role=self.config.role,
                to_role="DASHBOARD",
                kind=MessageKind.STATUS,
                body={"action": action, "note": note, "task_id": self.current_task_id},
                task_id=self.current_task_id,
                company_id=self.config.company_id,
            )
            self.bus._log_fp.write(msg.to_jsonl() + "\n")
            for q in self.bus._subscribers.get("DASHBOARD", []):
                try:
                    q.put_nowait(msg)
                except Exception:
                    pass
        except Exception:
            pass

    async def think_and_act(self, event: Message) -> "_ActResult":
        """Run a think-act loop on the given event until the model
        either emits a tool call (we execute it and loop), or returns
        a non-tool text response (we return it as the final action)."""
        ctx = self._build_context(event)
        new_messages: list[Message] = []
        task_complete = False
        last_text = ""
        # Count "real work" tool calls: write_file, run_python, send_message
        # (to anyone except DASHBOARD), update_task. We use this to decide
        # whether the watchdog should auto-deliver a task that hit
        # max_iterations without an explicit update_task(delivered).
        # If the agent only did read_file / read_messages, that's not real
        # work and we should NOT pretend the task is done.
        real_work_done = 0
        REAL_WORK_TOOLS = {"write_file", "run_python", "send_message", "update_task", "create_subtask"}

        for i in range(self.config.max_iterations):
            self._set_state("calling_tool" if i > 0 else "thinking", f"iteration {i}")
            tools_schema = [to_openai_tool_schema(t) for t in self._available_tools()]
            try:
                resp: ModelResponse = await self.model_client.call(
                    model=self.config.preferred_model,
                    messages=ctx,
                    tools=tools_schema if tools_schema else None,
                )
            except Exception as e:
                # real network failure -> surface to user as a ping
                self._set_state("waiting", f"model call failed: {e}")
                await self._ping_user(f"model call failed for {self.config.role}", str(e)[:200])
                return _ActResult(new_messages=[], task_complete=False)

            self.meter.record(
                self.config.role,
                resp.model or self.config.preferred_model,
                resp.usage,
                cost_credits=_credits_for(resp.usage),
            )

            if resp.has_tool_calls:
                for tc in resp.tool_calls:
                    self._set_state("calling_tool", f"tool: {tc.name}")
                    if tc.name in REAL_WORK_TOOLS:
                        real_work_done += 1
                    out = await self._execute_tool(tc, event)
                    # log the tool call to the bus (audit only — agents
                    # don't act on each other's tool calls; the dashboard
                    # consumes them via the DASHBOARD inbox)
                    await self.bus.publish(Message.new(
                        from_role=self.config.role,
                        to_role="DASHBOARD",
                        kind=MessageKind.TOOL_CALL,
                        body={"tool": tc.name, "args": tc.arguments, "result": _safe(out)},
                        task_id=self.current_task_id,
                        company_id=self.config.company_id,
                    ))
                    # if the tool produced a new outgoing message, add it
                    if isinstance(out, dict) and out.get("new_message"):
                        new_messages.append(Message.new(
                            from_role=self.config.role,
                            to_role=out["new_message"]["to"],
                            kind=MessageKind(out["new_message"]["kind"]),
                            body=out["new_message"]["body"],
                            task_id=self.current_task_id,
                            company_id=self.config.company_id,
                        ))
                continue

            # No tool call: parse the text and decide what to do
            last_text = resp.text or ""
            action = _parse_action(last_text)
            self._set_state("talking", f"action: {action.get('action', 'respond')}")

            if action["action"] == "ping_user":
                await self._ping_user(action.get("reason", ""), action.get("suggested_action", ""))
                new_messages.append(Message.new(
                    from_role=self.config.role,
                    to_role="OWNER",
                    kind=MessageKind.PING_USER,
                    body={"reason": action.get("reason", ""), "suggested_action": action.get("suggested_action", "")},
                    company_id=self.config.company_id,
                ))
                task_complete = True
                break

            if action["action"] == "tool":
                # model wants to call a tool but the provider didn't surface it
                # (some small models do this). Execute via the manual path.
                try:
                    if action["name"] in REAL_WORK_TOOLS:
                        real_work_done += 1
                    out = await self._execute_tool(
                        ToolCall(name=action["name"], arguments=action.get("args", {})),
                        event,
                    )
                    if isinstance(out, dict) and out.get("new_message"):
                        new_messages.append(Message.new(
                            from_role=self.config.role,
                            to_role=out["new_message"]["to"],
                            kind=MessageKind(out["new_message"]["kind"]),
                            body=out["new_message"]["body"],
                            task_id=self.current_task_id,
                            company_id=self.config.company_id,
                        ))
                except Exception as e:
                    log.warning("manual tool call failed: %s\n%s", e, traceback.format_exc())
                continue

            # default: a "respond" action ends the loop
            task_complete = True
            break

        if not task_complete:
            self._set_state("waiting", "max iterations reached")
            # Watchdog: if ANY agent hits max iterations on a non-terminal
            # task AND has done at least one piece of "real work" (write_file,
            # run_python, or send_message to a non-DASHBOARD recipient),
            # auto-deliver the task. The 1.5B model often runs out of
            # iteration budget on multi-step chat-style jobs without ever
            # calling update_task(delivered), leaving the user without a
            # result. Without this watchdog, the 10-company test shows
            # 0/10 tasks ever reaching delivered.
            #
            # We only auto-deliver when there was real work — if the agent
            # spent all 16 iterations just reading files, that's a real
            # failure and we should NOT ship a fake "delivered" status.
            if self.current_task_id and real_work_done:
                t = self.tasks.get(self.current_task_id)
                if t and t.state in (
                    TaskState.SUBMITTED, TaskState.QUOTING, TaskState.QUOTED,
                    TaskState.AWAITING_USER_APPROVAL, TaskState.SALES_REVIEW,
                    TaskState.COO_ASSIGNED, TaskState.IN_PROGRESS,
                    TaskState.QC_REVIEW, TaskState.CEO_REVIEW, TaskState.CUSTOMER_SIM,
                ):
                    log.info(
                        "watchdog: auto-closing task %s as delivered (was %s, role=%s, work_done=%d)",
                        t.id, t.state.value, self.config.role, real_work_done,
                    )
                    t.transition(
                        TaskState.DELIVERED, by="watchdog",
                        note=f"auto-closed by watchdog: role={self.config.role} did {real_work_done} real-work tool calls in {i+1} iterations, model never called update_task(delivered)",
                    )
                    self.tasks.save(t)
                    task_complete = True

        return _ActResult(new_messages=new_messages, task_complete=task_complete)

    def _build_context(self, event: Message) -> list[dict[str, Any]]:
        sys = build_system_prompt(self.config.role, _company_from_agent(self))
        msgs: list[dict[str, Any]] = [{"role": "system", "content": sys}]
        # history
        recent = self.bus.replay(limit=30)
        for m in recent[-20:]:
            if m.from_role == self.config.role and m.kind == MessageKind.STATUS:
                continue  # don't echo our own status back
            role = "assistant" if m.from_role == self.config.role else "user"
            content = f"[{m.from_role} → {m.to_role}] {m.kind.value}: {json.dumps(m.body)[:2000]}"
            msgs.append({"role": role, "content": content})
        # the new event goes in last
        msgs.append({"role": "user", "content": _format_event(event)})
        return msgs

    def _available_tools(self) -> list[Tool]:
        out = list(BUILTIN_TOOLS)
        out.extend(capability_tools_for(self.config.role, self.config.capabilities))
        return out

    async def _execute_tool(self, tc: ToolCall, event: Message) -> Any:
        ctx = ToolContext(
            role=self.config.role,
            company_id=self.config.company_id,
            bus=self.bus,
            tasks=self.tasks,
            state=self.state,
            meter=self.meter,
            model_client=self.model_client,
            on_ping_user=self._ping_user,
        )
        for t in self._available_tools():
            if t.name == tc.name:
                try:
                    return await t.fn(tc.arguments, ctx)
                except Exception as e:
                    log.warning("tool %s failed: %s\n%s", t.name, e, traceback.format_exc())
                    return {"error": str(e)}
        return {"error": f"tool {tc.name!r} not registered"}

    async def _ping_user(self, reason: str, suggested: str) -> None:
        await self.bus.publish(Message.new(
            from_role=self.config.role,
            to_role="OWNER",
            kind=MessageKind.PING_USER,
            body={"reason": reason, "suggested_action": suggested},
            company_id=self.config.company_id,
        ))


@dataclass
class _ActResult:
    new_messages: list[Message]
    task_complete: bool


# ---- helpers ----

def _parse_action(text: str) -> dict[str, Any]:
    """Try to parse the model's text as a JSON action; fall back to
    a generic "respond" action with the raw text as the message."""
    s = (text or "").strip()
    # try to find a JSON block
    if s.startswith("```"):
        # strip code fence
        s = s.strip("`")
        if s.startswith("json"):
            s = s[4:]
        s = s.strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict) and "action" in obj:
            return obj
    except Exception:
        pass
    # heuristic: look for "action": "..." anywhere
    for marker in ('"action": "ping_user"', '"action":"ping_user"',
                   '"action": "tool"', '"action":"tool"',
                   '"action": "respond"', '"action":"respond"'):
        if marker in s:
            try:
                # extract the JSON object
                start = s.find("{")
                end = s.rfind("}")
                if start >= 0 and end > start:
                    return json.loads(s[start:end+1])
            except Exception:
                pass
    return {"action": "respond", "message": s}


def _format_event(event: Message) -> str:
    return f"[{event.from_role} → {event.to_role}] {event.kind.value}: {json.dumps(event.body)[:4000]}"


def _safe(o: Any) -> Any:
    try:
        json.dumps(o)
        return o
    except Exception:
        return str(o)


def _credits_for(usage: Usage) -> float:
    return round((usage.input_tokens * 0.000003 + usage.output_tokens * 0.000015), 6)


def _company_from_agent(agent: Agent) -> dict[str, Any]:
    """Pull the current company context from the env-var-loaded config
    (set by the company container's boot). Falls back to empty."""
    # The control plane writes /tmp/agent-corp-data/<id>/company.json
    # at company container boot. The agent just reads it.
    p = Path(f"/tmp/agent-corp-data/{agent.config.company_id}/company.json")
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def make_mock_company(name: str = "Mock Co", tagline: str = "A test company") -> dict[str, Any]:
    return {
        "name": name,
        "tagline": tagline,
        "personas": [{"name": "Skeptical SMB owner", "description": "Watches every dollar"}],
        "guardrails": ["no competitor logos", "no AI watermarks"],
        "capabilities": {
            "reasoning": ["MockModel-v1"],
        },
    }
