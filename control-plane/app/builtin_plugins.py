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


# v2.1.6: open-source utilities. No API key required for any of these.
# They wrap stdlib + pure-Python packages so the orchestrator can use
# them in-process without spawning an MCP subprocess.

WORD_COUNT_TOOL = {
    "name": "text_stats",
    "description": "Compute text statistics: characters, words, sentences, lines, reading time.",
    "inputSchema": _schema({
        "text": {"type": "string", "description": "The text to analyze"},
    }, required=["text"]),
}

HASH_TOOL = {
    "name": "hash_text",
    "description": "Hash text with md5 / sha1 / sha256 / sha512 / blake2b. Pure-Python, no key.",
    "inputSchema": _schema({
        "text": {"type": "string", "description": "Text to hash"},
        "algorithm": {"type": "string", "description": "md5 | sha1 | sha256 | sha512 | blake2b (default sha256)"},
    }, required=["text"]),
}

UUID_TOOL = {
    "name": "uuid_generate",
    "description": "Generate one or more random UUIDv4 strings. Pure-Python, no key.",
    "inputSchema": _schema({
        "count": {"type": "integer", "description": "How many UUIDs to generate (default 1, max 100)"},
        "namespace": {"type": "string", "description": "Optional: 'task' / 'spec' / 'subtask' — used for categorization in logs"},
    }),
}

URL_TOOL = {
    "name": "url_parse",
    "description": "Parse a URL into scheme, host, port, path, query (as dict), fragment. Pure-Python.",
    "inputSchema": _schema({
        "url": {"type": "string", "description": "The URL to parse"},
    }, required=["url"]),
}

DIFF_TOOL = {
    "name": "text_diff",
    "description": "Unified diff between two texts. Pure-Python difflib.",
    "inputSchema": _schema({
        "a": {"type": "string", "description": "First text"},
        "b": {"type": "string", "description": "Second text"},
        "label_a": {"type": "string", "description": "Label for the first text (default 'a')"},
        "label_b": {"type": "string", "description": "Label for the second text (default 'b')"},
    }, required=["a", "b"]),
}

COLOR_TOOL = {
    "name": "color_utils",
    "description": "Color conversions (hex <-> rgb <-> hsl), and pick-a-palette-from-image (if path given).",
    "inputSchema": _schema({
        "action": {"type": "string", "description": "'hex_to_rgb' | 'rgb_to_hex' | 'hsl_to_hex' | 'palette'"},
        "value": {"type": "string", "description": "Input value (depends on action)"},
        "image_path": {"type": "string", "description": "For palette: path to an image file"},
        "count": {"type": "integer", "description": "For palette: how many swatches (default 5)"},
    }, required=["action"]),
}

CSV_TOOL = {
    "name": "csv_parse",
    "description": "Parse CSV text into a list of row dicts. Pure-Python.",
    "inputSchema": _schema({
        "text": {"type": "string", "description": "CSV text"},
        "delimiter": {"type": "string", "description": "Field delimiter (default ',')"},
        "max_rows": {"type": "integer", "description": "Max rows to return (default 1000)"},
    }, required=["text"]),
}

PIL_IMAGE_TOOL = {
    "name": "make_placeholder_image",
    "description": "Generate a small placeholder PNG (1024x1024 default) with a colored gradient + caption. Pure-Python (Pillow). NO external API. Useful as a last-resort fallback when image_generate is unavailable.",
    "inputSchema": _schema({
        "text": {"type": "string", "description": "Caption text to render on the image"},
        "size": {"type": "string", "description": "WxH, default 1024x1024"},
        "bg_hex": {"type": "string", "description": "Background hex color, default '#1A1A1A'"},
        "fg_hex": {"type": "string", "description": "Foreground (text) hex color, default '#F2E8D5'"},
        "out_path": {"type": "string", "description": "Where to save the PNG. Required."},
    }, required=["text", "out_path"]),
}

PANDOC_LITE_TOOL = {
    "name": "md_to_html",
    "description": "Convert markdown text to HTML using Python's markdown library. Pure-Python, no API key.",
    "inputSchema": _schema({
        "markdown": {"type": "string", "description": "Markdown source"},
        "out_path": {"type": "string", "description": "Where to save the HTML. If omitted, returns HTML in the result."},
    }, required=["markdown"]),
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


# v2.1.6: open-source utility handlers. All run in-process; no API key,
# no MCP subprocess, no external network except the stdlib / Pillow /
# markdown pip packages (all open source).

def _text_stats_handler(args: dict[str, Any]) -> dict[str, Any]:
    text = args.get("text") or ""
    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    words = len([w for w in text.split() if w])
    sentences = max(1, text.count(".") + text.count("!") + text.count("?"))
    chars = len(text)
    chars_no_ws = len(text.replace(" ", "").replace("\n", ""))
    # reading time at 250 wpm
    reading_min = round(words / 250, 2)
    return {"content": [{"type": "text", "text": json_dumps({
        "chars": chars, "chars_no_whitespace": chars_no_ws,
        "words": words, "sentences": sentences, "lines": lines,
        "reading_time_minutes": reading_min,
    })}]}


def _hash_text_handler(args: dict[str, Any]) -> dict[str, Any]:
    import hashlib
    text = args.get("text") or ""
    algo = (args.get("algorithm") or "sha256").lower()
    try:
        h = hashlib.new(algo)
    except ValueError:
        return {"content": [{"type": "text", "text": f"unsupported algorithm: {algo}"}], "isError": True}
    h.update(text.encode("utf-8"))
    return {"content": [{"type": "text", "text": h.hexdigest()}]}


def _uuid_generate_handler(args: dict[str, Any]) -> dict[str, Any]:
    import uuid
    count = max(1, min(int(args.get("count") or 1), 100))
    namespace = args.get("namespace") or ""
    prefix = f"{namespace}_" if namespace else ""
    return {"content": [{"type": "text", "text": json_dumps(
        [f"{prefix}{uuid.uuid4()}" for _ in range(count)]
    )}]}


def _url_parse_handler(args: dict[str, Any]) -> dict[str, Any]:
    from urllib.parse import urlparse, parse_qs
    url = args.get("url") or ""
    try:
        p = urlparse(url)
        return {"content": [{"type": "text", "text": json_dumps({
            "scheme": p.scheme, "host": p.hostname, "port": p.port,
            "path": p.path, "query": parse_qs(p.query), "fragment": p.fragment,
            "netloc": p.netloc,
        })}]}
    except Exception as e:
        return {"content": [{"type": "text", "text": f"parse failed: {e}"}], "isError": True}


def _text_diff_handler(args: dict[str, Any]) -> dict[str, Any]:
    import difflib
    a = args.get("a") or ""
    b = args.get("b") or ""
    la = args.get("label_a") or "a"
    lb = args.get("label_b") or "b"
    diff = list(difflib.unified_diff(
        a.splitlines(keepends=True), b.splitlines(keepends=True),
        fromfile=la, tofile=lb, lineterm="",
    ))
    text = "".join(diff) or "(no differences)"
    return {"content": [{"type": "text", "text": text,
                          "annotations": {"lines": len(diff)}}]}


def _color_utils_handler(args: dict[str, Any]) -> dict[str, Any]:
    action = (args.get("action") or "").strip()
    if action == "hex_to_rgb":
        h = (args.get("value") or "#000000").lstrip("#")
        if len(h) == 3:
            h = "".join(c*2 for c in h)
        if len(h) != 6:
            return {"content": [{"type": "text", "text": "hex must be 3 or 6 chars"}], "isError": True}
        return {"content": [{"type": "text", "text": json_dumps({
            "r": int(h[0:2], 16), "g": int(h[2:4], 16), "b": int(h[4:6], 16),
        })}]}
    if action == "rgb_to_hex":
        try:
            r, g, b = (int(x) for x in (args.get("value") or "0,0,0").split(","))
            return {"content": [{"type": "text", "text": "#{:02X}{:02X}{:02X}".format(
                max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)),
            )}]}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"bad value: {e}"}], "isError": True}
    if action == "palette":
        try:
            from PIL import Image
            from collections import Counter
            path = args.get("image_path")
            if not path or not Path(path).exists():
                return {"content": [{"type": "text", "text": f"image_path not found: {path}"}], "isError": True}
            count = max(1, min(int(args.get("count") or 5), 20))
            img = Image.open(path).convert("RGB").resize((128, 128))
            pixels = list(img.getdata())
            # quantize: bucket to nearest 32
            bucketed = [(r>>5<<5, g>>5<<5, b>>5<<5) for r, g, b in pixels]
            top = Counter(bucketed).most_common(count)
            palette = [{"_hex": "#{:02X}{:02X}{:02X}".format(r, g, b),
                         "rgb": [r, g, b], "count": c} for (r, g, b), c in top]
            return {"content": [{"type": "text", "text": json_dumps(palette)}]}
        except ImportError:
            return {"content": [{"type": "text", "text": "Pillow not installed"}], "isError": True}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"palette failed: {e}"}], "isError": True}
    return {"content": [{"type": "text", "text": f"unknown action: {action}"}], "isError": True}


def _csv_parse_handler(args: dict[str, Any]) -> dict[str, Any]:
    import csv, io
    text = args.get("text") or ""
    delim = args.get("delimiter") or ","
    max_rows = int(args.get("max_rows") or 1000)
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    rows = []
    for i, r in enumerate(reader):
        if i >= max_rows:
            break
        rows.append(r)
    return {"content": [{"type": "text", "text": json_dumps({
        "headers": reader.fieldnames, "rows": rows, "count": len(rows),
    })}]}


def _make_placeholder_image_handler(args: dict[str, Any]) -> dict[str, Any]:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return {"content": [{"type": "text", "text": "Pillow not installed; cannot generate placeholder image"}], "isError": True}
    text = args.get("text") or ""
    out_path = args.get("out_path")
    if not out_path:
        return {"content": [{"type": "text", "text": "out_path is required"}], "isError": True}
    try:
        w, h = (int(x) for x in (args.get("size") or "1024x1024").lower().split("x"))
    except Exception:
        return {"content": [{"type": "text", "text": "size must be WxH"}], "isError": True}
    bg = args.get("bg_hex") or "#1A1A1A"
    fg = args.get("fg_hex") or "#F2E8D5"
    img = Image.new("RGB", (w, h), bg)
    draw = ImageDraw.Draw(img)
    # Try a few common font paths; fall back to default.
    font = None
    for path in [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "C:/Windows/Fonts/arialbd.ttf",
    ]:
        if Path(path).exists():
            try:
                font = ImageFont.truetype(path, max(40, w // 18))
                break
            except Exception:
                continue
    if font is None:
        try:
            font = ImageFont.load_default()
        except Exception:
            font = None
    # Center text, multi-line if needed.
    lines = []
    cur = ""
    for word in text.split():
        if len(cur) + len(word) + 1 > 30:
            lines.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    if cur:
        lines.append(cur)
    line_h = (font.size + 12) if font is not None and hasattr(font, "size") else 30
    total_h = line_h * len(lines)
    y = (h - total_h) // 2
    for line in lines:
        try:
            bbox = draw.textbbox((0, 0), line, font=font)
            tw = bbox[2] - bbox[0]
        except Exception:
            tw = len(line) * 14
        draw.text(((w - tw) // 2, y), line, fill=fg, font=font)
        y += line_h
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return {"content": [{"type": "text", "text": json_dumps({
        "path": out_path, "width": w, "height": h, "format": "PNG",
    })}]}


def _md_to_html_handler(args: dict[str, Any]) -> dict[str, Any]:
    try:
        import markdown as _markdown
    except ImportError:
        # Fall back to a minimal in-place converter if python-markdown
        # isn't installed. Good enough for our agents.
        text = args.get("markdown") or ""
        html = "<pre>" + text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") + "</pre>"
        return {"content": [{"type": "text", "text": html}]}
    text = args.get("markdown") or ""
    html = _markdown.markdown(text, extensions=["fenced_code", "tables"])
    out_path = args.get("out_path")
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_text(html, encoding="utf-8")
        return {"content": [{"type": "text", "text": json_dumps({"path": out_path, "bytes": len(html)})}]}
    return {"content": [{"type": "text", "text": html}]}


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
    # v2.1.6: open-source utility library. None of these require an
    # API key. Agents can use them as-is or load workpieces without
    # a paid provider.
    "builtin.text_stats": {
        "id": "builtin.text_stats",
        "kind": "internal",
        "name": "Text Stats",
        "version": "1.0.0",
        "description": "Count characters, words, sentences, lines, reading time. Pure-Python.",
        "icon": "📏",
        "category": "compute",
        "tools": [WORD_COUNT_TOOL],
        "handlers": {"text_stats": _text_stats_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.hash_text": {
        "id": "builtin.hash_text",
        "kind": "internal",
        "name": "Hash Text",
        "version": "1.0.0",
        "description": "Hash text with md5/sha1/sha256/sha512/blake2b. Pure-Python hashlib.",
        "icon": "🔒",
        "category": "compute",
        "tools": [HASH_TOOL],
        "handlers": {"hash_text": _hash_text_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.uuid_generate": {
        "id": "builtin.uuid_generate",
        "kind": "internal",
        "name": "UUID Generator",
        "version": "1.0.0",
        "description": "Generate random UUIDv4 strings. Pure-Python.",
        "icon": "🆔",
        "category": "utility",
        "tools": [UUID_TOOL],
        "handlers": {"uuid_generate": _uuid_generate_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.url_parse": {
        "id": "builtin.url_parse",
        "kind": "internal",
        "name": "URL Parse",
        "version": "1.0.0",
        "description": "Parse URLs into scheme/host/port/path/query/fragment. Pure-Python.",
        "icon": "🔗",
        "category": "utility",
        "tools": [URL_TOOL],
        "handlers": {"url_parse": _url_parse_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.text_diff": {
        "id": "builtin.text_diff",
        "kind": "internal",
        "name": "Text Diff",
        "version": "1.0.0",
        "description": "Unified diff between two texts. Pure-Python difflib.",
        "icon": "🪄",
        "category": "compute",
        "tools": [DIFF_TOOL],
        "handlers": {"text_diff": _text_diff_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.color_utils": {
        "id": "builtin.color_utils",
        "kind": "internal",
        "name": "Color Utils",
        "version": "1.0.0",
        "description": "Hex<->RGB conversions + image palette extractor (Pillow). Pure-Python.",
        "icon": "🎨",
        "category": "design",
        "tools": [COLOR_TOOL],
        "handlers": {"color_utils": _color_utils_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.csv_parse": {
        "id": "builtin.csv_parse",
        "kind": "internal",
        "name": "CSV Parse",
        "version": "1.0.0",
        "description": "Parse CSV text into row dicts. Pure-Python csv module.",
        "icon": "📊",
        "category": "data",
        "tools": [CSV_TOOL],
        "handlers": {"csv_parse": _csv_parse_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.make_placeholder_image": {
        "id": "builtin.make_placeholder_image",
        "kind": "internal",
        "name": "Make Placeholder Image",
        "version": "1.0.0",
        "description": "Generate a PNG placeholder (colored background + caption). Pure-Python (Pillow). No API key. Use as a last-resort fallback when image_generate is unavailable.",
        "icon": "🖼️",
        "category": "design",
        "tools": [PIL_IMAGE_TOOL],
        "handlers": {"make_placeholder_image": _make_placeholder_image_handler},
        "required_env": [],
        "default_enabled_by_bot": True,
    },
    "builtin.md_to_html": {
        "id": "builtin.md_to_html",
        "kind": "internal",
        "name": "Markdown → HTML",
        "version": "1.0.0",
        "description": "Convert markdown to HTML (fenced code + tables). Pure-Python.",
        "icon": "📝",
        "category": "data",
        "tools": [PANDOC_LITE_TOOL],
        "handlers": {"md_to_html": _md_to_html_handler},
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