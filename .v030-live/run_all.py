"""Run all 10 companies live, one by one, no chunking.
Uses the real MiniMax-M3 model. Each company gets up to 5 minutes.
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
os.environ['AGENT_RUN_TOKEN_BUDGET'] = '120000'
os.environ['AGENT_CALL_TIMEOUT'] = '90'

from headless_onboarding import COMPANY_PROFILES, boot_control_plane
import importlib.util
spec = importlib.util.spec_from_file_location("run_chunk", REPO / "tests" / "run_chunk.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
run_one_company = mod.run_one_company

OUT_DIR = REPO / ".v030-live"
OUT_DIR.mkdir(exist_ok=True)

async def main():
    cp = boot_control_plane(18091)
    results = []
    overall_t0 = time.time()
    for i, p in enumerate(COMPANY_PROFILES):
        print(f"\n=== company {i+1}/10: {p['name']} ===", flush=True)
        t0 = time.time()
        try:
            r = run_one_company(18091, p, os.environ['MINIMAX_API_KEY'], job_timeout_s=300)
        except Exception as e:
            print(f"  EXCEPTION: {type(e).__name__}: {e}", flush=True)
            r = {"name": p['name'], "errors": [str(e)]}
        dt = time.time() - t0
        r['duration_s'] = round(dt, 1)
        results.append(r)
        deliv = r.get('stages', {}).get('final', {}).get('delivered')
        meter = r.get('meter_final', {}).get('meter', {}) or {}
        tok = (meter.get('input_tokens', 0) or 0) + (meter.get('output_tokens', 0) or 0)
        msgs = r.get('bus_summary', {}).get('total_messages', 0)
        errs = r.get('errors', [])
        print(f"  {p['name']}: {dt:.0f}s delivered={deliv} msgs={msgs} tokens={tok} errors={len(errs)}", flush=True)
        for e in errs[:3]:
            print(f"    ERR: {e[:200]}", flush=True)
        # save partial
        (OUT_DIR / "results.json").write_text(json.dumps(results, indent=2, default=str))
    total_dt = time.time() - overall_t0
    n_deliv = sum(1 for r in results if r.get('stages', {}).get('final', {}).get('delivered'))
    n_errs = sum(1 for r in results if r.get('errors'))
    total_tok = sum(
        (r.get('meter_final', {}).get('meter', {}) or {}).get('input_tokens', 0) or 0
        + (r.get('meter_final', {}).get('meter', {}) or {}).get('output_tokens', 0) or 0
        for r in results
    )
    total_msgs = sum(r.get('bus_summary', {}).get('total_messages', 0) for r in results)
    print(f"\n=== FINAL: {len(results)}/10 companies, {n_deliv} delivered, {n_errs} with errors, {total_tok} tokens, {total_msgs} msgs, {total_dt:.0f}s total ===", flush=True)
    cp.terminate()
    try:
        cp.wait(timeout=5)
    except Exception:
        cp.kill()

asyncio.run(main())
