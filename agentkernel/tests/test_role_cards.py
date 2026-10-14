"""Tests for v3.7 role cards."""
import unittest

from agentkernel.role_cards import (
    load_catalog, get_card, list_roles, render_worker_prompt,
    render_roster_block, render_roster_names,
)


class TestRoleCards(unittest.TestCase):
    def setUp(self):
        # Clear the cache so we pick up the YAML files fresh
        from agentkernel.role_cards import _CACHE
        _CACHE.clear()

    def test_catalog_loads(self):
        cat = load_catalog()
        self.assertGreater(len(cat), 0)
        # Should have at least Copywriter and Designer
        self.assertIn("Copywriter", cat)
        self.assertIn("Designer", cat)

    def test_card_has_required_fields(self):
        card = get_card("Copywriter")
        self.assertIsNotNone(card)
        self.assertEqual(card["role"], "Copywriter")
        self.assertEqual(card["kind"], "worker")
        self.assertIn("description", card)
        self.assertIn("output", card)
        self.assertIn("format", card["output"])
        self.assertIn("tools", card)

    def test_render_worker_prompt_includes_role(self):
        card = get_card("Copywriter")
        prompt = render_worker_prompt(card)
        self.assertIn("Copywriter", prompt)
        self.assertIn("write_file", prompt)
        self.assertIn("EXACTLY ONCE", prompt)

    def test_render_roster_block_lists_all_cards(self):
        cards = [get_card("Copywriter"), get_card("Designer")]
        block = render_roster_block(cards)
        self.assertIn("Copywriter", block)
        self.assertIn("Designer", block)
        self.assertIn("Good for:", block)
        self.assertIn("Not for:", block)

    def test_render_roster_names(self):
        cards = [get_card("Copywriter"), get_card("Designer")]
        names = render_roster_names(cards)
        self.assertIn("Copywriter", names)
        self.assertIn("Designer", names)

    def test_list_roles_filters_by_kind(self):
        workers = list_roles("worker")
        self.assertGreater(len(workers), 0)
        # All returned should have kind=worker
        for r in workers:
            card = get_card(r)
            self.assertEqual(card["kind"], "worker")

    def test_get_card_returns_none_for_missing(self):
        self.assertIsNone(get_card("NonexistentRole"))


if __name__ == "__main__":
    unittest.main()
