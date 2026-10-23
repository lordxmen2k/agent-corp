"""The one list of roles a company can staff.

Four copies of this list used to live in this repo and they had
drifted apart:

* ``budgets.WORKER_ROLES`` -- 8 roles, the token/iteration table.
* ``pools.WORKER_ROLES`` -- 7 roles, MISSING "Programmer", so the
  role that writes code was never pooled and every code subtask
  queued behind the one before it.
* the company image's own literal list of 8 roles.
* the role-card catalog (7 cards) -- which is what the COO's ROSTER
  prompt was rendered from, and which offered three roles the company
  never staffed: "Report Writer", "Categorizer", "Reconciler".

The drift had teeth. The Programmer's card tells the model to route
long design docs to "Report Writer"; the COO did exactly that; the bus
published the assignment to a role nobody was subscribed to, so the
message was written to the log and dropped on the floor; the subtask
sat in READY until the stall watchdog re-asked it three times and
failed the whole job.

An assignment to a role that does not exist can never finish, so the
kernel refuses it at creation time and names the roles that DO exist
(see ``agentkernel.tools``). For that refusal to be truthful, and for
the COO's roster prompt to be truthful, both must read the SAME list.
This module is that list.

Nothing here talks to the bus -- it is pure data plus two pure
functions -- so it can be imported from the kernel, the company image
and the tests without a runtime.
"""
from __future__ import annotations

#: The roles that drive the workflow. They are never a subtask target:
#: the CEO, CFO, COO, QC and Sales talk to each other, they do not
#: get work handed to them.
ORCHESTRATOR_ROLES = ("CEO", "CFO", "Sales", "COO", "QC")

#: The roles that PRICE a job: the CFO quotes it, Sales vets it.
#:
#: v2.2.125. This is a subset of :data:`ORCHESTRATOR_ROLES`, not a
#: second list of roles: it says WHICH orchestrators are advisors.
#: The CEO's fan-out used to be hardcoded to "Sales and CFO" in six
#: places, and a company that staffs no Sales agent -- the Tico
#: company staffs CEO, CFO, COO, Copywriter, Designer, Engineer,
#: Integrator, Marketer, Programmer, QC, Report Writer, Researcher and
#: Writer -- waited for a Sales reply that could never come. The live
#: Marigold Press cover job sat in ``quoting`` for ever: the kernel
#: opened a barrier expecting ``{"Sales", "CFO"}``, the CFO replied,
#: and the barrier never completed because the ghost never did.
#:
#: So the advisors are resolved against the RUNTIME, not against this
#: tuple: :func:`advisor_roles` returns the ones this company
#: actually staffs. The tuple is the canonical list, the runtime is
#: the truth.
ADVISOR_ROLES = ("CFO", "Sales")

#: The advisors must be orchestrators. If a name is added to one
#: tuple and not the other, the two lists have drifted -- and drift is
#: what this module exists to prevent.
assert set(ADVISOR_ROLES) <= set(ORCHESTRATOR_ROLES), (
    "the advisors must be a subset of the orchestrator roles"
)

#: The roles a company staffs and a subtask may be assigned to.
#:
#: "Report Writer" is here because the role card exists, the tool
#: allowlist has an entry for it, and other cards point at it
#: ("long design docs (use Report Writer)"). A role the catalog
#: references must be one the company can staff -- otherwise the
#: prompt teaches the model to assign to a hole.
WORKER_ROLES = (
    "Copywriter",
    "Designer",
    "Engineer",
    "Integrator",
    "Marketer",
    "Programmer",
    "Report Writer",
    "Researcher",
    "Writer",
)

#: Pseudo-roles. They are never a subtask target, whatever else is
#: true: "DASHBOARD" is the UI feed, "OWNER" is the human, "HARNESS"
#: is the kernel itself.
NON_ASSIGNABLE_ROLES = frozenset({"DASHBOARD", "OWNER", "HARNESS"})


def existing_roles(live_roles: list[str] | tuple[str, ...] | None) -> list[str]:
    """Every role that actually has an agent, in canonical casing.

    ``live_roles`` is what the runtime has -- the bus's subscribers.
    Pseudo-roles are dropped. The order follows the canonical roster
    first (so the common case reads in a stable, meaningful order) and
    then anything extra the company configured, alphabetically.

    Returns ``[]`` when the caller could not tell -- that is the
    "unknown" case, and the caller must not refuse anything on it.
    """
    if not live_roles:
        return []
    live: dict[str, str] = {}
    for raw in live_roles:
        name = str(raw or "").strip()
        if not name or name in NON_ASSIGNABLE_ROLES:
            continue
        live.setdefault(name.lower(), name)
    if not live:
        return []
    out: list[str] = []
    for role in WORKER_ROLES:
        if role.lower() in live:
            out.append(live[role.lower()])
    known = {r.lower() for r in WORKER_ROLES}
    orchestrators = {r.lower() for r in ORCHESTRATOR_ROLES}
    for low in sorted(live):
        if low in known or low in orchestrators:
            continue
        out.append(live[low])
    # The orchestrators are legal targets (they exist and they can
    # receive a message) but they are not work targets, so they go
    # last rather than being dropped.
    for role in ORCHESTRATOR_ROLES:
        if role.lower() in live:
            out.append(live[role.lower()])
    return out


def assignable_roles(live_roles: list[str] | tuple[str, ...] | None) -> list[str]:
    """The roles a subtask SHOULD be assigned to.

    That is the live worker roles: the canonical roster where it is
    staffed, plus any extra worker role the company configured. The
    orchestrators are excluded -- they run the workflow.

    When the caller cannot tell what exists (an empty list), the
    canonical roster is returned, so the prompt still names roles
    rather than an empty block.
    """
    if not live_roles:
        return list(WORKER_ROLES)
    existing = existing_roles(live_roles)
    if not existing:
        return list(WORKER_ROLES)
    orchestrators = {r.lower() for r in ORCHESTRATOR_ROLES}
    return [r for r in existing if r.lower() not in orchestrators]


def role_exists(role: str, live_roles: list[str] | tuple[str, ...] | None) -> bool:
    """True when ``role`` has an agent, compared case-insensitively.

    An empty ``live_roles`` means "unknown" and answers True: the
    kernel must not refuse work just because it could not look.
    """
    if not live_roles:
        return True
    want = str(role or "").strip().lower()
    if not want:
        return False
    return any(str(r or "").strip().lower() == want for r in live_roles)


def advisor_roles(live_roles: list[str] | tuple[str, ...] | None) -> list[str]:
    """The advisors THIS company can actually ask for a quote.

    v2.2.125. The canonical advisors are :data:`ADVISOR_ROLES`; the
    ones that exist are the intersection with the runtime roster.

    The kernel used to wait for Sales and CFO no matter who the
    company staffed. A message published to a role with no subscriber
    is written to the log and dropped -- it is not an error, it is
    silence -- so the barrier the CEO was waiting on never completed
    and the job sat in ``quoting`` until the turn hit its cap. The
    runtime is the truth about who can answer.

    An empty ``live_roles`` means "unknown" and returns the canonical
    list: the kernel must not wait for nobody because it could not
    look. Same rule as :func:`role_exists`.
    """
    if not live_roles:
        return list(ADVISOR_ROLES)
    live = {str(r or "").strip().lower() for r in live_roles}
    found = [role for role in ADVISOR_ROLES if role.lower() in live]
    if found:
        return found
    # The roster names no advisor at all. That is not evidence that the
    # company has none -- it is evidence that THIS roster does not say.
    # (Every company staffs the CFO and the Sales: the orchestrators are
    # unconditional in the company image.) So the canonical list stands,
    # and the kernel behaves exactly as it did before.
    return list(ADVISOR_ROLES)
