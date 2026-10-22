"""Prove, inside the LIVE container, that the deployed kernel refuses an
assignment to a role that has no agent (v2.2.46).

The bus is built with the roster the LIVE company actually staffs (read
from /api/agents), then the kernel's own create_subtask is asked to
assign the work to a phantom role. Nothing is persisted: the refusal
happens before the subtask is created.

Run: docker exec agent-corp-control-plane python /tmp/probe_live_refusal.py
"""
import asyncio
import json
import tempfile
import urllib.request
from pathlib import Path

from agentkernel.bus import MessageBus
from agentkernel.task_store import TaskStore
from agentkernel.tools import ToolContext, _create_subtask


class _State:
    def __init__(self) -> None:
        self.calls = []


def live_roles() -> list[str]:
    """The roles the live company has, from its own API.

    The company listens on a port the supervisor picks, so the probe
    scans the listening sockets the same way the other helpers do.
    """
    ports: list[int] = []
    try:
        for ln in Path("/proc/net/tcp").read_text().splitlines()[1:]:
            f = ln.split()
            if f[3] != "0A":  # LISTEN
                continue
            ports.append(int(f[1].split(":")[1], 16))
    except Exception as e:  # noqa: BLE001
        print("tcp scan err:", e)
    for p in sorted(set(ports)):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{p}/api/agents",
                                        timeout=3) as r:
                agents = json.loads(r.read())
            # /api/agents is a dict keyed by agent name; the control
            # plane's own /api/agents is a list. Take both.
            values = agents.values() if isinstance(agents, dict) else agents
            roles = {a.get("role") for a in values if isinstance(a, dict)}
            roles.discard(None)
            if roles:
                return sorted(roles)
        except Exception:
            continue
    return []


def main() -> None:
    roles = live_roles()
    if not roles:
        print("could not reach the company API")
        return
    print("live roster:", ", ".join(roles))
    print("Report Writer staffed:", "Report Writer" in roles)
    print()

    tmp = tempfile.mkdtemp(prefix="ac-probe-")
    bus = MessageBus(Path(tmp) / "messages.jsonl")
    for role in roles:
        bus.subscribe(role)
    store = TaskStore(Path(tmp) / "tasks.json")
    ctx = ToolContext(role="COO", company_id="probe", bus=bus, tasks=store,
                      state=_State(), meter=None, current_task_id=None)

    for target in ("Report Writer", "Categorizer", "Reconciler", "Copywriter"):
        out = asyncio.new_event_loop().run_until_complete(
            _create_subtask.fn({
                "parent_id": "no-such-task",
                "assigned_to": target,
                "title": "Probe",
                "spec": {"output_path": "probe.md"},
            }, ctx))
        if "error" in out:
            print(f"REFUSED  {target:<14} -> {out['error'][:120]}")
        else:
            print(f"accepted {target:<14} -> subtask {out.get('subtask_id')}")
    bus.close()


if __name__ == "__main__":
    main()
