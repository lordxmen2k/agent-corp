"""Test Bot Remove: API round-trip + cleanup via reseed."""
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
    # Pick a non-critical bot: Marketer (id 5a01fcd3ffb7)
    bot_id = "5a01fcd3ffb7"
    bot_name = "Marketer"

    # Verify the bot exists and is enabled
    bots = api("GET", "/api/v2/bots")["bots"]
    target = [b for b in bots if b["id"] == bot_id]
    print(f"BEFORE: {bot_name} status={target[0]['status']} enabled={target[0]['enabled']}")

    # Remove it (soft delete)
    deleted = api("DELETE", f"/api/v2/bots/{bot_id}")
    print(f"DELETE: {deleted}")

    # Verify
    bots = api("GET", "/api/v2/bots")["bots"]
    target = [b for b in bots if b["id"] == bot_id]
    print(f"AFTER: {bot_name} status={target[0]['status']} enabled={target[0]['enabled']}")

    # Restore via reseed-defaults
    reseed = api("POST", "/api/v2/bots/reseed-defaults")
    print(f"RESEED ok={reseed['ok']} count={reseed['count']}")

    # Verify it's back
    bots = api("GET", "/api/v2/bots")["bots"]
    target = [b for b in bots if b["id"] == bot_id]
    print(f"RESTORED: {bot_name} status={target[0]['status']} enabled={target[0]['enabled']}")


if __name__ == "__main__":
    main()
