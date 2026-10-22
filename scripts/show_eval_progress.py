"""Show the live eval's progress from the control plane's own API.

The eval runner buffers its report until the end, so this reads the
control plane's state instead: the threads it created, newest last, with
the state of the legacy job behind each one.
"""
from __future__ import annotations

import json
import sys
import urllib.request
from datetime import datetime, timezone

BASE = "http://localhost:8080"


def _get(url: str, timeout: float = 30.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> int:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    payload = _get(f"{BASE}/api/v2/threads?limit={limit}&offset=0")
    threads = payload.get("threads") or payload.get("items") or []
    total = payload.get("total")
    print(f"total threads: {total}  (showing {len(threads)})")
    for t in threads:
        created = t.get("created_at")
        if isinstance(created, (int, float)):
            created = datetime.fromtimestamp(
                created, timezone.utc).strftime("%m-%d %H:%M")
        live = {}
        try:
            live = _get(f"{BASE}/api/v2/threads/{t.get('id')}/live")
        except Exception as e:  # noqa: BLE001
            live = {"error": str(e)}
        state = live.get("state") or live.get("legacy_task_state") or "?"
        title = str(t.get("title") or "")[:40]
        brief = str(t.get("brief") or "")[:44].replace("\n", " ")
        print(f"{str(created):12} | {t.get('id')} | {str(state):16} | "
              f"task={live.get('legacy_task_id')} | {title:40} | {brief}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
