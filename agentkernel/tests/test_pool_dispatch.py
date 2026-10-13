"""Pool dispatch test: verify that when a role has N subscriber
instances, each message goes to the first idle instance, so multiple
subtasks can run in true parallel."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind


class TestPoolDispatch(unittest.IsolatedAsyncioTestCase):
    async def test_message_to_idle_instance(self):
        bus = MessageBus(Path("/tmp/test_pool_dispatch.jsonl"))
        q1 = bus.subscribe("Copywriter")
        q2 = bus.subscribe("Copywriter")
        q3 = bus.subscribe("Copywriter")

        # Send first message -> should go to one of them
        await bus.publish(Message.new("harness", "Copywriter", MessageKind.REQUEST, {"i": 1}))
        # all idle: pick first
        self.assertEqual(q1.qsize(), 1)
        self.assertEqual(q2.qsize(), 0)
        self.assertEqual(q3.qsize(), 0)

        # Second message: q1 busy, pick q2
        await bus.publish(Message.new("harness", "Copywriter", MessageKind.REQUEST, {"i": 2}))
        self.assertEqual(q1.qsize(), 1)
        self.assertEqual(q2.qsize(), 1)
        self.assertEqual(q3.qsize(), 0)

        # Third message: q1+q2 busy, pick q3
        await bus.publish(Message.new("harness", "Copywriter", MessageKind.REQUEST, {"i": 3}))
        self.assertEqual(q1.qsize(), 1)
        self.assertEqual(q2.qsize(), 1)
        self.assertEqual(q3.qsize(), 1)

        # Fourth message: all busy, broadcast to all
        await bus.publish(Message.new("harness", "Copywriter", MessageKind.REQUEST, {"i": 4}))
        self.assertEqual(q1.qsize(), 2)
        self.assertEqual(q2.qsize(), 2)
        self.assertEqual(q3.qsize(), 2)

        bus.close()

    async def test_single_subscriber_still_works(self):
        bus = MessageBus(Path("/tmp/test_pool_single.jsonl"))
        q = bus.subscribe("QC")
        await bus.publish(Message.new("harness", "QC", MessageKind.REQUEST, {"x": 1}))
        self.assertEqual(q.qsize(), 1)
        bus.close()

    async def test_reply_still_routes_to_inbox(self):
        """A response from a worker should still be routed to the
        CEO's inbox, not consumed by an empty pool pick."""
        bus = MessageBus(Path("/tmp/test_pool_reply.jsonl"))
        ceo_q = bus.subscribe("CEO")
        worker_q1 = bus.subscribe("Copywriter")
        worker_q2 = bus.subscribe("Copywriter")

        # Worker replies to CEO
        await bus.publish(Message.new("Copywriter", "CEO", MessageKind.RESPONSE, {"v": "p"}))
        self.assertEqual(ceo_q.qsize(), 1)
        self.assertEqual(worker_q1.qsize(), 0)
        self.assertEqual(worker_q2.qsize(), 0)
        bus.close()


if __name__ == "__main__":
    unittest.main()
