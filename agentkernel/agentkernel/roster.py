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


def canonical_role(role: str,
                   live_roles: list[str] | tuple[str, ...] | None) -> str:
    """The ROSTER's own spelling of a role, or "" when it has no agent.

    v2.2.216. A role name reaches the kernel in whatever casing the model
    wrote it in -- "designer" as often as "Designer". The roster is the
    truth about who is staffed, and it spells the roles in canonical
    casing; this returns that spelling, so a piece is assigned to the
    role that will actually pick it up.

    An empty ``live_roles`` means "unknown" and answers "": the kernel
    must not rewrite a role it cannot look up.
    """
    want = str(role or "").strip().lower()
    if not want:
        return ""
    for name in existing_roles(live_roles):
        if str(name or "").strip().lower() == want:
            return str(name).strip()
    return ""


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


# ---- v2.2.130: the ROLE -> CAPABILITY attribution ----
#
# WHY THIS EXISTS
#
# A capability on a Bot reaches the COMPANY. A capability in a hand
# reaches the ROLE that OWNS that work.
#
# The company image used to compute ONE company-wide capability set --
# the config's capabilities UNION the enabled bots' stamped model
# chains -- and hand the SAME set to EVERY agent's AgentConfig. So
# the Sales agent held ``image_generate``.
#
# Live symptom: on the Marigold Press cover job the Sales agent --
# asked for a scope VERDICT -- rendered the cover artwork instead of
# answering, and the job stalled until a watchdog papered over it.
#
# The rule is the ROLE'S JOB, and the role cards already say what each
# role produces:
#
#   designer.yaml    "Produces the visual asset deliverable: rendered
#                     images, and videos when the company has a video
#                     model"                       -> image, video, tts
#   copywriter.yaml  "Writes finished marketing copy"        -> reasoning
#   programmer.yaml  "Writes production-quality code"         -> reasoning
#   integrator.yaml  "Merges finished pieces ... into ONE
#                     coherent, shippable deliverable"         -> reasoning
#   categorizer.yaml / reconciler.yaml / report_writer.yaml
#                     data and prose deliverables              -> reasoning
#
# The CEO, CFO, COO, QC and Sales REASON and JUDGE. They do not
# produce artifacts, so they hold no capability tool at all.

#: The capability buckets the kernel knows how to turn into tools.
#: Mirrors ``tools.capability_tools_for`` -- one bucket, one tool.
CAPABILITY_BUCKETS = ("reasoning", "image", "video", "tts")

#: The tool each capability bucket buys. This is the join between a
#: role CARD (which names TOOLS) and a capability (which names a
#: BUCKET), so a card can be checked against the map below without a
#: second, drifting copy of the tool names.
CAPABILITY_TOOLS = {
    "reasoning": "text_generate",
    "image": "image_generate",
    "video": "video_generate",
    "tts": "tts_generate",
}

#: The canonical ROLE -> CAPABILITY attribution -- ONE place.
#:
#: A role listed here may use those capability buckets; a role listed
#: with an EMPTY set may use none; a role that is not listed at all
#: may use none either (see :func:`role_capabilities`).
ROLE_CAPABILITIES: dict[str, frozenset[str]] = {
    # The Designer owns the visual asset deliverable (designer.yaml:
    # "Produces the visual asset deliverable: rendered images, and
    # videos when the company has a video model"). Its card names
    # image_generate, video_generate and tts_generate.
    "Designer": frozenset({"reasoning", "image", "video", "tts"}),
    # The Copywriter produces written copy (copywriter.yaml).
    "Copywriter": frozenset({"reasoning"}),
    # The Programmer produces code (programmer.yaml).
    "Programmer": frozenset({"reasoning"}),
    # The Integrator merges finished pieces into ONE deliverable
    # (integrator.yaml). It does not draw, and it does not write new
    # content from scratch.
    "Integrator": frozenset({"reasoning"}),
    # The accounting roles produce data (categorizer.yaml,
    # reconciler.yaml) and prose (report_writer.yaml).
    "Categorizer": frozenset({"reasoning"}),
    "Reconciler": frozenset({"reasoning"}),
    "Report Writer": frozenset({"reasoning"}),
    # These four have no card, and none of them is credited with
    # producing a media artifact.
    "Writer": frozenset({"reasoning"}),
    "Researcher": frozenset({"reasoning"}),
    "Engineer": frozenset({"reasoning"}),
    "Marketer": frozenset({"reasoning"}),
    # The orchestrators REASON and JUDGE. They do not produce
    # artifacts: no image tool, no video tool, no tts tool, and not
    # even the text tool. A verdict is not a deliverable.
    "CEO": frozenset(),
    "CFO": frozenset(),
    "COO": frozenset(),
    "QC": frozenset(),
    "Sales": frozenset(),
}


def role_capabilities(role: str) -> frozenset[str]:
    """The capability buckets ``role`` may use.

    The canonical map is :data:`ROLE_CAPABILITIES`. The lookup is
    case-insensitive because the roster is written in canonical casing
    but arrives from a company's config in whatever casing the
    operator used.

    A role that is not in the map gets NOTHING. An unknown role must
    not inherit every capability the company bought -- that is the
    bug this map exists to kill. Staffing a role that is allowed to
    produce an artifact means adding its line to
    :data:`ROLE_CAPABILITIES`; that is the point of the map.
    """
    key = str(role or "").strip().lower()
    if not key:
        return frozenset()
    for name, buckets in ROLE_CAPABILITIES.items():
        if name.lower() == key:
            return buckets
    return frozenset()


def capabilities_for_role(role: str,
                          company_capabilities: dict[str, list[str]] | None,
                          ) -> dict[str, list[str]]:
    """What THIS role gets: what the company HAS, minus what the role
    does not own.

    ``company_capabilities`` is the company-wide view -- the config's
    capabilities UNION the live bots' stamped model chains. It says
    what the company BOUGHT. This function says what this role may
    USE, which is the intersection of the two.

    The company-wide view is not lost by this: the control plane's
    provider panel still shows what the company bought. What changes
    is that the tool stops travelling to every role in the company.
    """
    have = {str(k).strip().lower(): list(v or [])
            for k, v in (company_capabilities or {}).items()}
    allowed = role_capabilities(role)
    out: dict[str, list[str]] = {}
    for bucket in CAPABILITY_BUCKETS:
        if bucket not in allowed:
            continue
        models = [str(m).strip() for m in have.get(bucket, []) if str(m or "").strip()]
        if models:
            out[bucket] = models
    return out


def card_capabilities(role: str) -> frozenset[str]:
    """The capability buckets the role CARD's own tool list implies.

    This READS the card, so it is the truth :data:`ROLE_CAPABILITIES`
    is checked against: the map may not credit a role with a media
    bucket its card does not name, and may not deny it one it does.

    The card is read lazily (inside the function) so this module
    stays importable on its own -- the card catalog imports the
    prompt module, and the prompt module is a peer of this one.
    """
    from .role_cards import get_card

    card = get_card(role)
    if not card:
        return frozenset()
    tools = {str(t) for t in (card.get("tools") or [])}
    return frozenset(bucket for bucket, tool in CAPABILITY_TOOLS.items()
                      if tool in tools and bucket != "reasoning")
