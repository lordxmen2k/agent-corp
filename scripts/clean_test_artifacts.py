"""Clean ALL test artifacts: threads (DELETE) and routines (DELETE)."""
import json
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
    try:
        with urllib.request.urlopen(req) as r:
            body_bytes = r.read()
            return json.loads(body_bytes.decode("utf-8")) if body_bytes else None
    except urllib.error.HTTPError as e:
        print(f"  HTTP ERROR {e.code} on {method} {path}: {e.reason}", file=sys.stderr)
        return None


def main():
    # Threads
    threads = api("GET", "/api/v2/threads?limit=200")["threads"]
    print(f"threads to delete: {len(threads)}")
    for t in threads:
        result = api("DELETE", f"/api/v2/threads/{t['id']}")
        print(f"  delete thread {t['id'][:8]} ({t['state']}): {result}")

    # Routines
    routines = api("GET", "/api/v2/routines")["routines"]
    print(f"routines to delete: {len(routines)}")
    for r in routines:
        result = api("DELETE", f"/api/v2/routines/{r['id']}")
        print(f"  delete routine {r['id'][:8]} '{r['title']}': {result}")

    # Skills — keep the 5 starter skills, just verify they exist
    skills = api("GET", "/api/v2/skills")["skills"]
    print(f"skills (kept): {[s['name'] for s in skills]}")

    # Final count
    print("\n--- AFTER CLEANUP ---")
    print(f"threads remaining: {len(api('GET', '/api/v2/threads?limit=200')['threads'])}")
    print(f"routines remaining: {len(api('GET', '/api/v2/routines')['routines'])}")


if __name__ == "__main__":
    main()