"""Run all 10 marketing companies live, one at a time.
Saves the messages.jsonl + tasks.json + subtasks.json + deliverable
files for each company to a single output dir.

Each company's run takes ~90-150s. Total time: ~25 minutes.
"""
import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path

REPO = Path("/workspace")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

os.environ['MINIMAX_API_KEY'] = '[REDACTED-PROVIDER-KEY]'
os.environ['MINIMAX_INSECURE'] = '1'
os.environ['AGENT_RUN_TOKEN_BUDGET'] = '300000'
os.environ['AGENT_CALL_TIMEOUT'] = '90'

OUT_BASE = REPO / ".v030-live" / "batch"
OUT_BASE.mkdir(parents=True, exist_ok=True)

import importlib.util
spec = importlib.util.spec_from_file_location("run_chunk", REPO / "tests" / "run_chunk.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
run_one_company = mod.run_one_company

from headless_onboarding import boot_control_plane, COMPANY_PROFILES


async def main():
    # Run all 10 marketing companies + Ledgerline (index 10).
    # Ledgerline is the bookkeeping company with a real bank_feed.csv
    # to categorize; its live result is the v0.8.1 proof point.
    indices = list(range(11))
    port = 18091
    cp = boot_control_plane(port)
    try:
        for idx in indices:
            p = COMPANY_PROFILES[idx]
            slug = p["name"].lower().replace(" ", "_").replace(".", "")
            out_dir = OUT_BASE / f"{idx+1:02d}_{slug}"
            out_dir.mkdir(exist_ok=True)

            os.environ['AGENT_CORP_DATA'] = f'/tmp/agent-corp-run-{port}'
            print(f"\n========== {idx+1}/10: {p['name']} ==========", flush=True)
            t0 = time.time()
            try:
                r = run_one_company(port, p, os.environ['MINIMAX_API_KEY'], job_timeout_s=1500)
            except Exception as e:
                print(f"  EXCEPTION: {type(e).__name__}: {e}", flush=True)
                r = {"name": p['name'], "errors": [str(e)]}
            dt = time.time() - t0

            deliv = r.get('stages', {}).get('final', {}).get('delivered')
            meter = r.get('meter_final', {}).get('meter', {}) or {}
            tok = (meter.get('input_tokens', 0) or 0) + (meter.get('output_tokens', 0) or 0)
            msgs = r.get('bus_summary', {}).get('total_messages', 0)
            roles = sorted((r.get('bus_summary', {}) or {}).get('roles_active', []))
            errs = r.get('errors', [])
            print(f"  RESULT: {p['name']}", flush=True)
            print(f"    duration:   {dt:.0f}s", flush=True)
            print(f"    delivered:  {deliv}", flush=True)
            print(f"    messages:   {msgs}", flush=True)
            print(f"    tokens:     {tok}", flush=True)
            print(f"    roles:      {roles}", flush=True)
            print(f"    errors:     {len(errs)}", flush=True)

            # Save the result JSON
            (out_dir / "result.json").write_text(json.dumps(r, indent=2, default=str))

            # Copy the messages.jsonl + tasks + subtasks + any deliverables
            # BEFORE wiping the data dir. We need the LATEST company
            # directory (sorted by mtime), since previous companies'
            # dirs may still be in the data root.
            company_data_root = Path(f"/tmp/agent-corp-run-{port}/companies")
            if company_data_root.exists():
                company_dirs = sorted(
                    (d for d in company_data_root.iterdir() if d.is_dir()),
                    key=lambda d: d.stat().st_mtime,
                    reverse=True,
                )
                if company_dirs:
                    src = company_dirs[0]
                    print(f"    copying from {src}", flush=True)
                    for f in ["messages.jsonl", "tasks.json", "subtasks.json",
                              "meter.json", "messages.kernel_state.json",
                              "company.json"]:
                        s = src / f
                        if s.exists():
                            shutil.copy(s, out_dir / f)
                            print(f"      copied {f} ({s.stat().st_size:,} bytes)", flush=True)

                    # Copy the workspace (deliverables, briefs)
                    src_workspace = src / "workspace"
                    if src_workspace.exists():
                        dst_workspace = out_dir / "workspace"
                        if dst_workspace.exists():
                            shutil.rmtree(dst_workspace)
                        shutil.copytree(src_workspace, dst_workspace)
                        print(f"      copied workspace/", flush=True)

                    # Copy the agent state files
                    src_agents = src / "agents"
                    if src_agents.exists():
                        dst_agents = out_dir / "agents"
                        if dst_agents.exists():
                            shutil.rmtree(dst_agents)
                        shutil.copytree(src_agents, dst_agents)
                        print(f"      copied agents/", flush=True)

            print(f"    saved:     {out_dir}", flush=True)

            # Wipe for the next run
            shutil.rmtree(company_data_root, ignore_errors=True)
    finally:
        cp.terminate()
        cp.wait(timeout=5)


if __name__ == "__main__":
    asyncio.run(main())
