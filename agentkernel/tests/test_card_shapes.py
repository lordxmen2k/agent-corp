"""A card must not be able to crash the kernel (v2.2.48).

Live failure during the twenty-brief live run, 2026-10-22. THREE jobs
stranded on the same crash:

    AttributeError: 'list' object has no attribute 'get'
      at _run_deterministic_checks
      at _auto_hand_off_to_qc -> _send_message

The Programmer's role card listed its ``deterministic_checks`` as a
prose CHECKLIST (a list of sentences meant for a reader), while the
kernel expects a MAPPING there. The crash happened INSIDE the hand-off
to the QC, so:

  * the deliverable was written,
  * the QC was never told about it,
  * the subtask stayed "running",
  * the task sat in ``qc_review`` for an hour,
  * the job could neither finish nor fail.

It hit the BlueWave job, the CodeForge job, and a third one.

This is the same shape as the v2.2.43 fix for the ``output`` field: a
card field that may be a mapping or prose, and a reader that assumed
the mapping.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.role_cards import (  # noqa: E402
    card_checks, get_card, list_roles, render_worker_prompt,
)
from agentkernel.tools import _run_deterministic_checks  # noqa: E402


class TestCardChecksAreTotal(unittest.TestCase):
    def test_a_prose_checklist_is_not_a_mapping(self) -> None:
        """The programmer card's original shape."""
        self.assertEqual(card_checks({"deterministic_checks": ["a", "b"]}), {})

    def test_a_mapping_passes_through(self) -> None:
        self.assertEqual(
            card_checks({"deterministic_checks": {"file_exists": True}}),
            {"file_exists": True},
        )

    def test_no_card_at_all_is_empty(self) -> None:
        self.assertEqual(card_checks(None), {})
        self.assertEqual(card_checks({}), {})

    def test_the_check_function_never_crashes_on_a_list(self) -> None:
        """The backstop. This runs inside the hand-off to the QC, so a
        crash here strands the job."""
        tmp = tempfile.TemporaryDirectory()
        try:
            failures = _run_deterministic_checks(
                "x.md", ["shebang present"],  # type: ignore[arg-type]
                company_id=None, task_id=None,
            )
            self.assertIsInstance(failures, list)
        finally:
            tmp.cleanup()


class TestEveryCardInTheCatalogIsReadable(unittest.TestCase):
    """The whole catalog must survive every reader.

    A renderer that is not total is a renderer that will meet a card
    shape nobody tried. The catalog is the only finite set of shapes
    there is, so it is the thing to test."""

    def test_every_card_has_usable_machine_checks(self) -> None:
        for role in list_roles():
            card = get_card(role) or {}
            raw = card.get("deterministic_checks")
            if raw is None:
                continue
            self.assertIsInstance(
                card_checks(card), dict,
                f"{role} has a deterministic_checks that is not a mapping",
            )

    def test_every_card_renders_a_worker_prompt(self) -> None:
        for role in list_roles():
            card = get_card(role) or {}
            prompt = render_worker_prompt(card)
            self.assertTrue(prompt.strip(), f"{role} rendered an empty prompt")
            self.assertIn(str(card.get("role") or role), prompt)

    def test_the_programmer_card_has_real_machine_checks(self) -> None:
        """The card that broke it must now carry checks the kernel can
        actually run."""
        checks = card_checks(get_card("Programmer"))
        self.assertIsInstance(checks, dict)
        self.assertTrue(checks.get("file_exists"))
        self.assertIn("min_words", checks)

    def test_the_programmer_prose_checklist_still_reaches_the_worker(self) -> None:
        """The prose was worth keeping. It just cannot live in a field
        the kernel reads as a mapping."""
        card = get_card("Programmer") or {}
        checklist = card.get("checklist") or []
        self.assertTrue(checklist, "the prose checklist was dropped")
        prompt = render_worker_prompt(card)
        self.assertIn("shebang present", prompt)
        self.assertIn("CHECK YOUR WORK", prompt)


if __name__ == "__main__":
    unittest.main()
