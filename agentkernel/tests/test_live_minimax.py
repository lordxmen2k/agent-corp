"""LIVE e2e test: drive one company through the full 7-agent kernel
using the REAL MiniMax API. Requires MINIMAX_API_KEY in env.

This is the test that proves the system actually works end-to-end with
the real 428B MoE model — no mock. Run it after setting the key:

    export MINIMAX_API_KEY=sk-cp-...
    python3 -m unittest tests.test_live_minimax -v

What it does:
  1. Boots the real agentkernel (in-process, no Docker)
  2. Spawns all 7 agents (CEO/CFO/COO/Designer/Copywriter/QC/Sales)
  3. Submits one job: "Write 3 email subject lines for a SaaS free trial"
  4. Lets the real MiniMax-M3 model drive the loop
  5. Asserts the task reaches DELIVERED within budget

If the API key is dead, this test will skip with a clear message.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.meter import Meter
from agentkernel.model_client import RealModelClient
from agentkernel.task import Task, TaskState
from agentkernel.task_store import TaskStore


def _has_valid_key() -> bool:
    """Quick check: hit the API with the current key. If 200, proceed."""
    import urllib.request
    req = urllib.request.Request(
        "https://api.minimax.io/v1/chat/completions",
        method="POST",
        headers={
            "Authorization": f"Bearer {os.environ.get('MINIMAX_API_KEY', '')}",
            "Content-Type": "application/json",
        },
        data=json.dumps({
            "model": "MiniMax-M3",
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 8,
        }).encode(),
    )
    import ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=30) as r:
            return r.status == 200
    except Exception as e:
        print(f"  [key check failed: {e}]")
        return False


class TestLiveMiniMax(unittest.TestCase):
    """One company, real MiniMax-M3 model, end-to-end."""

    @classmethod
    def setUpClass(cls):
        cls.key = os.environ.get("MINIMAX_API_KEY", "")
        cls.key_works = bool(cls.key) and _has_valid_key()
        if not cls.key_works:
            print("\n[test_live_minimax] SKIP: no valid MINIMAX_API_KEY in env")
        else:
            print(f"\n[test_live_minimax] key ends in ...{cls.key[-6:]} — verified live")

    def test_one_company_delivers_via_real_model(self):
        if not self.key_works:
            self.skipTest("MINIMAX_API_KEY missing or invalid (HTTP 401)")

        async def go():
            td = Path(tempfile.mkdtemp(prefix="acp-live-"))
            cid = "live-co"
            (td / cid).mkdir(parents=True, exist_ok=True)
            (td / cid / "company.json").write_text(json.dumps({
                "id": cid, "name": "Live Test Co", "tagline": "Real model e2e",
                "type": "marketing_agency",
                "personas": [{"name": "SMB owner", "description": "Watches every dollar"}],
                "guardrails": ["factual claims", "no competitor logos"],
                "capabilities": {"reasoning": ["MiniMax-M3"]},
            }))
            bus = MessageBus(td / cid / "messages.jsonl")
            tasks = TaskStore(td / cid / "tasks.json")
            meter = Meter(td / cid / "meter.json")
            client = RealModelClient()

            roles = ["CEO", "CFO", "COO", "Designer", "Copywriter", "QC", "Sales"]
            inboxes: dict[str, asyncio.Queue[Message]] = {}
            agents: dict[str, Agent] = {}
            for role in roles:
                inboxes[role] = bus.subscribe(role)
                cfg = AgentConfig(
                    role=role, company_id=cid, system_prompt="",
                    inbox=inboxes[role],
                    preferred_model="MiniMax-M3",
                    max_iterations=50,
                    capabilities={"reasoning": ["MiniMax-M3"]},
                )
                agents[role] = Agent(cfg, bus, tasks, meter, client)

            brief = "Write 3 email subject lines for a SaaS free trial campaign"
            t = Task.new(title=brief, spec={"brief": brief}, created_by="OWNER")
            t.id = "ROOT"
            tasks.save(t)
            await bus.publish(Message.new("OWNER", "CEO", MessageKind.REQUEST, {
                "title": brief, "spec": t.spec, "task_id": t.id,
            }))

            # Drive until DELIVERED or 5 min timeout
            iterations = 0
            delivered = False
            trace = []
            deadline = asyncio.get_event_loop().time() + 300  # 5 min
            while asyncio.get_event_loop().time() < deadline:
                iterations += 1
                made_progress = False
                for role in roles:
                    while inboxes[role].qsize() > 0:
                        m = inboxes[role].get_nowait()
                        if m.body.get("task_id") and not agents[role].current_task_id:
                            agents[role].current_task_id = m.body["task_id"]
                        made_progress = True
                        try:
                            result = await agents[role].think_and_act(m)
                        except Exception as e:
                            trace.append(f"  EXC {role}: {type(e).__name__}: {e}")
                            continue
                        for nm in result.new_messages:
                            await bus.publish(nm)
                current = tasks.get(t.id)
                if current and current.state == TaskState.DELIVERED:
                    delivered = True
                    trace.append(f"=== DELIVERED at iter {iterations} ===")
                    break
                if not made_progress:
                    trace.append(f"=== no progress at iter {iterations} ===")
                    break

            log = bus.replay(limit=200)
            print("\n=== Live MiniMax E2E Trace ===")
            for line in trace:
                print(line)
            print(f"  Task: {tasks.get(t.id).state.value if tasks.get(t.id) else '?'}")
            print(f"  Total tokens: {meter.total_tokens}")
            print(f"  Roles that sent: {sorted({m.from_role for m in log})}")
            print(f"  Total messages: {len(log)}")
            bus.close()

            self.assertTrue(delivered,
                           f"Live MiniMax test: task did not reach DELIVERED in {iterations} iters")
            self.assertGreater(meter.total_tokens, 0)
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
