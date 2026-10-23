"""The company's capabilities must follow its bots.

v2.2.124. The company config's ``capabilities`` were written ONCE, when
the company was created. An operator who later put an image model on a
bot -- through the product's own Team view -- bought nothing: the
company never heard of it, so the Designer was never handed
``image_generate`` and the render could not happen.

The Bot table is already the company's sync channel -- the company reads
it -- so the capability travels WITH the chain: the control plane stamps
it (the catalog is the only place that knows what a model does) and the
company reads it from the row it already reads.

These tests fail on the old code: the company read its config and
nothing else, so a bot with an image model in its chain bought no image
tool at all.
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

    def _capabilities(self, config_caps: dict | None = None) -> dict:
        """The capabilities the company derives -- config plus bots."""
        return self.company._company_capabilities(
            config_caps or {}, self.company._bot_rows())

    def _tool_names(self, caps: dict) -> set[str]:
        return {t.name for t in capability_tools_for("Designer", caps)}


class TestTheCompanyFollowsItsBots(_CompanyCase):
    def test_a_bot_with_an_image_model_gives_the_designer_the_tool(self) -> None:
        """The operator put image-01 on the Designer through the Team
        view. The Designer must get the tool that renders."""
        self.bots.add("designer", [{"model_id": "image-01", "prefer": "off",
                                    "capability": "image"}])
        caps = self._capabilities({"reasoning": ["MiniMax-M3"]})
        self.assertIn("image-01", caps.get("image", []),
                      "the company never heard of the image model")
        self.assertIn("image_generate", self._tool_names(caps))

    def test_a_bot_with_no_image_model_leaves_the_image_tool_away(self) -> None:
        """No capability is invented."""
        self.bots.add("designer", [{"model_id": "MiniMax-M3", "prefer": "auto",
                                    "capability": "reasoning"}])
        caps = self._capabilities({"reasoning": ["MiniMax-M3"]})
        self.assertNotIn("image", caps)
        self.assertNotIn("image_generate", self._tool_names(caps))

    def test_a_disabled_bot_buys_nothing(self) -> None:
        """A bot the operator turned off is not a capability."""
        self.bots.add("designer", [{"model_id": "image-01", "prefer": "off",
                                    "capability": "image"}], enabled=False)
        caps = self._capabilities({"reasoning": ["MiniMax-M3"]})
        self.assertNotIn("image_generate", self._tool_names(caps))

    def test_a_company_born_with_an_image_model_keeps_it(self) -> None:
        """The union does not take anything away."""
        self.bots.add("designer", [{"model_id": "MiniMax-M3", "prefer": "auto",
                                    "capability": "reasoning"}])
        caps = self._capabilities({"reasoning": ["MiniMax-M3"],
                                    "image": ["seedream-4-0"]})
        self.assertIn("seedream-4-0", caps.get("image", []))
        self.assertIn("image_generate", self._tool_names(caps))

    def test_a_chain_written_before_the_stamp_does_not_break_the_company(self) -> None:
        """The live bots were written before the stamp existed. Their
        chain must still read, and must not invent a capability."""
        self.bots.add("designer", [{"model_id": "image-01", "prefer": "off"}])
        caps = self._capabilities({"reasoning": ["MiniMax-M3"]})
        self.assertIn("reasoning", caps)
        self.assertNotIn("image", caps,
                         "a chain with no stamped capability must not be "
                         "read as one")
        self.assertNotIn("image_generate", self._tool_names(caps))

    def test_a_company_with_no_bots_at_all_still_works(self) -> None:
        caps = self._capabilities({"reasoning": ["MiniMax-M3"]})
        self.assertEqual(caps.get("reasoning"), ["MiniMax-M3"])
        self.assertNotIn("image_generate", self._tool_names(caps))


if __name__ == "__main__":
    unittest.main()
