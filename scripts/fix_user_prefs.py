"""Round 1+2 fix: set Master key (per user request) + revert force_thinking + accent."""
import json
import os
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
    real_key = os.environ["MINIMAX_API_KEY"]

    # 1) Set master key back ON
    r1 = api("PATCH", "/api/v2/users/me", {
        "master_api_key": real_key,
        "force_thinking_everywhere": False,
        "accent_color": "cyan",
    })
    print("FINAL:", r1)
    assert r1["master_api_key_set"] is True
    assert r1["force_thinking_everywhere"] is False
    assert r1["accent_color"] == "cyan"


if __name__ == "__main__":
    main()
