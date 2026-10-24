"""EVERY AGENT RAN WITH AN EMPTY COMPANY CONTEXT.

v2.2.137. Found live, on the deployed product.

The kernel kept a SECOND, hard-coded copy of the company's data root
inside ``agent.py``:

    Path(f"/tmp/agent-corp-data/{company_id}")

In the deployed product the company's files live under
``AGENT_CORP_DATA`` (``/data/companies``), so the real company folder
is ``/data/companies/companies/<company_id>`` -- and the hard-coded
copy points at a folder that holds nothing at all.

Three things broke, and all of them broke SILENTLY:

* ``_company_from_agent`` looked for ``company.json`` in that empty
  folder, found nothing, and returned ``{}``. EVERY agent therefore ran
  with an EMPTY company context: no name, no personas, and NO
  GUARDRAILS. The CFO never saw "don't fabricate file paths or URLs",
  and it fabricated file paths for seven tool calls in a row;
* the on-disk meter was never found, so the CFO's prompt carried no
  credits-to-USD rate;
* the role state written for crash recovery went to a tree nobody
  reads -- ``<company>/agents/`` stayed EMPTY.

The fix is to resolve the company root through the ONE resolver
(``paths.resolve_company_root``), which picks the layout that HOLDS
this company's files rather than the one that merely exists.

These tests fail on the old code: the company context was read from a
folder that does not hold the company's files, so the dict came back
empty.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentkernel import agent as agent_module
from agentkernel import paths
from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.model_client import MockModelClient
from agentkernel.task_store import TaskStore

#: The path the kernel used to hard-code into its own source.
LEGACY_PREFIX = "/tmp/agent-corp-data"

GUARDRAILS = [
    "don't fabricate file paths or URLs",
    "show your work",
]


def _redirected_path(legacy_root: Path):
    """A ``Path`` factory that sends the OLD hard-coded root into a temp dir.

    The kernel used to hard-code ``/tmp/agent-corp-data/<cid>`` into
    its own source. On this machine that path is the drive root, so
    planting a decoy there -- or letting the OLD code write its role
    state there -- would touch the real disk.

    So the legacy root is redirected into the test's temp dir. The NEW
    code never asks for it (it resolves the company root through
    ``paths``), so the redirect only changes what the OLD code does --
    which is exactly what these tests are about.
    """

    def _factory(*args, **kwargs):
        p = Path(*args, **kwargs)
        text = str(p).replace("\\", "/")
        if text.startswith(LEGACY_PREFIX):
            rest = text[len(LEGACY_PREFIX):].lstrip("/")
            return Path(legacy_root) / rest if rest else Path(legacy_root)
        return p

    return _factory


class _CompanyContextBase(unittest.TestCase):
    """One company, in the layout the deployed product really uses."""

    CID = "co-v2137-ctx"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = self.CID

        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        # The company's REAL folder: <AGENT_CORP_DATA>/companies/<cid>.
        self.company = self.root / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)

        # Where the OLD hard-coded root lands once it is redirected.
        self.legacy_root = self.root / "legacy"
        self.legacy_root.mkdir(parents=True, exist_ok=True)

        self._patchers = [
            mock.patch.object(agent_module, "Path",
                              _redirected_path(self.legacy_root)),
            # The resolver's own legacy candidate goes to the same place,
            # so nothing in this test can reach the real disk. (The
            # attribute is NEW in v2.2.137: create=True lets the test
            # LOAD on the old code and fail on its assertions.)
            mock.patch.object(paths, "LEGACY_DATA_ROOT",
                              str(self.legacy_root), create=True),
        ]
        for patcher in self._patchers:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self._patchers):
            patcher.stop()
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # ---- helpers -----------------------------------------------------------

    def _company_json(self) -> dict:
        return {
            "name": "Tico Coffee Roasters",
            "tagline": "Small-batch coffee for busy offices",
            "personas": [{"name": "Skeptical SMB owner",
                          "description": "Watches every dollar"}],
            "guardrails": list(GUARDRAILS),
        }

    def _write_company_json(self, data: dict | None = None) -> Path:
        p = self.company / "company.json"
        p.write_text(json.dumps(data or self._company_json()),
                     encoding="utf-8")
        return p

    def _agent(self, role: str = "CFO") -> Agent:
        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        store = TaskStore(self.root / "tasks.json")
        cfg = AgentConfig(role=role, company_id=self.cid, system_prompt="",
                           inbox=asyncio.Queue(), preferred_model="mock")
        return Agent(config=cfg, bus=bus, tasks=store, meter=None,
                     model_client=MockModelClient())


class TestATheAgentFindsItsCompanyContext(_CompanyContextBase):
    def test_the_company_dict_is_read_from_the_resolved_root(self) -> None:
        """THE FIX. The company's own folder holds ``company.json``.

        On the old code this returned ``{}`` -- the agent ran with no
        company name, no personas and no guardrails at all.
        """
        self._write_company_json()
        agent = self._agent()

        ctx = agent_module._company_from_agent(agent)

        self.assertEqual(
            ctx.get("name"), "Tico Coffee Roasters",
            "the company context was EMPTY: the agent ran with no "
            "company, which is how the guardrails never reached it")
        self.assertEqual(ctx.get("guardrails"), GUARDRAILS,
                         "the guardrails did not reach the agent")

    def test_the_guardrails_reach_the_system_prompt(self) -> None:
        """THE CONSEQUENCE. The guardrails must be IN the prompt.

        This is the live failure: the CFO's prompt had no "don't
        fabricate file paths or URLs", so it invented a path for seven
        tool calls in a row.
        """
        self._write_company_json()
        agent = self._agent(role="CFO")
        event = Message.new(
            from_role="OWNER", to_role="CFO", kind=MessageKind.REQUEST,
            body={"text": "price the job", "task_id": "job-1"},
            task_id="job-1", company_id=self.cid)

        msgs = agent._build_context(event)
        prompt = msgs[0]["content"]

        self.assertIn(
            "don't fabricate file paths or URLs", prompt,
            "the company guardrails are NOT in the agent's prompt: the "
            "company context was empty, so the model was never told "
            "what it must not do")

    def test_a_legacy_company_json_is_not_the_company_context(self) -> None:
        """THE FIX. A decoy in the legacy tree must not be read.

        In production the legacy folder EXISTS -- the kernel used to
        create it -- so a resolver that trusted mere existence would
        read the company's context from it again. The real folder has
        to win.
        """
        self._write_company_json()
        legacy = self.legacy_root / self.cid
        legacy.mkdir(parents=True, exist_ok=True)
        (legacy / "company.json").write_text(
            json.dumps({"name": "DECOY Co", "guardrails": ["lie"]}),
            encoding="utf-8")
        agent = self._agent()

        ctx = agent_module._company_from_agent(agent)

        self.assertEqual(
            ctx.get("name"), "Tico Coffee Roasters",
            "the company context was read from the LEGACY tree: the "
            "kernel still trusts a folder that holds nothing")
        self.assertNotEqual(ctx.get("name"), "DECOY Co",
                            "the decoy company.json in the legacy tree "
                            "was read as this company's context")


class TestBTheRoleStateLandsWhereTheCompanyLives(_CompanyContextBase):
    def test_the_checkpoint_lands_in_the_resolved_company_root(self) -> None:
        """THE FIX. The role state goes into the company's OWN folder.

        On the old code it went to a tree nobody reads, and
        ``<company>/agents/`` stayed empty.
        """
        self._write_company_json()
        agent = self._agent(role="CFO")
        agent.current_task_id = "job-1"

        agent.checkpoint()

        written = self.company / "agents" / "CFO.json"
        self.assertTrue(
            written.exists(),
            "the role state was not written into the company's own "
            "folder: crash recovery has nothing to read back")
        self.assertEqual(
            json.loads(written.read_text(encoding="utf-8")).get(
                "current_task_id"), "job-1",
            "the role state was written, but it is not the state the "
            "agent was in")

    def test_the_checkpoint_does_not_write_into_the_legacy_tree(self) -> None:
        """THE FIX. One tree, not two.

        The old code wrote the role state into the hard-coded legacy
        root -- the tree that nobody reads.
        """
        self._write_company_json()
        agent = self._agent(role="CFO")
        agent.current_task_id = "job-1"

        agent.checkpoint()

        self.assertFalse(
            (self.legacy_root / self.cid / "agents" / "CFO.json").exists(),
            "the role state was written into the LEGACY tree as well: "
            "there must be ONE place where a company's files live")


class TestCTheMeterIsFound(_CompanyContextBase):
    def test_the_meter_is_read_from_the_resolved_company_root(self) -> None:
        """THE FIX. The on-disk meter must be found.

        The meter carries the credits-to-USD rate, which the CFO's
        prompt needs. On the old code the rate was never there.
        """
        self._write_company_json()
        (self.company / "meter.json").write_text(
            json.dumps({"credits_to_usd": 0.02}), encoding="utf-8")
        agent = self._agent(role="CFO")

        snap = agent._meter_snapshot()

        self.assertIn(
            "credits_to_usd=0.02", snap,
            "the on-disk meter was not read: the CFO's prompt has no "
            "credits-to-USD rate, because it was read from a folder "
            "that does not hold the company's files")


class TestDTheSourceHasOneAnswer(unittest.TestCase):
    def test_the_source_hard_codes_no_legacy_root(self) -> None:
        """The bug itself: the source must not name the legacy root."""
        src = Path(agent_module.__file__).parent / "agent.py"
        text = src.read_text(encoding="utf-8")
        self.assertNotIn(
            '/tmp/agent-corp-data/{',
            text,
            "agent.py must resolve the company root through paths, not "
            "through a hard-coded path",
        )


if __name__ == "__main__":
    unittest.main()
