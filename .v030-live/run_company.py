"""Run ONE company live, one at a time, blocking until delivered.
Uses the real MiniMax-M3 model. Tunes loop until it delivers.

Usage: python3 .v030-live/run_company.py <index>
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

REPO = Path("/workspace")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

os.environ['MINIMAX_API_KEY'] = '[REDACTED-PROVIDER-KEY]'
os.environ['MINIMAX_INSECURE'] = '1'
os.environ['AGENT_RUN_TOKEN_BUDGET'] = '150000'
os.environ['AGENT_CALL_TIMEOUT'] = '90'
# AGENT_CORP_DATA is set by boot_control_plane for the CP subprocess,
# but stage_brief runs in THIS process, so it needs the same value.
port = int(sys.argv[2]) if len(sys.argv) > 2 else 18091
os.environ['AGENT_CORP_DATA'] = f'/tmp/agent-corp-run-{port}'

from headless_onboarding import COMPANY_PROFILES, boot_control_plane
import importlib.util
spec = importlib.util.spec_from_file_location("run_chunk", REPO / "tests" / "run_chunk.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
run_one_company = mod.run_one_company

OUT_DIR = REPO / ".v030-live"
OUT_DIR.mkdir(exist_ok=True)

async def run_one(idx: int, port: int = 18091, timeout: int = 600) -> dict:
    p = COMPANY_PROFILES[idx]
    # ensure AGENT_CORP_DATA matches the CP's data root (so brief staging
    # aligns with the volume staging on create_company)
    os.environ['AGENT_CORP_DATA'] = f'/tmp/agent-corp-run-{port}'
    print(f"\n========== company {idx+1}/10: {p['name']} ==========", flush=True)
    print(f"  type: {p['type']}", flush=True)
    print(f"  job:  {p['job']}", flush=True)
    t0 = time.time()
    try:
        r = run_one_company(port, p, os.environ['MINIMAX_API_KEY'], job_timeout_s=timeout)
    except Exception as e:
        import traceback
        print(f"  EXCEPTION: {type(e).__name__}: {e}", flush=True)
        traceback.print_exc()
        r = {"name": p['name'], "errors": [str(e)]}
    dt = time.time() - t0
    r['duration_s'] = round(dt, 1)
    deliv = r.get('stages', {}).get('final', {}).get('delivered')
    meter = r.get('meter_final', {}).get('meter', {}) or {}
    tok = (meter.get('input_tokens', 0) or 0) + (meter.get('output_tokens', 0) or 0)
    msgs = r.get('bus_summary', {}).get('total_messages', 0)
    errs = r.get('errors', [])
    roles = sorted((r.get('bus_summary', {}) or {}).get('roles_active', []))
    print(f"\n  RESULT: {p['name']}", flush=True)
    print(f"    duration:   {dt:.0f}s", flush=True)
    print(f"    delivered:  {deliv}", flush=True)
    print(f"    messages:   {msgs}", flush=True)
    print(f"    tokens:     {tok}", flush=True)
    print(f"    roles:      {roles}", flush=True)
    print(f"    errors:     {len(errs)}", flush=True)
    for e in errs[:5]:
        print(f"      ERR: {str(e)[:200]}", flush=True)
    # Save this company
    out_path = OUT_DIR / f"company-{idx+1:02d}-{p['name'].replace(' ', '_')}.json"
    out_path.write_text(json.dumps(r, indent=2, default=str))
    print(f"    saved:     {out_path}", flush=True)
    return r

async def main():
    idx = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 18091
    cp = boot_control_plane(port)
    try:
        r = await run_one(idx, port=port)
    finally:
        cp.terminate()
        try:
            cp.wait(timeout=5)
        except Exception:
            cp.kill()

asyncio.run(main())
