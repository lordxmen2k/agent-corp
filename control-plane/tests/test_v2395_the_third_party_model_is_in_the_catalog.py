"""THE THIRD-PARTY MODEL IS A MODEL THE CUSTOMER CAN PICK.

v2.2.395. The MiniMax wire serves a third-party model, ``DeepSeek-Flash``
(DeepSeek V4.1 Flash, 1214), verified against the provider's own
``GET /v1/models`` on the deployed product.

THE DEFECT

The catalog listed every model the operator may pick, and it did not
list this one. So:

* the create-company route refused it (``unknown model``);
* ``stamp_chain_capabilities`` left a chain entry that named it with NO
  capability, and a capability nobody vouches for is not a capability a
  role may rely on;
* the cost helpers had no price for it, so a job run on it would be
  metered at zero.

A model the provider serves and the catalog does not know is a model the
operator cannot choose.

THE TRAP THIS TEST PINS

``DeepSeek-Flash-1214`` is the CHECKPOINT name. The wire serves
``DeepSeek-Flash``. Asking the wire for the checkpoint name comes back
unknown model -- the failure the catalog already records for
``MiniMax-M3-priority``, which was asked 4,303 times and failed 4,303
times. The catalog must carry the served id and must not carry the
checkpoint name.

These tests fail on the old tree: ``by_id("DeepSeek-Flash")`` is None.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import catalog as catalog_mod  # noqa: E402

SERVED_ID = "DeepSeek-Flash"
CHECKPOINT_NAME = "DeepSeek-Flash-1214"


class TestTheThirdPartyModelIsPickable(unittest.TestCase):
    def test_the_catalog_knows_the_id_the_wire_serves(self) -> None:
        entry = catalog_mod.by_id(SERVED_ID)
        self.assertIsNotNone(
            entry,
            "the MiniMax wire serves %s and the catalog does not list it: "
            "a model the provider serves and the catalog does not know is "
            "a model the operator cannot pick" % SERVED_ID)
        self.assertEqual(entry.get("provider"), "minimax")
        self.assertEqual(entry.get("capability"), "reasoning")

    def test_its_capability_travels_with_a_chain(self) -> None:
        chain = catalog_mod.stamp_chain_capabilities([{"model_id": SERVED_ID}])
        self.assertEqual(
            chain[0].get("capability"), "reasoning",
            "an unstamped entry contributes no capability to the company")

    def test_it_is_a_reasoning_model_with_a_price(self) -> None:
        entry = catalog_mod.by_id(SERVED_ID) or {}
        self.assertTrue(entry.get("reasoning_supported"))
        self.assertGreater(
            float(entry.get("output_per_1m") or 0.0), 0.0,
            "a model with no price is metered at zero")

    def test_the_checkpoint_name_is_not_an_id(self) -> None:
        self.assertIsNone(
            catalog_mod.by_id(CHECKPOINT_NAME),
            "the wire serves %s, not the checkpoint name; listing the "
            "checkpoint name would let an operator pick a model nobody "
            "serves" % SERVED_ID)


if __name__ == "__main__":
    unittest.main()
