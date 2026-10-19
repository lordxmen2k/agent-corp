"""Re-enable Engineer on the crashed Fetch plugin (mirror the user's flow)."""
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
    # Find the Fetch plugin for the active company
    plugins = api("GET", "/api/v2/plugins")["plugins"]
    fetches = [p for p in plugins if p["name"] == "Fetch (HTTP)"]
    active_id = fetches[0]["id"]  # most-recent installed is first
    print("active_fetch_id:", active_id)
    print("enabled_by_bot BEFORE:", fetches[0]["enabled_by_bot"])

    # Re-enable Engineer (remove the false override)
    updated = api("PATCH", f"/api/v2/plugins/{active_id}", {
        "enabled_by_bot": {"3efbe601736e": True},
    })
    print("PATCH result enabled_by_bot:", updated["config"]["enabled_by_bot"])

    # Verify
    after = api("GET", f"/api/v2/plugins/{active_id}")
    print("GET enabled_by_bot:", after["enabled_bot"])

    # Send null to fully clear (all enabled)
    cleared = api("PATCH", f"/api/v2/plugins/{active_id}", {
        "enabled_by_bot": None,
    })
    print("CLEAR result:", cleared.get("config", {}).get("enabled_by_bot", None))


if __name__ == "__main__":
    main()
