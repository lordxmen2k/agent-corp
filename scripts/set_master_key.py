"""Set Master API key via PATCH /api/v2/users/me and verify encrypt at rest."""
import json
import os
import sqlite3
import sys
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
    # Read the key from env var (mounted from secrets.env) or fall back
    real_key = (
        os.environ.get("MINIMAX_API_KEY", "")
        or open("/etc/agent-corp/secrets.env").read().strip().split("=", 1)[1]
    )
    assert real_key.startswith("sk-cp-"), f"key looks wrong: {real_key[:20]}…"

    # Step 1: confirm UI button currently says "NOT SET" (pre-state)
    pre = api("GET", "/api/v2/users/me")
    print("BEFORE:", pre)

    # Step 2: PATCH to set it
    after = api("PATCH", "/api/v2/users/me", {"master_api_key": real_key})
    print("AFTER_SET:", after)
    assert after["master_api_key_set"] is True, f"expected True, got {after['master_api_key_set']}"

    # Step 3: inspect the raw sqlite to verify the value is encrypted (not plaintext)
    db = sqlite3.connect("/data/control-plane.sqlite")
    cur = db.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(user_account)").fetchall()]
    print("user_account columns:", cols)
    master_cols = [c for c in cols if "master" in c.lower() or "api" in c.lower() or "key" in c.lower()]
    print("master-key-related columns:", master_cols)
    for col in master_cols:
        (val,) = cur.execute(f"SELECT {col} FROM user_account WHERE id='local'").fetchone()
        is_cipher = isinstance(val, str) and not val.startswith("sk-cp-")
        print(f"  {col}: stored={'encrypted' if is_cipher else 'PLAINTEXT!!!'} preview={val[:60] if val else '(null)'!r}")

    # Step 4: clear it back to NOT SET
    cleared = api("PATCH", "/api/v2/users/me", {"master_api_key": None})
    print("AFTER_CLEAR:", cleared)
    assert cleared["master_api_key_set"] is False, "clear failed"


if __name__ == "__main__":
    main()
