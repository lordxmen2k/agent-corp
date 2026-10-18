"""Built-in plugin manifests.

These don't actually spawn a subprocess — they're "internal" plugins that the
plugin manager handles directly via the `kind: "internal"` flag. Each entry
defines:

  - id, name, description (what the user sees)
  - tools (MCP-style tool list: name, description, inputSchema)
  - handler (Python callable that actually does the work)

When installed, the plugin is added to the registry with a special sentinel
"command" that the plugin_manager.py recognizes for internal routing. We keep
this module pure data + handlers; the plugin_manager handles lifecycle.

Tool schemas follow JSON Schema (subset supported by MCP: type, properties, required).
"""
from __future__ import annotations

import datetime as _dt
import os
import subprocess as _sp
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Any, Callable


# ---------------------------------------------------------------------------
# Tool definitions (MCP-shaped)
# ---------------------------------------------------------------------------

def _schema(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": required or [],
    }


WEB_SEARCH_TOOL = {
    "name": "web_search",
    "description": "Search the web for a query. Returns a list of {title, url, snippet} results.",
    "inputSchema": _schema({
        "query": {"type": "string", "description": "Search query"},
        "max_results": {"type": "integer", "description": "Max results to return (default 5)"},
    }, required=["query"]),
}

DATETIME_TOOL = {
    "name": "datetime_now",
    "description": "Return the current date/time in ISO 8601 with timezone.",
    "inputSchema": _schema({
        "tz": {"type": "string", "description": "IANA timezone name (e.g. America/New_York). Defaults to UTC."},
    }),
}

SAFE_READ_TOOL = {
    "name": "safe_read_file",
    "description": "Read a file from an allowed directory. Refuses to read files outside the workspace.",
    "inputSchema": _schema({
        "path": {"type": "string", "description": "Absolute or workspace-relative path"},
        "max_bytes": {"type": "integer", "description": "Maximum bytes to read (default 200000)"},
    }, required=["path"]),
}

SAFE_RUN_PYTHON_TOOL = {
    "name": "safe_run_python",
    "description": "Run a short Python snippet in a sandboxed subprocess. Returns stdout. Timeout 30s.",
    "inputSchema": _schema({
        "code": {"type": "string", "description": "Python 3.12 source. No imports of os/sys/subprocess allowed."},
        "timeout_s": {"type": "integer", "description": "Timeout in seconds (default 10, max 30)"},
    }, required=["code"]),
}

ECHO_TOOL = {
    "name": "echo",
    "description": "Echo back the arguments. Useful for testing plugin plumbing.",
    "inputSchema": _schema({
        "message": {"type": "string", "description": "Message to echo back"},
    }, required=["message"]),
}


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

def _workspace_root() -> Path:
    return Path(os.environ.get("AGENT_CORP_WORKSPACE", "/data/workspaces")).resolve()


def _web_search_handler(args: dict[str, Any]) -> dict[str, Any]:
    query = (args.get("query") or "").strip()
    if not query:
        return {"content": [{"type": "text", "text": "query is required"}], "isError": True}
    max_results = int(args.get("max_results") or 5)
    # Two strategies: (1) try DuckDuckGo's HTML endpoint; (2) fall back to a stub.
    # We deliberately do NOT scrape arbitrary sites — just structured search.
    url = "https://duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; AgentCorp/2.0)"})
        with urllib.request.urlopen(req, timeout=8.0) as r:
            html = r.read().decode("utf-8", errors="replace")
        # very simple scrape: <a class="result__a" href="...">title</a> + <a class="result__snippet">snip</a>
        import re
        titles = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.DOTALL)
        snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.DOTALL)
        results = []
        for i, (href, title) in enumerate(titles[:max_results]):
            clean_title = re.sub(r"<[^>]+>", "", title).strip()
            snip = re.sub(r"<[^>]+>", "", snippets[i]).strip() if i < len(snippets) else ""
            results.append({"title": clean_title, "url": href, "snippet": snip})
        if not results:
            results = [{"title": "(no results)", "url": url, "snippet": "DuckDuckGo returned no parsed results. Try a different query."}]
        return {"content": [{"type": "text", "text": json_dumps(results)}]}
    except Exception as e:
        return {"content": [{"type": "text", "text": f"search failed: {e}"}], "isError": True}


def _datetime_handler(args: dict[str, Any]) -> dict[str, Any]:
    tz = args.get("tz") or "UTC"
    try:
        from zoneinfo import ZoneInfo
        now = _dt.datetime.now(ZoneInfo(tz))
    except Exception:
        now = _dt.datetime.utcnow()
    return {"content": [{"type": "text", "text": now.isoformat()}]}


def _safe_read_handler(args: dict[str, Any]) -> dict[str, Any]:
    raw = (args.get("path") or "").strip()
    if not raw:
        return {"content": [{"type": "text", "text": "path is required"}], "isError": True}
    max_bytes = int(args.get("max_bytes") or 200000)
    root = _workspace_root()
    p = Path(raw)
    if not p.is_absolute():
        p = (root / raw).resolve()
    try:
        p.resolve().relative_to(root)
    except ValueError:
        return {"content": [{"type": "text", "text": f"refused: {p} is outside workspace {root}"}], "isError": True}
    if not p.exists():
        return {"content": [{"type": "text", "text": f"not found: {p}"}], "isError": True}
    try:
        data = p.read_bytes()[:max_bytes]
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("utf-8", errors="replace")
        return {"content": [{"type": "text", "text": text, "annotations": {"size": len(data), "path": str(p)}}]}
    except Exception as e:
        return {"content": [{"type": "text", "text": f"read failed: {e}"}], "isError": True}


_FORBIDDEN_PY_IMPORTS = ("os", "sys", "subprocess", "shutil", "pathlib", "socket", "ctypes", "multiprocessing")


def _safe_run_python_handler(args: dict[str, Any]) -> dict[str, Any]:
    code = args.get("code") or ""
    timeout = min(int(args.get("timeout_s") or 10), 30)
    # Refuse obviously dangerous imports — defense in depth (we already run in
    # a container, but plugins shouldn't be a backdoor).
    for bad in _FORBIDDEN_PY_IMPORTS:
        if f"import {bad}" in code or f"from {bad}" in code:
            return {"content": [{"type": "text", "text": f"refused: import of '{bad}' is not allowed in safe_run_python"}], "isError": True}
    try:
        proc = _sp.run(
            [sys.executable, "-I", "-S", "-c", code],
            capture_output=True,
            text=True,
            timeout=timeout,
            env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        out = proc.stdout or ""
        err = proc.stderr or ""
        if err:
            out = (out + ("\n--- stderr ---\n" if out else "") + err).strip()
        if proc.returncode != 0:
            return {"content": [{"type": "text", "text": out or "(no output)", "annotations": {"returncode": proc.returncode}}], "isError": True}
        return {"content": [{"type": "text", "text": out}]}
    except _sp.TimeoutExpired:
        return {"content": [{"type": "text", "text": f"timeout after {timeout}s"}], "isError": True}
    except Exception as e:
        return {"content": [{"type": "text", "text": f"exec failed: {e}"}], "isError": True}


def _echo_handler(args: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json_dumps(args)}]}


def json_dumps(obj: Any) -> str:
    import json
    return json.dumps(obj, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Built-in plugin registry
# ---------------------------------------------------------------------------

# Each entry: id -> manifest + dispatch table
BUILTINS: dict[str, dict[str, Any]] = {
    "builtin.web_search": {
        "id": "builtin.web_search",
        "kind": "internal",
        "name": "Web Search",
        "version": "1.0.0",
        "description": "Search the public web for any topic. Returns titles, URLs, and snippets.",
        "icon": "🔎",
        "category": "lookup",
        "tools": [WEB_SEARCH_TOOL],
        "handlers": {"web_search": _web_search_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.datetime_now": {
        "id": "builtin.datetime_now",
        "kind": "internal",
        "name": "Date & Time",
        "version": "1.0.0",
        "description": "Get the current date and time in any timezone.",
        "icon": "🕒",
        "category": "utility",
        "tools": [DATETIME_TOOL],
        "handlers": {"datetime_now": _datetime_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.safe_read_file": {
        "id": "builtin.safe_read_file",
        "kind": "internal",
        "name": "Read Workspace Files",
        "version": "1.0.0",
        "description": "Read files from your workspace. Refuses anything outside the workspace root.",
        "icon": "📄",
        "category": "data",
        "tools": [SAFE_READ_TOOL],
        "handlers": {"safe_read_file": _safe_read_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.safe_run_python": {
        "id": "builtin.safe_run_python",
        "kind": "internal",
        "name": "Run Python (sandboxed)",
        "version": "1.0.0",
        "description": "Run a small Python snippet in a sandboxed subprocess. No os/sys/subprocess imports. 30s timeout.",
        "icon": "🐍",
        "category": "compute",
        "tools": [SAFE_RUN_PYTHON_TOOL],
        "handlers": {"safe_run_python": _safe_run_python_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.echo": {
        "id": "builtin.echo",
        "kind": "internal",
        "name": "Echo",
        "version": "1.0.0",
        "description": "Echo back whatever you send. Useful for testing the plugin plumbing.",
        "icon": "🔊",
        "category": "utility",
        "tools": [ECHO_TOOL],
        "handlers": {"echo": _echo_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
}


def list_builtins() -> list[dict[str, Any]]:
    """Return manifests for the dashboard / library UI."""
    out = []
    for bid, m in BUILTINS.items():
        out.append({
            "id": bid,
            "kind": m["kind"],
            "name": m["name"],
            "version": m["version"],
            "description": m["description"],
            "icon": m.get("icon", "🧩"),
            "category": m.get("category", "general"),
            "tools": m["tools"],
            "required_env": m.get("required_env", []),
        })
    return out


def invoke_builtin(plugin_id: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Dispatch a tool call for an internal plugin. Returns the MCP-shaped result."""
    m = BUILTINS.get(plugin_id)
    if not m:
        return {"content": [{"type": "text", "text": f"unknown built-in plugin {plugin_id}"}], "isError": True}
    handler = m["handlers"].get(tool_name)
    if not handler:
        return {"content": [{"type": "text", "text": f"plugin {plugin_id} has no tool {tool_name}"}], "isError": True}
    try:
        return handler(arguments or {})
    except Exception as e:
        return {"content": [{"type": "text", "text": f"handler error: {e}"}], "isError": True}