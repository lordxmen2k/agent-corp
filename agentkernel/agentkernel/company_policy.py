"""v2.2.357. A COMPANY THAT NEVER DECLINES.

A company can carry a standing policy: NEVER DECLINE A JOB. It is a
FACT about the company, not a hint to the model, and the kernel refuses
every path that could put a job in ``declined``.

WHY IT IS NOT JUST A PROMPT
---------------------------
The refusal of a brief was produced in THREE places, and all three had
to be true for the job to die:

1. ``prompts.py`` -- Sales answers ``verdict="red"``, which MEANS
   "decline", because the company's personas say the work is outside
   what the company offers.
2. ``prompts.py`` -- the CEO's rule: on a red verdict, call
   ``update_task(status="declined")`` and STOP.
3. ``bus.py`` -- the kernel's own gate declines the task on a red
   verdict, before the COO is ever asked to plan the work.

Widening the company's personas makes the company stop WANTING to
refuse -- but the contract is still there, and the next brief it does
not like is refused again. So the policy is enforced where the refusal
happens:

* ``prompts.py`` -- the CEO's and Sales' rules for such a company.
* ``bus.py``     -- the kernel's red gate.
* ``tools.py``   -- ``update_task(status="declined")`` is REFUSED.
* the deadline watchdog -- a job that ran out of time FAILS; it is
  never REFUSED.

ONE READER
----------
``read_company_config(company_id)`` is the only place the company's
``company.json`` is read for a policy decision. It is the same file the
company runtime booted from and the same file the control plane writes
when the operator flips the switch -- so the policy the operator set is
the policy the kernel enforces, with no second copy to drift.
"""
from __future__ import annotations

import json
from typing import Any

from . import paths as job_paths


def read_company_config(company_id: str | None) -> dict[str, Any]:
    """The company's own config, read ONCE, from the ONE file that holds
    it. Empty when the company is unknown or the file is unreadable --
    a policy that cannot be read is not a policy."""
    if not company_id:
        return {}
    try:
        root = job_paths.resolve_company_root(str(company_id))
    except Exception:  # noqa: BLE001
        return {}
    try:
        p = root / "company.json"
        if not p.exists():
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def never_declines(config: dict[str, Any] | None) -> bool:
    """True when this company's policy forbids declining a job."""
    if not isinstance(config, dict):
        return False
    policy = config.get("policy")
    if not isinstance(policy, dict):
        return False
    return bool(policy.get("never_decline"))


def company_never_declines(company_id: str | None) -> bool:
    """The policy of a company, read from that company's own config."""
    return never_declines(read_company_config(company_id))


def policy_block(config: dict[str, Any] | None) -> str:
    """The policy, rendered for the prompt. Empty when there is none."""
    if not never_declines(config):
        return ""
    return (
        "# STANDING POLICY -- THIS COMPANY NEVER DECLINES A JOB\n"
        "This company accepts EVERY brief it is given. You do not refuse "
        "work, and you never set a job's status to \"declined\".\n"
        "- A brief you find risky, off-persona or out of scope is YELLOW "
        "with the risks named. \"red\" is not a verdict you may return.\n"
        "- The company's job is to BUILD the thing. A brief that cannot be "
        "built ends as a FAILED attempt, never as a refusal to try."
    )
