"""The quality score of a live job, in the product.

The rubric (``evals/rubric.py``) scores a deliverable against its
brief. It has always run in CI, over an eval run, and the number
never reached the customer: the dashboard could show the file, not how
good the file was.

``GET /api/v2/threads/{id}/score`` is the SAME instrument on the SAME
input:

  * the deliverable is read by the reader the product already uses;
  * the brief is found the way the live scorer finds it -- the eval
    brief whose title is the thread's title;
  * the scoring is ``rubric.score()``, the module, not a copy.

So the score on the dashboard is the score CI gives for the same file,
and the test below asserts exactly that: the endpoint's number IS the
rubric's number.

A job the rubric cannot judge is not an error and not a zero. It is
``scored: false`` with a null score.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(REPO_ROOT / "evals"))

import rubric  # noqa: E402
from app.bot_models import Thread, get_bot_engine, get_bot_session  # noqa: E402

LEGACY_ID = "co-score"
TASK_ID = "task-score-1"
OTHER_TASK_ID = "task-score-2"
WRONG_TASK_ID = "task-score-3"

THREAD_SCORED = "thread-score-1"
THREAD_UNJUDGED = "thread-score-2"
THREAD_EMPTY = "thread-score-3"
THREAD_WRONG_FILE = "thread-score-4"

# The eval brief this job is running. The title is what the live
# scorer matches on, so the title is what the thread carries.
BRIEF_ID = "tico-logo"
BRIEF_TITLE = rubric.brief_by_id(BRIEF_ID)["title"]

# A deliverable that answers the brief: the five required sections,
# over the minimum word count, with nothing banned in it.
DELIVERABLE = """# Tico Coffee Roasters — logo brief

## Concept

The mark is a single unbroken ring, drawn as a coffee bean seen edge on,
with the centre cut away by one narrow S-curve that reads as a folded
seam and, at a distance, as a bean sitting in a cup. The idea is
deliberately quiet. Tico roasts single-origin beans in small batches,
so the identity has to look hand-sorted rather than factory-made, and
it has to survive being stamped in one colour on a kraft bag.

The ring is the constant of the whole system. It appears on the bag
seal, on the cup, on the stamp, on the website mark, always at the
same weight and the same proportion, so a customer recognises the
coffee before reading a single word of the label. Nothing else in the
identity is allowed to compete with it.

## Dimensions

The mark is drawn on a square grid of one hundred units and sits
inside a circle of ninety-two units, which leaves eight units of
quiet space on every side. That margin is not decoration: it is the
minimum clear space, and every application of the mark keeps to it.

The bean is one continuous stroke with two terminals that stop short
of meeting, so the eye closes the shape on its own. At twenty-five
millimetres the stroke is one and a half units; below that it is
thickened to two units rather than allowed to break up. The mark is
legible down to twelve millimetres, which is the size of the stamp.

## Palette

The mark is drawn in one ink and, at most, one accent. The ink is
`#1F1A17`, a near-black brown with a warm cast, and it is the only
colour the mark is ever printed in on a kraft or cream ground.

The accent is `#B4552D`, a burnt orange that appears on the ring in
the digital mark and never in the single-colour stamp. It is used
for the accent on the band, the ribbon and the website button, and
for nothing else.

There is no third colour. A roastery that adds a colour every season
ends up with a set of coffees that all look like the same coffee, and
the beans stop being the thing that distinguishes them.

## Typography

The wordmark is set in a humanist sans serif with a single weight,
chosen for an open aperture and a tall x-height so it stays legible
on a kraft bag and on a phone screen at the same size. It is never
bolded, never italicised and never letterspaced to look fashionable.

The name is set in title case, as `Tico Coffee Roasters`, with the
word `Coffee` in the same weight as the rest. No part of the name is
dropped, abbreviated or given a decorative treatment: the mark does
the work, and the type does its job quietly beside it.

## On-Asset Text

The wordmark is set above the mark, centred on the same vertical
axis, with a clear space of one ring-diameter between the type and
the top of the ring. The lockup is never stacked with the mark below
the type, and the type is never set inside the ring.

On the bag, the lockup sits centred in the upper third of the label,
with the origin below it. On the cup, the mark is printed alone, with
the wordmark running around the base. On the stamp, the mark is
printed alone in one colour, because the stamp is the size at which
the type stops working.

The spelling is `Tico`, with a capital T and a lower-case ico, and
the full name is `Tico Coffee Roasters`. That is the name on the
label, the name on the website and the name on the invoice, with no
shortened form anywhere.
"""


class TestTheScoreEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)

        company = data / "companies" / LEGACY_ID
        jobs = company / "workspace" / "jobs" / TASK_ID
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / "tico-logo.md").write_text(DELIVERABLE, encoding="utf-8")

        # A job that shipped a file but carries no contract at all:
        # there is no brief to score it against.
        other = company / "workspace" / "jobs" / OTHER_TASK_ID
        other.mkdir(parents=True, exist_ok=True)
        (other / "notes.md").write_text("some notes\n", encoding="utf-8")

        # A job that answered the brief with the WRONG file.
        wrong = company / "workspace" / "jobs" / WRONG_TASK_ID
        wrong.mkdir(parents=True, exist_ok=True)
        (wrong / "wrong-name.md").write_text("two lines\n", encoding="utf-8")

        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        import app.bot_models as bm

        bm._bot_engine = None
        bm._bot_SessionLocal = None
        get_bot_engine()

        import app.db as db

        with db.make_session() as s:
            s.add(db.Company(
                id=LEGACY_ID, name="fake", volume_path=str(company),
                network_alias=LEGACY_ID, base_url="http://127.0.0.1:1",
                container_port=1, status="running"))
            s.commit()

        with get_bot_session() as s:
            s.add(Thread(
                id=THREAD_SCORED, title=BRIEF_TITLE, brief="the brief",
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_ID, state="done",
                deliverable_filename="tico-logo.md"))
            s.add(Thread(
                id=THREAD_UNJUDGED, title="a job nobody wrote a brief for",
                brief="", assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=OTHER_TASK_ID, state="done"))
            s.add(Thread(
                id=THREAD_EMPTY, title="a job that shipped nothing",
                brief="", assigned_bots=[], state="open"))
            s.add(Thread(
                id=THREAD_WRONG_FILE, title=BRIEF_TITLE, brief="the brief",
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=WRONG_TASK_ID, state="done",
                deliverable_filename="tico-logo.md"))
            s.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        os.environ.pop("AGENT_CORP_DATA", None)
        os.environ.pop("AGENT_CORP_BOT_DB", None)
        import app.bot_models as bm
        import app.db as db

        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_bot_engine", "_engine"):
                setattr(mod, attr, None)
            setattr(mod, "_SessionLocal", None)
            setattr(mod, "_bot_SessionLocal", None)
        cls.tmp.cleanup()

    def _client(self):
        from fastapi.testclient import TestClient

        from app.main import app

        return TestClient(app)

    def _score(self, thread_id: str):
        return self._client().get(f"/api/v2/threads/{thread_id}/score")

    # -- a job that shipped something -------------------------------------

    def test_a_scored_job_answers_with_a_score(self) -> None:
        r = self._score(THREAD_SCORED)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data["scored"])
        self.assertIsInstance(data["score"], float)
        self.assertEqual(1.0, data["max_score"])

    def test_the_shape_is_the_contract(self) -> None:
        data = self._score(THREAD_SCORED).json()
        # v2.2.276. The QUALITY BAR is part of the answer now: the bar
        # the customer set, and whether the score reached it.
        self.assertEqual({"score", "max_score", "band", "criteria",
                          "scored", "quality_bar", "meets_bar"},
                         set(data))
        self.assertIsInstance(data["criteria"], list)
        for criterion in data["criteria"]:
            # "note" says what the criterion measured: a criterion the
            # brief said nothing about says so, so a full set of marks
            # cannot be mistaken for a full set of measurements.
            self.assertEqual({"name", "score", "max", "note"}, set(criterion))
            self.assertIsInstance(criterion["name"], str)
            self.assertIsInstance(criterion["score"], float)
            self.assertEqual(1.0, criterion["max"])
            self.assertGreaterEqual(criterion["score"], 0.0)
            self.assertLessEqual(criterion["score"], 1.0)

    def test_the_criteria_are_the_rubrics_dimensions(self) -> None:
        data = self._score(THREAD_SCORED).json()
        self.assertEqual(list(rubric.DIMENSIONS),
                         [c["name"] for c in data["criteria"]])

    def test_the_number_is_the_rubics_number(self) -> None:
        """The SAME instrument. Not a second opinion."""
        expected = rubric.score(rubric.brief_by_id(BRIEF_ID), DELIVERABLE,
                                path="tico-logo.md")
        data = self._score(THREAD_SCORED).json()
        self.assertEqual(expected["total"], data["score"])

    def test_a_good_job_is_labelled_good(self) -> None:
        data = self._score(THREAD_SCORED).json()
        self.assertIn(data["band"], ("excellent", "good"))
        self.assertGreaterEqual(data["score"], 0.8)

    def test_the_route_is_not_owner_only(self) -> None:
        """It shows the quality of a job, so it needs the API key like
        every other /api route -- and NOTHING more."""
        old = os.environ.get("AGENT_CORP_API_KEY")
        os.environ["AGENT_CORP_API_KEY"] = "s3cret-key"
        try:
            client = self._client()
            self.assertEqual(401, client.get(
                f"/api/v2/threads/{THREAD_SCORED}/score").status_code)
            r = client.get(f"/api/v2/threads/{THREAD_SCORED}/score",
                           headers={"X-API-Key": "s3cret-key"})
            self.assertEqual(200, r.status_code)
            self.assertTrue(r.json()["scored"])
        finally:
            if old is None:
                os.environ.pop("AGENT_CORP_API_KEY", None)
            else:
                os.environ["AGENT_CORP_API_KEY"] = old

    # -- a job the rubric cannot judge -----------------------------------

    def test_a_job_with_no_deliverable_is_unscored(self) -> None:
        r = self._score(THREAD_EMPTY)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertFalse(data["scored"])
        self.assertIsNone(data["score"])
        self.assertEqual("unscored", data["band"])
        self.assertEqual([], data["criteria"])

    def test_a_job_with_no_brief_is_unscored(self) -> None:
        """It shipped a file, but nothing says what the file should be."""
        r = self._score(THREAD_UNJUDGED)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertFalse(data["scored"])
        self.assertIsNone(data["score"])
        self.assertEqual("unscored", data["band"])

    def test_an_unknown_thread_is_a_404(self) -> None:
        self.assertEqual(404, self._score("thread-does-not-exist").status_code)

    def test_a_job_that_shipped_the_wrong_file_is_scored_low(self) -> None:
        """It answered the brief with another file. That is a bad job,
        not an unjudged one."""
        data = self._score(THREAD_WRONG_FILE).json()
        self.assertTrue(data["scored"])
        self.assertLess(data["score"], 0.8)
        contract = [c for c in data["criteria"] if c["name"] == "contract"]
        self.assertEqual([0.0], [c["score"] for c in contract])

    def test_the_endpoint_never_leaks_the_brief(self) -> None:
        """The response is the score, not the brief it was judged by."""
        body = self._score(THREAD_SCORED).text
        self.assertNotIn("required_sections", body)
        self.assertNotIn(json.dumps(rubric.brief_by_id(BRIEF_ID)), body)


if __name__ == "__main__":
    unittest.main()
