#!/usr/bin/env python3
"""POST a brief to the v2 dashboard. Used for end-to-end manual tests."""
import json
import sys
import urllib.request

THREAD_BODY = {
    "title": "CoderDojo Python tips",
    "brief": "Write 3 short, friendly tips for an 11-year-old learning Python for the first time. Each tip one sentence. No marketing. Friendly tone.",
    "thinking_mode_override": "auto",
}


def main(base: str = "http://localhost:8080") -> str:
    body = json.dumps(THREAD_BODY).encode()
    req = urllib.request.Request(
        f"{base}/api/v2/threads",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        thread = json.load(r)
    print(f"created thread: {thread['id']}")

    # Dispatch
    req2 = urllib.request.Request(
        f"{base}/api/v2/threads/{thread['id']}/dispatch",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req2, timeout=15) as r:
        result = json.load(r)
    print(f"dispatched: {result}")
    return thread["id"]


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080")
