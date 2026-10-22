"""Who is making the refused transitions, and what are they trying to do?

Usage: python show_refused_transitions.py [since_epoch]

``since_epoch`` limits the count to refusals newer than that time, so
the effect of a fix can be measured instead of guessed: the all-time
totals include the 958 watchdog refusals that v2.2.40 removed and the
139 phase writes that v2.2.41 removed.
"""
import json
import os
import sys
from collections import Counter
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"

since = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0

tasks = json.loads((base / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])

who = Counter()
what = Counter()
notes = Counter()
for t in tasks:
    for h in (t.get("history") or []):
        note = str(h.get("note") or "")
        if "REJECTED" not in note:
            continue
        at = float(h.get("at") or 0)
        if at and at < since:
            continue
        who[h.get("by")] += 1
        notes[note.split(";")[0][:70]] += 1
        what[(h.get("by"), h.get("from"), h.get("to"))] += 1

label = f"since {since:.0f}" if since else "all time"
print(f"REFUSED transitions ({label}):")
for k, v in who.most_common():
    print(f"  {str(k):<16} {v}")
print("\ntop attempted moves:")
for (by, frm, to), v in what.most_common(10):
    print(f"  {v:>4}  {by}: {frm} -> {to}")
print("\ntop notes:")
for n, v in notes.most_common(6):
    print(f"  {v:>4}  {n}")
