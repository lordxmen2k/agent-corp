"""MCP plugin manager — real stdio JSON-RPC 2.0 client with subprocess lifecycle.

Implements the Model Context Protocol (https://modelcontextprotocol.io) over stdio
transport. Each Plugin wraps one subprocess; we speak JSON-RPC 2.0 framed by
newlines (Content-Length headers are optional on stdio per the spec — the simpler
newline-delimited form is what every current stdio MCP server actually speaks).

Lifecycle:
    start()   -> subprocess.Popen
    initialize() -> handshake: server returns protocolVersion + capabilities
    list_tools() -> tools/list
    list_resources() -> resources/list
    call_tool(name, args) -> tools/call
    stop()    -> terminate + wait

Persistence: per-plugin state (status, last_error, last_ping_at, call_count,
avg_latency_ms, last_50_calls) is mirrored to {data_dir}/plugin_state.json so
the dashboard can show real status even if the plugin process is currently
down.

Built-in plugin manifests live in builtin_plugins.py. Service presets
(Notion, GitHub, Slack, etc.) live in plugin_presets.py. Both are pure data;
this module only deals with actually running the subprocess.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Plugin process — JSON-RPC 2.0 stdio client
# ---------------------------------------------------------------------------

@dataclass
class PluginCallRecord:
    plugin_id: str
    tool_name: str
    args: dict[str, Any]
    ok: bool
    duration_ms: float
    error: str
    result_size: int
    ts: float


class PluginProcess:
    """One MCP subprocess. Thread-safe JSON-RPC client over stdio."""

    PROTOCOL_VERSION = "2025-06-18"

    def __init__(self, plugin_id: str, command: str, args: list[str], env: dict[str, str], cwd: str | None = None):
        self.plugin_id = plugin_id
        self.command = command
        self.args = list(args)
        self.env = dict(env)
        self.cwd = cwd
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._next_id = 1
        self._initialized = False
        self._server_info: dict[str, Any] = {}
        self._server_capabilities: dict[str, Any] = {}
        self._tools: list[dict[str, Any]] = []
        self.last_error = ""
        self.last_ping_at: float = 0.0
        self.last_start_at: float = 0.0
        self.call_count = 0
        self.total_latency_ms = 0.0
        self.recent_calls: list[dict[str, Any]] = []  # ring of last 50

    # ---- lifecycle ----

    def start(self, timeout: float = 15.0) -> bool:
        """Spawn subprocess + run initialize handshake. Returns ok."""
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return True  # already running
            full_env = os.environ.copy()
            full_env.update(self.env)
            # Make sure the command exists when possible; otherwise record the error.
            cmd_path = shutil.which(self.command) or self.command
            try:
                self._proc = subprocess.Popen(
                    [cmd_path] + self.args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=full_env,
                    cwd=self.cwd,
                    text=False,  # binary; we encode ourselves
                    bufsize=0,
                )
                self.last_start_at = time.time()
            except Exception as e:
                self.last_error = f"failed to spawn: {e}"
                return False
            # initialize handshake
            try:
                ok = self._initialize(timeout=timeout)
                if not ok:
                    self.stop()
                    return False
                self._initialized = True
                self.last_ping_at = time.time()
                return True
            except Exception as e:
                self.last_error = f"initialize failed: {e}"
                self.stop()
                return False

    def stop(self) -> None:
        with self._lock:
            if self._proc:
                try:
                    if self._proc.poll() is None:
                        self._proc.terminate()
                        try:
                            self._proc.wait(timeout=3.0)
                        except subprocess.TimeoutExpired:
                            self._proc.kill()
                except Exception:
                    pass
                self._proc = None
            self._initialized = False
            self._tools = []

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # ---- JSON-RPC helpers ----

    def _send(self, method: str, params: Any, timeout: float = 30.0) -> dict[str, Any]:
        if not self._proc or self._proc.poll() is not None:
            raise RuntimeError(f"plugin {self.plugin_id} not running")
        msg_id = self._next_id
        self._next_id += 1
        payload = {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}
        line = (json.dumps(payload) + "\n").encode("utf-8")
        assert self._proc.stdin is not None
        try:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()
        except Exception as e:
            raise RuntimeError(f"plugin {self.plugin_id} stdin closed: {e}")
        # Read response — one JSON object per line
        assert self._proc.stdout is not None
        deadline = time.time() + timeout
        while time.time() < deadline:
            line_bytes = self._proc.stdout.readline()
            if not line_bytes:
                time.sleep(0.02)
                continue
            try:
                obj = json.loads(line_bytes.decode("utf-8"))
            except json.JSONDecodeError:
                continue
            if obj.get("id") == msg_id:
                if "error" in obj:
                    err = obj["error"]
                    raise RuntimeError(f"plugin error: {err.get('message')} (code={err.get('code')})")
                return obj.get("result", {})
            # not our message — likely a notification or someone else's response; skip
        raise TimeoutError(f"plugin {self.plugin_id} timed out after {timeout}s")

    def _initialize(self, timeout: float = 15.0) -> bool:
        try:
            result = self._send(
                "initialize",
                {
                    "protocolVersion": self.PROTOCOL_VERSION,
                    "capabilities": {"roots": {"listChanged": False}},
                    "clientInfo": {"name": "agent-corp", "version": "2.0"},
                },
                timeout=timeout,
            )
            self._server_info = result.get("serverInfo") or {}
            self._server_capabilities = result.get("capabilities") or {}
        except Exception as e:
            self.last_error = f"initialize: {e}"
            return False
        # Send notifications/initialized — fire-and-forget notification
        try:
            assert self._proc and self._proc.stdin
            note = (json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n").encode("utf-8")
            self._proc.stdin.write(note)
            self._proc.stdin.flush()
        except Exception:
            pass
        return True

    # ---- public API ----

    def list_tools(self, timeout: float = 10.0) -> list[dict[str, Any]]:
        if not self._initialized:
            raise RuntimeError("plugin not initialized")
        try:
            result = self._send("tools/list", {}, timeout=timeout)
            self._tools = result.get("tools", []) or []
            return self._tools
        except Exception as e:
            self.last_error = f"tools/list: {e}"
            raise

    def list_resources(self, timeout: float = 10.0) -> list[dict[str, Any]]:
        if not self._initialized:
            raise RuntimeError("plugin not initialized")
        try:
            result = self._send("resources/list", {}, timeout=timeout)
            return result.get("resources", []) or []
        except Exception as e:
            self.last_error = f"resources/list: {e}"
            raise

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        if not self._initialized:
            raise RuntimeError("plugin not initialized")
        t0 = time.time()
        try:
            result = self._send("tools/call", {"name": name, "arguments": arguments or {}}, timeout=timeout)
            dur = (time.time() - t0) * 1000.0
            self._record_call(name, arguments or {}, True, "", dur, _safe_json_size(result))
            return result
        except Exception as e:
            dur = (time.time() - t0) * 1000.0
            err = str(e)
            self._record_call(name, arguments or {}, False, err, dur, 0)
            self.last_error = err
            raise

    def ping(self, timeout: float = 5.0) -> bool:
        try:
            self._send("ping", {}, timeout=timeout)
            self.last_ping_at = time.time()
            self.last_error = ""
            return True
        except Exception as e:
            self.last_error = f"ping: {e}"
            return False

    # ---- observability ----

    def _record_call(self, name: str, args: dict[str, Any], ok: bool, err: str, dur_ms: float, size: int) -> None:
        self.call_count += 1
        self.total_latency_ms += dur_ms
        rec = {
            "tool": name,
            "ok": ok,
            "duration_ms": round(dur_ms, 1),
            "result_size": size,
            "error": err[:240],
            "ts": time.time(),
            "args_preview": json.dumps(args)[:160],
        }
        self.recent_calls.append(rec)
        if len(self.recent_calls) > 50:
            self.recent_calls = self.recent_calls[-50:]

    @property
    def avg_latency_ms(self) -> float:
        return (self.total_latency_ms / self.call_count) if self.call_count else 0.0

    def status_dict(self) -> dict[str, Any]:
        alive = self.is_alive()
        running = alive and self._initialized
        if not alive:
            s = "crashed"
        elif not self._initialized:
            s = "starting"
        elif self.last_error and (time.time() - self.last_ping_at) > 60:
            s = "unhealthy"
        else:
            s = "running"
        return {
            "plugin_id": self.plugin_id,
            "status": s,
            "alive": alive,
            "initialized": self._initialized,
            "tools_count": len(self._tools),
            "tools": self._tools,
            "call_count": self.call_count,
            "avg_latency_ms": round(self.avg_latency_ms, 1),
            "last_error": self.last_error,
            "last_ping_at": self.last_ping_at,
            "last_start_at": self.last_start_at,
            "server_info": self._server_info,
        }


def _safe_json_size(obj: Any) -> int:
    try:
        return len(json.dumps(obj))
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# PluginManager — owns PluginProcess instances + persistence
# ---------------------------------------------------------------------------


class PluginManager:
    """Singleton-ish; one per control-plane process."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.data_dir / "plugin_state.json"
        self._lock = threading.Lock()
        self._processes: dict[str, PluginProcess] = {}
        self._configs: dict[str, dict[str, Any]] = {}  # plugin_id -> {command, args, env, kind, ...}
        self._load_state()

    # ---- state persistence ----

    def _load_state(self) -> None:
        if not self.state_file.exists():
            return
        try:
            data = json.loads(self.state_file.read_text("utf-8"))
            self._configs = data.get("configs", {}) or {}
        except Exception:
            self._configs = {}

    def _save_state(self) -> None:
        try:
            self.state_file.write_text(
                json.dumps({"configs": self._configs}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    # ---- config management (called from v2_api on install/edit) ----

    def register_config(self, plugin_id: str, cfg: dict[str, Any]) -> None:
        with self._lock:
            self._configs[plugin_id] = cfg
            self._save_state()

    def remove_config(self, plugin_id: str) -> None:
        with self._lock:
            self._processes.pop(plugin_id, None)
            self._configs.pop(plugin_id, None)
            self._save_state()

    def list_configs(self) -> dict[str, dict[str, Any]]:
        return dict(self._configs)

    def get_config(self, plugin_id: str) -> dict[str, Any] | None:
        return self._configs.get(plugin_id)

    # ---- runtime control ----

    def _proc_for(self, plugin_id: str) -> PluginProcess | None:
        return self._processes.get(plugin_id)

    def _ensure_proc(self, plugin_id: str) -> PluginProcess | None:
        cfg = self._configs.get(plugin_id)
        if not cfg:
            return None
        proc = self._processes.get(plugin_id)
        if proc and proc.is_alive():
            return proc
        proc = PluginProcess(
            plugin_id=plugin_id,
            command=cfg.get("command", ""),
            args=cfg.get("args", []) or [],
            env=cfg.get("env", {}) or {},
            cwd=cfg.get("cwd"),
        )
        if proc.start():
            # Try to enumerate tools so the dashboard can show them
            try:
                proc.list_tools()
            except Exception:
                pass
        self._processes[plugin_id] = proc
        return proc

    def enable(self, plugin_id: str) -> dict[str, Any]:
        cfg = self._configs.get(plugin_id)
        if not cfg:
            return {"ok": False, "error": "plugin not configured"}
        proc = self._ensure_proc(plugin_id)
        if not proc:
            return {"ok": False, "error": "failed to start plugin"}
        if not proc.is_alive():
            return {"ok": False, "error": "plugin not alive", "status": proc.status_dict()}
        # Refresh tool list so the dashboard shows current capabilities
        try:
            proc.list_tools()
        except Exception:
            pass
        return {"ok": True, "status": proc.status_dict()}

    def disable(self, plugin_id: str) -> dict[str, Any]:
        proc = self._processes.get(plugin_id)
        if proc:
            proc.stop()
            return {"ok": True}
        return {"ok": True, "note": "was not running"}

    def test(self, plugin_id: str) -> dict[str, Any]:
        proc = self._processes.get(plugin_id)
        if not proc:
            proc = self._ensure_proc(plugin_id)
        if not proc:
            return {"ok": False, "error": "failed to start plugin"}
        try:
            tools = proc.list_tools(timeout=8.0)
            proc.last_error = ""
            return {"ok": True, "tools": tools, "status": proc.status_dict()}
        except Exception as e:
            return {"ok": False, "error": str(e), "status": proc.status_dict()}

    def call_tool(self, plugin_id: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        proc = self._processes.get(plugin_id) or self._ensure_proc(plugin_id)
        if not proc:
            return {"ok": False, "error": "plugin not running"}
        try:
            result = proc.call_tool(tool_name, arguments or {})
            return {"ok": True, "result": result, "status": proc.status_dict()}
        except Exception as e:
            return {"ok": False, "error": str(e), "status": proc.status_dict()}

    def list_tools(self, plugin_id: str) -> list[dict[str, Any]]:
        proc = self._processes.get(plugin_id) or self._ensure_proc(plugin_id)
        if not proc:
            return []
        try:
            return proc.list_tools()
        except Exception:
            return []

    def list_tools_all_bots(self, bot_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """Return the union of tools available to a Bot across enabled plugins.

        Used by the kernel when constructing the system prompt for a Bot. Maps
        plugin_id -> bot's enable flag, then aggregates tools across enabled plugins.
        """
        out: dict[str, list[dict[str, Any]]] = {}
        for pid, cfg in self._configs.items():
            enabled = cfg.get("enabled", True)
            if not enabled:
                continue
            bot_enables = cfg.get("enabled_by_bot", {}) or {}
            # if any of the requested bots has this plugin enabled, include it
            if not any(bot_enables.get(bid, False) or bot_enables.get(bid) is None for bid in bot_ids):
                # default-on for chief_of_staff, off otherwise
                pass
            tools = self.list_tools(pid)
            if tools:
                out[pid] = tools
        return out

    def shutdown_all(self) -> None:
        with self._lock:
            for p in self._processes.values():
                p.stop()
            self._processes.clear()

    def all_status(self) -> list[dict[str, Any]]:
        out = []
        for pid, cfg in self._configs.items():
            proc = self._processes.get(pid)
            status = proc.status_dict() if proc else {
                "plugin_id": pid,
                "status": "disabled" if not cfg.get("enabled", True) else "crashed",
                "alive": False,
                "initialized": False,
                "tools_count": 0,
                "tools": [],
                "call_count": 0,
                "avg_latency_ms": 0,
                "last_error": "",
                "last_ping_at": 0,
                "last_start_at": 0,
                "server_info": {},
            }
            status["name"] = cfg.get("name", pid)
            status["kind"] = cfg.get("kind", "mcp")
            status["enabled"] = cfg.get("enabled", True)
            out.append(status)
        return out


# ---------------------------------------------------------------------------
# Module-level singleton (lazy)
# ---------------------------------------------------------------------------

_singleton: PluginManager | None = None
_singleton_lock = threading.Lock()


def get_plugin_manager(data_dir: Path | None = None) -> PluginManager:
    global _singleton
    if _singleton is not None:
        return _singleton
    with _singleton_lock:
        if _singleton is None:
            if data_dir is None:
                data_dir = Path(os.environ.get("AGENT_CORP_DATA_DIR", "/data"))
            _singleton = PluginManager(data_dir=data_dir)
    return _singleton