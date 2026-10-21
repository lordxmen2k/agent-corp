"""List the control-plane v2 threads with their legacy job ids and states."""
import json
import urllib.request

BASE = "http://localhost:8080"


def get(path):
    with urllib.request.urlopen(f"{BASE}{path}", timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> None:
    for path in ("/api/v2/threads", "/api/v2/threads?limit=50"):
        try:
            data = get(path)
        except Exception as e:  # noqa: BLE001
            print(f"{path} -> {e}")
            continue
        rows = data.get("threads") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            print(f"{path} -> {json.dumps(data)[:800]}")
            continue
        print(f"=== {path} ({len(rows)} threads) ===")
        rows = sorted(rows, key=lambda t: t.get("created_at", 0))
        for t in rows[-10:]:
            print(f"created={t.get('created_at')} updated={t.get('updated_at')} "
                  f"state={t.get('state')} id={t.get('id')} "
                  f"job={t.get('legacy_job_id')} title={str(t.get('title'))[:50]}")
        print("--- saltwater ---")
        for t in rows:
            if "saltwater" in str(t.get("title", "")).lower():
                print(json.dumps(t)[:600])
        break


if __name__ == "__main__":
    main()
