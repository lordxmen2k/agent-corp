"""Replicate the control plane's spawn -> stop path, and check the PID.

v2.2.44. The boot test's DELETE step logged "stop failed: [WinError 5]
Access is denied" and then the TEST PROCESS DIED -- no traceback, no
output, just gone. A hard death like that is what TerminateProcess
does to a process it was not supposed to touch.

This reproduces the exact path: spawn the company through
``docker_ops.spawn_company_container``, then read what the volume's
container.pid actually contains, and compare it with the pid the
registry knows.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "control-plane"))
sys.path.insert(0, str(ROOT / "agentkernel"))

from app import docker_ops  # noqa: E402


def main() -> int:
    data = Path(tempfile.mkdtemp(prefix="stop-probe2-"))
    os.environ["AGENT_CORP_DATA"] = str(data)
    company_id = "probe2"
    volume = docker_ops.create_volume(company_id, data)
    print("volume =", volume, flush=True)
    docker_ops.write_company_config(volume, {
        "id": company_id, "name": "Probe Co", "tagline": "t",
        "type": "marketing_agency", "personas": [], "guardrails": [],
        "capabilities": {"reasoning": ["MiniMax-M3"]},
    })
    port = docker_ops.find_free_port()
    info = docker_ops.spawn_company_container(
        company_id=company_id, volume=volume,
        network_alias=f"company-{company_id}", port=port,
    )
    print(f"spawned: {info}", flush=True)
    time.sleep(5)

    pid_file = volume / "container.pid"
    on_disk = pid_file.read_text(encoding="utf-8").strip() if pid_file.exists() else "(missing)"
    rec = docker_ops.get_subprocess_record(company_id)
    registry_pid = rec.proc.pid if rec is not None else "(no record)"
    print(f"container.pid on disk = {on_disk}", flush=True)
    print(f"registry knows pid   = {registry_pid}", flush=True)
    print(f"my pid              = {os.getpid()}", flush=True)
    print(f"company alive       = {rec.proc.poll() is None if rec else '?'}", flush=True)

    print("--- stop_company_container ---", flush=True)
    try:
        ok = docker_ops.stop_company_container(volume)
        print("stop_company_container ->", ok, flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"RAISED {type(e).__name__}: {e}", flush=True)
    print("still alive:",
          rec.proc.poll() is None if rec else "?", flush=True)
    print("--- done ---", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
