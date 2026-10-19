"""POST a smoke-test MCP server config to verify the Custom MCP install endpoint."""
import json
import urllib.request


def api(method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"http://localhost:8080{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    # Try to install a smoke-test custom MCP plugin via the install endpoint
    # The form would JSON-encode {name, kind, command, args, env, icon, description}
    payload = {
        "name": "Smoke Test MCP (UI)",
        "kind": "mcp",
        "command": "echo",  # We use `echo` as a fake command because stdio MCP is hard without uvx
        "args": ["hello"],
        "env": {},
        "icon": "🧪",
        "description": "Smoke-test plugin created via the Custom MCP install path.",
        "required_env": [],
        "enabled_by_bot": {},
        "enabled": True,
    }
    try:
        result = api("POST", "/api/v2/plugins/install-custom", payload)
        print("INSTALLED:")
        print(json.dumps(result, indent=2, default=str))
        # Verify it appears in the list
        plugins = api("GET", "/api/v2/plugins")["plugins"]
        match = [p for p in plugins if p["name"] == "Smoke Test MCP (UI)"]
        print(f"LIST_MATCH: {len(match)} plugins with that name")
        # Remove it for clean state
        if match:
            pid = match[0]["id"]
            deleted = api("DELETE", f"/api/v2/plugins/{pid}")
            print("CLEANUP:", deleted)
    except urllib.error.HTTPError as e:
        print(f"HTTP ERROR {e.code}: {e.reason}")
        print("body:", e.read().decode("utf-8"))
    except Exception as e:
        print(f"ERROR: {e}")


if __name__ == "__main__":
    main()
