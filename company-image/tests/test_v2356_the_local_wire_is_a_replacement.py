"""THE ROLE'S CHAIN DOES NOT PULL IN THE LOCAL WIRE.

v2.2.356. The kernel's rule changed: the local wire is a REPLACEMENT,
not a fallback -- it is added to a chain only when that chain has no
wired provider left.

The company composes the chain a role uses, so the company is where
the rule reaches the runtime. And the company had a second half to the
rule: the role's PREFERRED model is what the client tries first, so it
counts as one of the role's providers. A role whose Bot carries no
chain at all still has a preferred model, and while the cloud is
enabled that model IS a provider -- so the local wire must not be
handed to that role as a backstop.

These tests fail on the old tree, and they fail on an ASSERTION.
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

CLOUD = "MiniMax-M3.1-Flash"
LOCAL_MODEL = "Ornith-1.5-9B-Q6_K.gguf"
LOCAL = "custom:" + LOCAL_MODEL

_WIRE_ENV = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "CUSTOM_API_KEY",
    "CUSTOM_BASE_URL",
    "CUSTOM_PROBE_MODEL",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "COMPANY_ID",
)


def _load_company():
    """The company container's module, loaded the way the container runs it.

    It is loaded from its FILE, not as a package: the control plane's
    package is also called ``app``, and the company image's own ``app``
    package has no ``bot_models`` in it.

    A tree where the module cannot even be loaded returns the error
    instead of raising it: the test then fails on an assertion that
    says what is missing.
    """
    path = REPO_ROOT / "company-image" / "app" / "main.py"
    spec = importlib.util.spec_from_file_location("company_image_main", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as e:  # noqa: BLE001 - the reason is the message
        return None, e
    return module, None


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

    def add(self, bot_id: str, chain: list[dict], sector: str = "writing",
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
        self._saved = {k: os.environ.get(k) for k in _WIRE_ENV}
        for name in _WIRE_ENV:
            os.environ.pop(name, None)
        self.addCleanup(self._restore_env)
        self.bots = _BotTable(self.tmp.name)
        self.addCleanup(self.bots.close)
        self.company, self.error = _load_company()

    def _restore_env(self) -> None:
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _company(self):
        """The company runtime.

        On a tree without the rule the runtime cannot even be loaded,
        and the failure has to be an ASSERTION that says why.
        """
        self.assertIsNotNone(
            self.company,
            "the company runtime did not load: %s: %s"
            % (type(self.error).__name__, self.error))
        return self.company

    def _wire(self, **overrides: str | None) -> None:
        for name, value in overrides.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _chain(self, role: str = "Copywriter") -> list[str]:
        company = self._company()
        chain, _thinking = company._bot_chain_and_thinking(role)
        return [str(entry.get("model_id") or "") for entry in chain]


class TestTheRoleChainDoesNotPullInTheLocalWire(_CompanyCase):
    def setUp(self) -> None:
        super().setUp()
        # The operator's chain: the cloud, and nothing else.
        self.bots.add("writer", [{"model_id": CLOUD, "prefer": "auto"}])

    def test_both_enabled_the_cloud_links_are_the_whole_chain(self) -> None:
        """While the cloud is enabled it is the only provider. The local
        wire is not in the chain, so a cloud failure is loud."""
        self._wire(MINIMAX_API_KEY="cloud-key",
                   CUSTOM_API_KEY="local-key",
                   CUSTOM_BASE_URL="http://local.test/v1",
                   CUSTOM_PROBE_MODEL=LOCAL_MODEL)
        self.assertEqual([CLOUD], self._chain())

    def test_only_local_the_cloud_link_is_gone(self) -> None:
        """The operator switched the cloud off. The role talks to the
        local model, because it is the only model that is wired."""
        self._wire(MINIMAX_API_KEY=None,
                   CUSTOM_API_KEY="local-key",
                   CUSTOM_BASE_URL="http://local.test/v1",
                   CUSTOM_PROBE_MODEL=LOCAL_MODEL)
        self.assertEqual([LOCAL], self._chain())

    def test_only_cloud_there_is_no_local_link(self) -> None:
        """The operator switched the local wire off. The chain is the
        cloud's, and there is nothing else in it."""
        self._wire(MINIMAX_API_KEY="cloud-key",
                   CUSTOM_API_KEY=None,
                   CUSTOM_BASE_URL=None,
                   CUSTOM_PROBE_MODEL=None)
        self.assertEqual([CLOUD], self._chain())

    def test_the_role_prefers_the_first_model_of_its_chain(self) -> None:
        """The preferred model is the chain's first link -- so with the
        cloud off it is the local model, not the cloud."""
        company = self._company()
        self._wire(MINIMAX_API_KEY=None,
                   CUSTOM_API_KEY="local-key",
                   CUSTOM_BASE_URL="http://local.test/v1",
                   CUSTOM_PROBE_MODEL=LOCAL_MODEL)
        chain, _thinking = company._bot_chain_and_thinking("Copywriter")
        self.assertTrue(chain)
        self.assertEqual(LOCAL, chain[0]["model_id"])

    def test_a_role_with_no_chain_is_not_handed_the_local_wire(self) -> None:
        """The Bot carries no chain, but the role still has a PREFERRED
        model -- and while the cloud is enabled that model is a
        provider. The local wire must not be handed to the role as a
        backstop."""
        # The Bot table is the company's: clear it, so the role finds
        # the Bot that carries no chain.
        con = sqlite3.connect(str(self.bots.path))
        con.execute("DELETE FROM bot")
        con.commit()
        con.close()
        self.bots.add("empty", [], sector="writing")
        self._wire(MINIMAX_API_KEY="cloud-key",
                   CUSTOM_API_KEY="local-key",
                   CUSTOM_BASE_URL="http://local.test/v1",
                   CUSTOM_PROBE_MODEL=LOCAL_MODEL)
        self.assertEqual([], self._chain())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
