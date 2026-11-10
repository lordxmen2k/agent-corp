"""THE QUALITY BAR IS A PROMISE MADE BEFORE THE WORK STARTS.

v2.2.276. Asked for by the customer, in their own words:

    "the quality score of a job should default to 0.90 and be changeable
     by the user before the job is submitted. A (0.60 / 1.00) for a
     finished job should only be acceptable if that is what is defined at
     the outset."

So the bar is chosen BEFORE the job is dispatched, it is carried into the
work, and the finished job is read AGAINST it. Two facts that were
conflated are now told apart:

  * a job that has not been scored yet is NOT below the bar -- it has no
    verdict at all, and the answer says so with a null;
  * a job that scored 0.60 against a bar of 0.90 is below the bar, and the
    answer says that in words.

These tests fail on the old tree, on the ASSERTION and not on an import:
the old tree had no bar at all, and the score response said nothing about
one.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.bot_models import Thread, get_bot_engine, get_bot_session  # noqa: E402

LEGACY_ID = "co-bar"
GOOD_TASK = "task-good"
GOOD_THREAD = "thread-good"
WEAK_TASK = "task-weak"
WEAK_THREAD = "thread-weak"
PENDING_THREAD = "thread-pending"
SCORED_THREAD = "thread-scored"

# The title of the eval brief the rubric knows. A thread running it is
# scored with the brief's own criteria.
LOGO_TITLE = "Design minimalist company logo for Tico Coffee Roasters"

# A deliverable that answers the brief: every required section, enough
# words, no banned phrase, a heading.
GOOD_DELIVERABLE = """# Tico Coffee Roasters -- logo brief

## Concept

The mark is a single-origin bean drawn as a circle with one clean
negative-space seam, so the shape reads at any size and needs no
ornament. Geometry stays simple: one circle, one arc, one notch. The
negative space between the arc and the circle carries the idea that a
roaster separates the raw bean from the cup it becomes. Scalability is
the point: the same geometry holds together on a one-inch stamp and on a
three-metre shopfront sign, because nothing in the mark depends on a
detail that disappears when the artwork is scaled down.

## Dimensions

The mark is built on a 24-unit square grid with the circle centred on
the vertical axis, leaving equal margins on all four sides so the
whitespace stays generous. The seam is three units wide and runs from
the ten o'clock position to the four o'clock position, leaving a solid
top and a solid bottom. Every measurement is a multiple of the base unit,
so the artwork can be rebuilt at any scale from the same numbers without
drift, and the optical centre sits half a unit above the geometric centre
because a circle drawn slightly high reads as balanced.

## Palette

- #1B4332 -- deep pine: the primary ink, used for the mark on paper and
  on the shopfront sign.
- #2D6A4F -- mid green: the secondary tone, used for the wordmark when
  the mark sits on a light background.
- #F2E8DC -- oat: the ground, used for packaging and for reversed marks.
- #B08968 -- clay: the accent, used only for the roast-level band on
  the bag and for one rule under the wordmark.
- #081C15 -- near-black: the text colour for body copy on oat stock.

## Typography

The wordmark is set in a humanist sans with a wide aperture and a single
weight, tracked out slightly so the letters breathe at small sizes. The
name is set in two lines, "TICO" above "COFFEE ROASTERS", both in the
same weight, with the second line smaller and tracked wider so the two
lines share a common width.

## On-Asset Text

The exact wordmark is "TICO COFFEE ROASTERS" with no ampersand and no
period, in uppercase. It is set BELOW the mark, never above it and never
inside it, so the negative space of the circle is never interrupted by
type. On the bag the wordmark sits below the mark and above the roast
band; on the shopfront sign it sits below the mark at the same optical
centre as the circle's seam.
"""


def _with_bar(row, bar: float):
    """Set the bar on a thread row, but only if the column exists.

    The OLD tree has no ``quality_bar`` column at all, so setting it
    there would raise at the INSERT -- and the whole fixture would ERROR
    instead of the checks failing on an ASSERTION. The old tree has to
    fail on the assertion, so the bar is set only when the model carries
    the column.
    """
    if hasattr(row, "quality_bar"):
        row.quality_bar = bar
    return row


class TestTheQualityBar(unittest.TestCase):
    """The bar is chosen before the job, and the score is read against it."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        cls.data_dir = data

        company = data / "companies" / LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        for task, content in ((GOOD_TASK, GOOD_DELIVERABLE),
                              (WEAK_TASK, "two lines\n")):
            folder = company / "workspace" / "jobs" / task
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "tico-logo.md").write_text(content, encoding="utf-8")
        (company / "tasks.json").write_text(
            '{"tasks": [{"id": "%s", "state": "delivered", "title": "a job",'
            ' "created_by": "v2-bridge", "spec": {"text": "the brief"}},'
            ' {"id": "%s", "state": "delivered", "title": "a job",'
            ' "created_by": "v2-bridge", "spec": {"text": "the brief"}}]}'
            % (GOOD_TASK, WEAK_TASK), encoding="utf-8")
        (company / "subtasks.json").write_text(
            '{"subtasks": []}', encoding="utf-8")

        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        import app.bot_models as bm
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        get_bot_engine()

        with get_bot_session() as s:
            # A job that shipped a deliverable the rubric can judge.
            s.add(_with_bar(Thread(
                id=GOOD_THREAD, title=LOGO_TITLE, brief=LOGO_TITLE,
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=GOOD_TASK, state="done",
            ), 0.90))
            # A job that shipped a deliverable the rubric must fail.
            s.add(_with_bar(Thread(
                id=WEAK_THREAD, title=LOGO_TITLE, brief=LOGO_TITLE,
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=WEAK_TASK, state="done",
            ), 0.90))
            # A job that has not been dispatched yet: its bar may change.
            s.add(Thread(
                id=PENDING_THREAD, title="a new job", brief="the brief",
                assigned_bots=[], state="open",
            ))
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

    def setUp(self) -> None:
        os.environ.pop("AGENT_CORP_API_KEY", None)
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)

    def _client(self):
        from fastapi.testclient import TestClient
        # The import comes FIRST on purpose: importing the app runs the
        # boot-time secrets loader, which puts the key back in the
        # environment. So the key is cleared AFTER the import, or the
        # first request of the run is refused with a 401.
        from app.main import app
        os.environ.pop("AGENT_CORP_API_KEY", None)
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        return TestClient(app)

    def _open(self, **body):
        body.setdefault("title", "a new job")
        body.setdefault("brief", "the brief")
        return self._client().post("/api/v2/threads", json=body)

    # -- the checks ------------------------------------------------------

    def test_the_default_bar_is_ninety(self):
        """The default the customer asked for, and it is a default."""
        r = self._open()
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertEqual(0.90, data.get("effective_quality_bar"),
                         "the default quality bar is not 0.90")
        self.assertIsNone(data.get("quality_bar"),
                          "a job with no bar must not pretend one was "
                          "chosen")

    def test_the_customer_may_set_the_bar(self):
        """The bar is the customer's to choose."""
        r = self._open(quality_bar=0.75)
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertEqual(0.75, data.get("quality_bar"),
                         "the bar the customer chose was not kept")
        self.assertEqual(0.75, data.get("effective_quality_bar"))

    def test_a_bar_outside_the_scale_is_refused(self):
        """A bar is a score: it is between 0 and 1."""
        r = self._open(quality_bar=1.5)
        self.assertEqual(400, r.status_code,
                         "a bar above 1.00 was accepted, so it is not a score")
        r = self._open(quality_bar=-0.1)
        self.assertEqual(400, r.status_code)

    def test_a_bar_that_is_not_a_number_is_refused(self):
        """A bar the customer did not mean is worse than no bar at all."""
        r = self._open(quality_bar="high")
        self.assertEqual(400, r.status_code,
                         "a bar that is not a number was accepted")

    def test_the_bar_may_be_changed_before_the_job_starts(self):
        """Before it is dispatched, the promise is still being made."""
        r = self._client().patch(f"/api/v2/threads/{PENDING_THREAD}",
                                 json={"quality_bar": 0.50})
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertEqual(0.50, data.get("quality_bar"),
                         "the bar could not be changed before the job "
                         "started")
        self.assertEqual(0.50, data.get("effective_quality_bar"))

    def test_the_bar_may_not_be_changed_after_the_job_starts(self):
        """Once the work is under way, the promise is the promise."""
        r = self._client().patch(f"/api/v2/threads/{GOOD_THREAD}",
                                 json={"quality_bar": 0.10})
        self.assertEqual(409, r.status_code,
                         "the bar of a job that has already started was "
                         "changed, so the score is judged against a bar "
                         "nobody promised")

    def test_the_thread_carries_its_bar(self):
        """The reader shows the bar the customer set."""
        r = self._client().get(f"/api/v2/threads/{GOOD_THREAD}")
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertEqual(0.90, data.get("quality_bar"))
        self.assertEqual(0.90, data.get("effective_quality_bar"))

    def test_the_score_is_read_against_the_bar(self):
        """The score answer carries the bar and the verdict."""
        r = self._client().get(f"/api/v2/threads/{GOOD_THREAD}/score")
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertIn("quality_bar", data,
                      "the score does not carry the bar, so nothing can be "
                      "read against it")
        self.assertIn("meets_bar", data,
                      "the score does not say whether the work met the bar")
        self.assertEqual(0.90, data.get("quality_bar"))

    def test_work_that_meets_the_bar_says_so(self):
        """A finished job above its bar gets the verdict."""
        r = self._client().get(f"/api/v2/threads/{GOOD_THREAD}/score")
        data = r.json()
        score = data.get("score")
        self.assertIsNotNone(score,
                             "the fixture deliverable was not scored, so "
                             "this check proves nothing")
        self.assertTrue(data.get("meets_bar"),
                        "a deliverable that scored %r did not meet a bar of "
                        "0.90" % (score,))

    def test_work_that_misses_the_bar_says_so(self):
        """A finished job below its bar gets the other verdict."""
        r = self._client().get(f"/api/v2/threads/{WEAK_THREAD}/score")
        data = r.json()
        score = data.get("score")
        self.assertIsNotNone(score,
                             "the fixture deliverable was not scored, so "
                             "this check proves nothing")
        self.assertLess(score, 0.90,
                        "the fixture deliverable was expected to score "
                        "below 0.90")
        self.assertIn("meets_bar", data,
                      "the score does not say whether the work met the bar")
        self.assertFalse(data.get("meets_bar"),
                         "work that scored %r was reported as meeting a bar "
                         "of 0.90" % (score,))

    def test_an_unscored_job_is_not_below_the_bar(self):
        """'Not scored yet' is not 'below the bar'."""
        r = self._client().get(f"/api/v2/threads/{PENDING_THREAD}/score")
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertIn("meets_bar", data)
        self.assertIsNone(data.get("meets_bar"),
                          "a job with no score was given a verdict against "
                          "the bar, and it was judged below it")


if __name__ == "__main__":
    unittest.main()
