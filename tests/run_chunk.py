"""Run a chunk of the 10-company test (3 at a time) to avoid the bash
harness timeout that kills long jobs.

Usage:
    python tests/run_chunk.py --start 0 --end 3   # companies 1, 2, 3
    python tests/run_chunk.py --start 3 --end 6   # companies 4, 5, 6
    python tests/run_chunk.py --start 6 --end 9   # companies 7, 8, 9
    python tests/run_chunk.py --start 9 --end 10  # company 10
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
from headless_onboarding import (
    boot_control_plane, run_one_company, COMPANY_PROFILES,
)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--port", type=int, default=18080)
    p.add_argument("--job-timeout", type=int, default=120)
    p.add_argument("--api-key", default=os.environ.get("MINIMAX_API_KEY"))
    p.add_argument("--out", default=None)
    args = p.parse_args()

    print(f"[chunk] start={args.start} end={args.end}", flush=True)
    cp = boot_control_plane(args.port)
    profiles = COMPANY_PROFILES[args.start:args.end]
    results = []
    overall_errors = []
    for i, p_obj in enumerate(profiles, args.start + 1):
        print(f"\n[chunk] === company {i}/{len(COMPANY_PROFILES)}: {p_obj['name']} ===", flush=True)
        t0 = time.time()
        r = run_one_company(args.port, p_obj, args.api_key, args.job_timeout)
        dt = time.time() - t0
        r["total_duration_s"] = round(dt, 2)
        results.append(r)
        status = "✓" if not r.get("errors") else "✗"
        roles = len(r.get("bus_summary", {}).get("roles_active", []))
        msgs = r.get("bus_summary", {}).get("total_messages", 0)
        # meter has input_tokens + output_tokens, no total_tokens field
        meter = r.get("meter_final", {}).get("meter", {})
        tokens = meter.get("input_tokens", 0) + meter.get("output_tokens", 0)
        delivered = r.get("stages", {}).get("final", {}).get("delivered")
        print(f"[chunk] {status} {p_obj['name']} — {dt:.0f}s — {roles} roles, "
              f"{msgs} msgs, {tokens} tokens, delivered={delivered}", flush=True)
        for e in r.get("errors", []):
            print(f"[chunk]   ERR: {e}", flush=True)
            overall_errors.append(f"{p_obj['name']}: {e}")
        for w in r.get("warnings", []):
            print(f"[chunk]   WARN: {w}", flush=True)

    summary = {
        "chunk": f"[{args.start},{args.end})",
        "companies": results,
        "errors": overall_errors,
        "summary": {
            "total": len(results),
            "with_errors": sum(1 for r in results if r.get("errors")),
            "delivered": sum(1 for r in results if r.get("stages", {}).get("final", {}).get("delivered")),
            "total_tokens": sum(
                (r.get("meter_final", {}).get("meter", {}).get("input_tokens", 0)
                 + r.get("meter_final", {}).get("meter", {}).get("output_tokens", 0))
                for r in results
            ),
            "total_messages": sum(r.get("bus_summary", {}).get("total_messages", 0) for r in results),
        },
    }
    if args.out:
        Path(args.out).write_text(json.dumps(summary, indent=2, default=str))
        print(f"\n[chunk] wrote {args.out}", flush=True)
    else:
        print(f"\n[chunk] summary: {summary['summary']}", flush=True)
    cp.terminate()
    try:
        cp.wait(timeout=5)
    except Exception:
        cp.kill()
    return 0 if not overall_errors else 1


if __name__ == "__main__":
    sys.exit(main())
