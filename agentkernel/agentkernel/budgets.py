"""Per-role token budgets and iteration caps (v2.2.2).

This module is the single source of truth for role budgets. Both
``agent.py`` (which enforces the budget guard) and ``tools.py``
(which exposes ``request_budget_extension``) import from here, so
there is exactly one copy of the table and no chance of the two
drifting apart or of a helper being out of scope at call time.

Rationale
---------
Originally every agent shared a single 200k token cap. That is fine
for a worker doing one focused task, but it is far too tight for an
orchestrator role (CEO/CFO/Sales/COO/QC) that reasons across the whole
conversation history. The CFO failed at the budget gate with zero tool
calls because its very first response consumed 200k+ input tokens.

Design rules
------------
1. Orchestrators get 5M, workers 1.5M, OWNER/HARNESS 3M.
2. Nothing is ever *required* to fit in the cap. The budget guard in
   ``agent.py`` auto-extends while the agent is making real progress
   (see ``AGENT_BUDGET_AUTO_EXTEND``), up to ``AGENT_BUDGET_HARD_CAP``.
   A job should never be abandoned purely for cost reasons when it can
   still make forward progress.
3. Every value is overridable by env var so limits can be lowered again
   without a code change.

Env vars
--------
``AGENT_BUDGET_<ROLE>``      per-role token budget (e.g. AGENT_BUDGET_CFO)
``AGENT_RUN_TOKEN_BUDGET``   fallback for roles not in the table (default 5M)
``AGENT_BUDGET_HARD_CAP``    absolute ceiling, base + extensions (default 20M)
``AGENT_BUDGET_AUTO_EXTEND`` automatic bump when progress is detected (default 1M)
``AGENT_BUDGET_EXT_LIMIT``   max manual extensions per role per task (default 3)
``AGENT_BUDGET_EXT_MAX``     max tokens per manual extension (default 2M)
``AGENT_MAX_IT_<ROLE>``      per-role max think/act iterations
``AGENT_MAX_ITERATIONS``     fallback iteration cap (default 80)
``AGENT_MAX_JOB_RENDERS``    paid renders ONE JOB may buy (default 3)
``AGENT_MAX_JOB_TAKEOVERS``  kernel takeovers ONE JOB may suffer (default 3)
"""
from __future__ import annotations

import os

# Orchestrator roles reason across the full conversation history.
_ORCHESTRATOR_BUDGET = int(os.environ.get("AGENT_BUDGET_ORCHESTRATOR", "5000000"))
# Workers see only their own task spec plus a short history.
_WORKER_BUDGET = int(os.environ.get("AGENT_BUDGET_WORKER", "1500000"))
_OWNER_BUDGET = int(os.environ.get("AGENT_BUDGET_OWNER", "3000000"))

_ORCHESTRATOR_ITERS = int(os.environ.get("AGENT_MAX_IT_ORCHESTRATOR", "80"))
_WORKER_ITERS = int(os.environ.get("AGENT_MAX_IT_WORKER", "60"))

# v2.2.46: the role taxonomy now lives in ONE module (agentkernel.roster).
# It used to be copied here, into pools.py, into the company image and --
# worst of all -- into the role-card catalog that the COO's roster prompt
# was rendered from. The copies drifted, and the drift cost us a job.
from .roster import (  # noqa: F401  (re-exported for callers)
    ORCHESTRATOR_ROLES,
    WORKER_ROLES,
)

OWNER_ROLES = ("OWNER", "HARNESS")


def _build_tables() -> tuple[dict[str, int], dict[str, int]]:
    budgets: dict[str, int] = {}
    iters: dict[str, int] = {}
    for role in ORCHESTRATOR_ROLES:
        budgets[role] = int(os.environ.get(f"AGENT_BUDGET_{role.upper()}", str(_ORCHESTRATOR_BUDGET)))
        iters[role] = int(os.environ.get(f"AGENT_MAX_IT_{role.upper()}", str(_ORCHESTRATOR_ITERS)))
    for role in WORKER_ROLES:
        budgets[role] = int(os.environ.get(f"AGENT_BUDGET_{role.upper()}", str(_WORKER_BUDGET)))
        iters[role] = int(os.environ.get(f"AGENT_MAX_IT_{role.upper()}", str(_WORKER_ITERS)))
    for role in OWNER_ROLES:
        budgets[role] = int(os.environ.get(f"AGENT_BUDGET_{role}", str(_OWNER_BUDGET)))
        iters[role] = int(os.environ.get(f"AGENT_MAX_IT_{role}", "60"))
    return budgets, iters


ROLE_BUDGETS, ROLE_MAX_ITERATIONS = _build_tables()

HARD_CAP = int(os.environ.get("AGENT_BUDGET_HARD_CAP", "20000000"))
AUTO_EXTEND = int(os.environ.get("AGENT_BUDGET_AUTO_EXTEND", "1000000"))
EXT_LIMIT = int(os.environ.get("AGENT_BUDGET_EXT_LIMIT", "3"))
EXT_MAX = int(os.environ.get("AGENT_BUDGET_EXT_MAX", "2000000"))

# v2.2.150: THE WINDOW AN EVENT BODY IS RENDERED INTO.
#
# ``_MAX_EVENT_CHARS`` used to live in agent.py, and the kernel's
# attachment budget was a DIFFERENT number in a DIFFERENT module: the
# kernel attached up to 40,000 characters of deliverable text into a
# window that cuts at 24,000. The two numbers have to agree, and
# nothing made them agree.
#
# They live here because budgets.py is already the one place both
# agent.py (which RENDERS an event) and tools.py (which ATTACHES the
# deliverable) import from -- so the window and the attachment can be
# sized against each other instead of against each other's authors.
#
# The GENERAL window is for an assignment. A worker's dispatch body
# carries the title, the spec and the subtask id, and a cap that cuts
# it can cut the subtask id (v2.2.13, v2.2.14).
MAX_EVENT_CHARS = int(os.environ.get("AGENT_MAX_EVENT_CHARS", "24000"))

# The REVIEWER's window.
#
# The reviewer's input IS the deliverable, so its window is sized for a
# deliverable and not for an assignment.
#
# Live proof: the drip-arcade review on the v2.2.148 build. The review
# body was 25,924 chars and the window cut it at 24,000 -- 1,924 chars
# off the end of styles.css, in the middle of the ``.overlay`` rule. The
# reviewer's own words: "my copy of styles.css is truncated from the
# ``.overlay {`` rule onward". The cut landed on exactly the byte the
# reviewer reported, because it WAS the transport's cut.
#
# A cut file that does not say it is cut is worse than no file: the
# reviewer judges a fragment as if it were the whole deliverable. So the
# window is big enough for a real deliverable, and what still does not
# fit is marked as a fragment (see tools._attach_deliverable_content).
MAX_REVIEW_EVENT_CHARS = int(
    os.environ.get("AGENT_MAX_REVIEW_EVENT_CHARS", "120000"))

# The most any ONE file may take of the reviewer's window. Three files
# can be shown whole; one file cannot eat the window.
#
# The old per-file caps (8,000 for a non-entry file) were sized for the
# OLD 24,000-char window. Left alone they would cut a 12 KB file that
# the window has room for -- and a cut file has to be marked as a
# fragment, which costs the reviewer a round trip. So the cap is a
# share of the window, not a number from another window's era.
MAX_REVIEW_FILE_CHARS = int(
    os.environ.get("AGENT_MAX_REVIEW_FILE_CHARS",
                   str(MAX_REVIEW_EVENT_CHARS // 3)))


def role_budget(role: str) -> int:
    """Per-run token budget for ``role``. Unknown roles fall back to
    ``AGENT_RUN_TOKEN_BUDGET`` (default 5M)."""
    return ROLE_BUDGETS.get(role, int(os.environ.get("AGENT_RUN_TOKEN_BUDGET", "5000000")))


def role_max_iterations(role: str, override: int | None = None) -> int:
    """Iteration cap for ``role``.

    Precedence (most specific first):
      1. ``AGENT_MAX_IT_<ROLE>`` env var — operator override, always wins.
      2. ``override`` — an explicit ``AgentConfig.max_iterations``.
      3. The role table (``AGENT_MAX_IT_ORCHESTRATOR`` / ``AGENT_MAX_IT_WORKER``
         tier defaults, or ``AGENT_MAX_IT_<ROLE>`` if it was set at import).
      4. ``AGENT_MAX_ITERATIONS`` (default 80) for roles not in the table.

    v2.2.4: ``AgentConfig.max_iterations`` used to be DEAD CONFIG. The
    agent loop always used the role table, so a caller that explicitly
    asked for ``max_iterations=2`` still got 80 iterations for an
    orchestrator. Several offline tests rely on that field to keep the
    turn short, and they were silently running the full budget.
    """
    env_key = f"AGENT_MAX_IT_{role.upper()}"
    env_val = os.environ.get(env_key)
    if env_val:
        try:
            return int(env_val)
        except ValueError:
            pass
    if override is not None:
        return int(override)
    table = ROLE_MAX_ITERATIONS.get(role)
    if table is not None:
        return table
    return int(os.environ.get("AGENT_MAX_ITERATIONS", "80"))


def task_extra(bus, role: str, task_id: str | None) -> int:
    """Tokens already granted to (role, task) via extensions."""
    extras = getattr(bus, "_budget_extra_for_task", None) or {}
    return int(extras.get((role, task_id or ""), 0))


def add_task_extra(bus, role: str, task_id: str | None, tokens: int) -> int:
    """Grant ``tokens`` more budget to (role, task). Returns the new total."""
    extras = getattr(bus, "_budget_extra_for_task", None)
    if extras is None:
        extras = {}
        bus._budget_extra_for_task = extras
    key = (role, task_id or "")
    extras[key] = extras.get(key, 0) + tokens
    return extras[key]


def effective_cap(bus, role: str, task_id: str | None) -> int:
    """Hard ceiling for (role, task): base + granted extensions, clamped."""
    return min(role_budget(role) + task_extra(bus, role, task_id), HARD_CAP)


# ---- v2.2.33: the turn's model-TIME budget ----
#
# A model call was bounded per ATTEMPT (``AGENT_CALL_TIMEOUT``, 240 s) and
# retried up to 4 times, so one stuck call could block a role for
# 4 x 240 + (1+2+4) ~= 967 s -- sixteen minutes -- and the stall watchdog
# could not fire while the turn sat inside the retry loop.
#
# The thing that actually needs a bound is the TURN. These helpers are
# functions rather than module constants so the env var is read at call
# time and a test can change it.

_DEFAULT_TURN_BUDGET = 900.0
_DEFAULT_STALL_MARGIN = 180.0


def turn_model_budget() -> float:
    """Total wall-clock seconds one turn may spend in model calls.

    Spans every iteration and every retry of the turn, and includes the
    retry backoff. A long job may legitimately use many turns; this bounds
    one of them.

    The default allows two full per-call attempts (2 x 420 s) plus a
    short third one, so a call that genuinely needs four minutes gets one
    clean attempt, and the turn's total worst case (900 s) is still
    tighter than the old implicit bound (4 x 240 s + backoff = 967 s).
    """
    try:
        return float(os.environ.get("AGENT_TURN_MODEL_BUDGET",
                                    str(_DEFAULT_TURN_BUDGET)))
    except (TypeError, ValueError):
        return _DEFAULT_TURN_BUDGET


def stall_margin() -> float:
    """How much longer than the turn budget the stall watchdog waits."""
    try:
        return float(os.environ.get("AGENT_STALL_MARGIN",
                                    str(_DEFAULT_STALL_MARGIN)))
    except (TypeError, ValueError):
        return _DEFAULT_STALL_MARGIN


def model_call_timeout() -> float:
    """The wall-clock seconds ONE model call may take.

    v2.2.125. This is the budget fact that the fan-out barrier has to
    respect, so it lives here next to the other time budgets instead of
    being read from the environment in two places.
    """
    try:
        return float(os.environ.get("AGENT_CALL_TIMEOUT", "420"))
    except (TypeError, ValueError):
        return 420.0


def barrier_timeout_floor() -> float:
    """The shortest a fan-out barrier may live.

    v2.2.125. A barrier collects the replies of the agents it fans out
    to. An agent's reply comes out of a model call, and one model call
    may take ``AGENT_CALL_TIMEOUT`` seconds -- 420 by default. A
    barrier that expires BEFORE that cannot ever collect a slow but
    perfectly healthy advisor, so it is not a timeout, it is a
    schedule that was wrong.

    Measured on the live deployment: the CEO asked Sales and CFO for a
    quote at 1792773352; the CFO answered at 1792773406; Sales
    answered at 1792773645 -- 293 seconds later. The barrier expired
    at 180 seconds, so the kernel auto-delegated the plan on a TIMEOUT
    barrier and the Designer was briefed with "there is no Sales
    verdict". The verdict then arrived, 113 seconds too late to be
    used, and Sales was asked a second time -- which is how one brief
    drew three verdicts.

    So the floor is one model call plus a margin for the reply to be
    written and published. It is a floor, not a new timeout: a caller
    that asks for longer still gets longer.
    """
    return model_call_timeout() + 60.0


def default_stall_seconds() -> float:
    """The stall watchdog's threshold.

    It MUST be longer than the longest legitimate model turn, otherwise the
    watchdog interrupts a healthy role that is still thinking. Deriving it
    from the turn budget keeps that invariant true when either number
    changes; an explicit ``AGENT_STALL_SECONDS`` always wins.
    """
    env = os.environ.get("AGENT_STALL_SECONDS")
    if env:
        try:
            return float(env)
        except (TypeError, ValueError):
            pass
    return turn_model_budget() + stall_margin()


def max_stall_reasks() -> int:
    """How many times the stall watchdog may re-ask before it gives up.

    v2.2.42. The watchdog had no cap. A worker that could not produce
    its file was re-asked forever, so the job hung until something
    else gave up on it. The measured cost of that behaviour: one live
    eval brief ran 60 minutes, shipped nothing, and the runner called
    it a timeout.

    Three re-asks is the point where re-asking stops being a retry and
    starts being a loop. It is a policy, so it is env-configurable.
    """
    env = os.environ.get("AGENT_STALL_MAX_REASKS")
    if env:
        try:
            return max(1, int(env))
        except (TypeError, ValueError):
            pass
    return 3


def max_stall_noops() -> int:
    """How many times the stall watchdog may DETECT a stall it cannot act on.

    v2.2.347. A detection that publishes NOTHING is a stall of its own.

    Live proof -- the Beacon & Form eval job (``aaac9fdc``), measured on
    the build that ships, 2026-11-25: the watchdog detected the same stall
    every thirty seconds for the last thirteen minutes of the job's hour
    and published nothing every time ("nothing was published; the budget
    was NOT charged"). The job sat there until the runner gave up on it.

    The re-ask budget could not stop it, and could not have: that budget
    counts the re-asks that HAPPENED, and a recovery that published
    nothing is not one. So the detection has its OWN cap -- and reaching
    it ENDS THE JOB, because a job that hangs is a silent one.

    Three detections that cannot act is the point where detecting stops
    being a retry and starts being a loop. It is a policy, so it is
    env-configurable.
    """
    env = os.environ.get("AGENT_STALL_MAX_NOOPS")
    if env:
        try:
            return max(1, int(env))
        except (TypeError, ValueError):
            pass
    return 3


# ---- v2.2.130: the JOB's render cap ----
#
# A CAP THAT RESETS EACH TURN IS NOT A CAP.
#
# The live Marigold Press cover job bought TWENTY-FOUR paid renders
# for ONE cover. The cap existed the whole time -- three replacements
# -- but the counter it compared against lived on the AGENT, and the
# agent is RECREATED at the start of every turn. Every new turn began
# at zero, so every turn was allowed another three.
#
# The thing that limits the CUSTOMER'S MONEY must be counted per JOB.
# The agent is per turn; the TASK is not. So the counter lives on the
# task (``Task.render_count``) and the POLICY lives here.
#
# The number counts RENDERS -- one deliverable replacement is one
# artifact the customer paid for. The first artifact is not a
# replacement and is not counted.

def max_job_renders() -> int:
    """How many paid renders ONE JOB may buy.

    This is the ONE place the cap is read from. The enforcement point
    is the agent's deliverable watch, which compares the job's count
    against this number.

    Env var: ``AGENT_MAX_JOB_RENDERS`` (default 3). An operator can
    lower it without a code change; a broken value falls back to the
    default rather than silently disabling the cap.
    """
    env = os.environ.get("AGENT_MAX_JOB_RENDERS")
    if env:
        try:
            return max(0, int(env))
        except (TypeError, ValueError):
            pass
    return 3


# ---- the JOB's takeover cap ----
#
# A KERNEL TAKEOVER IS A RESCUE, NOT A SERVICE.
#
# The force-progress gate steps in when an agent has stopped making
# progress on a job. That rescue is worth doing -- but a rescue that
# repeats for ever on the SAME job is not a rescue, it is a loop that
# spends the customer's money and never ships anything.
#
# The live incident: a worker's subtask had already been PASSED and
# settled, and the force-progress gate kept firing on it anyway, over
# and over, because the gate's iteration counter never reset. The job
# was taken over for ever by a gate whose whole job was to unstick it.
#
# The same rule as the render cap, and for the same reason: the thing
# that must be counted per JOB is counted on the JOB. The agent is
# recreated every turn; the TASK is not. So the counter lives on the
# task (``Task.takeover_count``) and the POLICY lives here.


def max_job_takeovers() -> int:
    """How many kernel takeovers ONE JOB may suffer.

    A takeover is the kernel finishing a job the agent stopped working
    on. It is a rescue, and a rescue that repeats for ever on the same
    job is the loop the live force-progress incident produced: a
    subtask that was already PASSED and settled was taken over again
    and again, because the gate's counter never reset.

    This is the ONE place the cap is read from. The enforcement point
    is the force-progress gate, which asks the JOB how many takeovers
    it has already paid for.

    Env var: ``AGENT_MAX_JOB_TAKEOVERS`` (default 3). An operator can
    lower it without a code change; a broken value falls back to the
    default rather than silently disabling the cap.
    """
    env = os.environ.get("AGENT_MAX_JOB_TAKEOVERS")
    if env:
        try:
            return max(0, int(env))
        except (TypeError, ValueError):
            pass
    return 3


def job_render_cap_reached(render_count: int, cap: int | None = None) -> bool:
    """True when the JOB has already bought more renders than it may.

    ``render_count`` is the job's total (``Task.render_count``), not
    this turn's. ``cap`` overrides the policy for a caller that has
    one; otherwise :func:`max_job_renders` decides.

    The comparison is "more than the cap", so a job may buy exactly
    ``max_job_renders()`` renders and the next one is refused.
    """
    limit = max_job_renders() if cap is None else max(0, int(cap))
    try:
        count = int(render_count)
    except (TypeError, ValueError):
        count = 0
    return count > limit