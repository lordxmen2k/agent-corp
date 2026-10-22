"""Regression tests: the brief's contract beats the role card's default (v2.2.50).

Live symptom: the Lumen job (8a846b78) shipped a 1263-word spec with
exactly the five headings its brief asked for -- Concept, Layout,
Palette, Typography, On-Asset Text -- and the deterministic check
REJECTED it for a missing section called ``dimensions``.

The Designer's card asks for ``dimensions``. The brief asks for
``Layout`` and says "use EXACTLY these markdown headers, in this order,
as level-2 headers and nothing else at level 2". The brief FORBADE the
very section the check demanded, so the brief could never pass. The
job sat in the revision loop until the runner gave up on it.

Two contracts, and the kernel enforced the wrong one:

* the role card's ``required_sections`` -- a DEFAULT describing the
  typical deliverable for a role, and
* the brief's own declaration -- the contract for THIS deliverable.

The fix is the same shape as the roster contract and the alias table:
ONE reader for the brief, and the brief wins where the two disagree.

The second half of the bug was an EMPTY brief. The revision request
the COO receives was built with ``spec.get("brief") or
spec.get("assignment")``, but a job dispatched through the v2 bridge
stores its brief under ``text`` -- so the revision request went out
with no contract in it at all.
"""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import brief  # noqa: E402
from agentkernel import drafts  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

REPO = Path(__file__).resolve().parents[2]

# The Lumen brief, verbatim, as the v2 bridge stores it.
LUMEN_BRIEF = (
    "Lumen Analytics shows delivery teams where their parcels are. Write "
    "the visual specification for its operations dashboard.\n\n"
    "Required sections (use these exact markdown headers):\n"
    "## Concept\n## Layout\n## Palette\n## Typography\n## On-Asset Text\n\n"
    "The palette must list 4-6 concrete hex codes with a usage note each, "
    "including at least one colour reserved for exceptions. The layout "
    "section must name the panels and say which one carries the primary "
    "action. At least 250 words.\n\n"
    "Write the finished file to jobs/<task_id>/lumen-dashboard-spec.md and "
    "report that exact path to QC."
)

# The Designer's card, as it stands.
CARD_SECTIONS = ["concept", "dimensions", "palette", "typography",
                  "on-asset text"]

# A deliverable that satisfies the BRIEF exactly.
LUMEN_DELIVERABLE = """# Lumen Analytics -- Operations Dashboard Visual Specification

## Concept

A calm dispatch surface for depot staff, built for a mounted tablet
that a dispatcher glances at all day.

## Layout

Four panels. The DISPATCH QUEUE carries the primary action: the
selected parcel is the one the driver is loading now.

## Palette

- #1B2A24 -- surface, reserved for exceptions
- #E8EDF5 -- primary text
- #C8553D -- action

## Typography

Inter for labels, 14px minimum, 1.5 line height.

## On-Asset Text

"Depot 4 -- 12 parcels staged"
"""


class TestTheBriefReader(unittest.TestCase):
    """One reader, so the reader, the injector and the checker agree."""

    def test_the_v2_bridge_key_is_read(self) -> None:
        self.assertEqual(brief.brief_text({"text": "hello"}), "hello")

    def test_the_brief_key_is_read(self) -> None:
        self.assertEqual(brief.brief_text({"brief": "hello"}), "hello")

    def test_the_assignment_key_is_read(self) -> None:
        self.assertEqual(brief.brief_text({"assignment": "hello"}), "hello")

    def test_a_spec_with_no_brief_reads_as_empty(self) -> None:
        self.assertEqual(brief.brief_text({"deliverable_filename": "x.md"}), "")

    def test_a_non_dict_reads_as_empty(self) -> None:
        self.assertEqual(brief.brief_text("not a spec"), "")

    def test_a_block_of_headers_is_read(self) -> None:
        self.assertEqual(
            brief.declared_sections(LUMEN_BRIEF),
            ["Concept", "Layout", "Palette", "Typography", "On-Asset Text"],
        )

    def test_inline_headers_are_read(self) -> None:
        text = ("Use EXACTLY these markdown headers, in this order, as "
                "level-2 headers and nothing else at level 2: "
                "`## Concept`, `## Layout`, `## Palette`.")
        self.assertEqual(brief.declared_sections(text),
                         ["Concept", "Layout", "Palette"])

    def test_a_brief_that_declares_nothing_reads_as_empty(self) -> None:
        self.assertEqual(brief.declared_sections("Write a landing page."), [])

    def test_a_structural_list_wins_over_the_prose(self) -> None:
        spec = {"required_sections": ["Alpha", "Beta"],
                "text": LUMEN_BRIEF}
        self.assertEqual(brief.spec_required_sections(spec), ["Alpha", "Beta"])

    def test_the_first_spec_that_states_a_contract_wins(self) -> None:
        out = brief.required_sections({"text": LUMEN_BRIEF}, {"text": "other"})
        self.assertEqual(out, ["Concept", "Layout", "Palette", "Typography",
                               "On-Asset Text"])


class TestTheBriefBeatsTheCard(unittest.TestCase):
    """Where they disagree, the brief wins. Where they agree, nothing moves."""

    def test_the_brief_wins_when_it_disagrees(self) -> None:
        out = brief.effective_sections(
            CARD_SECTIONS,
            ["Concept", "Layout", "Palette", "Typography", "On-Asset Text"])
        self.assertNotIn("dimensions", [s.lower() for s in out])
        self.assertIn("Layout", out)

    def test_a_card_that_agrees_is_left_alone(self) -> None:
        card = ["subject", "body"]
        brief_sections = ["Overview", "Subject", "Body"]
        self.assertEqual(brief.effective_sections(card, brief_sections), card)

    def test_the_card_still_applies_when_the_brief_declares_nothing(self) -> None:
        self.assertEqual(brief.effective_sections(CARD_SECTIONS, []),
                         CARD_SECTIONS)

    def test_a_card_with_no_section_list_keeps_having_none(self) -> None:
        """The card defines the machine checks. A role with no list has
        no objective criteria, and the brief does not invent one."""
        self.assertEqual(brief.effective_sections([], ["Concept", "Layout"]), [])

    def test_the_checks_carry_the_reconciled_sections(self) -> None:
        checks = {"file_exists": True, "min_words": 80,
                  "required_sections": list(CARD_SECTIONS)}
        out = brief.checks_for(checks, ["Concept", "Layout", "Palette"])
        self.assertNotIn("dimensions",
                         [s.lower() for s in out["required_sections"]])
        self.assertEqual(out["min_words"], 80)

    def test_the_checks_are_not_mutated(self) -> None:
        checks = {"required_sections": list(CARD_SECTIONS)}
        brief.checks_for(checks, ["Concept"])
        self.assertIn("dimensions", checks["required_sections"])


class TestTheKernelEnforcesTheBrief(unittest.TestCase):
    """The check the worker is measured against is the brief's."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={"text": LUMEN_BRIEF},
                             created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Designer", title="spec",
            spec={"brief": LUMEN_BRIEF, "output_path": "x.md"}, final=True,
        )
        self.store.save_subtask(self.sub)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="Designer", company_id="c1", bus=None, tasks=self.store,
            state=None, meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
        )

    def test_the_task_spec_is_the_brief_of_record(self) -> None:
        from agentkernel.tools import _brief_sections_for
        out = _brief_sections_for(self.sub, self._ctx())
        self.assertEqual(out, ["Concept", "Layout", "Palette", "Typography",
                               "On-Asset Text"])

    def test_the_checks_ask_for_the_briefs_sections(self) -> None:
        from agentkernel.tools import _deterministic_checks_for
        checks = _deterministic_checks_for(self._ctx())
        got = [str(s).lower() for s in checks.get("required_sections") or []]
        self.assertNotIn("dimensions", got)
        self.assertIn("layout", got)

    def test_a_deliverable_that_satisfies_the_brief_passes(self) -> None:
        from agentkernel.tools import _deterministic_checks_for
        checks = _deterministic_checks_for(self._ctx())
        failures = drafts.check_text(LUMEN_DELIVERABLE, checks,
                                     path="x.md")
        self.assertEqual(failures, [], f"the brief's own contract failed: "
                                        f"{failures}")

    def test_the_card_alone_would_have_rejected_it(self) -> None:
        """The old behaviour, kept as the proof that this was the bug."""
        failures = drafts.check_text(
            LUMEN_DELIVERABLE, {"required_sections": list(CARD_SECTIONS)},
            path="x.md")
        self.assertTrue(failures)


class TestTheRevisionCarriesTheBrief(unittest.TestCase):
    """A revision request with no contract in it is a revision request
    the COO cannot act on."""

    def test_the_task_specs_text_is_the_brief(self) -> None:
        spec = {"text": LUMEN_BRIEF, "deliverable_filename": "x.md"}
        self.assertEqual(brief.brief_text(spec), LUMEN_BRIEF)

    def test_the_old_reader_found_nothing(self) -> None:
        """The old behaviour, kept as the proof that this was the bug."""
        spec = {"text": LUMEN_BRIEF, "deliverable_filename": "x.md"}
        old = spec.get("brief") or spec.get("assignment") or ""
        self.assertEqual(old, "")


class TestTheWorkingBriefsDoNotChange(unittest.TestCase):
    """The fix must not disturb the 19 briefs that already ship.

    Their cards ask for a SUBSET of what the brief asks for, so the
    reconciled list is the card's list and the checks are identical.
    """

    def _card_sections(self, role: str) -> list[str]:
        p = (REPO / "agentkernel" / "agentkernel" / "role_cards"
             / f"{role.lower().replace(' ', '_')}.yaml")
        if not p.exists():
            return []
        m = re.search(r"required_sections:\s*\[(.*?)\]",
                      p.read_text(encoding="utf-8"))
        if not m:
            return []
        return [x.strip().strip("'\"") for x in m.group(1).split(",")
                if x.strip()]

    def test_only_the_lumen_brief_conflicts(self) -> None:
        data = json.loads((REPO / "evals" / "briefs.json")
                          .read_text(encoding="utf-8"))
        briefs = data["briefs"] if isinstance(data, dict) and "briefs" in data \
            else data
        conflicts = []
        for b in briefs:
            want = brief.declared_sections(b.get("brief", ""))
            if not want:
                continue
            card = self._card_sections(b.get("role", ""))
            if brief.effective_sections(card, want) != card:
                conflicts.append(b["id"])
        self.assertEqual(conflicts, ["lumen-dashboard-spec"])

    def test_the_lumen_brief_is_the_one_that_moves(self) -> None:
        want = brief.declared_sections(LUMEN_BRIEF)
        out = brief.effective_sections(CARD_SECTIONS, want)
        self.assertEqual(out, want)


if __name__ == "__main__":
    unittest.main()
