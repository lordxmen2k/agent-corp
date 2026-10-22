"""Smoke-test the new v2 endpoints: paged threads, pinning, activity."""
import json
import urllib.request

BASE = "http://localhost:8080"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as r:
        return json.loads(r.read().decode())


def patch(path, body):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="PATCH")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


page = get("/api/v2/threads?limit=5")
print("total:", page["total"], "| page size:", len(page["threads"]),
      "| limit/offset:", page["limit"], page["offset"])

# Page 2 must not repeat page 1.
p2 = get("/api/v2/threads?limit=5&offset=5")
ids1 = {t["id"] for t in page["threads"]}
ids2 = {t["id"] for t in p2["threads"]}
print("page1/page2 overlap:", len(ids1 & ids2), "(want 0)")

# Pin the oldest thread on page 3 and check it floats to the top.
oldest = p2["threads"][-1]
res = patch(f"/api/v2/threads/{oldest['id']}", {"pinned": True})
print("pinned:", oldest["id"], "->", res["pinned"])

after = get("/api/v2/threads?limit=5")
print("pinned job is now first:", after["threads"][0]["id"] == oldest["id"],
      "|", after["threads"][0]["title"][:40])

act = get(f"/api/v2/threads/{oldest['id']}/activity")
print("activity: agents", len(act["agents"]), "messages", len(act["messages"]),
      "subtasks", len(act["subtasks"]), "task_state", act["task_state"])

# Unpin again so the live list is unchanged.
patch(f"/api/v2/threads/{oldest['id']}", {"pinned": False})
print("unpinned again")
