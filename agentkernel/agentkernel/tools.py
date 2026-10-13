"""Tool registry for the agent kernel.

Built-in tools are available to every agent. Capability tools (text_gen,
image_gen, etc.) are registered per-agent based on what the company has
access to.

A Tool is just (name, description, parameters schema, async callable).
"""
from __future__ import annotations

import inspect
import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .message import Message, MessageKind
from .task import Task, TaskState


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]   # JSON-schema-like
    fn: Callable[..., Awaitable[Any]]


def tool(name: str, description: str, parameters: dict[str, Any]):
    """Decorator for registering a tool function."""

    def wrap(fn: Callable[..., Awaitable[Any]]) -> Tool:
        return Tool(name=name, description=description, parameters=parameters, fn=fn)

    return wrap


# A ToolContext is passed into every tool fn. It's the agent's
# handle back to the bus, the task store, the meter, and the
# user-facing ping channel.
@dataclass
class ToolContext:
    role: str
    company_id: str
    bus: Any              # MessageBus
    tasks: Any            # TaskStore
    state: Any            # per-agent state dict
    meter: Any
    on_ping_user: Callable[[str, str], Awaitable[None]] | None = None
    on_request_credits: Callable[[float, str], Awaitable[None]] | None = None
    model_client: Any = None  # ModelClient (for capability tools)


# ---- built-in tools (every agent gets these) ----

@tool(
    name="send_message",
    description="Send a message to another agent (or to the user via OWNER).",
    parameters={
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "role name or OWNER or * for broadcast"},
            "kind": {"type": "string", "enum": [k.value for k in MessageKind]},
            "body": {"type": "object"},
            "task_id": {"type": "string"},
        },
        "required": ["to", "kind", "body"],
    },
)
async def _send_message(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    # Validate required args explicitly so a malformed tool call from
    # the model doesn't crash the agent loop with a KeyError.
    to = args.get("to")
    kind = args.get("kind")
    body = args.get("body")
    if not to:
        return {"error": "send_message requires 'to' (role name, OWNER, or * for broadcast)"}
    if not kind:
        return {"error": "send_message requires 'kind' (one of: " + ", ".join(k.value for k in MessageKind) + ")"}
    if body is None:
        return {"error": "send_message requires 'body' (object)"}
    try:
        kind_enum = MessageKind(kind)
    except ValueError:
        return {"error": f"send_message: invalid kind {kind!r}, must be one of: " + ", ".join(k.value for k in MessageKind)}
    msg = Message.new(
        from_role=ctx.role,
        to_role=to,
        kind=kind_enum,
        body=body,
        task_id=args.get("task_id"),
        company_id=ctx.company_id,
    )
    await ctx.bus.publish(msg)
    return {"sent": True, "message_id": msg.id}


@tool(
    name="read_messages",
    description="Read recent messages from the bus log.",
    parameters={
        "type": "object",
        "properties": {
            "since": {"type": "string", "description": "ISO timestamp; optional"},
            "from_role": {"type": "string"},
            "kind": {"type": "string"},
            "limit": {"type": "integer", "default": 50},
        },
    },
)
async def _read_messages(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    msgs = ctx.bus.replay(limit=int(args.get("limit", 50)))
    out: list[dict[str, Any]] = []
    for m in msgs:
        if args.get("from_role") and m.from_role != args["from_role"]:
            continue
        if args.get("kind") and m.kind.value != args["kind"]:
            continue
        out.append({
            "id": m.id,
            "timestamp": m.timestamp,
            "from": m.from_role,
            "to": m.to_role,
            "kind": m.kind.value,
            "body": m.body,
            "task_id": m.task_id,
        })
    return {"messages": out}


@tool(
    name="update_task",
    description="Update a task's state, notes, or assigned agent.",
    parameters={
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "status": {"type": "string", "enum": [s.value for s in TaskState]},
            "note": {"type": "string"},
        },
        "required": ["task_id", "status"],
    },
)
async def _update_task(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    task_id = args.get("task_id")
    status = args.get("status")
    if not task_id:
        return {"error": "update_task requires 'task_id'"}
    if not status:
        return {"error": "update_task requires 'status' (one of: " + ", ".join(s.value for s in TaskState) + ")"}
    t: Task | None = ctx.tasks.get(task_id)
    if t is None:
        return {"error": f"task {task_id} not found"}
    try:
        new_state = TaskState(status)
    except ValueError:
        return {"error": f"update_task: invalid status {status!r}, must be one of: " + ", ".join(s.value for s in TaskState)}
    note = args.get("note", "")
    old = t.state
    t.transition(new_state, by=ctx.role, note=note)
    if note:
        t.add_note(ctx.role, note)
    ctx.tasks.save(t)
    # broadcast (dashboard-only, not all agents — task state changes are
    # coordination-relevant, not inbox-flood)
    await ctx.bus.publish(Message.new(
        from_role=ctx.role,
        to_role="DASHBOARD",
        kind=MessageKind.TASK_EVENT,
        body={"task_id": t.id, "from": old.value, "to": new_state.value, "by": ctx.role, "note": note},
        task_id=t.id,
        company_id=ctx.company_id,
    ))
    return {"task_id": t.id, "state": new_state.value}


@tool(
    name="create_subtask",
    description="Create a subtask under a parent task, assign to another agent.",
    parameters={
        "type": "object",
        "properties": {
            "parent_id": {"type": "string"},
            "assigned_to": {"type": "string"},
            "title": {"type": "string"},
            "spec": {"type": "object"},
        },
        "required": ["parent_id", "assigned_to", "title", "spec"],
    },
)
async def _create_subtask(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    title = args.get("title")
    spec = args.get("spec")
    parent_id = args.get("parent_id")
    assigned_to = args.get("assigned_to")
    if not title:
        return {"error": "create_subtask requires 'title'"}
    if spec is None:
        return {"error": "create_subtask requires 'spec' (object)"}
    if not parent_id:
        return {"error": "create_subtask requires 'parent_id'"}
    if not assigned_to:
        return {"error": "create_subtask requires 'assigned_to' (role name)"}
    t = Task.new(title=title, spec=spec, created_by=ctx.role)
    t.parent_id = parent_id
    t.assigned_to = assigned_to
    t.transition(TaskState.QUEUED if hasattr(TaskState, "QUEUED") else TaskState.SUBMITTED, by=ctx.role)
    ctx.tasks.save(t)
    # notify assignee
    await ctx.bus.publish(Message.new(
        from_role=ctx.role,
        to_role=assigned_to,
        kind=MessageKind.REQUEST,
        body={"title": t.title, "spec": t.spec, "task_id": t.id},
        task_id=t.id,
        company_id=ctx.company_id,
    ))
    return {"task_id": t.id}


@tool(
    name="ping_user",
    description="Last-resort escalation to the user. Only use when the agent has exhausted self-recovery and needs human help.",
    parameters={
        "type": "object",
        "properties": {
            "reason": {"type": "string"},
            "suggested_action": {"type": "string"},
        },
        "required": ["reason"],
    },
)
async def _ping_user(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    reason = args.get("reason")
    if not reason:
        return {"error": "ping_user requires 'reason'"}
    suggested = args.get("suggested_action", "")
    await ctx.bus.publish(Message.new(
        from_role=ctx.role,
        to_role="OWNER",
        kind=MessageKind.PING_USER,
        body={"reason": reason, "suggested_action": suggested},
        company_id=ctx.company_id,
    ))
    if ctx.on_ping_user:
        await ctx.on_ping_user(reason, suggested)
    return {"pinged": True}


@tool(
    name="write_file",
    description="Write a text file inside the company's volume (e.g., a draft).",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        "required": ["path", "content"],
    },
)
async def _write_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from pathlib import Path
    path = args.get("path")
    content = args.get("content")
    if not path:
        return {"error": "write_file requires 'path'"}
    if content is None:
        return {"error": "write_file requires 'content'"}
    # Write to the company volume's WORKSPACE/ dir (the agent's working
    # area). The volume is at AGENT_CORP_DATA/companies/{company_id}/.
    agc = os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane")
    base = Path(agc) / "companies" / ctx.company_id / "workspace"
    base.mkdir(parents=True, exist_ok=True)
    p = base / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return {"path": str(p)}


@tool(
    name="read_file",
    description="Read a text file from the company's workspace.",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    },
)
async def _read_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from pathlib import Path
    path = args.get("path")
    if not path:
        return {"error": "read_file requires 'path'"}
    # Read from the company volume's WORKSPACE/ dir. Falls back to the
    # volume root and the legacy /tmp/agent-corp-data/{id}/workspace/
    # path for older deployments.
    agc = os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane")
    base = Path(agc) / "companies" / ctx.company_id / "workspace"
    vol_root = Path(agc) / "companies" / ctx.company_id
    p = base / path
    if not p.exists():
        # try volume root (e.g. for staged data/input.csv)
        p = vol_root / path
    if not p.exists():
        # legacy fallback
        p = Path(f"/tmp/agent-corp-data/{ctx.company_id}/workspace") / path
    if not p.exists():
        return {"error": f"file not found: {p}"}
    return {"path": str(p), "content": p.read_text(encoding="utf-8")}


@tool(
    name="run_python",
    description=(
        "Execute a small Python script (≤8 KB, ≤5s) inside the company "
        "volume. The script's CWD is the volume root. stdout is returned. "
        "Useful for deterministic transforms: classify rows, compute "
        "aggregates, build the deliverable .md table. Path and os are "
        "auto-imported at the top so you can use them without import "
        "statements."
    ),
    parameters={
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "Python source. Max 8 KB."},
        },
        "required": ["code"],
    },
)
async def _run_python(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    import subprocess
    import tempfile
    from pathlib import Path
    code: str = args["code"]
    if len(code) > 8 * 1024:
        return {"error": "code too long (max 8 KB)"}
    agc = os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane")
    vol = Path(agc) / "companies" / ctx.company_id
    if not vol.exists():
        return {"error": f"volume not found: {vol}"}
    # Auto-import common names so the model can use Path/os/csv/json
    # without remembering to import them.
    prelude = "from pathlib import Path\nimport os, csv, json, sys\nimport collections\n"
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(prelude + code)
        script_path = f.name
    try:
        proc = subprocess.run(
            ["python3", script_path],
            cwd=str(vol), capture_output=True, text=True, timeout=5,
        )
        out = proc.stdout
        if len(out) > 8 * 1024:
            out = out[:8 * 1024] + "\n[truncated]"
        return {
            "returncode": proc.returncode,
            "stdout": out,
            "stderr": proc.stderr[:2 * 1024] if proc.stderr else "",
        }
    except subprocess.TimeoutExpired:
        return {"error": "script exceeded 5s timeout"}
    finally:
        try:
            os.unlink(script_path)
        except OSError:
            pass


BUILTIN_TOOLS: list[Tool] = [
    _send_message, _read_messages, _update_task,
    _create_subtask, _ping_user, _write_file, _read_file, _run_python,
]


def capability_tools_for(role: str, capabilities: dict[str, list[str]]) -> list[Tool]:
    """Build the capability tool list for an agent based on what the
    company has access to.

    `capabilities` is a dict like:
        {"reasoning": ["gpt-4o", "claude-opus-4-8"],
         "image": ["gpt-image-2-5-sunburst"]}

    For each capability this agent uses, register the corresponding
    tool bound to the first available model (agents can override
    via `model` argument).
    """
    out: list[Tool] = []

    if "reasoning" in capabilities and capabilities["reasoning"]:
        out.extend(_text_tools(capabilities["reasoning"]))
    if "image" in capabilities and capabilities["image"]:
        out.extend(_image_tools(capabilities["image"]))
    if "tts" in capabilities and capabilities["tts"]:
        out.extend(_tts_tools(capabilities["tts"]))
    return out


def _text_tools(models: list[str]) -> list[Tool]:
    @tool(
        name="text_generate",
        description="Generate text using one of the configured text models.",
        parameters={
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "model": {"type": "string"},
                "max_tokens": {"type": "integer", "default": 2048},
            },
            "required": ["prompt"],
        },
    )
    async def _text_gen(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        model = args.get("model") or models[0]
        r = await ctx.model_client.call(
            model=model,
            messages=[{"role": "user", "content": args["prompt"]}],
            max_tokens=int(args.get("max_tokens", 2048)),
        )
        ctx.meter.record(ctx.role, model, r.usage, cost_credits=_credits(r.usage))
        return {"text": r.text, "model": model, "tokens": r.usage.total}

    return [_text_gen]


def _image_tools(models: list[str]) -> list[Tool]:
    @tool(
        name="image_generate",
        description="Generate an image using one of the configured image models.",
        parameters={
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "model": {"type": "string"},
                "size": {"type": "string", "default": "1024x1024"},
            },
            "required": ["prompt"],
        },
    )
    async def _image_gen(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        # v0: same ModelClient.call path; image-capable models respond with
        # an image URL or base64 in the text body. v0.1: real per-provider
        # image generation. We use text-only path here for safety.
        return {
            "status": "queued",
            "note": "image_generate stub in v0; v0.1 will route to provider image APIs",
            "requested_model": args.get("model") or models[0],
        }

    return [_image_gen]


def _tts_tools(models: list[str]) -> list[Tool]:
    @tool(
        name="tts_generate",
        description="Synthesize speech using one of the configured TTS models.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "model": {"type": "string"},
                "voice": {"type": "string", "default": "default"},
            },
            "required": ["text"],
        },
    )
    async def _tts_gen(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        return {
            "status": "queued",
            "note": "tts_generate stub in v0; v0.1 will route to provider TTS APIs",
            "requested_model": args.get("model") or models[0],
        }

    return [_tts_gen]


def _credits(usage) -> float:
    """Very rough credit estimate; CFO uses a more precise calculation."""
    return round((usage.input_tokens * 0.000003 + usage.output_tokens * 0.000015), 6)


def to_openai_tool_schema(tool: Tool) -> dict[str, Any]:
    """Convert an internal Tool into an OpenAI-compatible tool schema
    so the model sees it as a callable function."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }
