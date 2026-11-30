"""Company container: hosts 7 agents + an HTTP API + WebSocket.

On boot:
1. Read company.json from the volume
2. Load providers.json (or env vars) into the ModelClient
3. Start 7 agent loops (CEO, CFO, COO, Designer, Copywriter, QC, Sales)
4. Start a FastAPI app that serves /api/jobs, /api/log, /api/meter,
   /api/stream (websocket), and forwards user inputs to the CEO agent.

This is a self-contained Python process — runs in Docker OR as a
subprocess fallback (no Docker required for dev / sandbox).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

# Make sure agentkernel is importable from the repo root
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "agentkernel") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "agentkernel"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind, OWNER
from agentkernel.meter import Meter
# v2.2.145: the registry of providers whose key was refused, and the
# TaskState enum. The parked-job watchdog reads the registry -- it is
# the SAME process-wide object the agents write to, because the
# company runs its agents in this process -- and the park state is a
# first-class task state, not a note.
from agentkernel import provider_chain
from agentkernel.model_client import DEAD_PROVIDERS, RealModelClient
from agentkernel.task import TaskState
from agentkernel.task_store import TaskStore
# v2.2.130: the canonical ROLE -> CAPABILITY attribution. It lives in
# the kernel so the kernel, the company image and the tests all read
# ONE map. See agentkernel.roster for why a capability belongs to a
# role and not to the whole company.
from agentkernel import roster as _roster


log = logging.getLogger("agent-corp.company")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")


COMPANY_ID = os.environ.get("COMPANY_ID") or uuid.uuid4().hex[:12]
COMPANY_PORT = int(os.environ.get("COMPANY_PORT", "7000"))
NETWORK_ALIAS = os.environ.get("COMPANY_NETWORK_ALIAS", f"company-{COMPANY_ID}")
DATA_ROOT = Path(os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane"))
VOLUME = DATA_ROOT / "companies" / COMPANY_ID


# ---- boot ----

def _load_company_config() -> dict[str, Any]:
    p = VOLUME / "company.json"
    if not p.exists():
        # dev / test fallback: use a canned mock
        return {
            "id": COMPANY_ID,
            "name": "Mock Co",
            "tagline": "A test company",
            "type": "marketing_agency",
            "personas": [{"name": "Skeptical SMB owner", "description": "Watches every dollar."}],
            "guardrails": ["no competitor logos", "no AI provider watermarks"],
            "capabilities": {"reasoning": ["minimax-MiniMax-M3"]},
        }
    return json.loads(p.read_text(encoding="utf-8"))


def _load_providers_into_env() -> None:
    """Read providers.json (if present) and set env vars so RealModelClient
    picks them up. Only sets vars that aren't already set (env wins)."""
    p = VOLUME / "providers.json"
    if not p.exists():
        return
    try:
        providers = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return
    env_map = {
        "openai": "OPENAI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "google": "GOOGLE_API_KEY",
        "xai": "XAI_API_KEY",
        "deepseek": "DEEPSEEK_API_KEY",
        "mistral": "MISTRAL_API_KEY",
        "cohere": "COHERE_API_KEY",
        "groq": "GROQ_API_KEY",
        "elevenlabs": "ELEVENLABS_API_KEY",
        "cartesia": "CARTESIA_API_KEY",
        "bfl": "BFL_API_KEY",
        "stability": "STABILITY_API_KEY",
        "ideogram": "IDEOGRAM_API_KEY",
        "recraft": "RECRAFT_API_KEY",
        "adobe": "ADOBE_API_KEY",
        "midjourney": "MIDJOURNEY_API_KEY",
        "klingai": "KLINGAI_API_KEY",
        "bytedance": "BYTEDANCE_API_KEY",
        "alibaba": "ALIBABA_API_KEY",
        "moonshot": "MOONSHOT_API_KEY",
        "minimax": "MINIMAX_API_KEY",
        "runway": "RUNWAY_API_KEY",
        "pika": "PIKA_API_KEY",
        "luma": "LUMA_API_KEY",
        "inworld": "INWORLD_API_KEY",
        "microsoft": "AZURE_API_KEY",
        "zhipu": "ZHIPU_API_KEY",
        "meta": "META_API_KEY",
        "perplexity": "PERPLEXITY_API_KEY",
    }
    for prov, key in providers.items():
        if not key:
            continue
        env_var = env_map.get(prov.lower())
        if not env_var:
            continue
        if not os.environ.get(env_var):
            os.environ[env_var] = key


# ---- state ----

class CompanyState:
    config: dict[str, Any]
    bus: MessageBus
    tasks: TaskStore
    meter: Meter
    model_client: RealModelClient
    agents: dict[str, Agent] = {}
    agent_tasks: dict[str, asyncio.Task] = {}
    dashboard_clients: set[WebSocket] = set()
    role_hourly: dict[str, float] = {
        "CEO": 150.0, "CFO": 120.0, "COO": 100.0, "Designer": 85.0,
        "Copywriter": 75.0, "QC": 70.0, "Sales": 90.0,
        # v3.7: bookkeeping + integrator rates
        "Categorizer": 60.0, "Reconciler": 90.0, "Report Writer": 100.0,
        "Integrator": 80.0,
    }
    pings: list[dict[str, Any]] = []  # recent user-facing pings


state: CompanyState | None = None


def _state() -> CompanyState:
    global state
    if state is None:
        raise RuntimeError("company not initialized")
    return state


# ---- agent spawn ----

def _default_model_for_role(role: str, capabilities: dict[str, list[str]]) -> str:
    """Pick the first reasoning-capable model the company has, or
    fall back to a sensible default per provider."""
    reasoning = capabilities.get("reasoning", [])
    if reasoning:
        return reasoning[0]
    # fallback: prefer MiniMax if available, else any minimax, else gpt-4o
    return "MiniMax-M3"


def _bot_rows() -> list[dict]:
    """Read the v2 Bot table with a standalone sqlite3 query.

    v2.2.4: the company subprocess runs with PYTHONPATH=/company-image, so
    ``import app.bot_models`` resolves to the COMPANY image's own ``app``
    package, which has no bot_models module — the import always failed
    and the lookup always returned an empty chain. Reading the table
    directly with the stdlib avoids the package conflict entirely.

    The DB path comes from AGENT_CORP_BOT_DB (set by the control plane
    when it spawns the company), falling back to the control plane's
    data dir.
    """
    import sqlite3
    import json as _json
    db = os.environ.get("AGENT_CORP_BOT_DB")
    if not db:
        return []
    try:
        if not os.path.exists(db):
            return []
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            cur = con.execute(
                "SELECT id, name, sector, enabled, model_chain, thinking_mode_override "
                "FROM bot"
            )
            rows = []
            for rid, name, sector, enabled, chain_json, thinking in cur.fetchall():
                try:
                    chain = _json.loads(chain_json) if chain_json else []
                except Exception:
                    chain = []
                if not isinstance(chain, list):
                    chain = []
                rows.append({
                    "id": rid,
                    "name": name or "",
                    "sector": (sector or "").lower(),
                    "enabled": bool(enabled),
                    "model_chain": chain,
                    "thinking_mode_override": thinking or "auto",
                })
            return rows
        finally:
            con.close()
    except Exception as e:
        log.warning("bot table read failed (%s): %s", db, e)
        return []


def _the_bot_for_role(rows: list[dict], role: str) -> tuple[list[dict], str] | None:
    """The Bot whose chain this role uses, and its thinking mode.

    v2.2.4: this previously only looked up a Bot whose id == COMPANY_ID.
    The v2 Bot ids (e.g. "3c53a415f533" for Chief of Staff) never match a
    legacy company id ("cd08aa95e7e7"), so the lookup ALWAYS missed and
    every agent fell back to the hardcoded preferred_model
    "MiniMax-M3". The whole v2 Bot model chain -- including the
    MiniMax-M3.1-Flash primary the user asked for -- never reached the
    runtime. The live meter confirmed it: every call was billed to
    MiniMax-M3, not MiniMax-M3.1-Flash.

    Resolution order:
      1. A Bot whose id == COMPANY_ID (an exact twin).
      2. A Bot whose sector matches this role's sector.
      3. The orchestrator Bot (Chief of Staff) as the generic fallback.
      4. Nothing -- None.
    """
    # 1) exact twin
    for b in rows:
        if COMPANY_ID and b["id"] == COMPANY_ID:
            return list(b["model_chain"]), b["thinking_mode_override"]
    # 2) sector match
    sector = _ROLE_SECTOR.get(role)
    if sector:
        for b in rows:
            if b["sector"] == sector and b["enabled"]:
                return list(b["model_chain"]), b["thinking_mode_override"]
    # 3) generic orchestrator fallback
    for b in rows:
        if b["sector"] == "orchestrator" and b["enabled"]:
            return list(b["model_chain"]), b["thinking_mode_override"]
    return None


def _bot_chain_and_thinking(role: str,
                             capabilities: dict | None = None
                             ) -> tuple[list[dict], str]:
    """Return the (model_chain, thinking_mode_override) this role should use.

    v2.2.355: THE CHAIN FOLLOWS THE WIRING.

    The role's chain is the operator's chain, and the operator's chain
    is a list of MODELS. The ENVIRONMENT says which providers this
    company may talk to: the control plane delivers the key of an
    ENABLED connection and nothing at all for a DISABLED one. So a link
    whose provider is not wired is dropped.

    v2.2.356: AND THE LOCAL WIRE IS A REPLACEMENT, NOT A FALLBACK.
    While the cloud is enabled it is the only provider, so the local
    wire is not added to the chain at all; it is added only when the
    role has no wired provider left, which is the case when the
    operator switched the cloud OFF.

    So the three settings an operator can make are three answers of
    one rule:

    * both enabled -- the cloud links, and no local link: the cloud is
      the only provider, and its failure is the operator's to hear
      about;
    * only local -- the cloud links are gone, the local model is the
      only link, and it is what the role talks to;
    * only cloud -- there is no local link, and the chain is the
      cloud's.

    The rule is decided in ONE place -- the kernel's provider chain --
    and the company asks it.

    THE ROLE'S PREFERRED MODEL GOES IN WITH THE CHAIN. The preferred
    model is what the client tries first, so it counts as one of the
    role's providers: a role whose chain is empty but whose preferred
    model is a wired cloud model has a provider, and must not be
    handed the local wire as a backstop.
    """
    rows = _bot_rows()
    if not rows:
        return [], "auto"
    found = _the_bot_for_role(rows, role)
    if found is None:
        return [], "auto"
    chain, thinking = found
    preferred = _default_model_for_role(role, capabilities or {})
    return list(provider_chain.effective_chain(chain, primary=preferred)), thinking


def _chain_capabilities(rows: list[dict]) -> dict[str, list[str]]:
    """The capabilities the ENABLED bots' model chains carry.

    v2.2.124. A chain entry says WHICH model; the control plane stamps
    that model's capability onto the entry when the chain is written, so
    the capability travels WITH the chain and this company needs no
    second copy of the catalog.

    An entry with no stamped capability -- a row written before the
    stamp existed -- contributes NOTHING. It is not a guess and it is
    not an error: the company falls back to what its config already
    carries.
    """
    out: dict[str, list[str]] = {}
    for row in rows or []:
        if not isinstance(row, dict) or not row.get("enabled"):
            continue
        for entry in row.get("model_chain") or []:
            if not isinstance(entry, dict):
                continue
            cap = str(entry.get("capability") or "").strip()
            model = str(entry.get("model_id") or "").strip()
            if not cap or not model:
                continue
            bucket = out.setdefault(cap, [])
            if model not in bucket:
                bucket.append(model)
    return out


def _company_capabilities(config_caps: dict, rows: list[dict]) -> dict[str, list[str]]:
    """The capabilities this company really has.

    v2.2.124. The config was written once, when the company was created,
    so a company born with an image model keeps it -- and a company
    whose operator later put an image model on a bot GETS one. The union
    is the honest answer: a capability is real when the company was
    created with it OR when a live bot carries it.
    """
    out: dict[str, list[str]] = {}
    for cap, models in (config_caps or {}).items():
        name = str(cap or "").strip()
        if not name:
            continue
        bucket = out.setdefault(name, [])
        for model in models or []:
            mid = str(model or "").strip()
            if mid and mid not in bucket:
                bucket.append(mid)
    for cap, models in _chain_capabilities(rows).items():
        bucket = out.setdefault(cap, [])
        for model in models:
            if model not in bucket:
                bucket.append(model)
    return out


def _role_capabilities(role: str, company_caps: dict[str, list[str]]) -> dict[str, list[str]]:
    """The capabilities THIS agent gets.

    v2.2.130. What the company HAS -- ``_company_capabilities``, the
    config's capabilities union the live bots' stamped model chains --
    INTERSECTED with what this ROLE may use, which is the canonical
    role -> capability attribution in ``agentkernel.roster`` (read off
    the role cards).

    The company-wide view is untouched and still exists: the control
    plane's provider panel shows what the company bought. What changes
    is that the tool no longer travels to every role in the company.

    Live symptom this fixes: the company bought an image model, so
    EVERY agent got ``image_generate`` -- including the Sales agent,
    which answered a request for a scope VERDICT by rendering the
    cover artwork instead, and stalled the job until a watchdog papered
    over it.
    """
    return _roster.capabilities_for_role(role, company_caps)


# v2.2.4: company role -> v2 Bot sector. Used so the per-Bot model
# chain (MiniMax-M3.1-Flash primary) reaches the legacy runtime.
_ROLE_SECTOR = {
    "CEO": "orchestrator",
    "Sales": "orchestrator",
    "CFO": "finance",
    "COO": "operations",
    "QC": "quality",
    "Integrator": "integration",
    "Designer": "design",
    "Copywriter": "writing",
    "Writer": "writing",
    "Engineer": "engineering",
    "Programmer": "engineering",
    "Marketer": "marketing",
    "Researcher": "research",
}


async def _start_agents() -> None:
    s = _state()
    s.bus = MessageBus(VOLUME / "messages.jsonl")
    s.tasks = TaskStore(VOLUME / "tasks.json")
    s.meter = Meter(VOLUME / "meter.json")
    # Wire the bus's auto-delegate path so it can stamp the
    # company_id on the COO delegation message the kernel creates
    # when the CEO's fan-out barrier completes.
    s.bus.set_company_id_resolver(lambda _tid: COMPANY_ID or "")
    # Wire the bus's task lookup so the auto-delegate can include
    # the original brief + structured Sales/CFO fields when it
    # publishes to COO. Without this the COO has no idea what the
    # user actually asked for and refuses to plan.
    s.bus.set_task_lookup(s.tasks.get)
    # v2.2.11: give the bus the TaskStore so it can move a task along
    # its lifecycle when it observes a workflow event (an advisor
    # replied, the barrier completed, the kernel auto-delegated to the
    # COO). Without this the task stayed in "submitted" for its whole
    # life, the dashboard showed every job as "submitted", and the
    # submitted-wakeup watchdog below kept re-nudging the CEO for jobs
    # that were already mid-flight.
    s.bus.set_task_store(s.tasks)
    # v2.0 Bot config: per-Bot model_chain + thinking override. v2.2.4:
    # the per-role lookup happens in the agent loop below (each role
    # resolves its own Bot), so this global call is only a fallback.
    model_chain, thinking_mode = _bot_chain_and_thinking(
        "CEO", s.config.get("capabilities", {}) or {})
    # v3.8.1: start the auto-deliver watchdog. If all final
    # subtasks have deliverable files on disk but the CEO is
    # too slow to call update_task(delivered), the watchdog
    # marks the task DELIVERED on the kernel's behalf.
    s.bus.start_watchdog(COMPANY_ID or "")

    # v2.2.14: the wake-up replays run AFTER the agents are started --
    # see _replay_pending_wakeups() at the end of this function.
    #
    # They used to run here, BEFORE the agents subscribed. The bus
    # delivers a message to the queues of its CURRENT subscribers, so
    # a message published before the QC exists is written to the log
    # and never reaches anybody. The replay looked like it worked (the
    # log said "replayed QC request for subtask ...") but the QC sat
    # with an empty inbox forever.
    s.model_client = RealModelClient()
    s.agents = {}
    s.agent_tasks = {}
    # v3.7: roster-driven agent spawning. The orchestrators are
    # always there; workers come from the company config's roster.
    # If no roster is configured, default to the FULL marketing +
    # engineering roster so the COO can route any job to a real
    # worker. Earlier this defaulted to just Copywriter + Designer,
    # which left jobs routed to "Programmer" stuck (no Programmer
    # agent existed).
    orchestrators = ["CEO", "CFO", "COO", "QC", "Sales", "Integrator"]
    # v2.2.46: the worker roster comes from the KERNEL, not from a
    # literal copy in this file. The copy had drifted from the
    # kernel's own list, and the kernel's COO prompt was rendered from
    # a third list (the role cards) that named three roles no company
    # ever staffed -- "Report Writer" among them. The COO assigned
    # work to a hole, the bus dropped it, and the job died.
    #
    # One list: agentkernel.roster.WORKER_ROLES.
    roster = s.config.get("roster") or list(_roster.WORKER_ROLES)
    roles = orchestrators + [r for r in roster if r not in orchestrators]
    # Always include Integrator for parallel-piece merging
    if "Integrator" not in roles:
        roles.append("Integrator")
    # v2.2.124: the capabilities the company has are the ones its config
    # was born with PLUS the ones its live bots' chains carry. The
    # config alone is not the truth: an operator can put an image model
    # on a bot after the company exists, and the tool that model buys
    # has to reach the Designer.
    config_caps = s.config.get("capabilities", {}) or {}
    caps = _company_capabilities(config_caps, _bot_rows())
    # v2.1.6: worker concurrency. The bus already supports pool dispatch
    # (multiple subscribers per role get round-robin'd to whichever queue
    # is empty). We spawn N copies of each worker role so N tasks can run
    # truly in parallel instead of being serialized on a single agent.
    # Configurable via WORKER_CONCURRENCY env var (default 3).
    #
    # v2.2.34: the QC gets a pool of its own (QC_CONCURRENCY, default 2).
    # The other orchestrators stay at 1 -- the CEO/Sales/CFO/COO chain
    # really is serial -- but QC reviews are INDEPENDENT per subtask:
    # three files can be reviewed three ways at once. With one QC, the
    # review stage of every job was the sum of all its review times.
    # The sizing policy lives in the kernel (agentkernel.pools) so it can
    # be unit-tested.
    from agentkernel import pools as _pools
    for role in roles:
        n = _pools.pool_size_for(role)
        # v2.2.4: per-role model chain + preferred model. The agent tries
        # preferred_model FIRST and only falls back through model_chain on
        # failure, so the chain's first entry must BE the preferred model
        # — otherwise the hardcoded "MiniMax-M3" wins and the user's
        # configured primary (MiniMax-M3.1-Flash) is never used.
        role_chain, role_thinking = _bot_chain_and_thinking(role, config_caps)
        # v2.2.124: the model a role TALKS to is still the company's own
        # list -- a bot's chain may name a model this company's key
        # does not cover. The chain's capability decides what a role may
        # DO; it does not change who it talks to.
        preferred = _default_model_for_role(role, config_caps)
        if role_chain:
            first = role_chain[0].get("model_id")
            if first:
                preferred = first
        for instance in range(n):
            inbox = s.bus.subscribe(role)
            cfg = AgentConfig(
                role=role,
                company_id=COMPANY_ID,
                system_prompt="",   # kernel builds it from company context
                inbox=inbox,
                preferred_model=preferred,
                # v2.0 Bot config: per-Bot model_chain + thinking override.
                # The kernel tries preferred_model first then falls back through
                # model_chain on transient failures. thinking_mode is applied
                # per-entry via each entry's `prefer` field; the top-level
                # thinking_mode_override is what the call site uses for the
                # primary model when no entry-specific prefer is set.
                model_chain=role_chain,
                thinking_mode_override=role_thinking,
                capabilities=({
                    # v2.2.130: the values are the PER-ROLE capabilities:
                    # what the company HAS (the derived capabilities --
                    # the config's plus the live bots' chains) INTERSECTED
                    # with what this ROLE may use. So an image model the
                    # operator put on a bot still reaches the Designer
                    # as an image_generate tool -- and reaches nobody
                    # else. The Sales agent asked for a verdict and
                    # rendered the cover instead; that cannot happen
                    # now, because Sales owns no media capability.
                    **_role_capabilities(role, caps),
                }),
            )
            agent = Agent(config=cfg, bus=s.bus, tasks=s.tasks, meter=s.meter, model_client=s.model_client)
            # v2.1.6: instance 0 keeps the bare role name ("Copywriter") so
            # the dashboard's per-role activity feed and the /api/agents
            # endpoint don't have to know about concurrency; additional
            # instances get suffixes.
            key = role if instance == 0 else f"{role}-{instance}"
            s.agents[key] = agent
            s.agent_tasks[key] = asyncio.create_task(agent.run(), name=f"agent-{key}")

    # v2.2.133: tell the REWIND module where this company's live agents
    # are, so a checkpoint can carry their conversation histories.
    #
    # Without this a checkpoint would hold the job's tasks and nothing
    # else: rewinding would put the plan back but leave every agent
    # with the conversation it had already had, and the model would
    # carry on from a state the operator cannot see.
    try:
        from agentkernel.rewind import register_agents
        register_agents(COMPANY_ID, s.agents)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger("company").exception(
            "could not register the agents for the rewind checkpoints")

    # v2.2.14: replay the wake-ups that the restart swallowed.
    #
    # This MUST run after the agents exist. The bus delivers a message
    # to the queues of its current subscribers; a message published
    # before the QC (or the CEO) subscribes is written to the log and
    # delivered to nobody. The replay used to run earlier in this
    # function, and it looked like it worked -- the log said "replayed
    # QC request for subtask ..." -- while the QC sat with an empty
    # inbox and the job stayed in qc_review forever.
    await _replay_pending_wakeups()


def _task_is_alive(s, task_id: str) -> bool:
    """Is this job still open? A DEAD job needs no work.

    v2.2.29: the boot replay used to re-dispatch EVERY running subtask
    and re-notify the QC about EVERY in_qc subtask -- including the ones
    belonging to tasks that were delivered, declined or retired long
    ago. The worker's inbox filled with abandoned work: the Designer
    had four stale assignments queued ahead of the live Tico logo
    revision, each costing a full model turn, so the live job was
    starved.

    So a dead task needs no work. Only a task that is still open gets
    its subtasks replayed.

    v2.2.310. The reader FAILS CLOSED: a job that cannot be read is
    not a job that needs work. The old nested copy failed OPEN -- an
    exception in the store meant "every job is alive", and every stale
    assignment of a dead job went back on a worker's inbox.
    """
    try:
        from agentkernel.task import TaskState as _TS_ALIVE
        _DEAD = {_TS_ALIVE.DELIVERED, _TS_ALIVE.DECLINED,
                 _TS_ALIVE.RETIRED, _TS_ALIVE.FAILED}
    except Exception:  # noqa: BLE001
        # The kernel itself cannot be read. Nothing can be judged dead,
        # and skipping every recovery would strand every job.
        return True
    try:
        t = s.tasks.get(task_id)
    except Exception:  # noqa: BLE001
        return False
    if t is None:
        return False
    return t.state not in _DEAD


def _live_pieces_of(s, task_id: str) -> list[Any]:
    """The pieces of a job that are still WORK IN FLIGHT.

    v2.2.310. ONE reader for "is this job doing anything?".

    A piece is work in flight while it is READY (planned, not yet
    dispatched), RUNNING (a worker has it), IN_QC (the QC is judging
    it) or BLOCKED (it waits on another piece). A piece that is PASSED,
    FAILED or SUPERSEDED is not: nothing is going to happen to it
    without somebody acting on it.
    """
    try:
        from agentkernel.task import SubtaskState as _SS
    except Exception:  # noqa: BLE001
        return []
    in_flight = {_SS.READY, _SS.RUNNING, _SS.IN_QC, _SS.BLOCKED}
    out: list[Any] = []
    try:
        for sub in s.tasks.all_subtasks(parent_id=str(task_id)):
            if getattr(sub, "state", None) in in_flight:
                out.append(sub)
    except Exception:  # noqa: BLE001
        return out
    return out


def _state_to_resume_into(t: Any, live: list[Any]) -> TaskState:
    """The state a resumed job comes back to.

    v2.2.310. THE PARK IS A PAUSE, NOT A RESTART.

    1. The state the park interrupted wins. The kernel records it when
       it parks the job (``Task.parked_from_state``), so the job comes
       back exactly where it stopped.
    2. With no recorded state, the job's OWN PIECES decide: a job with
       work in flight is IN PROGRESS.
    3. A job with no work in flight is SUBMITTED -- it never started,
       and the CEO is the one who starts it.
    """
    raw = str(getattr(t, "parked_from_state", "") or "")
    if raw:
        try:
            state = TaskState(raw)
        except ValueError:
            state = None
        if (state is not None and state != TaskState.PARKED
                and state not in TaskState.terminal()):
            return state
    if live:
        return TaskState.IN_PROGRESS
    return TaskState.SUBMITTED


def _pieces_of(s, task_id: str) -> list[Any]:
    """Every piece of a job, whatever state it is in.

    v2.2.310. The reader that answers "does this job HAVE a plan?".

    A job with pieces has a plan; a job with none has never been
    planned, and the CEO is the one who plans it.
    """
    try:
        return list(s.tasks.all_subtasks(parent_id=str(task_id)))
    except Exception:  # noqa: BLE001
        return []


async def _replay_live_work(s, only_task_id: str = "") -> int:
    """Re-notify the work that was in flight. Returns how many pieces.

    v2.2.310. ONE function for ONE job of work.

    Two kinds of work are in flight:

    * a piece IN QC -- the file is on disk and the QC has to rule on
      it. The QC's inbox is in memory, so a restart -- or a park that
      took the workers down -- lost the request, and the piece waited
      for a verdict that could never arrive.

    * a piece RUNNING -- the worker never finished it and nothing else
      will pick it up: the deliverable is not on disk, the piece is not
      READY (so the harness does not dispatch it), and the QC has no
      request.

    Before v2.2.310 this code lived inside the boot replay only, so
    the PARKED RESUME could not use it. Live proof -- the customer's
    LumiGreet job (44c4247c), 2026-11-21: the provider's window closed
    with twenty pieces running, the resume put the job back to
    "submitted" and woke the CEO instead of the workers, and every
    agent sat in "inbox timeout (qsize=0)" while the job held fifteen
    of its twenty-eight files.

    ``only_task_id`` narrows the replay to one job: a park-resume wakes
    the work of the job it resumed, not the whole company.
    """
    from agentkernel.task import SubtaskState as _SS
    count = 0
    # v2.2.14: re-notify QC about deliverables that were already handed
    # over when the process stopped.
    try:
        for sub in s.tasks.all_subtasks():
            if sub.state != _SS.IN_QC:
                continue
            # v2.2.29: a subtask of a dead task needs no work.
            if only_task_id and str(sub.parent_id) != str(only_task_id):
                continue
            if not _task_is_alive(s, sub.parent_id):
                continue
            path = getattr(sub, "deliverable_path", "") or ""
            if not path:
                continue
            spec = sub.spec if isinstance(sub.spec, dict) else {}
            body = {
                "text": f"Deliverable ready for review: {getattr(sub, 'title', '')}",
                "deliverable_path": path,
                "subtask_id": sub.id,
                "brief": spec.get("brief") or spec.get("assignment") or "",
                "replayed_qc_request": True,
            }
            if spec.get("requirements"):
                body["requirements"] = spec["requirements"]
            # v2.2.15: the QC has no read_file any more -- the kernel
            # hands it the text it has to judge.
            try:
                from agentkernel.tools import _resolve_workspace_file
                _p = _resolve_workspace_file(COMPANY_ID or "", path, sub.parent_id)
                if _p is not None and _p.exists():
                    body["deliverable_content"] = _p.read_text(
                        encoding="utf-8", errors="replace")[:16000]
            except Exception:  # noqa: BLE001
                pass
            await s.bus.publish(Message.new(
                from_role="harness",
                to_role="QC",
                kind=MessageKind.REQUEST,
                body=body,
                task_id=sub.parent_id,
                company_id=COMPANY_ID,
            ))
            log.info("replayed QC request for subtask %s (task %s)",
                     sub.id[:8], sub.parent_id[:8])
            count += 1
    except Exception as _e:  # noqa: BLE001
        log.warning("could not replay QC requests: %s", _e)
    # v2.2.17: re-dispatch subtasks that were RUNNING when the process
    # stopped.
    try:
        for sub in s.tasks.all_subtasks():
            if sub.state != _SS.RUNNING:
                continue
            if only_task_id and str(sub.parent_id) != str(only_task_id):
                continue
            # v2.2.29: a subtask of a dead task needs no work.
            if not _task_is_alive(s, sub.parent_id):
                continue
            spec = sub.spec if isinstance(sub.spec, dict) else {}
            body = {
                "subtask_id": sub.id,
                "task_id": sub.parent_id,
                "title": sub.title,
                "spec": spec,
                "replayed_dispatch": True,
            }
            # v2.2.29: hand the worker the draft it is revising, so it
            # never has to call read_file (and never loops on it).
            rev_of = str(spec.get("revision_of") or "")
            if rev_of:
                try:
                    from agentkernel.tools import _resolve_workspace_file
                    old = s.tasks.get_subtask(rev_of)
                    old_path = str(getattr(old, "deliverable_path", "") or "")
                    if old_path:
                        _p = _resolve_workspace_file(COMPANY_ID or "",
                                                     old_path, sub.parent_id)
                        if _p is not None and _p.exists():
                            body["previous_draft"] = _p.read_text(
                                encoding="utf-8", errors="replace")[:24000]
                            body["previous_draft_path"] = old_path
                            body["qc_feedback"] = str(
                                getattr(old, "last_notes", "") or "")[:4000]
                except Exception:  # noqa: BLE001
                    pass
            await s.bus.publish(Message.new(
                from_role="harness",
                to_role=sub.assigned_to,
                kind=MessageKind.REQUEST,
                body=body,
                task_id=sub.parent_id,
                company_id=COMPANY_ID,
            ))
            log.info("re-dispatched running subtask %s to %s",
                     sub.id[:8], sub.assigned_to)
            count += 1
    except Exception as _e:  # noqa: BLE001
        log.warning("could not re-dispatch running subtasks: %s", _e)
    return count


async def _heal_a_job_with_work_in_flight(s) -> int:
    """Put a job that has work in flight back where work in flight belongs.

    v2.2.310. A JOB WITH WORK IN FLIGHT IS NOT A JOB THAT NEVER STARTED.

    "submitted" is the state of a job whose brief has not been planned
    yet: the delivery gate skips it for ever ("the plan has not been
    submitted, so nothing in the job folder is a deliverable yet"), and
    the CEO is the one who starts it.

    A job that HAS pieces in flight is not that job. The state is the
    label; the pieces are the truth. So the job is put back where work
    in flight belongs -- IN PROGRESS -- and its pieces are replayed by
    ``_replay_live_work``. It is NOT woken as a new job.

    Live proof -- the customer's LumiGreet job (44c4247c), 2026-11-21:
    a park-resume on the old code left the job "submitted" with
    twenty-two pieces running and eleven files still owed. Every boot
    woke the CEO to plan a job that was already fifteen files deep --
    and the CEO could not do it, because the plan was locked. So the
    job was re-planned by accident, the old pieces were superseded, and
    the work was done twice.

    Returns the number of jobs healed.
    """
    healed = 0
    for t in s.tasks.all():
        if getattr(t, "state", None) is None:
            continue
        if t.state.value != "submitted":
            continue
        live = _live_pieces_of(s, t.id)
        if not live:
            continue
        t.transition(TaskState.IN_PROGRESS, by="kernel", force=True,
                     note="the job has work in flight: it is in progress, "
                          "not waiting to start")
        s.tasks.save(t)
        log.warning(
            "boot recovery: task %s was 'submitted' with %d piece(s) in "
            "flight -- it is IN PROGRESS and its pieces are replayed",
            str(t.id)[:8], len(live))
        healed += 1
    return healed


async def _replay_pending_wakeups() -> None:
    """Re-publish the wake-ups a restart swallowed.

    Two cases:

    * a task still in ``submitted`` -- the CEO never started it, so it
      gets the OWNER->CEO wake-up again and runs the normal Sales+CFO
      fan-out / COO plan / worker pipeline.

    * a subtask in ``IN_QC`` -- "the file is on disk and QC has the
      request". The QC's inbox is in memory, so a restart lost the
      request and the subtask waited for a verdict that could never
      arrive. The job then sat in ``qc_review`` forever while the
      auto-deliver watchdog correctly refused to ship it ("has a
      subtask QC has not ruled on yet; skipping").
    """
    s = _state()
    # v2.2.310. A job that has work in flight is put back where work in
    # flight belongs BEFORE anything is woken, so the wake-up below
    # cannot start a second plan for a job that is already deep in its
    # work.
    await _heal_a_job_with_work_in_flight(s)
    # v2.1.9: re-publish OWNER->CEO wake-up events for any submitted
    # tasks that survived the restart.
    for t in s.tasks.all():
        if t.state.value != "submitted":
            continue
        spec = t.spec if isinstance(t.spec, dict) else {"text": str(t.spec or "")}
        wake = Message.new(
            from_role="OWNER",
            to_role="CEO",
            kind=MessageKind.REQUEST,
            body={
                "title": t.title,
                "spec": spec,
                "task_id": t.id,
                "title_short": t.title,
                "deadline_at": t.deadline_at,
                "replayed_wakeup": True,
            },
            task_id=t.id,
            company_id=COMPANY_ID,
        )
        await s.bus.publish(wake)
        log.info("replayed wake-up for submitted task %s", t.id)
    # v2.2.310. THE WORK THAT WAS IN FLIGHT IS RE-NOTIFIED BY THE ONE
    # FUNCTION THAT KNOWS HOW TO DO IT.
    #
    # Before v2.2.310 this code lived here and nowhere else, so the
    # PARKED RESUME could not use it: a job parked with twenty pieces
    # running came back with none of them re-dispatched, and the job
    # sat with its workers idle for ever. A boot and a resume are the
    # same event -- the work that was in flight has to be picked up
    # again -- so they use the same code.
    await _replay_live_work(s)
    # v2.2.18: re-delegate a task the COO never planned.
    #
    # The COO's delegation is a message on the bus. If the COO's model
    # call died (240 s timeout, a retry that gave up) the event was
    # gone and nobody asked again: the task sat in "coo_assigned" with
    # zero subtasks forever. Live symptom: task cb1b3337 sat there for
    # more than ten minutes. The COO gets the brief again so it can
    # plan.
    try:
        from agentkernel.task import TaskState as _TS3
        for t in s.tasks.all():
            if t.state != _TS3.COO_ASSIGNED:
                continue
            if s.tasks.all_subtasks(parent_id=t.id):
                # The COO already planned. Not orphaned.
                continue
            spec = t.spec if isinstance(t.spec, dict) else {"text": str(t.spec or "")}
            body = s.bus._build_coo_delegation_body(
                task_id=t.id,
                barrier_id="",
                reason="boot recovery (no plan after the restart)",
                received=[],
                reply_summary=[],
            )
            body["stall_recovery"] = True
            await s.bus.publish(Message.new(
                from_role="harness",
                to_role="COO",
                kind=MessageKind.REQUEST,
                body=body,
                task_id=t.id,
                company_id=COMPANY_ID,
            ))
            log.info("re-delegated unplanned task %s to the COO", t.id[:8])
    except Exception as _e:  # noqa: BLE001
        log.warning("could not re-delegate unplanned tasks to the COO: %s", _e)

    # v2.2.94: roll back the jobs a FAILED revision left stranded.
    #
    # A job whose revision failed used to hang for ever: the customer
    # could not ask for another change (the API refuses while a job is
    # running), the job was not delivered, and the files the customer
    # had received sat overwritten by the failed attempt.
    #
    # The rollback now happens where the verdict is recorded. This is
    # the safety net for the jobs that were stranded before that rule
    # existed -- and it is what repairs the live Tico Coffee job
    # (fd52ea79) on the next boot.
    try:
        from agentkernel.changes import recover_stranded_jobs
        rolled = recover_stranded_jobs(COMPANY_ID or "", s.tasks)
        for rec in rolled:
            log.info("rolled back the stranded job %s: the change request "
                     "%s did not go through, so the delivered version %d "
                     "stands again (%d files restored)",
                     rec["task_id"][:8], rec["change_request_id"][:8],
                     rec["version"], len(rec.get("restored") or []))
    except Exception as _e:  # noqa: BLE001
        log.warning("could not roll back stranded jobs: %s", _e)

    # v2.2.100: reconcile the VERSION STATE of every job with change
    # requests.
    #
    # The version number is what the customer is told ("This is version
    # 2 of the deliverable"), so it has to count the versions they
    # RECEIVED. Two failed revisions used to leave two snapshot folders
    # behind, and the number was derived from those folders -- so a job
    # that had delivered one version called its next change version 5.
    #
    # This is also what closes the requests that never reached the
    # worker: the live Tico job had one, left "open" since the
    # %-format crash, with no subtask behind it.
    try:
        from agentkernel.changes import reconcile_company
        for rec in reconcile_company(COMPANY_ID or ""):
            log.info("reconciled the version state of %s: %d delivered "
                     "version(s), %d snapshot(s) of failed attempts removed, "
                     "%d request(s) that never reached the worker closed",
                     str(rec.get("task_id") or "")[:8], rec.get("delivered"),
                     len(rec.get("removed_snapshots") or []),
                     len(rec.get("closed_requests") or []))
    except Exception as _e:  # noqa: BLE001
        log.warning("could not reconcile the version state: %s", _e)


async def _stop_agents() -> None:
    s = _state()
    for agent in s.agents.values():
        agent.stop()
    for t in s.agent_tasks.values():
        t.cancel()
    for t in s.agent_tasks.values():
        try:
            await t
        except asyncio.CancelledError:
            pass


# ---- app ----

class JobIn(BaseModel):
    title: str
    spec: dict[str, Any]
    submitted_by: str = "OWNER"
    # v3.1: optional per-job deadline in seconds from now. If not
    # given, defaults to 1800 (30min) which is the kernel's default
    # for marketing jobs. Predefined ranges in the dashboard:
    # 5min/30min/2hr/8hr/24hr/3d. The kernel auto-declines the job
    # if the deadline passes before delivery.
    deadline_seconds: int | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    _load_providers_into_env()
    config = _load_company_config()
    global state
    state = CompanyState()
    state.config = config
    await _start_agents()
    log.info("company %s booted: %s with %d agents", COMPANY_ID, config["name"], len(state.agents))
    # also subscribe to the DASHBOARD inbox so we can stream events to the SPA
    state.dashboard_inbox = state.bus.subscribe("DASHBOARD")
    state.dashboard_pump_task = asyncio.create_task(_dashboard_pump())
    # v2.1.9: submitted-task wake-up watchdog. If a task sits in
    # 'submitted' for more than 90s with no events, re-publish the
    # OWNER->CEO wake-up so the CEO can re-engage. This catches the
    # case where the CEO processed the original wake-up but failed
    # to advance (e.g. Sales+CFO barrier stalled and the kernel
    # auto-delegated to a COO that crashed).
    state.submitted_wakeup_task = asyncio.create_task(_submitted_wakeup_loop())
    # v2.2.145: the parked-job watchdog. A job parked on the provider's
    # plan limit waits here, and this loop is what wakes it when the
    # provider answers again -- and what ends it when the limit
    # outlasts the job's deadline. Without it a parked job would sit
    # for ever, which is the exact defect v2.2.144 fixed for the
    # permanent case.
    state.parked_resume_task = asyncio.create_task(_parked_resume_loop())
    yield
    await _stop_agents()
    if state.dashboard_pump_task:
        state.dashboard_pump_task.cancel()
    if getattr(state, "submitted_wakeup_task", None):
        state.submitted_wakeup_task.cancel()
    if getattr(state, "parked_resume_task", None):
        state.parked_resume_task.cancel()


async def _parked_resume_loop() -> None:
    """v2.2.145: resume the jobs that are PARKED on a provider limit.

    A job is parked when the model's provider answered with a PERIODIC
    refusal -- HTTP 402, "The Token Plan usage limit has been reached"
    -- because the owner's rule is that such a limit resets on its own
    and the job must be able to carry on when it does.

    This loop is the other half of that promise:

    * while the provider is still blocked, the job stays parked and NO
      request goes on the wire. The provider's own cooldown decides how
      often a probe is allowed, not this loop's clock.
    * when the provider is no longer blocked, the job goes back to
      'submitted' and the CEO is woken with the brief, so the work
      continues from the job folder where it stopped.
    * if the job's DEADLINE passes while it is parked, the job ends
      with the reason. A parked job is not a job that lives for ever.

    The provider's block lives in the kernel's process-wide registry
    (``DEAD_PROVIDERS``), and the company runs its agents in this same
    process -- so this loop reads the very registry the agents wrote.
    """
    s = _state()
    import time as _t
    while True:
        try:
            await asyncio.sleep(60)
            await _resume_parked_jobs(s, _t.time())
        except asyncio.CancelledError:
            return
        except Exception:  # noqa: BLE001
            log.exception("parked-resume: the loop hit an error")


async def _resume_parked_jobs(s, now: float) -> None:
    """Move the parked jobs on: resume them, or end them.

    Split out of the loop so it can be exercised directly -- a
    watchdog that can only be tested by waiting a minute is a watchdog
    nobody tests.
    """
    try:
        tasks = list(s.tasks.all())
    except Exception:  # noqa: BLE001
        return
    for t in tasks:
        try:
            if getattr(t, "state", None) is None:
                continue
            if t.state.value != "parked":
                # v2.2.288. A STALE PARK MARKER IS NOT A MARKER.
                #
                # A job that has MOVED ON can still carry the marker the
                # park left on it, and then the record contradicts
                # itself: the task is in qc_review and it also says it is
                # parked on a provider. The dashboard reads the marker,
                # the customer reads the state, and the two disagree.
                #
                # Live proof -- the customer's LumiGreet job (8d350c8a):
                # its record carried state=qc_review together with
                # parked_provider='minimax' and a parked_at. The job was
                # not parked; it was waiting for a verdict. Nothing ever
                # cleared the marker, because this loop only ever looked
                # at jobs whose state IS parked.
                #
                # So: a job that is not parked and still carries the
                # marker has the marker taken off it. A marker is a
                # FACT about a job that is parked, and it is only true
                # while the job is.
                if (str(getattr(t, "parked_provider", "") or "")
                        or str(getattr(t, "parked_reason", "") or "")
                        or float(getattr(t, "parked_at", 0.0) or 0.0)):
                    t.parked_provider = ""
                    t.parked_reason = ""
                    t.parked_at = 0.0
                    s.tasks.save(t)
                    log.warning(
                        "parked-resume: task %s is %s and carried a stale "
                        "park marker -- the marker is off",
                        str(t.id)[:8], str(t.state.value))
                continue
            provider = str(getattr(t, "parked_provider", "") or "")
            deadline = float(getattr(t, "deadline_at", 0.0) or 0.0)
            # v2.2.145. A parked job is BOUNDED. The limit outlasting
            # the work ends the job, with the reason -- a customer must
            # never be left with a job that never ends.
            if deadline and deadline < now:
                reason = (f"the {provider or 'provider'} account stayed out "
                          f"of quota until the job's deadline passed")
                t.transition(TaskState.FAILED, by="kernel", note=reason)
                t.add_note("kernel", reason)
                t.parked_provider = ""
                t.parked_reason = ""
                t.parked_at = 0.0
                s.tasks.save(t)
                log.warning("parked-resume: task %s ended -- %s",
                            str(t.id)[:8], reason)
                continue
            # Still blocked? Then the provider has NOT answered, and a
            # timer is not evidence. The job waits, and no request goes
            # on the wire.
            if provider and DEAD_PROVIDERS.blocked(provider) is not None:
                continue
            # The provider is available again (or the job was parked
            # without a provider marker). Resume it.
            #
            # v2.2.310. THE JOB RESUMES WHERE IT STOPPED.
            #
            # The park is a PAUSE. The job comes back to the state the
            # park interrupted, and the work that was in flight is
            # re-notified -- the same re-notify a boot does.
            #
            # Before v2.2.310 the resume put the job back to
            # "submitted" and woke the CEO with the brief. "submitted"
            # is the state of a job that has NEVER STARTED: the
            # delivery gate skips it for ever ("the plan has not been
            # submitted, so nothing in the job folder is a deliverable
            # yet"), while the pieces that were running were never
            # re-dispatched. The job could neither ship nor finish.
            #
            # Live proof -- the customer's LumiGreet job (44c4247c),
            # 2026-11-21: fifteen of twenty-eight files on disk, twenty
            # pieces running, every agent in "inbox timeout (qsize=0)",
            # and the job's own delivery gate skipping it every fifteen
            # seconds for the rest of its life.
            live = _live_pieces_of(s, t.id)
            restore = _state_to_resume_into(t, live)
            t.transition(restore, by="kernel", force=True,
                         note="the provider's limit reset; the job resumes")
            t.parked_provider = ""
            t.parked_reason = ""
            t.parked_at = 0.0
            t.parked_from_state = ""
            s.tasks.save(t)
            if live:
                # The work that was in flight is re-notified: the
                # workers get their assignments back and the QC gets
                # its requests back. The CEO is NOT woken: the job has
                # a plan, and waking the CEO starts a SECOND plan for a
                # job that is already deep in its work.
                replayed = await _replay_live_work(s, only_task_id=t.id)
                log.warning(
                    "parked-resume: task %s resumed as %s -- the provider "
                    "answered again and %d piece(s) are back in flight",
                    str(t.id)[:8], str(restore.value), replayed)
                continue
            if _pieces_of(s, t.id):
                # The job HAS a plan. Its pieces are done, or waiting on
                # somebody else. The CEO starts jobs that have NO plan,
                # so it is not woken here: the delivery gate and the QC
                # take it from here.
                log.warning(
                    "parked-resume: task %s resumed as %s -- the provider "
                    "answered again; the job has a plan",
                    str(t.id)[:8], str(restore.value))
                continue
            # No plan at all: the job never started, and the CEO is the
            # one who starts it. (v2.2.145)
            spec = t.spec if isinstance(t.spec, dict) else {"text": str(t.spec or "")}
            wake = Message.new(
                from_role="OWNER",
                to_role="CEO",
                kind=MessageKind.REQUEST,
                body={
                    "title": t.title,
                    "spec": spec,
                    "task_id": t.id,
                    "title_short": t.title,
                    "deadline_at": t.deadline_at,
                    "resumed_from_park": True,
                },
                task_id=t.id,
                company_id=COMPANY_ID,
            )
            await s.bus.publish(wake)
            log.warning("parked-resume: task %s resumed -- the provider "
                        "answered again", str(t.id)[:8])
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("parked-resume: could not settle task %s",
                          str(getattr(t, "id", ""))[:8])


async def _submitted_wakeup_loop() -> None:
    """v2.1.9: every 90s, re-publish OWNER->CEO wake-up events for
    any tasks that have sat in 'submitted' state for more than 90s.
    The CEO loop awaits events; without this nudge a stalled task
    (e.g. after a Sales+CFO barrier timeout that the kernel couldn't
    recover from) sits idle forever. The CEO reads the brief from
    the body and restarts the Sales+CFO fan-out. Stop on cancel.

    v2.2.11: a task only stays in 'submitted' if it never started.
    Now that the kernel drives the lifecycle, a job that is actually
    running has moved on to quoting / coo_assigned / in_progress /
    qc_review, so this loop skips it automatically.

    The extra guards below cover the case where the phase transition
    could not happen (a store that is not attached, a transition that
    was refused because the task was already terminal). A task with an
    open barrier, an active plan, or a recorded advisor reply is IN
    FLIGHT — the CEO already asked and is waiting. Re-nudging it woke
    the CEO mid-job, and the CEO asked Sales and CFO a second time;
    the kernel refused the duplicate and the live log filled with
    "you already sent to Sales in this turn" while the job never
    advanced.
    """
    s = _state()
    import time as _t
    last_wake: dict[str, float] = {}
    while True:
        try:
            await asyncio.sleep(90)
            now = _t.time()
            for t in s.tasks.all():
                if t.state.value != "submitted":
                    last_wake.pop(t.id, None)
                    continue
                # only re-wake if no recent wake-up (avoid infinite ping-pong)
                if now - last_wake.get(t.id, 0) < 180:
                    continue
                # also skip if the CEO is already on this task
                ceo = s.agents.get("CEO")
                if ceo and getattr(ceo, "current_task_id", None) == t.id:
                    continue
                # v2.2.11: skip anything that is already in flight.
                if _task_is_in_flight(s, t.id):
                    continue
                spec = t.spec if isinstance(t.spec, dict) else {"text": str(t.spec or "")}
                wake = Message.new(
                    from_role="OWNER",
                    to_role="CEO",
                    kind=MessageKind.REQUEST,
                    body={
                        "title": t.title,
                        "spec": spec,
                        "task_id": t.id,
                        "title_short": t.title,
                        "deadline_at": t.deadline_at,
                        "replayed_wakeup": True,
                    },
                    task_id=t.id,
                    company_id=COMPANY_ID,
                )
                await s.bus.publish(wake)
                last_wake[t.id] = now
                log.warning("submitted-wakeup: nudged CEO for task %s (stuck in submitted)", t.id[:8])
        except asyncio.CancelledError:
            return


def _task_is_in_flight(s, task_id: str) -> bool:
    """v2.2.11: True when the task is already running and must not be
    re-nudged.

    The signal lives in the bus (it owns the barrier, planning and
    advisor-reply state); this wrapper only adds the "no bus yet"
    guard so the watchdog can never crash.
    """
    bus = getattr(s, "bus", None)
    if bus is None:
        return False
    try:
        return bool(bus.is_task_in_flight(task_id))
    except Exception:  # noqa: BLE001
        return False


async def _dashboard_pump() -> None:
    """Pump events from the DASHBOARD inbox out to all connected
    WebSocket clients (the React UI)."""
    s = _state()
    while True:
        try:
            msg = await s.dashboard_inbox.get()
        except asyncio.CancelledError:
            return
        payload = json.dumps({
            "id": msg.id,
            "timestamp": msg.timestamp,
            "from_role": msg.from_role,
            "to_role": msg.to_role,
            "kind": msg.kind.value,
            "body": msg.body,
            "task_id": msg.task_id,
        })
        # capture pings for /api/pings
        if msg.kind == MessageKind.PING_USER:
            s.pings.append({
                "timestamp": msg.timestamp,
                "from_role": msg.from_role,
                "reason": msg.body.get("reason", ""),
                "suggested_action": msg.body.get("suggested_action", ""),
            })
            s.pings[:] = s.pings[-200:]
        dead: list[WebSocket] = []
        for ws in s.dashboard_clients:
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            s.dashboard_clients.discard(ws)


app = FastAPI(title=f"Agent Corp Company {COMPANY_ID}", lifespan=lifespan)


@app.get("/api/health")
def health():
    return {"status": "ok", "company_id": COMPANY_ID, "name": _state().config.get("name")}


@app.get("/api/config")
def config():
    s = _state()
    return s.config


@app.get("/api/meter")
def meter():
    s = _state()
    return s.meter.snapshot()


@app.get("/api/agents")
def agents_state():
    s = _state()
    return {
        role: {
            "role": agent.config.role,
            "last_action": agent.last_action,
            "last_active_at": agent.last_active_at,
            "current_task_id": agent.current_task_id,
        }
        for role, agent in s.agents.items()
    }


@app.get("/api/pings")
def pings():
    return {"pings": _state().pings}


@app.post("/api/jobs")
async def submit_job(body: JobIn):
    s = _state()
    from agentkernel.task import Task, TaskState
    # v2.1.5: dedupe re-submissions of the same title within the last
    # 5 minutes. The v2 dispatch layer and the company subprocess both
    # have a submit endpoint, and re-dispatching the same thread creates
    # a second copy the orchestrator then has to process in serial. If
    # there's already a non-terminal task with this title that was
    # created in the last 5 minutes, return that task_id instead of
    # creating a duplicate.
    from time import time as _now
    existing = None
    for t in s.tasks.all():
        if (t.title == body.title
                and t.state.value not in ("delivered", "failed", "declined", "retired")
                and (created := getattr(t, "created_at", 0)) and (_now() - created) < 300):
            existing = t
            break
    if existing is not None:
        return {"task_id": existing.id, "state": existing.state.value,
                "deadline_at": existing.deadline_at, "deduped": True}
    task = Task.new(title=body.title, spec=body.spec, created_by=body.submitted_by)
    # v3.1: deadline. 0 means no deadline.
    #
    # v2.2.16: the default was 1800s (30min). A real job runs CEO ->
    # Sales + CFO -> COO -> worker -> QC -> CEO, and with several jobs
    # queued each model call is 40-110s, so 30 minutes was routinely
    # not enough. The live run had a QC-passed landing page declined by
    # the deadline watchdog three minutes after the CEO shipped it.
    # Four hours is generous but still a real deadline.
    deadline_s = body.deadline_seconds if body.deadline_seconds is not None else 14400
    if deadline_s > 0:
        import time as _time
        task.deadline_at = _time.time() + deadline_s
    s.tasks.save(task)
    # message the CEO
    msg = Message.new(
        from_role="OWNER",
        to_role="CEO",
        kind=MessageKind.REQUEST,
        body={"title": task.title, "spec": task.spec, "task_id": task.id,
              "title_short": task.title, "deadline_at": task.deadline_at},
        task_id=task.id,
        company_id=COMPANY_ID,
    )
    await s.bus.publish(msg)
    return {"task_id": task.id, "state": task.state.value, "deadline_at": task.deadline_at}


@app.post("/api/jobs/{task_id}/retire")
async def retire_job(task_id: str):
    s = _state()
    ok = s.tasks.retire(task_id)
    if not ok:
        raise HTTPException(404, "task not found")
    return {"retired": task_id}


# v2.2.180. A JOB THAT CANNOT PROGRESS RESUMES IN PLACE.
#
# The operator's way of saying "finish this job" WITHOUT throwing away the
# work that is already done. The job is not re-run from the top: the pieces
# that passed keep their files, the pieces the reviewer rejected get
# replacements that carry the reviewer's notes, and the crew does the work
# that is left.
#
# Why it exists: the only recovery a stuck job had was a REWIND (the state
# of every piece goes back) or a NEW job (every file is written again).
# Both throw away files that are already on disk, and both cost a full run
# of model time to fix one file. The Neuragreet web-app job (13f6a6c9) was
# rewound twice on the deployed build for exactly this reason.
@app.post("/api/tasks/{task_id}/resume")
async def resume_task(task_id: str):
    """Plan the replacement this job's failed pieces owe, and carry on."""
    s = _state()
    from agentkernel.task import TaskState
    t = s.tasks.get(task_id)
    if t is None:
        raise HTTPException(404, "task not found")
    if str(t.state.value) in ("delivered", "declined", "retired"):
        raise HTTPException(409, "this job is finished; there is nothing to resume")
    if str(t.state.value) == "failed":
        # A job the watchdog gave up on can be resumed: it goes back to
        # review, where the failed pieces are owed a replacement.
        t.state = TaskState("qc_review")
        s.tasks.save(t)
    try:
        resumed = await s.bus._resume_the_job_in_place(task_id, s.tasks)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"the resume failed: {e}")
    if not resumed:
        raise HTTPException(
            409,
            "the kernel could not plan a replacement for this job: it has "
            "no failed piece to replace, or the plan was refused")
    return {"resumed": task_id, "state": str(t.state.value)}


# ---- v2.2.78: the CHANGES area ----
#
# A customer who has received a landing page and then says "the image
# is not centred" must not have to open a new job. The job is the unit
# of work; the change is a request against it.
#
# The decision of WHAT happens is in the kernel (``agentkernel.changes``),
# not here: this endpoint reports what the kernel decided. The dashboard
# is a view of the same thing, not a second implementation of it.
class ChangeRequestIn(BaseModel):
    text: str
    kind: str = "change"          # "change" -> a new version; "question" -> the CEO answers
    requested_by: str = "OWNER"
    target: str = ""              # the file the customer named, if any


@app.get("/api/tasks/{task_id}/changes")
def list_changes(task_id: str):
    """The requests the customer has made against this job."""
    from agentkernel.changes import list_versions, store_for

    s = _state()
    company_id = s.config.get("id") or os.environ.get("COMPANY_ID", "unknown")
    store = store_for(company_id)
    return {
        "task_id": task_id,
        "changes": [c.to_dict() for c in store.all(task_id)],
        "versions": list_versions(company_id, task_id),
    }


@app.post("/api/tasks/{task_id}/changes")
async def create_change(task_id: str, body: ChangeRequestIn):
    """Ask for a change (or ask a question) about a finished job."""
    from agentkernel.changes import open_change_request, store_for

    s = _state()
    company_id = s.config.get("id") or os.environ.get("COMPANY_ID", "unknown")
    result = await open_change_request(
        company_id=company_id,
        task_id=task_id,
        text=body.text,
        kind=body.kind,
        requested_by=body.requested_by,
        target=body.target,
        tasks=s.tasks,
        bus=s.bus,
        store=store_for(company_id),
    )
    if result.get("error"):
        # A refusal is a refusal: it says what went wrong and it does
        # not claim that anything was sent.
        raise HTTPException(409, str(result["error"]))
    return result


# v3.1: extend / override the deadline on a running job. The
# dashboard uses this when a job needs more time. The kernel will
# auto-decline a job if its deadline passes; this lets the user push
# the deadline out.
class DeadlineOverrideIn(BaseModel):
    add_seconds: int | None = None  # relative: add N seconds from now
    set_at: float | None = None     # absolute: set deadline_at to this unix time


@app.post("/api/jobs/{task_id}/deadline")
async def override_deadline(task_id: str, body: DeadlineOverrideIn):
    import time as _time
    s = _state()
    t = s.tasks.get(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    if body.add_seconds is not None:
        t.deadline_at = _time.time() + int(body.add_seconds)
    elif body.set_at is not None:
        t.deadline_at = float(body.set_at)
    else:
        raise HTTPException(400, "either add_seconds or set_at required")
    t.history.append({
        "at": _time.time(), "from": t.state.value, "to": t.state.value,
        "by": "deadline-override", "note": f"deadline_at set to {t.deadline_at:.0f}",
    })
    s.tasks.save(t)
    return {"task_id": t.id, "deadline_at": t.deadline_at}


@app.get("/api/jobs/{task_id}/deadline")
async def get_deadline(task_id: str):
    s = _state()
    t = s.tasks.get(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    import time as _time
    now = _time.time()
    return {
        "task_id": t.id,
        "deadline_at": t.deadline_at,
        "remaining_s": int(t.deadline_at - now) if t.deadline_at else None,
        "state": t.state.value,
    }


@app.get("/api/tasks")
def list_tasks():
    s = _state()
    return {
        "tasks": [
            {
                "id": t.id,
                "title": t.title,
                "state": t.state.value,
                "assigned_to": t.assigned_to,
                "cost_virtual": t.cost_virtual,
                "cost_real": t.cost_real,
                "revisions": t.revisions,
                "created_at": t.created_at,
                "updated_at": t.updated_at,
                "deadline_at": t.deadline_at,
            }
            for t in s.tasks.all()
        ]
    }


@app.post("/api/tasks/{task_id}/state")
def set_task_state(task_id: str, body: dict):
    """Update a task's state directly. Used by the batch auto-deliver
    watchdog when the model produced all deliverable files but
    didn't call update_task(delivered)."""
    s = _state()
    from agentkernel.task import TaskState
    new_state_str = body.get("state")
    note = body.get("note", "")
    if not new_state_str:
        raise HTTPException(400, "missing state")
    try:
        new_state = TaskState(new_state_str)
    except ValueError:
        raise HTTPException(400, f"invalid state: {new_state_str}")
    t = s.tasks.get(task_id)
    if t is None:
        raise HTTPException(404, f"task {task_id} not found")
    old = t.state
    # v2.2.114. A RELEASE is a SHIP, so it goes through the kernel's ONE
    # ship path: the package is rebuilt from the files as they are NOW,
    # and the change request that asked for this version is closed.
    #
    # Live proof: the Tico Coffee job (fd52ea79). The grounded change
    # was made, the QC passed it, and the customer approved it through
    # the dashboard -- and the archive the customer downloaded still held
    # the version BEFORE their change, because this endpoint set the
    # state and stopped. The request stayed "working" for ever, so the
    # customer could not ask for anything else and the next change
    # would be told it produced a version that does not exist.
    try:
        from types import SimpleNamespace
        from agentkernel.tools import ship_task
        result = ship_task(
            SimpleNamespace(
                company_id=s.config.get("id")
                or os.environ.get("COMPANY_ID", "unknown"),
                tasks=s.tasks,
            ),
            task_id, new_state, note=note, by="kernel")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"could not ship the job: {e}")
    if result.get("error"):
        raise HTTPException(404, result["error"])
    return {"task_id": task_id, "from": old.value, "to": new_state.value,
            "by": "kernel"}


@app.get("/api/deliverables")
def list_deliverables(path: str = ""):
    """List files in this company's workspace.

    The agents write their final outputs to
    `$AGENT_CORP_DATA/companies/{company_id}/workspace/`. This endpoint
    walks that tree and returns a JSON listing of every file with
    metadata: relative path, size, last modified. The dashboard
    uses this to render files-per-task under the Jobs tab.

    Optional `?path=<subdir>` query param scopes the listing to a
    subdirectory (e.g. ?path=deliverables/).

    Also returns `by_task: {task_id: {title, files: [...]}}` so the
    dashboard can group files under their parent job without a
    second round-trip.
    """
    from datetime import datetime
    s = _state()
    company_id = s.config.get("id") or os.environ.get("COMPANY_ID", "unknown")
    workspace = DATA_ROOT / "companies" / company_id / "workspace"
    target = workspace / path if path else workspace
    target = target.resolve()
    # Reject path traversal — only allow paths under workspace.
    if not str(target).startswith(str(workspace.resolve())):
        raise HTTPException(400, "path escapes workspace")
    if not target.exists():
        return {"files": [], "path": path, "workspace": str(workspace), "by_task": {}}
    if target.is_file():
        # Single-file request via ?path=foo.md
        stat = target.stat()
        return {
            "files": [{
                "path": path,
                "size": stat.st_size,
                "mtime": stat.st_mtime,
                "mtime_iso": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            }],
            "path": path,
            "workspace": str(workspace),
            "by_task": {},
        }

    def _file_info(p: Path) -> dict:
        stat = p.stat()
        return {
            "path": p.relative_to(workspace).as_posix(),
            "size": stat.st_size,
            "mtime": stat.st_mtime,
            "mtime_iso": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        }

    # Build a path -> task_id map from subtasks. Each subtask that
    # produced a deliverable records the workspace-relative path;
    # we bucket files by their subtask's parent task so the
    # dashboard can show "files for THIS job" under the job row.
    path_to_task: dict[str, str] = {}
    task_titles: dict[str, str] = {}
    for t in s.tasks.all():
        task_titles[t.id] = t.title
    for sub in s.tasks.all_subtasks():
        if sub.deliverable_path and sub.parent_id:
            # Subtask paths are usually relative to workspace already
            # (e.g. "deliverables/foo.md"). Normalize.
            p = sub.deliverable_path.lstrip("/")
            path_to_task[p] = sub.parent_id

    files = []
    by_task: dict[str, dict] = {}
    for p in sorted(target.rglob("*")):
        if not p.is_file():
            continue
        try:
            rel = p.relative_to(workspace).as_posix()
        except ValueError:
            continue
        info = _file_info(p)
        files.append(info)
        task_id = path_to_task.get(rel)
        if task_id:
            bucket = by_task.setdefault(task_id, {"title": task_titles.get(task_id, ""), "files": []})
            bucket["files"].append(info)

    return {
        "files": files,
        "path": path,
        "workspace": str(workspace),
        "count": len(files),
        "by_task": by_task,
    }


@app.get("/api/deliverables/raw")
def read_deliverable_raw(path: str):
    """Return the raw bytes of a workspace file. The control plane
    proxy uses this to stream the file back to the dashboard for
    download. The `path` param must be a relative path under the
    company's workspace (no traversal)."""
    s = _state()
    company_id = s.config.get("id") or os.environ.get("COMPANY_ID", "unknown")
    workspace = DATA_ROOT / "companies" / company_id / "workspace"
    target = (workspace / path).resolve()
    if not str(target).startswith(str(workspace.resolve())):
        raise HTTPException(400, "path escapes workspace")
    if not target.exists() or not target.is_file():
        raise HTTPException(404, f"file not found: {path}")
    from fastapi.responses import FileResponse
    return FileResponse(
        path=str(target),
        filename=Path(path).name,
        media_type="application/octet-stream",
    )


@app.websocket("/api/stream")
async def websocket_stream(ws: WebSocket):
    s = _state()
    await ws.accept()
    s.dashboard_clients.add(ws)
    try:
        # also forward user-to-CEO messages from the client
        while True:
            data = await ws.receive_text()
            try:
                obj = json.loads(data)
            except Exception:
                continue
            if obj.get("kind") == "user_message":
                # route to the CEO
                await s.bus.publish(Message.new(
                    from_role="OWNER",
                    to_role=obj.get("to", "CEO"),
                    kind=MessageKind.REQUEST,
                    body={"text": obj.get("text", ""), "title": obj.get("title", "(no title)")},
                    company_id=COMPANY_ID,
                ))
    except WebSocketDisconnect:
        pass
    finally:
        s.dashboard_clients.discard(ws)


def run() -> None:
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=COMPANY_PORT, log_level="info")


if __name__ == "__main__":
    run()
