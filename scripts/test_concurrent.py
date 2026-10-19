import urllib.request
import urllib.error
import json
import time

# Submit 3 threads concurrently
briefs = [
    {"title": "Concurrent 1", "brief": "Write a 1-line summary of Docker"},
    {"title": "Concurrent 2", "brief": "Write a 1-line summary of Kubernetes"},
    {"title": "Concurrent 3", "brief": "Write a 1-line summary of containers"},
]
import concurrent.futures

def submit(brief):
    url = "http://localhost:8080/api/v2/threads"
    data = json.dumps(brief).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req) as r:
            return r.getcode(), json.loads(r.read().decode()), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), time.time() - t0

with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
    futures = [ex.submit(submit, b) for b in briefs]
    results = [f.result() for f in futures]

for i, (code, body, dt) in enumerate(results):
    if code == 200:
        print(f"[{code}] {dt:.2f}s: thread_id={body.get('id')} title={body.get('title')}")
    else:
        print(f"[{code}] {dt:.2f}s: {body[:120]}")
