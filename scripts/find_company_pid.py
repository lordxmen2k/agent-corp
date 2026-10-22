"""Identify the company runtime process inside the control-plane container.

The control plane (PID 1) supervises the company runtime as a
subprocess. Both run `python -m app.main`, so the command line alone
does not tell them apart -- the company one runs with
PYTHONPATH=/company-image.

Usage: python find_company_pid.py
"""
import os

rows = []
for pid in sorted(p for p in os.listdir("/proc") if p.isdigit()):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            cmd = fh.read().decode("utf-8", "replace").replace("\0", " ").strip()
        with open(f"/proc/{pid}/environ", "rb") as fh:
            env = fh.read().decode("utf-8", "replace").split("\0")
    except Exception:
        continue
    if "app.main" not in cmd and "python" not in cmd:
        continue
    ppid = "?"
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("PPid:"):
                    ppid = line.split(":", 1)[1].strip()
    except Exception:
        pass
    py_path = next((e.split("=", 1)[1] for e in env
                    if e.startswith("PYTHONPATH=")), "")
    company = next((e.split("=", 1)[1] for e in env
                    if e.startswith("COMPANY_ID=")), "")
    rows.append((pid, ppid, py_path, company, cmd[:90]))

for pid, ppid, py_path, company, cmd in rows:
    kind = "COMPANY" if "company-image" in py_path else "control-plane"
    print(f"pid={pid:>6} ppid={ppid:>6}  {kind:<14} "
          f"PYTHONPATH={py_path!r} COMPANY_ID={company!r}  {cmd}")
