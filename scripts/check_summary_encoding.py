"""Check the em-dash in the deployed thread_activity.py and the summary output."""
import re
import sys
from pathlib import Path

sys.path.insert(0, "/app")

t = Path("/app/app/thread_activity.py").read_text(encoding="utf-8")
for line in t.splitlines():
    if "note" in line and "f\"" in line:
        print("SRC:", repr(line))

from app.thread_activity import _summarise  # noqa: E402

print("OUT:", repr(_summarise({"kind": "status",
                                "body": {"action": "idle", "note": "task 1 delivered"}})))
print("OUT:", repr(_summarise({"kind": "task_event",
                                "body": {"from": "ceo_review", "to": "delivered",
                                         "note": "shipped"}})))
