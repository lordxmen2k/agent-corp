"""Run just the last 3 companies (Northstar, Saltwater, Foundry) sequentially.
Used to complete the 10-company test after the full run was killed by the
bash harness timeout."""
import sys
import os
import json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from headless_onboarding import (
    boot_control_plane, run_one_company, COMPANY_PROFILES,
)

if __name__ == "__main__":
    port = 18080
    cp = boot_control_plane(port)
    api_key = os.environ.get("MINIMAX_API_KEY")
    profiles = COMPANY_PROFILES[7:10]  # Northstar, Saltwater, Foundry
    results = []
    for i, p in enumerate(profiles, 8):
        print(f"\n=== company {i}/10: {p['name']} ===", flush=True)
        r = run_one_company(port, p, api_key, job_timeout_s=90)
        results.append(r)
        status = "✓" if not r.get("errors") else "✗"
        roles = len(r.get("bus_summary", {}).get("roles_active", []))
        msgs = r.get("bus_summary", {}).get("total_messages", 0)
        print(f"{status} {p['name']} — {r.get('total_duration_s', 0):.1f}s — {roles} roles, {msgs} msgs", flush=True)
        for e in r.get("errors", []):
            print(f"  ERR: {e}", flush=True)
        for w in r.get("warnings", []):
            print(f"  WARN: {w}", flush=True)
    Path("/tmp/corp_run_last3.json").write_text(json.dumps({"results": results}, indent=2, default=str))
    print("\nwrote /tmp/corp_run_last3.json", flush=True)
    cp.terminate()
