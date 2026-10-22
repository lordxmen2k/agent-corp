"""Replicate the control plane's company spawn, exactly.

v2.2.44. The boot test's DELETE step logged "stop failed: [WinError 5]
Access is denied" -- the PID in container.pid was NOT the company. The
likely reason is that the company process EXITED during boot and
Windows reused its PID. This replicates the spawn with the same cwd,
PYTHONPATH and env, and then watches whether the child stays alive.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    data = Path(tempfile.mkdtemp(prefix="spawn-probe-"))
    volume = data / "companies" / "probe123"
    volume.mkdir(parents=True, exist_ok=True)
    (volume / "company.json").write_text(
        '{"id": "probe123", "name": "Probe Co", "tagline": "t", '
        '"type": "marketing_agency", "personas": [], "guardrails": [], '
        '"capabilities": {"reasoning": ["MiniMax-M3"]}}', encoding="utf-8")
    company_app = ROOT / "company-image" / "app" / "main.py"
    log_path = volume / "container.log"
    log_fp = open(log_path, "ab")
    env = os.environ.copy()
    env.update({
        "COMPANY_ID": "probe123",
        "COMPANY_PORT": "18234",
        "COMPANY_NETWORK_ALIAS": "company-probe123",
        "AGENT_CORP_DATA": str(volume.parent.parent),
        "PYTHONPATH": str(company_app.parent.parent) + os.pathsep
        + env.get("PYTHONPATH", ""),
    })
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.main"],
        cwd=str(volume), env=env,
        stdout=log_fp, stderr=subprocess.STDOUT,
    )
    print(f"spawned pid={proc.pid} cwd={volume}")
    for i in range(8):
        time.sleep(2.5)
        alive = proc.poll() is None
        print(f"t+{(i + 1) * 2.5:4.1f}s  alive={alive}  rc={proc.poll()}")
        if not alive:
            break
    log_fp.flush()
    print("--- container.log ---")
    print(log_path.read_text(encoding="utf-8", errors="replace")[-3000:])
    if proc.poll() is None:
        # Now the decisive experiment: the control plane's own stop path.
        print("--- stop_company_container ---", flush=True)
        (volume / "container.pid").write_text(str(proc.pid), encoding="utf-8")
        sys.path.insert(0, str(ROOT / "control-plane"))
        import faulthandler
        faulthandler.enable()
        print("PYTHONPATH =", repr(os.environ.get("PYTHONPATH")), flush=True)
        print("sys.path =", sys.path[:6], flush=True)
        print("importing app.docker_ops ...", flush=True)
        from app import docker_ops
        print("imported OK", flush=True)
        try:
            ok = docker_ops.stop_company_container(volume)
            print("stop_company_container ->", ok, flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"stop_company_container RAISED: {type(e).__name__}: {e}",
                  flush=True)
        time.sleep(1.0)
        print("child alive after stop:", proc.poll() is None, flush=True)

        # --- the same steps, one at a time ---
        pid_file = volume / "container.pid"
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        print(f"pid from file = {pid}; child was {proc.pid}", flush=True)
        print("os.kill(pid, 15) ...", flush=True)
        os.kill(pid, 15)
        print("  ok", flush=True)
        for i in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                print(f"  ProcessLookupError at i={i}", flush=True)
                break
            if i == 0:
                print("  os.kill(pid, 0) returned ok", flush=True)
            time.sleep(0.1)
        print("loop done", flush=True)
        print("os.kill(pid, 9) ...", flush=True)
        os.kill(pid, 9)
        print("  ok", flush=True)
        print("--- done ---", flush=True)
        print("--- deleting the volume ---", flush=True)
        import shutil
        shutil.rmtree(volume, ignore_errors=True)
        print("volume deleted", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
