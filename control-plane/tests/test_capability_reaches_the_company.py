"""The capability a model has must travel to the company.

v2.2.124. The catalog is the only place that knows what a model does --
``image-01`` renders an image, ``MiniMax-M3`` reasons. A Bot row's model
chain said only WHICH model, so the company -- which reads that row --
could not tell an image model from a reasoning model, and never handed
the Designer its ``image_generate`` tool.

So the control plane stamps the capability onto each chain entry when
the chain is written. The catalog is the ONE implementation of that
mapping: a model the catalog does not know gets NO capability, because a
capability nobody vouches for is not one.

These tests fail on the old code: the catalog had no capability lookup
and no stamper, and the bot create/update path wrote the chain through
untouched.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import catalog as catalog_mod  # noqa: E402


class TestTheCatalogKnowsWhatAModelDoes(unittest.TestCase):
    """The ONE answer to "what can this model do?"."""

    def test_the_image_model_is_an_image_model(self) -> None:
        self.assertEqual(catalog_mod.capability_for("image-01"), "image")

    def test_a_reasoning_model_is_not_an_image_model(self) -> None:
        self.assertEqual(catalog_mod.capability_for("MiniMax-M3"), "reasoning")

    def test_a_model_the_catalog_does_not_know_has_no_capability(self) -> None:
        """Nothing is invented for a model nobody vouches for."""
        self.assertEqual(catalog_mod.capability_for("gpt-from-the-future"), "")

    def test_every_image_model_in_the_catalog_really_is_one(self) -> None:
        """The lookup and the catalog cannot disagree."""
        for model in catalog_mod.CATALOG:
            self.assertEqual(
                catalog_mod.capability_for(model["model_id"]),
                model["capability"],
                f"{model['model_id']} is not what the catalog says it is")


class TestTheChainCarriesTheCapability(unittest.TestCase):
    """The chain is the company's sync channel, so it carries the fact."""

    def test_the_chain_carries_the_capability_of_each_model(self) -> None:
        stamped = catalog_mod.stamp_chain_capabilities(
            [{"model_id": "image-01", "prefer": "off"}])
        self.assertEqual(len(stamped), 1)
        self.assertEqual(stamped[0]["capability"], "image")

    def test_the_rest_of_the_entry_is_preserved(self) -> None:
        """The chain is the kernel's fallback list -- every other key the
        kernel reads has to survive."""
        stamped = catalog_mod.stamp_chain_capabilities([{
            "model_id": "MiniMax-M3", "prefer": "auto",
            "max_thinking_tokens": 4096}])
        self.assertEqual(stamped[0]["model_id"], "MiniMax-M3")
        self.assertEqual(stamped[0]["prefer"], "auto")
        self.assertEqual(stamped[0]["max_thinking_tokens"], 4096)
        self.assertEqual(stamped[0]["capability"], "reasoning")

    def test_a_model_the_catalog_does_not_know_gets_no_capability(self) -> None:
        stamped = catalog_mod.stamp_chain_capabilities(
            [{"model_id": "gpt-from-the-future", "prefer": "auto"}])
        self.assertNotIn("capability", stamped[0],
                         "a capability nobody vouches for is not one")

    def test_a_chain_that_is_not_a_chain_is_empty(self) -> None:
        self.assertEqual(catalog_mod.stamp_chain_capabilities(None), [])


class _BotRowCase(unittest.TestCase):
    """The bot create/update path, on a temp Bot table."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls._saved_db = os.environ.get("AGENT_CORP_BOT_DB")
        os.environ["AGENT_CORP_BOT_DB"] = str(Path(cls.tmp.name) / "bot.sqlite")

        import app.bot_models as bm

        bm._bot_engine = None
        bm._bot_SessionLocal = None
        bm.get_bot_engine()

        import app.v2_api as v2_api

        cls.v2_api = v2_api
        cls.bm = bm

    @classmethod
    def tearDownClass(cls) -> None:
        import app.bot_models as bm

        engine = getattr(bm, "_bot_engine", None)
        if engine is not None:
            engine.dispose()
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        if cls._saved_db is None:
            os.environ.pop("AGENT_CORP_BOT_DB", None)
        else:
            os.environ["AGENT_CORP_BOT_DB"] = cls._saved_db
        cls.tmp.cleanup()

    def _chain_of(self, bot_id: str) -> list[dict]:
        with self.bm.get_bot_session() as s:
            bot = s.query(self.bm.Bot).filter_by(id=bot_id).first()
            return list(bot.model_chain or [])


class TestTheBotRowCarriesTheCapability(_BotRowCase):
    def test_a_bot_created_with_an_image_model_carries_the_capability(self) -> None:
        """This is the shape the operator built through the Team view:
        the Designer with image-01 in its chain."""
        out = self.v2_api.create_bot({
            "name": "Designer",
            "sector": "design",
            "model_chain": [{"model_id": "image-01", "prefer": "off"}],
        })
        chain = self._chain_of(out["id"])
        self.assertEqual(chain[0]["model_id"], "image-01")
        self.assertEqual(chain[0]["capability"], "image",
                         "the company reads this row: without the stamp it "
                         "cannot tell an image model from a reasoning one")

    def test_a_bot_updated_with_an_image_model_carries_the_capability(self) -> None:
        """The live bots were written before the stamp existed, so the
        operator re-saves the chain -- that is the path that has to
        stamp it."""
        out = self.v2_api.create_bot({
            "name": "Designer",
            "sector": "design",
            "model_chain": [{"model_id": "MiniMax-M3", "prefer": "auto"}],
        })
        self.v2_api.update_bot(out["id"], {
            "model_chain": [{"model_id": "image-01", "prefer": "off"}],
        })
        chain = self._chain_of(out["id"])
        self.assertEqual(chain[0]["capability"], "image")

    def test_a_bot_that_keeps_its_chain_keeps_it_usable(self) -> None:
        """The chain is the kernel's fallback list -- a stamped chain is
        still a chain."""
        out = self.v2_api.create_bot({
            "name": "Copywriter",
            "model_chain": [{"model_id": "MiniMax-M3", "prefer": "auto",
                             "max_thinking_tokens": 2048}],
        })
        chain = self._chain_of(out["id"])
        self.assertEqual(chain[0]["model_id"], "MiniMax-M3")
        self.assertEqual(chain[0]["prefer"], "auto")
        self.assertEqual(chain[0]["max_thinking_tokens"], 2048)


if __name__ == "__main__":
    unittest.main()
