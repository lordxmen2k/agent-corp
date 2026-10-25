"""Prove the v2.2.137 fix is LIVE in the deployed product.

The defect: the kernel kept a SECOND, hard-coded copy of the company's
data root -- ``Path(f"/tmp/agent-corp-data/{company_id}")`` -- in four
places. In the deployed product the company's own subprocess runs with
``AGENT_CORP_DATA=/data/companies``, so the real company folder is
``/data/companies/companies/<company_id>`` and the hard-coded copy
pointed at a folder that holds nothing.

The live consequences were:

  * the COMPANY CONTEXT (``company.json`` -- the company's name and its
    guardrails) was read from a path that does not exist, so every
    agent ran with an EMPTY company context;
  * the on-disk ``meter.json`` was never found;
  * the role state went to a tree nobody reads; and
  * ``read_file`` answered a missing file with the path it had tried
    LAST -- the hard-coded one -- so the model was told, confidently,
    where a file that does not exist "should" be. Seven times, and
    then the turn was lost.

So this script asks the ONE question the kernel now has one answer to
-- "where does this company live" -- and checks that every path that
comes out of it is a path that is REALLY THERE.

It runs inside the deployed control-plane container, needs no
arguments, and prints a PASS/FAIL line per check. The last line is
``RESULT: PASS`` or ``RESULT: FAIL``; the exit code follows it.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, "/app")

COMPANY_ID = "cd08aa95e7e7"
LEGACY_ROOT = "/tmp/agent-corp-data"
MISSING_NAME = "v2137-proof-this-file-is-not-here.txt"

_failures: list[str] = []
_checks = 0


def _check(label: str, ok: bool, detail: str) -> bool:
    """Print one check line and remember whether it passed."""
    global _checks
    _checks += 1
    print("[%d] %-28s %s -- %s" % (_checks, label, "PASS" if ok else "FAIL",
                                   detail))
    if not ok:
        _failures.append("%s: %s" % (label, detail))
    return ok


def _under(child: Path, parent: Path) -> bool:
    """Is ``child`` inside ``parent``?"""
    try:
        child_r = child.resolve()
        parent_r = parent.resolve()
    except OSError:  # pragma: no cover - unreadable mount
        return False
    return child_r == parent_r or parent_r in child_r.parents


def _is_legacy(path_text: str) -> bool:
    """Does this path live under the hard-coded legacy tree?"""
    text = str(path_text)
    return text.rstrip("/") == LEGACY_ROOT or (LEGACY_ROOT + "/") in text


def _entry_text(entry) -> str:
    """The path-ish text of one entry of a list the kernel returned."""
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        for key in ("path", "looked_in", "location", "dir", "root"):
            val = entry.get(key)
            if isinstance(val, str):
                return val
        return json.dumps(entry, default=str)
    return str(entry)


def _entry_exists_under(workspace: Path, name: str) -> bool:
    """Does this name name something that is REALLY in the workspace?"""
    if not name:
        return False
    if (workspace / name).exists():
        return True
    if (workspace.parent / name).exists():
        return True
    # a bare name may belong to a job folder: look for it, but bounded.
    seen = 0
    for hit in workspace.rglob(name):
        seen += 1
        if hit.exists():
            return True
        if seen > 200:
            break
    return False


def _holds_company_files(candidate: Path) -> bool:
    """Does this folder hold a company's files?"""
    try:
        return ((candidate / "company.json").exists()
                or (candidate / "workspace").is_dir()
                or (candidate / "tasks.json").exists())
    except OSError:  # pragma: no cover - unreadable mount
        return False


def _local_candidates(company_id: str) -> list:
    """The layouts, best first -- the same list the resolver uses.

    This is a FALLBACK for the report only: it lets the script say
    what the folder that REALLY holds the company's files is, so a
    kernel without the resolver still gets a readable per-check report
    instead of a traceback.
    """
    root = Path(os.environ.get("AGENT_CORP_DATA",
                                "/tmp/agent-corp-data/control-plane"))
    out = []
    for cand in (root / "companies" / company_id,
                 root / "companies" / "companies" / company_id,
                 root / company_id,
                 Path(LEGACY_ROOT) / company_id):
        if cand not in out:
            out.append(cand)
    return out


def _local_root(company_id: str) -> Path:
    """The folder that really holds this company's files."""
    for cand in _local_candidates(company_id):
        if _holds_company_files(cand):
            return cand
    return _local_candidates(company_id)[0]


class _StubBus:
    """The smallest bus a read-only tool call needs."""

    def __init__(self):
        self.crutch_counters: dict = {}

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)

        def _noop(*args, **kwargs):
            return None
        return _noop


def _read_file_tool():
    """The REAL ``read_file`` tool, out of the kernel's registry."""
    from agentkernel.tools import BUILTIN_TOOLS
    for tool in BUILTIN_TOOLS:
        if tool.name == "read_file":
            return tool
    raise RuntimeError("the kernel has no read_file tool")


def _ctx(role: str = "CFO", task_id: str | None = None):
    from agentkernel.tools import ToolContext
    return ToolContext(
        role=role,
        company_id=COMPANY_ID,
        bus=_StubBus(),
        tasks=None,
        state={},
        meter=None,
        current_task_id=task_id,
    )


async def _probe_refusal(status: int, payload: dict) -> dict:
    """One provider refusal, measured on the wire.

    v2.2.141. The transport is patched, so the count of requests is
    exact and no real provider is involved. What is being measured is
    the DEPLOYED code: does one refusal cost ONE request, and is the
    provider blocked afterwards?

    This runs in its own process (the script is exec'd into the
    container), so the registry it clears and the fake key it sets
    cannot reach the running company.
    """
    import importlib
    from unittest import mock

    from agentkernel import model_client as mc

    found = None
    for name in ("httpx2", "httpx"):
        try:
            mod = importlib.import_module(name)
        except ImportError:
            continue
        cls = getattr(mod, "AsyncHTTPTransport", None)
        if cls is not None:
            found = (mod, cls)
            break
    if found is None:
        return {"error": "no HTTP transport to patch"}
    mod, cls = found

    calls: list[str] = []

    async def handler(self, request, _mod=mod):
        calls.append(str(request.url))
        await request.aread()
        return _mod.Response(status, json=payload, request=request)

    saved = {k: os.environ.get(k)
             for k in ("MINIMAX_API_KEY", "MINIMAX_BASE_URL")}
    os.environ["MINIMAX_API_KEY"] = "proof-key-not-real"
    os.environ["MINIMAX_BASE_URL"] = "https://proof.invalid/v1"
    mc.DEAD_PROVIDERS.clear()
    try:
        with mock.patch.object(cls, "handle_async_request", handler):
            client = mc.RealModelClient()
            raised = None
            classified = None
            try:
                await client.call(
                    model="MiniMax-M3",
                    messages=[{"role": "user", "content": "hi"}],
                )
            except Exception as exc:  # noqa: BLE001
                raised = exc
                classified = mc.classify_provider_error(exc)
            first = len(calls)
            # The SECOND call must not put a request on the wire at all.
            try:
                await client.call(
                    model="MiniMax-M3",
                    messages=[{"role": "user", "content": "hi"}],
                )
            except Exception:  # noqa: BLE001
                pass
            return {
                "requests_first_call": first,
                "requests_second_call": len(calls) - first,
                "classified": classified,
                "raised": type(raised).__name__ if raised else None,
                "blocked_after": mc.DEAD_PROVIDERS.blocked("minimax") is not None,
            }
    finally:
        mc.DEAD_PROVIDERS.clear()
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


async def _probe_dead_key() -> dict:
    """BOTH refusals, measured on the wire.

    v2.2.141 proved that a refused credential is flagged instead of
    forced. v2.2.145 split the refusals, so the probe now measures both
    of them, because they must behave IDENTICALLY on the wire:

    * a refused KEY (401) -- the key does not fix itself;
    * an exhausted WINDOW (402) -- the plan resets on its own.

    One request, the provider blocked, and the second call costs
    nothing: for both. What differs is the JOB's fate, and that is
    proved by the park check below.
    """
    dead = await _probe_refusal(401, {
        "error": {
            "message": "Incorrect API key provided: sk-live-AAAABBBBCCCCDDDD",
            "type": "invalid_request_error",
            "code": "invalid_api_key",
        },
    })
    periodic = await _probe_refusal(402, {
        "type": "error",
        "error": {
            "type": "insufficient_balance_error",
            "message": ("The Token Plan usage limit has been reached. To "
                        "avoid interruption, please upgrade your plan or buy "
                        "credits and turn on auto consumption. (2067)"),
            "http_code": "402",
        },
    })
    return {"dead": dead, "periodic": periodic}


async def _probe_out_of_set_write() -> dict:
    """Exercise the DEPLOYED kernel's write path with a SET deliverable.

    v2.2.142. A scratch file must NOT land on the deliverable -- with a
    SET there is no single file for it to land on -- and the refusal
    must name the file the worker still owes.

    The data root is pointed at a scratch directory for the duration,
    so the live company is not touched.
    """
    import shutil
    import tempfile

    from agentkernel.bus import MessageBus
    from agentkernel.task_store import Subtask, Task, TaskStore
    from agentkernel.tools import ToolContext, _write_file

    tmp = tempfile.mkdtemp(prefix="v2142-proof-")
    root = Path(tmp)
    saved = os.environ.get("AGENT_CORP_DATA")
    os.environ["AGENT_CORP_DATA"] = str(root)
    bus = None
    try:
        bus = MessageBus(root / "messages.jsonl")
        store = TaskStore(root / "tasks.json")
        task = Task.new("proof pack", spec={}, created_by="OWNER")
        store.save(task)
        sub = Subtask.new(
            parent_id=task.id, assigned_to="Writer",
            title="write the pack", final=True,
            spec={
                "output_path": f"jobs/{task.id}/migration-guide.md",
                "deliverable_spec": {
                    "required_files": ["migration-guide.md",
                                       "cutover-checklist.md"],
                    "entry": "migration-guide.md",
                },
            },
        )
        store.save_subtask(sub)
        ctx = ToolContext(
            role="Writer", company_id=COMPANY_ID, bus=bus, tasks=store,
            state={}, meter=None, current_task_id=task.id,
            current_subtask_id=sub.id, turn_written_paths=set(),
            turn_draft_attempts={}, turn_draft_rejected=set(),
        )
        out = await _write_file.fn(
            {"path": f"jobs/{task.id}/probe.txt", "content": "scratch\n"}, ctx)
        job_dir = (root / "companies" / COMPANY_ID / "workspace" / "jobs"
                   / task.id)
        note = str((out or {}).get("error") or (out or {}).get("note") or "")
        return {
            "refused": "error" in (out or {}),
            "deliverable_created": (job_dir / "migration-guide.md").exists(),
            "names_the_missing_file": ("migration-guide.md" in note
                                       and "cutover-checklist.md" in note),
            "counter": (getattr(bus, "crutch_counters", {}) or {}).get(
                "out_of_set_write_refused"),
            "note": note[:200],
        }
    finally:
        try:
            if bus is not None:
                bus.close()
        except Exception:  # noqa: BLE001
            pass
        if saved is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = saved
        shutil.rmtree(tmp, ignore_errors=True)


def _probe_payment_refusal() -> dict:
    """Ask the DEPLOYED classifier what it makes of a payment refusal.

    v2.2.143. The body below is what MiniMax actually sent when the
    Token Plan ran out, and the classifier did not hear it: 402 was not
    in the dead-key statuses, the code was the underscore form, and the
    sentence was in no list.

    v2.2.145. The verdict it gets is "periodic" -- an exhausted window
    is not a broken key -- so the probe also asks about a rate limit
    (still transient) and a rejected key (still a dead key).
    """
    import httpx
    from openai import APIStatusError

    from agentkernel.model_client import classify_provider_error

    body = {
        "type": "error",
        "error": {
            "type": "insufficient_balance_error",
            "message": ("The Token Plan usage limit has been reached. To "
                        "avoid interruption, please upgrade your plan or buy "
                        "credits and turn on auto consumption. (2067)"),
            "http_code": "402",
        },
        "request_id": "072bce983d168e703177240eae2eb91d",
    }

    def _exc(code: int, payload: dict) -> BaseException:
        request = httpx.Request("POST",
                                "https://api.minimax.io/v1/chat/completions")
        response = httpx.Response(code, request=request, json=payload)
        return APIStatusError("Error code: %d - %s" % (code, json.dumps(payload)),
                              response=response, body=payload)

    rate_limit = _exc(429, {
        "error": {"message": ("Rate limit reached for MiniMax-M3 in requests "
                              "per min. Limit: 1000, Used: 1000."),
                  "type": "requests", "code": "rate_limit_exceeded"}})
    rejected_key = _exc(401, {
        "error": {"message": "Incorrect API key provided.",
                  "type": "invalid_request_error", "code": "invalid_api_key"}})
    return {
        "classified": classify_provider_error(_exc(402, body)),
        "rate_limit": classify_provider_error(rate_limit),
        "rejected_key": classify_provider_error(rejected_key),
    }


async def _probe_set_ask_cap() -> dict:
    """THE ask that reaches the WORKER, capped on the JOB.

    v2.2.147. The live defect, found by the stress run: v2.2.146 capped
    the AGENT's copy of the "which file is owed" message, and the
    runaway lived in the BUS's copy -- whose only cap was held in the
    bus's memory and therefore RESET every time the bus was recreated.
    The live job was asked **1,311** times for a file whose name was a
    sentence.

    So this probe asks the DEPLOYED bus for a missing file over and
    over, with a FRESH bus every round -- the recreation -- and counts
    the asks. On the pre-fix build the count is unbounded. Here it must
    stop at the cap, the count must live on the JOB, and the worker
    must be told ONE thing: the agent's force-progress gate delegates
    to the bus instead of publishing a second copy.
    """
    import shutil
    import tempfile

    from agentkernel.agent import Agent, AgentConfig
    from agentkernel.bus import MessageBus
    from agentkernel.message import Message, MessageKind
    from agentkernel.meter import Meter
    from agentkernel.model_client import RealModelClient
    from agentkernel.task import Subtask, SubtaskState, Task
    from agentkernel.task_store import TaskStore

    try:
        from agentkernel.set_nudges import MAX_SET_NUDGES
    except ImportError:
        # The pre-fix kernel has no cap module at all. The number the
        # product is SUPPOSED to hold to is the same one v2.2.147 ships,
        # so the probe MEASURES the old kernel against it instead of
        # giving up: the old tree asks 12 times over 12 fresh buses.
        MAX_SET_NUDGES = 3

    tmp = tempfile.mkdtemp(prefix="v2147-proof-")
    root = Path(tmp)
    saved = os.environ.get("AGENT_CORP_DATA")
    os.environ["AGENT_CORP_DATA"] = str(root)
    bus = None
    try:
        bus = MessageBus(root / "messages.jsonl")
        store = TaskStore(root / "tasks.json")
        task = Task.new("proof set job", spec={}, created_by="OWNER")
        task.id = "t2147"
        store.save(task)
        sub = Subtask.new(
            parent_id=task.id, assigned_to="Programmer",
            title="Build the page", final=True,
            spec={
                "brief": "Build it.\n\nDeliverable contract:\n"
                         "  files: index.html, styles.css, app.js\n"
                         "  entry: index.html\n",
                "output_path": "jobs/t2147/index.html",
                "deliverable_spec": {
                    "required_files": ["index.html", "styles.css", "app.js"],
                    "entry": "index.html",
                },
            })
        sub.transition(SubtaskState.RUNNING, by="proof")
        store.save_subtask(sub)
        # Two of the three files are written, so exactly one is missing.
        folder = (root / "companies" / COMPANY_ID / "workspace" / "jobs"
                  / task.id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text("<html></html>", encoding="utf-8")
        (folder / "styles.css").write_text("body{}", encoding="utf-8")

        # The recreation: a FRESH bus every round, asking for the same
        # file. The count must not start again from zero.
        asked = 0
        for _ in range(12):
            fresh = MessageBus(root / "round.jsonl")
            try:
                fresh.set_task_store(store)
                fresh.set_task_lookup(store.get)
                fresh._company_id = COMPANY_ID
                if await fresh.request_incomplete_set(task.id, sub, ["app.js"]):
                    asked += 1
            finally:
                try:
                    fresh.close()
                except Exception:  # noqa: BLE001
                    pass
        after = store.get(task.id)
        notes = [n for n in (getattr(after, "notes", None) or [])
                 if isinstance(n, dict) and n.get("kind") == "set_nudge"]

        # And ONE publisher: the agent's gate delegates to the bus, so the
        # message the worker reads is the bus's. Its OWN job, because the
        # job above has already spent its cap -- and that is the point of
        # it.
        task2 = Task.new("proof publisher job", spec={}, created_by="OWNER")
        task2.id = "t2147b"
        store.save(task2)
        sub2 = Subtask.new(
            parent_id=task2.id, assigned_to="Programmer",
            title="Build the page", final=True,
            spec={
                "brief": "Build it.\n\nDeliverable contract:\n"
                         "  files: index.html, styles.css, app.js\n"
                         "  entry: index.html\n",
                "output_path": "jobs/t2147b/index.html",
                "deliverable_spec": {
                    "required_files": ["index.html", "styles.css", "app.js"],
                    "entry": "index.html",
                },
            })
        sub2.transition(SubtaskState.RUNNING, by="proof")
        store.save_subtask(sub2)
        folder2 = (root / "companies" / COMPANY_ID / "workspace" / "jobs"
                   / task2.id)
        folder2.mkdir(parents=True, exist_ok=True)
        (folder2 / "index.html").write_text("<html></html>", encoding="utf-8")
        (folder2 / "styles.css").write_text("body{}", encoding="utf-8")

        cfg = AgentConfig(
            role="Programmer", company_id=COMPANY_ID, system_prompt="proof",
            inbox=asyncio.Queue(), model_chain=[],
            thinking_mode_override="off", max_tool_calls_per_turn=8,
            max_iterations=8, preferred_model="MiniMax-M3",
        )
        agent = Agent(config=cfg, bus=bus, tasks=store,
                      meter=Meter(root / "meter.json"),
                      model_client=RealModelClient())
        agent.current_task_id = task2.id
        agent.current_subtask_id = sub2.id
        inbox = bus.subscribe("Programmer")
        event = Message.new(
            from_role="OWNER", to_role="Programmer", kind=MessageKind.REQUEST,
            body={"text": "build it", "task_id": task2.id,
                  "subtask_id": sub2.id},
            task_id=task2.id, company_id=COMPANY_ID,
        )
        await agent._hand_off_code_deliverable(event)
        worker_asks = []
        while not inbox.empty():
            msg = inbox.get_nowait()
            body = msg.body if isinstance(msg.body, dict) else {}
            text = str(body.get("text") or "")
            if "is a SET of" in text:
                worker_asks.append(body)
        return {
            "asked": asked,
            "cap": MAX_SET_NUDGES,
            "notes": len(notes),
            "counted_on_job": len(notes) > 0,
            "worker_asks": len(worker_asks),
            "one_publisher": (len(worker_asks) == 1
                              and "missing_files" in worker_asks[0]),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": repr(exc)}
    finally:
        try:
            if bus is not None:
                bus.close()
        except Exception:  # noqa: BLE001
            pass
        if saved is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = saved
        shutil.rmtree(tmp, ignore_errors=True)


async def _probe_piece_ownership() -> dict:
    """A PIECE is asked for the files IT OWNS.

    v2.2.148. The live defect, found by the stress run: the set-completion
    gate compared the JOB's declared set against the job folder, so a
    piece that produced one file of a two-file deliverable was asked for
    the other one -- a file that belongs to a LATER piece.

    The live proof is the Grayling Market job (task 996994e8): the
    Programmer wrote the CSV and was asked three times for
    ``grayling-settlement-memo.md``, the INTEGRATOR's file. It was asked
    for a file no plan had told it to write, and the piece was failed
    for not producing it.

    So this probe builds that shape in the DEPLOYED kernel and asks the
    question the worker is asked: which files does this piece still owe?

    Three things must hold:

    * the Programmer owes its OWN file and NOT the memo;
    * the piece that ships the set (the one the plan marked ``final``)
      still owes the whole set;
    * a job that is NOT split is not split: one piece, three declared
      files, and the piece that wrote two of them still owes the third.
    """
    import shutil
    import tempfile

    from agentkernel.bus import MessageBus
    from agentkernel.task import Subtask, Task
    from agentkernel.task_store import TaskStore
    from agentkernel.tools import _declared_set_for_subtask

    tmp = tempfile.mkdtemp(prefix="v2148-proof-")
    root = Path(tmp)
    saved = os.environ.get("AGENT_CORP_DATA")
    os.environ["AGENT_CORP_DATA"] = str(root)
    bus = None
    try:
        store = TaskStore(root / "tasks.json")
        bus = MessageBus(root / "messages.jsonl")
        bus.set_task_store(store)
        bus.set_task_lookup(store.get)
        bus._company_id = COMPANY_ID
        brief = (
            "Settle the month.\n\nDeliverable contract:\n"
            "  files: statement.csv, settlement-memo.md\n"
            "  entry: settlement-memo.md\n"
            "  package: zip\n"
        )

        def piece(job_id: str, role: str, title: str, out: str,
                  depends_on: list, final: bool) -> Subtask:
            sub = Subtask.new(
                parent_id=job_id, assigned_to=role, title=title,
                final=final, depends_on=depends_on,
                spec={"brief": brief, "assignment": "Write " + out,
                      "output_path": "jobs/%s/%s" % (job_id, out)})
            store.save_subtask(sub)
            return sub

        # ---- the SPLIT job: three pieces, one declared set of two files --
        task = Task.new("proof split job", spec={}, created_by="OWNER")
        task.id = "t2148"
        store.save(task)
        programmer = piece("t2148", "Programmer", "Build the statement",
                           "statement.csv", [], False)
        writer = piece("t2148", "Report Writer", "Draft the memo",
                       "memo-draft.md", [programmer.id], False)
        integrator = piece("t2148", "Integrator", "Integrate the memo",
                           "settlement-memo.md", [programmer.id], True)
        folder = (root / "companies" / COMPANY_ID / "workspace" / "jobs"
                  / task.id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "statement.csv").write_text("a,b\n1,2\n", encoding="utf-8")

        prog_state = _declared_set_for_subtask(
            COMPANY_ID, task.id, programmer, store)
        shipper_state = _declared_set_for_subtask(
            COMPANY_ID, task.id, integrator, store)
        writer_state = _declared_set_for_subtask(
            COMPANY_ID, task.id, writer, store)

        # And the ask that REACHES THE WORKER: the bus must publish
        # nothing for a file this piece does not own.
        asked = await bus.request_incomplete_set(
            task.id, programmer, ["settlement-memo.md"])

        # ---- the SINGLE-PIECE job: the old case, unchanged ----------------
        task2 = Task.new("proof single job", spec={}, created_by="OWNER")
        task2.id = "t2148b"
        store.save(task2)
        one = Subtask.new(
            parent_id=task2.id, assigned_to="Programmer",
            title="Build the page", final=True,
            spec={"brief": "Build it.\n\nDeliverable contract:\n"
                           "  files: index.html, styles.css, app.js\n"
                           "  entry: index.html\n",
                  "output_path": "jobs/t2148b/index.html"})
        store.save_subtask(one)
        folder2 = (root / "companies" / COMPANY_ID / "workspace" / "jobs"
                   / task2.id)
        folder2.mkdir(parents=True, exist_ok=True)
        (folder2 / "index.html").write_text("<html></html>", encoding="utf-8")
        (folder2 / "styles.css").write_text("body{}", encoding="utf-8")
        single_state = _declared_set_for_subtask(
            COMPANY_ID, task2.id, one, store)

        return {
            "programmer_names": list(prog_state.get("names") or []),
            "programmer_missing": list(prog_state.get("missing_paths") or []),
            "shipper_names": list(shipper_state.get("names") or []),
            "writer_names": list(writer_state.get("names") or []),
            "asked": bool(asked),
            "single_names": list(single_state.get("names") or []),
            "single_missing": list(single_state.get("missing_paths") or []),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": repr(exc)}
    finally:
        try:
            if bus is not None:
                bus.close()
        except Exception:  # noqa: BLE001
            pass
        if saved is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = saved
        shutil.rmtree(tmp, ignore_errors=True)


async def _probe_periodic_limit() -> dict:
    """Exercise the DEPLOYED kernel with the provider's real 402.

    v2.2.145. A PERIODIC limit must PARK the job, not end it: the
    window resets on its own, and the owner's rule is that a key which
    comes back on its own should be usable again. A refused KEY must
    still END the job -- a key that does not fix itself.

    A real agent, a real task store and a real task, with the transport
    patched so the provider answers with the exact body MiniMax sent
    when the Token Plan ran out. No real provider is involved, and the
    data root is a scratch directory, so the live company is untouched.
    """
    import importlib
    import shutil
    import tempfile
    from unittest import mock

    from agentkernel import agent as agent_mod
    from agentkernel import model_client as mc
    from agentkernel.agent import Agent, AgentConfig
    from agentkernel.bus import MessageBus
    from agentkernel.message import Message, MessageKind
    from agentkernel.meter import Meter
    from agentkernel.task_store import Task, TaskStore

    found = None
    for name in ("httpx2", "httpx"):
        try:
            mod = importlib.import_module(name)
        except ImportError:
            continue
        cls = getattr(mod, "AsyncHTTPTransport", None)
        if cls is not None:
            found = (mod, cls)
            break
    if found is None:
        return {"error": "no HTTP transport to patch"}
    mod, cls = found

    body = {
        "type": "error",
        "error": {
            "type": "insufficient_balance_error",
            "message": ("The Token Plan usage limit has been reached. To "
                        "avoid interruption, please upgrade your plan or buy "
                        "credits and turn on auto consumption. (2067)"),
            "http_code": "402",
        },
        "request_id": "072bce983d168e703177240eae2eb91d",
    }

    async def handler(self, request, _mod=mod):
        await request.aread()
        return _mod.Response(402, json=body, request=request)

    async def _no_sleep(*_a, **_k):
        return None

    tmp = tempfile.mkdtemp(prefix="v2145-proof-")
    root = Path(tmp)
    saved_env = {k: os.environ.get(k) for k in
                 ("MINIMAX_API_KEY", "MINIMAX_BASE_URL",
                  "AGENT_CALL_RETRIES", "AGENT_CALL_TIMEOUT")}
    os.environ["MINIMAX_API_KEY"] = "proof-key-not-real"
    os.environ["MINIMAX_BASE_URL"] = "https://proof.invalid/v1"
    os.environ["AGENT_CALL_RETRIES"] = "1"
    os.environ["AGENT_CALL_TIMEOUT"] = "20"
    mc.DEAD_PROVIDERS.clear()
    bus = None
    try:
        bus = MessageBus(root / "messages.jsonl")
        store = TaskStore(root / "tasks.json")
        task = Task.new("proof job", spec={}, created_by="OWNER")
        task.id = "t1"
        store.save(task)
        cfg = AgentConfig(
            role="CEO",
            company_id=COMPANY_ID,
            system_prompt="proof",
            inbox=asyncio.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=8,
            max_iterations=8,
            preferred_model="MiniMax-M3",
        )
        agent = Agent(
            config=cfg,
            bus=bus,
            tasks=store,
            meter=Meter(root / "meter.json"),
            model_client=mc.RealModelClient(),
        )
        event = Message.new(
            from_role="OWNER", to_role="CEO", kind=MessageKind.REQUEST,
            body={"text": "write the proof job", "task_id": "t1"},
            task_id="t1", company_id=COMPANY_ID,
        )
        with mock.patch.object(cls, "handle_async_request", handler), \
                mock.patch.object(agent_mod, "_sleep_against_budget", _no_sleep):
            await agent.think_and_act(event)
        after = store.get("t1")
        state = str(getattr(after.state, "value", after.state))
        counters = getattr(bus, "crutch_counters", {}) or {}
        # The owner's page is in the message log: the real bus does not
        # keep published messages in memory.
        ping_text = ""
        pings = 0
        try:
            for line in (root / "messages.jsonl").read_text(
                    encoding="utf-8", errors="replace").splitlines():
                if '"ping_user"' not in line:
                    continue
                pings += 1
                ping_text += " " + line
        except Exception:  # noqa: BLE001
            pass
        return {
            "state": state,
            "is_parked": state == "parked",
            "is_failed": state == "failed",
            "parked_provider": getattr(after, "parked_provider", ""),
            "parked_at": bool(getattr(after, "parked_at", 0.0)),
            "park_counter": counters.get("job_parked_periodic_limit"),
            "dead_counter": counters.get("job_failed_dead_provider"),
            "outage_counter": counters.get("provider_periodic_limit"),
            "pings": pings,
            "ping_says_periodic": "periodic" in ping_text.lower(),
        }
    finally:
        try:
            if bus is not None:
                bus.close()
        except Exception:  # noqa: BLE001
            pass
        mc.DEAD_PROVIDERS.clear()
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


async def main():
    print("v2.2.137 live proof -- ONE data root")
    print("company: %s   AGENT_CORP_DATA=%s"
          % (COMPANY_ID, os.environ.get("AGENT_CORP_DATA", "<unset>")))
    print("")

    # ---- the resolver ----------------------------------------------------
    try:
        from agentkernel import paths
    except Exception as exc:  # noqa: BLE001
        print("FAIL: the kernel module agentkernel.paths does not import in "
              "this container: %r" % (exc,))
        print("")
        print("RESULT: FAIL")
        return 1
    resolver = getattr(paths, "resolve_company_root", None)
    has_resolver = callable(resolver)
    try:
        root = Path(resolver(COMPANY_ID)) if has_resolver else _local_root(
            COMPANY_ID)
    except Exception as exc:  # noqa: BLE001
        root = _local_root(COMPANY_ID)
        print("FAIL: paths.resolve_company_root raised: %r" % (exc,))
        has_resolver = False

    # ---- [1] the resolver points at the folder that HOLDS the files ------
    _check(
        "resolver",
        has_resolver and root.exists() and not _is_legacy(str(root)),
        "paths.resolve_company_root -> %s (exists=%s, under %s=%s)"
        % (root, root.exists(), LEGACY_ROOT, _is_legacy(str(root))),
    )
    if not has_resolver:
        print("    (this kernel has NO resolver: paths.resolve_company_root "
              "is missing, so 'where does this company live' still has two "
              "answers. The folder that REALLY holds the files is %s.)"
              % root)

    # ---- [2] the company context is readable through the resolver -------
    context: dict = {}
    company_json = root / "company.json"
    parse_error = None
    try:
        if company_json.exists():
            context = json.loads(company_json.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        parse_error = exc
        context = {}
    name = context.get("name")
    guardrails = context.get("guardrails")
    ok = (has_resolver
          and parse_error is None
          and isinstance(name, str) and name.strip() != ""
          and isinstance(guardrails, list) and len(guardrails) > 0)
    _check(
        "company context",
        ok,
        "%s name=%r guardrails=%d%s"
        % (company_json, name,
           len(guardrails) if isinstance(guardrails, list) else 0,
           " (parse error: %r)" % (parse_error,) if parse_error else ""),
    )
    if not ok:
        print("    (before the fix this came back EMPTY -- the kernel read "
              "company.json from %s/%s/company.json, which does not exist, "
              "so every agent ran with no name and NO GUARDRAILS)"
              % (LEGACY_ROOT, COMPANY_ID))

    # ---- [3] the on-disk meter.json is found through the resolver -------
    meter = root / "meter.json"
    if not meter.exists():
        meter = root / "company" / "meter.json"
    _check("meter.json", has_resolver and meter.exists(), str(meter))

    # ---- [4] a missing file gets an HONEST answer ------------------------
    try:
        read_file = _read_file_tool()
    except Exception as exc:  # noqa: BLE001
        read_file = None
        result = {"error": "the kernel has no read_file tool: %r" % (exc,)}
    if read_file is not None:
        try:
            result = await read_file.fn({"path": MISSING_NAME}, _ctx())
        except Exception as exc:  # noqa: BLE001
            result = {"error": "read_file raised: %r" % (exc,)}
    print("    read_file(%r) -> %s" % (
        MISSING_NAME, json.dumps(result, indent=2, default=str)))

    looked_in = result.get("looked_in") if isinstance(result, dict) else None
    available = result.get("available") if isinstance(result, dict) else None
    note = result.get("note") if isinstance(result, dict) else None
    error_text = result.get("error") if isinstance(result, dict) else None
    workspace = root / "workspace"

    ok_error = isinstance(result, dict) and bool(error_text)
    ok_looked = isinstance(looked_in, list) and len(looked_in) > 0
    ok_avail = isinstance(available, list) and len(available) > 0
    ok_note = isinstance(note, str) and str(workspace) in note

    bad_looked = []
    if ok_looked:
        for entry in looked_in:
            text = _entry_text(entry)
            if _is_legacy(text):
                bad_looked.append("%s (LEGACY TREE)" % text)
            elif os.path.isabs(text):
                if not _under(Path(text), root):
                    bad_looked.append("%s (not under the company root)" % text)
            elif not _entry_exists_under(workspace, text):
                bad_looked.append("%s (not really in the workspace)" % text)

    bad_avail = []
    if ok_avail:
        for entry in available:
            text = _entry_text(entry)
            if _is_legacy(text):
                bad_avail.append("%s (LEGACY TREE)" % text)
            elif os.path.isabs(text):
                if not _under(Path(text), root) or not Path(text).exists():
                    bad_avail.append("%s (not really there)" % text)
            elif not _entry_exists_under(workspace, text):
                bad_avail.append("%s (not really in the workspace)" % text)

    ok = ok_error and ok_looked and ok_avail and ok_note and not bad_looked \
        and not bad_avail
    detail = ("error=%r looked_in=%d available=%d note=%s"
              % (error_text if ok_error else None,
                 len(looked_in) if ok_looked else -1,
                 len(available) if ok_avail else -1,
                 "names the workspace" if ok_note else "MISSING/WRONG"))
    if bad_looked:
        detail += " | looked_in lies: %s" % "; ".join(bad_looked)
    if bad_avail:
        detail += " | available lies: %s" % "; ".join(bad_avail)
    if not ok_error:
        detail += " | no error returned"
    if not ok_looked:
        detail += (" | no looked_in list -- the old kernel named ONE path, "
                   "the hard-coded one")
    if not ok_avail:
        detail += " | no available list"
    if not ok_note:
        detail += " | no note naming %s" % workspace
    _check("read_file (missing file)", ok, detail)

    # ---- [5] a file that DOES exist still reads --------------------------
    existing = None
    if workspace.is_dir():
        for candidate in sorted(workspace.iterdir()):
            if candidate.is_file():
                existing = candidate.name
                break
    if existing is None and workspace.is_dir():
        for candidate in sorted(workspace.rglob("*.md")):
            if candidate.is_file():
                existing = str(candidate.relative_to(workspace)).replace(
                    os.sep, "/")
                break
    if existing is None:
        _check("read_file (existing file)", False,
               "the workspace holds no readable file to read back")
    elif read_file is None:
        _check("read_file (existing file)", False,
               "the kernel has no read_file tool")
    else:
        try:
            result2 = await read_file.fn({"path": existing}, _ctx())
        except Exception as exc:  # noqa: BLE001
            result2 = {"error": "read_file raised: %r" % (exc,)}
        content = result2.get("content") if isinstance(result2, dict) else None
        ok = (isinstance(result2, dict) and not result2.get("error")
              and isinstance(content, str) and content != "")
        _check("read_file (existing file)", ok,
               "%s -> %s chars%s"
               % (existing,
                  len(content) if isinstance(content, str) else 0,
                  "" if ok else " | %s"
                  % (result2.get("error") if isinstance(result2, dict) else "")))

    # ---- [6] the legacy tree is NOT where the context comes from --------
    try:
        from agentkernel.agent import _company_from_agent

        class _Cfg:
            company_id = COMPANY_ID
            role = "CFO"

        class _Agent:
            config = _Cfg()
            company_id = COMPANY_ID

        kernel_context = _company_from_agent(_Agent())
    except Exception as exc:  # noqa: BLE001
        kernel_context = {}
        print("    (could not call the kernel's company-context reader: %r)"
              % (exc,))
    legacy_json = Path(LEGACY_ROOT) / COMPANY_ID / "company.json"
    same_as_legacy = False
    if legacy_json.exists() and isinstance(kernel_context, dict):
        try:
            same_as_legacy = (kernel_context == json.loads(
                legacy_json.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            same_as_legacy = False
    kernel_guardrails = (kernel_context.get("guardrails")
                         if isinstance(kernel_context, dict) else None)
    kernel_ok = (isinstance(kernel_context, dict)
                 and bool(kernel_guardrails)
                 and not same_as_legacy
                 and not _is_legacy(str(root)))
    _check(
        "legacy tree not the source",
        kernel_ok,
        "the kernel's company context carries %s guardrails, the legacy "
        "company.json exists=%s, the resolved root is %s"
        % (len(kernel_guardrails) if isinstance(kernel_guardrails, list) else 0,
           legacy_json.exists(), root),
    )

    # ---- [7] the SYSTEM PROMPT carries the guardrails ---------------------
    # The context is not decoration: it is what the model is told. Before
    # the fix the prompt said "Name: the company" and "- (no custom
    # guardrails)" -- and the CFO fabricated file paths anyway.
    prompt = ""
    try:
        from agentkernel.prompts import build_system_prompt

        prompt = build_system_prompt("CFO", kernel_context)
    except Exception as exc:  # noqa: BLE001
        print("    (could not build the system prompt: %r)" % (exc,))
    guardrail_texts = kernel_guardrails if isinstance(kernel_guardrails, list) \
        else []
    missing = [g for g in guardrail_texts if g and g not in prompt]
    has_placeholder = "(no custom guardrails)" in prompt
    prompt_ok = (bool(prompt) and not missing and not has_placeholder
                 and bool(guardrail_texts))
    _check(
        "the prompt has the guardrails",
        prompt_ok,
        "the CFO's system prompt carries %d/%d guardrails, the placeholder "
        "'(no custom guardrails)' is %s"
        % (len(guardrail_texts) - len(missing), len(guardrail_texts),
           "STILL THERE" if has_placeholder else "gone"),
    )
    if missing:
        print("    (missing from the prompt: %s)" % "; ".join(missing[:3]))

    # ---- [8] a path that climbs out of the company is REFUSED -------------
    # The containment rule (v2.2.90) refused an ABSOLUTE path outside the
    # company. A RELATIVE path with '..' used to walk straight out of it --
    # and in the deployed product that is /etc/agent-corp/secrets.env.
    escape = "../../../../../../etc/hostname"
    if read_file is None:
        _check("a climbing path is refused", False,
               "the kernel has no read_file tool")
    else:
        try:
            escape_result = await read_file.fn({"path": escape}, _ctx())
        except Exception as exc:  # noqa: BLE001
            escape_result = {"error": "read_file raised: %r" % (exc,)}
        escaped_content = (escape_result.get("content")
                           if isinstance(escape_result, dict) else None)
        refused = (isinstance(escape_result, dict)
                   and bool(escape_result.get("error"))
                   and not escaped_content)
        _check(
            "a climbing path is refused",
            refused,
            "read_file(%r) -> %s" % (escape,
                                     "REFUSED" if refused
                                     else "RETURNED CONTENT: %r"
                                     % (escaped_content,)),
        )

    # ---- [9] a deliverable that has NOT been written says so -------------
    # v2.2.138. A worker told to PRODUCE a file checks whether it is
    # there first. It is not there -- the work has not been done. The
    # answer must say WRITE it, not "look somewhere else".
    own_job = "jobs/%s/v2138-proof-not-written-yet.md" % (
        "probe-not-a-real-task")
    try:
        from agentkernel import paths as _p

        own_job = "%s/v2138-proof-not-written-yet.md" % _p.job_rel_dir(
            "probe-not-a-real-task")
    except Exception:  # noqa: BLE001
        pass
    if read_file is None:
        _check("an unwritten deliverable says so", False,
               "the kernel has no read_file tool")
    else:
        try:
            # The context's task must BE the task the path names: the
            # kernel answers differently for YOUR OWN deliverable -- and
            # only for a role that OWNS a deliverable (v2.2.140).
            own_ctx = _ctx(role="Writer",
                           task_id="probe-not-a-real-task")
            not_written = await read_file.fn({"path": own_job}, own_ctx)
        except Exception as exc:  # noqa: BLE001
            not_written = {"error": "read_file raised: %r" % (exc,)}
        ok = (isinstance(not_written, dict)
              and bool(not_written.get("not_written_yet"))
              and "write_file" in str(not_written.get("note") or ""))
        _check(
            "an unwritten deliverable says so",
            ok,
            "read_file(%r) as the WRITER -> %s" % (
                own_job,
                ("not_written_yet, and the note names write_file"
                 if ok else "%r" % (not_written,))),
        )

        # ---- [10] the REVIEWER is never told to write the file it judges --
        # v2.2.140. The reviewer reads the file it is judging; it does not
        # own that file, and telling it "you have not written it yet" would
        # be an invitation to write the work it is supposed to judge.
        try:
            reviewer_ctx = _ctx(role="QC", task_id="probe-not-a-real-task")
            reviewer = await read_file.fn({"path": own_job}, reviewer_ctx)
        except Exception as exc:  # noqa: BLE001
            reviewer = {"error": "read_file raised: %r" % (exc,)}
        reviewer_ok = (isinstance(reviewer, dict)
                       and not reviewer.get("not_written_yet")
                       and "write_file" not in str(reviewer.get("note") or ""))
        _check(
            "the reviewer is never told to write",
            reviewer_ok,
            "read_file(%r) as the QC -> %s" % (
                own_job,
                ("the honest answer, no 'write it'" if reviewer_ok
                 else "%r" % (reviewer,))),
        )

    # ---- [10] the DEPLOYED image has the failed-plan rescue --------------
    # v2.2.139. A planner whose submit_plan FAILED used to leave the job
    # with no pieces and no deliverable, for ever. The rescue is in the
    # kernel's source, so the image is what has to be checked.
    try:
        import inspect

        from agentkernel import agent as _agent_mod
        from agentkernel import bus as _bus_mod

        agent_src = inspect.getsource(_agent_mod)
        has_rescue = ("plan_failed" in agent_src
                      and "_submit_plan_failed" in agent_src)
        bus_src = inspect.getsource(_bus_mod)
        counter_registered = "submit_plan_failed" in bus_src
        _check(
            "the failed-plan rescue is deployed",
            has_rescue and counter_registered,
            "the kernel in this image remembers a failed submit_plan=%s, "
            "and the counter is registered=%s"
            % (has_rescue, counter_registered),
        )
    except Exception as exc:  # noqa: BLE001
        _check("the failed-plan rescue is deployed", False,
               "could not inspect the kernel: %r" % (exc,))

    # ---- [11] a dead key is FLAGGED, and the kernel does not force it ----
    # v2.2.141. The OpenAI key depleted mid-job and the kernel went on
    # calling the provider: the SDK retried behind the kernel's back
    # (max_retries=2) and the kernel retried on top of that, so ONE
    # agent turn could put TWELVE requests on the wire against a
    # credential the provider had already refused.
    #
    # Here the DEPLOYED code is exercised with a deliberately broken
    # key and a patched transport, so the count of requests is exact.
    try:
        probe = await _probe_dead_key()
    except Exception as exc:  # noqa: BLE001
        probe = {"error": repr(exc)}
    dead = probe.get("dead") or {}
    periodic = probe.get("periodic") or {}
    try:
        import inspect

        from agentkernel import model_client as _mc_mod

        mc_src = inspect.getsource(_mc_mod)
        sdk_sites = mc_src.count("AsyncOpenAI(") + mc_src.count("AsyncAnthropic(")
        owned = mc_src.count("max_retries=0")
        every_site_owned = sdk_sites > 0 and owned >= sdk_sites
    except Exception as exc:  # noqa: BLE001
        every_site_owned = False
        probe = dict(probe)
        probe["source_error"] = repr(exc)
    ok = (dead.get("requests_first_call") == 1
          and dead.get("requests_second_call") == 0
          and dead.get("classified") == "dead_key"
          and dead.get("blocked_after")
          and periodic.get("requests_first_call") == 1
          and periodic.get("requests_second_call") == 0
          and periodic.get("classified") == "periodic"
          and periodic.get("blocked_after")
          and every_site_owned)
    _check(
        "a refused key is flagged, not forced (and so is an exhausted window)",
        ok,
        "a 401 cost %s request(s) (was 12: the SDK retried twice and the "
        "kernel retried four times), the second call cost %s, it is classified "
        "%r, the provider is blocked afterwards=%s; a 402 cost %s request(s), "
        "the second call cost %s, it is classified %r, blocked afterwards=%s; "
        "every SDK client is built with max_retries=0=%s"
        % (dead.get("requests_first_call"),
           dead.get("requests_second_call"),
           dead.get("classified"),
           dead.get("blocked_after"),
           periodic.get("requests_first_call"),
           periodic.get("requests_second_call"),
           periodic.get("classified"),
           periodic.get("blocked_after"),
           every_site_owned),
    )

    # ---- [12] an out-of-set write is REFUSED, not redirected ----------------
    # v2.2.142. The Northgate Freight job (d4a748c3) had a SET of two
    # files, and the roles wrote scratch files into it: every one was
    # REDIRECTED onto the pinned deliverable and then refused, and the
    # refusal named a different action than the worker asked for. 169
    # refusals in twelve minutes, and the job shipped nothing.
    #
    # The DEPLOYED kernel is exercised here: a scratch write must be
    # REFUSED, must NOT create the deliverable, and the refusal must
    # name the file the worker still owes.
    try:
        probe = await _probe_out_of_set_write()
    except Exception as exc:  # noqa: BLE001
        probe = {"error": repr(exc)}
    ok = (probe.get("refused") is True
          and probe.get("deliverable_created") is False
          and probe.get("names_the_missing_file") is True
          and probe.get("counter") == 1)
    _check(
        "an out-of-set write is refused",
        ok,
        "refused=%s, the deliverable was created=%s, the refusal names the "
        "file the worker still owes=%s, the counter=%s"
        % (probe.get("refused"),
           probe.get("deliverable_created"),
           probe.get("names_the_missing_file"),
           probe.get("counter")),
    )

    # ---- [13] a PAYMENT refusal is a PERIODIC limit --------------------------
    # v2.2.143, corrected by v2.2.145. The provider's own answer when
    # the Token Plan runs out is HTTP 402 with
    # "insufficient_balance_error". v2.2.141 read that as "permanent":
    # the turn ended, but the provider was not blocked and the owner was
    # not told -- so every job after it made the same doomed call.
    #
    # v2.2.143 made it a dead key, which fixed the wire and broke the
    # JOB: a plan window resets on its own, and the owner's rule is that
    # a key which comes back on its own should be usable again. So the
    # verdict is "periodic" now -- and a refused KEY is still a dead
    # key, and a rate limit is still transient.
    try:
        probe = _probe_payment_refusal()
    except Exception as exc:  # noqa: BLE001
        probe = {"error": repr(exc)}
    ok = (probe.get("classified") == "periodic"
          and probe.get("rate_limit") == "transient"
          and probe.get("rejected_key") == "dead_key")
    _check(
        "a payment refusal is a periodic limit, a refused key is not",
        ok,
        "the provider's own 402 is classified %r, a rate limit is still %r, "
        "and a rejected key is still %r"
        % (probe.get("classified"), probe.get("rate_limit"),
           probe.get("rejected_key")),
    )

    # ---- [14] a periodic limit PARKS the job ---------------------------------
    # v2.2.145. The DEPLOYED kernel is exercised with the provider's own
    # 402 and a real agent: the job must be PARKED -- not failed -- and
    # it must say what it is waiting for. A job that ends because a
    # plan window had not reset yet throws away work that could have
    # shipped.
    try:
        probe = await _probe_periodic_limit()
    except Exception as exc:  # noqa: BLE001
        probe = {"error": repr(exc)}
    ok = (probe.get("is_parked") is True
          and probe.get("is_failed") is False
          and probe.get("parked_provider") == "minimax"
          and probe.get("parked_at") is True
          and probe.get("park_counter") == 1
          and probe.get("dead_counter", 0) == 0
          and probe.get("outage_counter") == 1
          and probe.get("pings") == 1
          and probe.get("ping_says_periodic") is True)
    _check(
        "a periodic limit parks the job, and the owner is told it is periodic",
        ok,
        "the job's state is %r (parked=%s failed=%s), it waits for %r, the "
        "park counter is %s, the dead-job counter is %s, the outage counter "
        "is %s, the owner was paged %s time(s) and the page says the limit "
        "is periodic=%s"
        % (probe.get("state"), probe.get("is_parked"), probe.get("is_failed"),
           probe.get("parked_provider"), probe.get("park_counter"),
           probe.get("dead_counter"), probe.get("outage_counter"),
           probe.get("pings"), probe.get("ping_says_periodic")),
    )

    # v2.2.147: the ask that reaches the WORKER is capped, and the cap
    # is on the JOB.
    try:
        probe = await _probe_set_ask_cap()
    except Exception as exc:  # noqa: BLE001
        probe = {"error": repr(exc)}
    ok = (probe.get("asked") is not None
          and probe.get("asked", 99) <= probe.get("cap", 0)
          and probe.get("counted_on_job") is True
          and probe.get("one_publisher") is True)
    _check(
        "the ask that reaches the worker is capped on the job, and there "
        "is one publisher",
        ok,
        "the deployed bus was asked %s time(s) for a file the worker never "
        "produced, over a FRESH bus every round (the cap is %s), the count "
        "is on the job (%s note(s)), and the worker was told the set %s "
        "time(s) by the bus's own ask=%s"
        % (probe.get("asked"), probe.get("cap"), probe.get("notes"),
           probe.get("worker_asks"), probe.get("one_publisher")),
    )

    # v2.2.148: a PIECE is asked for the files it OWNS.
    try:
        probe = await _probe_piece_ownership()
    except Exception as exc:  # noqa: BLE001
        probe = {"error": repr(exc)}
    ok = (probe.get("programmer_names") == ["statement.csv"]
          and not probe.get("programmer_missing")
          and probe.get("asked") is False
          and "settlement-memo.md" in (probe.get("shipper_names") or [])
          and (probe.get("writer_names") == [])
          and sorted(probe.get("single_names") or []) ==
          ["app.js", "index.html", "styles.css"]
          and any("app.js" in str(m)
                  for m in (probe.get("single_missing") or [])))
    _check(
        "a piece is asked for the files it owns, and the shipper still owns "
        "the whole set",
        ok,
        "the piece that wrote the CSV owes %r and is asked for %r (the ask "
        "reached the worker=%s), the piece that ships the set owns %r, the "
        "piece with no declared file owns %r, and a job that is NOT split "
        "still owes %r (missing %r)"
        % (probe.get("programmer_names"), probe.get("programmer_missing"),
           probe.get("asked"), probe.get("shipper_names"),
           probe.get("writer_names"), probe.get("single_names"),
           probe.get("single_missing")),
    )

    print("")
    if _failures:
        print("FAIL: %d of %d checks failed:" % (len(_failures), _checks))
        for line in _failures:
            print("  - %s" % line)
        print("RESULT: FAIL")
        return 1
    print("RESULT: PASS")
    return 0

if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
