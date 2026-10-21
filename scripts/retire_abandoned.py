"""Retire every abandoned job so the live queue can drain.

The verification run for the six deliverables shares one runtime with
the jobs left over from earlier sessions. Those abandoned jobs sit in
qc_review / coo_assigned, and the stall watchdog keeps re-asking the
QC to review them -- every one of those re-asks costs a model turn, so
the abandoned work was ahead of the live job in the reviewer's queue.

This retires every task that is NOT in the keep list. It is an
operator action on work nobody is waiting for.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"
KEEP = {"9ce5c6fe", "5f4c18fc", "8b661d49", "87ac5397", "cb1b3337", "e0674fb2"}
TERMINAL = {"delivered", "declined", "retired", "failed"}


def live_base() -> str | None:
    """The company API base url."""
    for port_file in (BASE / "container.port",):
        if port_file.exists():
            return f"http://localhost:{port_file.read_text().strip()}"
    # Fall back: probe the control plane's own record.
    try:
        import sqlite3
        con = sqlite3.connect("/data/control-plane.sqlite")
        con.row_factory = sqlite3.Row
        for r in con.execute("SELECT base_url, container_port FROM company"):
            for cand in (r["base_url"], f"http://localhost:{r['container_port']}"):
                if not cand:
                    continue
                try:
                    with urllib.request.urlopen(f"{cand}/api/health", timeout=4) as resp:
                        h = json.load(resp)
                except Exception:
                    continue
                if h.get("company_id") == "cd08aa95e7e7":
                    return cand
    except Exception:
        pass
    return None


def main() -> int:
    base = live_base()
    if not base:
        print("no live company API found")
        return 1
    print("live company:", base)
    with urllib.request.urlopen(f"{base}/api/tasks", timeout=20) as resp:
        tasks = json.load(resp)
    rows = tasks if isinstance(tasks, list) else tasks.get("tasks", [])
    retired = 0
    for t in rows:
        tid = str(t.get("id", ""))
        state = str(t.get("state", ""))
        if not tid or tid[:8] in KEEP:
            continue
        if state in TERMINAL:
            continue
        req = urllib.request.Request(f"{base}/api/jobs/{tid}/retire", data=b"",
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                resp.read()
            print(f"retired {tid[:8]} ({state}) {str(t.get('title',''))[:40]}")
            retired += 1
        except urllib.error.HTTPError as e:
            print(f"retire {tid[:8]} failed: HTTP {e.code}")
        except Exception as e:
            print(f"retire {tid[:8]} failed: {e}")
    print(f"\n{retired} abandoned job(s) retired; {len(KEEP)} kept")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
