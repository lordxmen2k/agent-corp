"""Retire the stale verification jobs so the re-run starts clean."""
import json
import sqlite3
import sys
from pathlib import Path
import urllib.request
import urllib.error

DB = "/data/control-plane.sqlite"
STALE = ["3e262806", "83cb0215", "1cbfccba", "5b1a4c45", "c0fec26a", "ae8e68b7"]

# If a submission record is present, retire THOSE job ids instead -- the
# previous round's ids are almost always stale by then.
if len(sys.argv) > 1:
    STALE = sys.argv[1:]
else:
    rec = Path("/tmp/submitted_jobs.json")
    if rec.exists():
        try:
            rows = json.loads(rec.read_text(encoding="utf-8"))
            ids = [str(r["legacy_job_id"])[:8] for r in rows if r.get("legacy_job_id")]
            if ids:
                STALE = ids
        except Exception:
            pass


def main() -> int:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id, name, base_url, container_port FROM company"
    ).fetchall()
    if not rows:
        print("no company rows")
        return 1

    # The table keeps rows for companies whose subprocess is long gone.
    # Probe each one and keep the port that actually answers.
    base = None
    for r in rows:
        for cand in (r["base_url"], f"http://localhost:{r['container_port']}"):
            if not cand:
                continue
            try:
                with urllib.request.urlopen(f"{cand}/api/health", timeout=4) as resp:
                    h = json.load(resp)
            except Exception:
                continue
            if h.get("company_id") == "cd08aa95e7e7":
                base = cand
                print(f"live company: {r['id']} at {cand}")
                break
        if base:
            break
    if not base:
        print("no live company answering /api/health")
        return 1

    for pref in STALE:
        # Find the full task id from the company task store.
        try:
            with urllib.request.urlopen(f"{base}/api/tasks", timeout=15) as resp:
                tasks = json.load(resp)
        except Exception as e:
            print(f"could not list tasks: {e}")
            tasks = []
        full = None
        for t in (tasks if isinstance(tasks, list) else tasks.get("tasks", [])):
            tid = str(t.get("id", ""))
            if tid.startswith(pref):
                full = tid
                break
        if not full:
            print(f"{pref}: not found")
            continue
        req = urllib.request.Request(
            f"{base}/api/jobs/{full}/retire", data=b"", method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                print(f"retired {pref} -> {resp.read().decode(errors='replace')[:120]}")
        except urllib.error.HTTPError as e:
            print(f"retire {pref} failed: HTTP {e.code} {e.read().decode(errors='replace')[:120]}")
        except Exception as e:
            print(f"retire {pref} failed: {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
