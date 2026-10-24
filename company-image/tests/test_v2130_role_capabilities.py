"""A capability must reach the ROLE that OWNS the work (v2.2.130).

The company image computed ONE company-wide capability set -- the
config's capabilities UNION the enabled bots' stamped model chains --
and handed the SAME set to EVERY agent's ``AgentConfig.capabilities``.
So the Sales agent held ``image_generate``.

Live symptom: on the Marigold Press cover job the Sales agent -- asked
for a scope VERDICT -- rendered the cover artwork instead of answering,
and the job stalled until a watchdog papered over it.

The rule is the role's JOB, and the role cards already say what each
role produces (``designer.yaml``: "Produces the visual asset
deliverable: rendered images, and videos when the company has a video
model"; ``copywriter.yaml``: "Writes finished marketing copy"). The
CEO, CFO, COO, QC and Sales reason and judge; they produce no artifact,
so they get no image, video or tts tool.

These tests fail on the old code: the company image had no per-role
filter at all, so every agent received the company's whole capability
set.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "agentkernel"))

from agentkernel.tools import capability_tools_for  # noqa: E402


def _load_company():
    """The company container's module, loaded the way the container runs it.

    It is loaded from its FILE, not as a package: the control plane's
    package is also called ``app``, and the company image's own ``app``
    package has no ``bot_models`` in it.
    """
    path = REPO_ROOT / "company-image" / "app" / "main.py"
    spec = importlib.util.spec_from_file_location("company_image_main", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _BotTable:
    """The Bot table the company reads, on a temp file."""

    def __init__(self, tmp: str) -> None:
        self.path = Path(tmp) / "bot.sqlite"
        con = sqlite3.connect(str(self.path))
        con.execute(
            "CREATE TABLE bot (id TEXT PRIMARY KEY, name TEXT, sector TEXT, "
            "enabled INTEGER, model_chain TEXT, thinking_mode_override TEXT)")
        con.commit()
        con.close()
        self._saved = os.environ.get("AGENT_CORP_BOT_DB")
        os.environ["AGENT_CORP_BOT_DB"] = str(self.path)

    def add(self, bot_id: str, chain: list[dict], sector: str = "design",
            enabled: bool = True) -> None:
        con = sqlite3.connect(str(self.path))
        con.execute(
            "INSERT INTO bot (id, name, sector, enabled, model_chain, "
            "thinking_mode_override) VALUES (?, ?, ?, ?, ?, ?)",
            (bot_id, bot_id, sector, 1 if enabled else 0,
             json.dumps(chain), "auto"))
        con.commit()
        con.close()

    def close(self) -> None:
        if self._saved is None:
            os.environ.pop("AGENT_CORP_BOT_DB", None)
        else:
            os.environ["AGENT_CORP_BOT_DB"] = self._saved


class _CompanyCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.company = _load_company()
        self.bots = _BotTable(self.tmp.name)
        self.addCleanup(self.bots.close)

    def _company_capabilities(self, config_caps: dict | None = None) -> dict:
        """What the company HAS -- the company-wide view."""
        return self.company._company_capabilities(
            config_caps or {}, self.company._bot_rows())

    def _role_capabilities(self, role: str, company_caps: dict) -> dict:
        """What ONE role gets -- the per-hand view."""
        return self.company._role_capabilities(role, company_caps)

    def _tool_names(self, role: str, caps: dict) -> set[str]:
        return {t.name for t in capability_tools_for(role, caps)}


class TestTheCapabilityReachesTheRoleThatOwnsTheWork(_CompanyCase):
    def test_the_company_still_has_the_image_model(self) -> None:
        """The company-level view is unchanged -- the control plane's
        provider panel shows what the company bought."""
        self.bots.add("designer", [{"model_id": "image-01", "prefer": "off",
                                    "capability": "image"}])
        caps = self._company_capabilities({"reasoning": ["MiniMax-M3"]})
        self.assertIn("image-01", caps.get("image", []))

    def test_the_designer_gets_the_image_tool(self) -> None:
        """The whole image product depends on this one line."""
        self.bots.add("designer", [{"model_id": "image-01", "prefer": "off",
                                    "capability": "image"}])
        company = self._company_capabilities({"reasoning": ["MiniMax-M3"]})
        designer = self._role_capabilities("Designer", company)
        self.assertIn("image-01", designer.get("image", []))
        self.assertIn("image_generate", self._tool_names("Designer", designer))

    def test_the_sales_agent_gets_no_image_tool(self) -> None:
        """THE BUG. Sales prices and vets; it does not draw.

        On the live cover job the Sales agent rendered the artwork
        instead of answering, and the job stalled.
        """
        self.bots.add("designer", [{"model_id": "image-01", "prefer": "off",
                                    "capability": "image"}])
        company = self._company_capabilities({"reasoning": ["MiniMax-M3"]})
        sales = self._role_capabilities("Sales", company)
        self.assertNotIn("image", sales)
        self.assertNotIn("video", sales)
        self.assertNotIn("tts", sales)
        names = self._tool_names("Sales", sales)
        self.assertNotIn("image_generate", names)
        self.assertNotIn("video_generate", names)
        self.assertNotIn("tts_generate", names)

    def test_the_per_agent_capability_set_differs_by_role(self) -> None:
        """Two agents of the same company, one company-wide set: the
        sets they are handed are NOT the same."""
        self.bots.add("designer", [{"model_id": "image-01", "prefer": "off",
                                    "capability": "image"}])
        company = self._company_capabilities({"reasoning": ["MiniMax-M3"]})
        designer = self._role_capabilities("Designer", company)
        sales = self._role_capabilities("Sales", company)
        self.assertNotEqual(designer, sales)
        self.assertEqual(designer.get("image"), ["image-01"])
        self.assertNotIn("image", sales)

    def test_every_role_without_an_artifact_gets_no_media(self) -> None:
        """CEO, CFO, COO, QC and Sales hold no media capability."""
        self.bots.add("designer", [{"model_id": "image-01", "prefer": "off",
                                    "capability": "image"}])
        company = self._company_capabilities({"reasoning": ["MiniMax-M3"]})
        owned = {role: self._role_capabilities(role, company)
                 for role in ("CEO", "CFO", "COO", "QC", "Sales")}
        for role, caps in owned.items():
            with self.subTest(role=role):
                for bucket in ("image", "video", "tts"):
                    self.assertNotIn(bucket, caps)

    def test_the_copywriter_reasons_but_does_not_render(self) -> None:
        self.bots.add("designer", [{"model_id": "image-01", "prefer": "off",
                                    "capability": "image"}])
        company = self._company_capabilities({"reasoning": ["MiniMax-M3"]})
        caps = self._role_capabilities("Copywriter", company)
        self.assertEqual(caps.get("reasoning"), ["MiniMax-M3"])
        self.assertNotIn("image", caps)

    def test_a_company_with_no_image_model_gives_nobody_the_image_tool(self) -> None:
        """The other half: no capability is invented."""
        self.bots.add("designer", [{"model_id": "MiniMax-M3", "prefer": "auto",
                                    "capability": "reasoning"}])
        company = self._company_capabilities({"reasoning": ["MiniMax-M3"]})
        owned = {role: self._role_capabilities(role, company)
                 for role in ("Designer", "Sales", "Copywriter")}
        for role, caps in owned.items():
            with self.subTest(role=role):
                self.assertNotIn("image", caps)

    def test_the_agent_config_is_built_from_the_per_role_set(self) -> None:
        """Guard against the wiring being edited out.

        The company image must not hand the company-wide set to every
        agent again.
        """
        src = (REPO_ROOT / "company-image" / "app" / "main.py").read_text(
            encoding="utf-8")
        self.assertIn("_role_capabilities(role, caps)", src)
        self.assertIn("capabilities_for_role", src)

    def test_the_company_view_is_kept(self) -> None:
        """The control plane's provider panel reads the company-level
        view, so the derivation must survive."""
        src = (REPO_ROOT / "company-image" / "app" / "main.py").read_text(
            encoding="utf-8")
        self.assertIn("def _company_capabilities(", src)
        self.assertIn("def _chain_capabilities(", src)


if __name__ == "__main__":
    unittest.main()
