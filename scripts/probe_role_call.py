"""Probe: make ONE model call with a role's exact tool schema.

Why this exists. A live eval brief (tico-logo) ran 60 minutes and
timed out. The Designer's turn woke up, took the assignment, and
produced no file, no message and no error -- and the API logged a
scattering of "400 Bad Request" around the same window. A 400 from
the chat completions endpoint is a malformed request: a model name
the API refuses, or a tool schema it rejects, or an extra_body the
model does not support. Any of those would silently kill every turn
for that role.

So: build the role's tool list exactly the way the agent does, send
one call, and print the response -- or the error body, which is
where the reason is.

Usage: python probe_role_call.py <Role> [model] [thinking]
"""
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, "/usr/local/lib/python3.12/site-packages")

from agentkernel.prompts import ROLE_TOOL_ALLOWLIST  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    BUILTIN_TOOLS,
    capability_tools_for,
    to_openai_tool_schema,
)

role = sys.argv[1]
model = sys.argv[2] if len(sys.argv) > 2 else "MiniMax-M3"
thinking = sys.argv[3] if len(sys.argv) > 3 else "off"

allow = ROLE_TOOL_ALLOWLIST.get(role)
if allow is None:
    tools = list(BUILTIN_TOOLS)
else:
    tools = [t for t in BUILTIN_TOOLS if t.name in allow]
# The live company config has no capabilities, so no capability tools.
tools.extend(capability_tools_for(role, {"reasoning": [], "image": [], "tts": []}))
schema = [to_openai_tool_schema(t) for t in tools]
print(f"role={role} model={model} thinking={thinking}")
print("tools:", [t["function"]["name"] for t in schema])

URL = os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.io/v1") + "/chat/completions"
KEY = os.environ.get("MINIMAX_API_KEY", "")


def call(payload, label):
    req = urllib.request.Request(
        URL, data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    try:
        r = urllib.request.urlopen(req, timeout=90)
        body = r.read().decode("utf-8", "replace")
        print(f"{label}: OK {body[:300]}")
    except urllib.error.HTTPError as e:
        print(f"{label}: HTTP {e.code} {e.read().decode('utf-8','replace')[:800]}")
    except Exception as e:
        print(f"{label}: ERR {type(e).__name__} {str(e)[:300]}")


base = {"model": model,
        "messages": [{"role": "user", "content": "Reply with the single word: ready"}],
        "max_tokens": 64}

call(base, "no tools")
if schema:
    call(dict(base, tools=schema), "with tools")
    if thinking == "on":
        call(dict(base, tools=schema,
                  extra_body={"reasoning_split": True}), "with tools + thinking")
