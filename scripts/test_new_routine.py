"""POST to /api/v2/routines with the exact payload the SchedulesView modal would send."""
import json
import sys
import urllib.request


PAYLOAD = {
    "name": "Friday roundup (UI test)",
    "title": "Friday roundup (UI test)",
    "brief": "Pull Friday commits and summarize the week. Keep it under 200 words.",
    "schedule": {"kind": "cron", "expr": "0 17 * * 5"},  # 5pm Fridays
    "assigned_bots": ["afb37b7ea9a4"],  # Designer
    "enabled": False,
}


def main():
    req = urllib.request.Request(
        "http://localhost:8080/api/v2/routines",
        data=json.dumps(PAYLOAD).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req) as r:
            created = json.loads(r.read().decode("utf-8"))
            print("CREATED:", json.dumps(created, indent=2, default=str))
            return created["id"] if "id" in created else None
    except urllib.error.HTTPError as e:
        print("HTTP ERROR:", e.code, e.reason)
        print("body:", e.read().decode("utf-8"))
        return None


if __name__ == "__main__":
    routine_id = main()
    if routine_id:
        # verify it shows in the list endpoint
        with urllib.request.urlopen("http://localhost:8080/api/v2/routines") as r:
            data = json.loads(r.read().decode("utf-8"))
        m = [x for x in data["routines"] if x["id"] == routine_id]
        if m:
            print("LIST_HAS_IT:", m[0]["title"], m[0]["schedule"])
        else:
            print("NOT_FOUND_IN_LIST")
        # verify visible in dashboard via Work/Schedules page JSON
        with urllib.request.urlopen("http://localhost:8080/v2/schedules") as r:
            html = r.read().decode("utf-8")
        if "Friday roundup (UI test)" in html or routine_id[:8] in html:
            print("DASHBOARD_HTML_HAS_IT")
        else:
            print("DASHBOARD_HTML_MISSING (routine_id short:", routine_id[:8], ")")
