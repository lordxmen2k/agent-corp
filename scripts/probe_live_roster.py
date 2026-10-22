"""Prove, inside the LIVE container, that the COO's roster prompt is the
runtime's roster (v2.2.46).

Run: docker exec agent-corp-control-plane python /tmp/probe_live_roster.py
"""
import sys

from agentkernel import roster as role_roster
from agentkernel.bus import MessageBus
from agentkernel.prompts import build_system_prompt

LIVE = [
    "CEO", "CFO", "COO", "Copywriter", "Designer", "Engineer", "Integrator",
    "Marketer", "Programmer", "QC", "Report Writer", "Researcher", "Sales",
    "Writer",
]

prompt = build_system_prompt("COO", {}, roster=LIVE)
block = prompt.split("# ROSTER (the ONLY roles you may assign)")[-1]
named = [ln.split("**")[1] for ln in block.splitlines() if ln.startswith("- **")]

print("canonical roster :", ", ".join(role_roster.WORKER_ROLES))
print("prompt names     :", ", ".join(named))
from agentkernel.role_cards import list_roles
phantom = [r for r in list_roles() if r not in LIVE]
print("phantom roles    :", ", ".join(phantom) or "(none)")
print("phantom in prompt:", ", ".join(r for r in phantom if r in named) or "(none)")
print()
print("--- the roster block the COO actually sees ---")
print(block.split("ROLES.")[0][:1400])
