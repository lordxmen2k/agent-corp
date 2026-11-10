"""A criterion the brief said nothing about must SAY SO on the wire.

The dashboard's "Quality score" panel shows a number and the criteria
the number came from. The number was real, and it was misleading: a
product job's brief is PROSE, so the rubric brief the product builds
from it declares a file name, maybe a file set, maybe a couple of
strings -- and the rubric's rule for a criterion the brief does not
state is "the brief asked for nothing", which it scored as a perfect
1.0. So the panel said

    1.0 / 1.0   excellent
      contract      1.0
      structure     1.0
      substance     1.0
      fidelity      1.0
      completeness  1.0
      constraints   1.0

and the customer could not tell a perfect measurement from five empty
ones. The rubric now returns a NOTE per dimension, and the endpoint
carries it on the criterion.

What these tests pin down:

  1. the criterion carries the note the rubric reported, and "" when
     the rubric had nothing to say;
  2. the RESPONSE SHAPE is unchanged -- ``{"score", "max_score",
     "band", "criteria", "scored"}`` -- and the total, the band and the
     ``scored`` flag behave exactly as they did;
  3. the brief the job was judged against NEVER appears in the
     response. The note is the rubric's own words about what was NOT
     measured, not the contract.

The rubric is faked for the first two, because the only thing this
endpoint owes the rubric is to carry what the rubric said. The third
test is run against the REAL rubric, because that is the case the
customer meets.

Note on the environment: ``app.main`` loads ``config/secrets.env`` at
import time, and that file carries a real control-plane API key on a
developer machine. The fixture removes it, so the endpoint is reached
the same way on every machine -- the same pattern
``tests/test_thread_score_contract.py`` uses.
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

from app.bot_models import Thread, get_bot_engine, get_bot_session  # noqa: E402

LEGACY_ID = "co-notes"
TASK = "task-notes"
THREAD = "thread-notes"

# The wording the rubric uses for a criterion the brief said nothing
# about.
NOTHING = "the brief asked for nothing"

# The contract the kernel enforced: the set of files, and the entry.
# It says NOTHING about strings, a minimum size, banned phrases,
# fields or promises -- which is what a product job's contract looks
# like.
KERNEL_CONTRACT = {
    "required_files": ["index.html"],
    "entry": "index.html",
}

INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Tico Coffee Roasters</title></head>
<body><h1>Tico Coffee Roasters</h1><p>Order now</p></body>
</html>
"""

# What a rubric that measured nothing but the file name would report.
FAKE_RESULT = {
    "scores": {"contract": 1.0, "structure": 1.0, "substance": 1.0,
               "fidelity": 1.0, "completeness": 1.0, "constraints": 1.0},
    "total": 1.0,
    "notes": {"contract": "", "structure": NOTHING, "substance": NOTHING,
              "fidelity": NOTHING, "completeness": NOTHING,
              "constraints": NOTHING},
}


class _FakeRubric:
    """The rubric, faked: it reports what the test tells it to.

    The endpoint owes the rubric exactly one thing here -- to carry the
    note it reported onto the criterion, and to invent nothing. A fake
    is the only way to say that without inventing a brief that states
    exactly what the test needs.
    """

    DIMENSIONS = ("contract", "structure", "substance", "fidelity",
                  "completeness", "constraints")

    def __init__(self, result: dict) -> None:
        self.result = result
        self.calls: list[dict] = []

    def load_briefs(self) -> list:
        return []

    def score(self, brief, content, path=None, files=None):
        self.calls.append({"brief": brief, "content": content,
                           "path": path, "files": files})
        return dict(self.result)


class _FakeRubricFixture:
    """Put the fake rubric in place of the real one, for a while."""

    def __init__(self, result: dict) -> None:
        self.fake = _FakeRubric(result)
        self._old = None

    def __enter__(self) -> _FakeRubric:
        import app.v2_api as v2_api

        self._module = v2_api
        self._old = v2_api._rubric
        v2_api._rubric = lambda: self.fake
        return self.fake

    def __exit__(self, *exc) -> None:
        self._module._rubric = self._old


class TestTheScoreEndpoint(unittest.TestCase):
    """One thread, one delivered file, one contract."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        cls.company = data / "companies" / LEGACY_ID

        jobs = cls.company / "workspace" / "jobs" / TASK
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / "index.html").write_text(INDEX_HTML, encoding="utf-8")
        manifest = {
            "format": "zip",
            "package": "deliverable.zip",
            "file_count": 1,
            "total_bytes": len(INDEX_HTML.encode("utf-8")),
            "version": 1,
            "files": [{"path": "index.html",
                       "size": len(INDEX_HTML.encode("utf-8"))}],
            "contract": KERNEL_CONTRACT,
        }
        (jobs / "deliverable.zip.manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8")

        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        import app.bot_models as bm

        bm._bot_engine = None
        bm._bot_SessionLocal = None
        get_bot_engine()

        import app.db as db

        with db.make_session() as s:
            s.add(db.Company(
                id=LEGACY_ID, name="fake", volume_path=str(cls.company),
                network_alias=LEGACY_ID, base_url="http://127.0.0.1:1",
                container_port=1, status="running"))
            s.commit()

        with get_bot_session() as s:
            s.add(Thread(
                id=THREAD, title="a product job: the coffee landing page",
                brief="build me a landing page for the coffee shop",
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK, state="done"))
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

        os.environ.pop("AGENT_CORP_API_KEY", None)
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        return TestClient(app)

    def _score(self, thread_id: str = THREAD):
        return self._client().get(f"/api/v2/threads/{thread_id}/score")

    @staticmethod
    def _criterion(data: dict, name: str) -> dict:
        for criterion in data["criteria"]:
            if criterion["name"] == name:
                return criterion
        raise AssertionError(f"no {name!r} criterion in {data['criteria']}")

    # -- the note is carried --------------------------------------------

    def test_the_criterion_carries_the_note(self) -> None:
        """What the rubric said about a criterion is on the criterion."""
        with _FakeRubricFixture(FAKE_RESULT) as fake:
            r = self._score()
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertTrue(data["scored"])
        self.assertEqual(NOTHING, self._criterion(data, "structure")["note"])
        self.assertEqual(NOTHING, self._criterion(data, "substance")["note"])
        self.assertEqual(NOTHING, self._criterion(data, "fidelity")["note"])
        self.assertEqual(NOTHING, self._criterion(data, "completeness")["note"])
        self.assertEqual(NOTHING, self._criterion(data, "constraints")["note"])
        # The criterion the brief DID state has nothing to say.
        self.assertEqual("", self._criterion(data, "contract")["note"])
        # And the fake really was called with the job's own brief.
        self.assertEqual(1, len(fake.calls))

    def test_a_criterion_with_nothing_to_say_has_an_empty_note(self) -> None:
        """The note is a string, and "" is a string: the panel must not
        have to guess whether the key is there."""
        result = dict(FAKE_RESULT)
        result["notes"] = {d: "" for d in result["notes"]}
        with _FakeRubricFixture(result):
            data = self._score().json()
        for criterion in data["criteria"]:
            self.assertIn("note", criterion)
            self.assertEqual("", criterion["note"])

    def test_the_note_never_moves_the_number(self) -> None:
        """The total, the band and the ``scored`` flag are exactly what
        they were: the note is carried, it is not scored."""
        with _FakeRubricFixture(FAKE_RESULT):
            data = self._score().json()
        self.assertEqual(1.0, data["score"])
        self.assertEqual(1.0, data["max_score"])
        self.assertEqual("excellent", data["band"])
        self.assertTrue(data["scored"])
        for criterion in data["criteria"]:
            self.assertEqual(1.0, criterion["score"])
            self.assertEqual(1.0, criterion["max"])

    # -- the shape is the contract --------------------------------------

    def test_the_response_shape_is_unchanged(self) -> None:
        """The top-level shape is the shape it was. A criterion may GAIN
        a key; none may go."""
        with _FakeRubricFixture(FAKE_RESULT):
            data = self._score().json()
        # v2.2.276. The QUALITY BAR is part of the answer now: the bar
        # the customer set, and whether the score reached it. A score
        # without them cannot be read against the bar.
        self.assertEqual({"score", "max_score", "band", "criteria", "scored",
                          "quality_bar", "meets_bar"},
                         set(data))
        for criterion in data["criteria"]:
            self.assertEqual({"name", "score", "max", "note"}, set(criterion))

    # -- the brief is never in the response -----------------------------

    def test_the_endpoint_never_leaks_the_brief(self) -> None:
        """The response is the score, not the contract it was judged
        against -- and the note does not smuggle it out either."""
        with _FakeRubricFixture(FAKE_RESULT):
            body = self._score().text
        self.assertNotIn("required_files", body)
        self.assertNotIn("required_elements", body)
        self.assertNotIn(json.dumps(KERNEL_CONTRACT), body)
        # Not the job's brief either: the panel shows the score, not
        # what the customer asked for.
        self.assertNotIn("build me a landing page", body)

    # -- the REAL rubric -------------------------------------------------

    def test_a_product_job_says_what_it_did_not_measure(self) -> None:
        """The real rubric, on a real product job whose contract says
        nothing but the file name.

        This is the case the customer met: six perfect criteria, and
        five of them with nothing behind them. The five now say so.
        """
        data = self._score().json()
        self.assertTrue(data["scored"])
        self.assertEqual(1.0, data["score"])
        # The contract was stated: the kernel enforced the file name.
        self.assertEqual("", self._criterion(data, "contract")["note"])
        # The other five were not, and each of them says so.
        for name in ("structure", "substance", "fidelity", "completeness",
                     "constraints"):
            self.assertEqual(NOTHING, self._criterion(data, name)["note"],
                             f"{name} must say the brief asked for nothing")

    def test_the_real_rubric_still_scores_the_job_the_same_way(self) -> None:
        """The number did not move: the job still scores 1.0, because
        what it shipped really does satisfy what it was asked for."""
        data = self._score().json()
        self.assertEqual(1.0, data["score"])
        self.assertEqual("excellent", data["band"])
        for criterion in data["criteria"]:
            self.assertEqual(1.0, criterion["score"])


if __name__ == "__main__":
    unittest.main()
