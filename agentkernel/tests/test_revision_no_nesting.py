"""A revision assignment must never contain ANOTHER revision assignment.

The live failure this fixes
---------------------------
The Tico Coffee job (``fd52ea79``) took a second change request and the
assignment the Programmer read was 11,030 characters long. It carried:

    THE CUSTOMER'S CHANGE (in their words -- this is the job):
    --- REVISION OF THE DELIVERED VERSION ---
    ... the whole five-section revision instruction block ...

TWICE, with the original brief buried inside the second copy. The worker
then spent eighteen model iterations reading files and re-reading them
instead of making the one edit it had been asked for.

Why it duplicated
-----------------
``_revision_spec`` built the context of a revision from the CURRENT
brief of the spec it was given::

    original_brief = brief_contract.brief_text(spec)
    context = _strip_kernel_owned(original_brief)

But the first change request REPLACED that brief with the revision
assignment -- the assignment IS the brief of a revision piece. So the
second change request read the first revision's assignment as the job's
"original brief" and nested it.

The rule
--------
The context of a revision is the brief of the JOB: captured ONCE, before
the first revision replaces it, and read from there afterwards. A job
that predates the capture recovers it from the brief it has -- the
original brief is what is UNDER the context heading.

The tests below call the kernel the SAME way on the old and the new
code, so the old code fails on the BEHAVIOUR and not on a missing name.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import changes  # noqa: E402

CID = "cd08aa95e7e7"
TASK = "fd52ea79-0871-49cd-8aac-eff589c6f861"
FILES = ["index.html", "styles.css", "app.js"]
OUT = "jobs/%s/index.html" % TASK

CONTRACT = {
    "required_files": FILES,
    "entry": "index.html",
}

#: The brief of the JOB -- what the deliverable IS, and what the QC
#: measures against. It is long on purpose: the nested assignment of the
#: live job was 11,030 characters, and the fix has to be visible in the
#: SIZE of the assignment, not only in its wording.
ORIGINAL_BRIEF = """
Build a one-page marketing site for Tico Coffee Roasters, a small
roastery in Aguadilla, Puerto Rico, that sells single-origin coffee by
subscription and by the bag. The audience is the home barista and the
small office manager: they care about where the beans came from, they
care about the roast date, and they do not care about anything they
cannot see or taste from the page they are reading.

The page must feel like a roastery and not like a bank: warm paper
colours, one confident headline, and a price list a person can read in
ten seconds. Every claim on the page has to be a claim we can stand
behind, so the copy names the farms, the altitude and the process
rather than saying the coffee is premium.

Deliverable contract:
  files: index.html, styles.css, app.js
  entry: index.html
  contains: Our Coffee, How It Works, Pricing, Contact
  package: zip

Sections, in this order and with these exact markdown headers: Our
Coffee, How It Works, Pricing, Contact.

Content requirements. The Our Coffee section lists four coffees and
each one carries the name of the farm, the altitude in metres, the
process, the tasting notes and the price per 250g bag. The How It Works
section explains the subscription in three steps and says how many
roasts a month a subscriber receives. The Pricing section carries one
table with three rows -- a single bag, a monthly subscription and a
three month subscription -- and each row carries the price and what it
includes. The Contact section carries the address, the opening hours,
the email address and a form with a name field, an email field and a
message field.

Design requirements. The layout is a single column on a phone and two
columns on a wide screen. The hero uses the farm photograph at full
width with the headline over it. The coffee list is a four item grid
that collapses to one column on a phone. The price table is a real
table with a header row, not a set of styled paragraphs. The type is a
serif for the headlines and a sans for the body, and both are declared
in the stylesheet and not inlined in the markup.

Behaviour requirements. The form does not submit anywhere: it validates
the email field in the browser and shows a short confirmation in the
page. The navigation is a set of in-page anchors to the four sections.
There is no carousel, no modal, no cookie banner, no third party
script and no analytics tag.

Accessibility requirements. Every image carries alternative text that
says what the picture shows rather than that it is an image. The form
labels are associated with their fields. The colour contrast of the
body text on the paper background is at least seven to one, and the
navigation is reachable by keyboard in the order it appears on the
page.

Image requirements. The farm photograph is a wide landscape that the
hero uses without cropping the coffee sacks at the bottom. The four
coffee photographs are square, the same size as each other, and they
are not stretched. Every photograph is compressed and sized for the
screen it is shown on.

What the page must NOT have. It must not have a hero carousel. It must
not have a full screen video background. It must not have a chat
widget. It must not have a pop up that appears on a timer. It must not
have a second price list somewhere else on the page. It must not have
text that is smaller than sixteen pixels in the body copy.
""".strip()

#: The first change request, from the live job.
CHANGE_ONE = (
    "In styles.css the .hero-cta rule has only a margin, so the button "
    "row does not fill the column. Add the single declaration "
    "'width: 100%' to that one rule and change nothing else: every "
    "other rule, every line of index.html and every line of app.js "
    "must stay exactly as they are."
)

#: The second change request on the same job.
CHANGE_TWO = (
    "In styles.css the .hero-media rule has no width rule, so the "
    "photo does not fill its column. Add the single declaration "
    "'width: 100%' to that one rule and change nothing else: every "
    "other rule, every line of index.html and every line of app.js "
    "must stay exactly as they are."
)

CHANGE_HEADING = "THE CUSTOMER'S CHANGE (in their words"
REVISION_HEADING = "--- REVISION OF THE DELIVERED VERSION ---"


def _original_spec() -> dict:
    """The spec of the piece that produced the delivered version."""
    return {
        "brief": ORIGINAL_BRIEF,
        "output_path": OUT,
        "deliverable_spec": dict(CONTRACT),
    }


def _revision(spec: dict, change: str, live: int) -> dict:
    """What the kernel builds for a change request on that spec."""
    return changes._revision_spec(
        spec, change, OUT, live, company_id=CID, task_id=TASK)


def _old_assignment(brief: str, change: str, live: int) -> str:
    """What the OLD code produced for a change request.

    The old code read the CURRENT brief of the spec as the original
    brief and rendered the context from it. For a job whose brief IS
    the original brief that is right -- so this is the yardstick the
    new code has to match, byte for byte.
    """
    context = changes._strip_kernel_owned(brief)
    return changes._revision_brief(
        change, OUT, FILES, context, live, company_id=CID, task_id=TASK,
        target=changes._named_target_file(change, FILES))


class TestAFirstRevision(unittest.TestCase):
    """THE OLD CASE: the brief of the job IS the original brief."""

    def setUp(self) -> None:
        self.spec = _revision(_original_spec(), CHANGE_ONE, 1)
        self.brief = str(self.spec.get("brief") or "")

    def test_the_change_is_in_the_assignment_exactly_once(self):
        self.assertEqual(self.brief.count(CHANGE_HEADING), 1,
                         "the customer's change must be stated once")
        self.assertEqual(self.brief.count(CHANGE_ONE), 1,
                         "the customer's words must be stated once")

    def test_the_original_brief_is_the_context(self):
        self.assertEqual(self.brief.count(changes.CONTEXT_HEADING), 1)
        self.assertIn(changes._strip_kernel_owned(ORIGINAL_BRIEF), self.brief)

    def test_the_assignment_is_the_same_as_before(self):
        """NO REGRESSION: the old code got this one right."""
        self.assertEqual(
            self.brief, _old_assignment(ORIGINAL_BRIEF, CHANGE_ONE, 1),
            "the first revision of a job with an original brief must be "
            "the assignment it always was")

    def test_the_original_brief_is_captured(self):
        self.assertEqual(self.spec.get(changes.ORIGINAL_BRIEF_KEY),
                         changes._strip_kernel_owned(ORIGINAL_BRIEF),
                         "the brief of the job must be captured before it "
                         "is replaced by the assignment")


class TestASecondRevision(unittest.TestCase):
    """THE DEFECT: the second change request nested the first one."""

    def setUp(self) -> None:
        self.first = _revision(_original_spec(), CHANGE_ONE, 1)
        self.spec = _revision(self.first, CHANGE_TWO, 2)
        self.brief = str(self.spec.get("brief") or "")

    def test_the_change_is_in_the_assignment_exactly_once(self):
        self.assertEqual(self.brief.count(CHANGE_HEADING), 1,
                         "the customer's change must be stated once")
        self.assertEqual(self.brief.count(CHANGE_TWO), 1,
                         "the customer's words must be stated once")

    def test_the_revision_block_is_in_the_assignment_exactly_once(self):
        self.assertEqual(self.brief.count(REVISION_HEADING), 1,
                         "the revision instructions must be stated once")
        self.assertEqual(self.brief.count(changes.CONTEXT_HEADING), 1,
                         "the context heading must be stated once")

    def test_the_context_is_the_original_brief(self):
        self.assertIn(changes._strip_kernel_owned(ORIGINAL_BRIEF), self.brief,
                      "the context of a revision is the brief of the JOB")

    def test_the_context_is_not_the_earlier_assignment(self):
        earlier = str(self.first.get("brief") or "")
        self.assertNotIn(
            earlier, self.brief,
            "the earlier revision's assignment was nested inside this "
            "one: the worker was handed two work orders")
        self.assertNotIn(
            changes._strip_kernel_owned(earlier), self.brief,
            "the earlier revision's assignment was nested inside this "
            "one: the worker was handed two work orders")

    def test_the_assignment_is_materially_shorter(self):
        nested = _old_assignment(str(self.first.get("brief") or ""),
                                  CHANGE_TWO, 2)
        self.assertGreater(
            len(nested), 8000,
            "the nested assignment of the live job was 11,030 characters; "
            "this fixture has to reproduce that shape")
        self.assertLess(
            len(self.brief), 8000,
            "the assignment is still a wall of text: %d characters"
            % len(self.brief))
        self.assertLess(
            len(self.brief), len(nested) - 1500,
            "the assignment must be MATERIALLY shorter than the nested "
            "one: %d characters against %d"
            % (len(self.brief), len(nested)))


class TestAnOlderJob(unittest.TestCase):
    """A job that predates the capture recovers the original brief."""

    def setUp(self) -> None:
        # A revision piece made by the OLD code: its brief is the
        # assignment, and it carries NO captured original.
        self.stale = {
            "brief": _old_assignment(ORIGINAL_BRIEF, CHANGE_ONE, 1),
            "output_path": OUT,
            "deliverable_spec": dict(CONTRACT),
        }
        self.spec = _revision(self.stale, CHANGE_TWO, 2)
        self.brief = str(self.spec.get("brief") or "")

    def test_the_original_brief_is_recovered(self):
        self.assertIn(changes._strip_kernel_owned(ORIGINAL_BRIEF), self.brief,
                      "the original brief is what is under the context "
                      "heading: it must be recovered from there")

    def test_the_assignment_is_not_nested(self):
        self.assertEqual(self.brief.count(CHANGE_HEADING), 1)
        self.assertEqual(self.brief.count(REVISION_HEADING), 1)
        self.assertEqual(self.brief.count(changes.CONTEXT_HEADING), 1)
        self.assertLess(len(self.brief), 8000)

    def test_the_captured_brief_is_the_original_one(self):
        self.assertEqual(self.spec.get(changes.ORIGINAL_BRIEF_KEY),
                         changes._strip_kernel_owned(ORIGINAL_BRIEF))


class _Piece:
    """The ONE thing the refresher asks the store for."""

    def __init__(self, spec: dict) -> None:
        self.spec = spec


class _Store:
    """A store that knows one piece."""

    def __init__(self, spec: dict) -> None:
        self._piece = _Piece(spec)

    def get_subtask(self, _sub_id: str = "") -> _Piece:
        return self._piece


class TestAReAsk(unittest.TestCase):
    """The RE-RENDER path -- the stall watchdog re-asking a piece.

    It is the other way into the assignment builder, and it renders
    from the piece the revision SUPERSEDES: so a revision of a
    revision renders from a revision, and the nesting comes back
    there too.
    """

    def test_a_re_asked_revision_of_a_revision_is_not_nested(self):
        first = _revision(_original_spec(), CHANGE_ONE, 1)
        piece = dict(first)
        piece["revision_of"] = "the-first-revision"
        piece["change_request"] = "cr-1"
        piece["base_version"] = 1
        piece["qc_feedback"] = CHANGE_TWO

        fresh = changes.refresh_revision_spec(
            piece, company_id=CID, task_id=TASK,
            store=_Store(dict(first)))
        brief = str(fresh.get("brief") or "")

        self.assertEqual(brief.count(CHANGE_HEADING), 1,
                         "the customer's change must be stated once")
        self.assertEqual(brief.count(REVISION_HEADING), 1,
                         "the revision instructions must be stated once")
        self.assertEqual(brief.count(changes.CONTEXT_HEADING), 1)
        self.assertIn(changes._strip_kernel_owned(ORIGINAL_BRIEF), brief,
                      "the context of a re-render is the brief of the JOB")
        self.assertLess(len(brief), 8000)


if __name__ == "__main__":
    unittest.main()
