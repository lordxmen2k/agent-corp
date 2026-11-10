"""The contract a product job is judged against, and the entry of a SET.

The dashboard shows a "Quality score" for every job. It is produced by
``GET /api/v2/threads/{id}/score``, which scores the deliverable with
the ONE rubric (``evals/rubric.py``) against the contract the job was
held to.

Two things had to be true for that number to mean anything, and both
were false:

  * the job's contract has to be FOUND. A landing page is a SET
    (index.html + styles.css + app.js) and the contract that says so
    lives in the KERNEL's manifest, in the sidecar the kernel writes
    at ship time. The scorer read neither the manifest nor anything
    else about a set job, so a job whose contract lived only there was
    not scored at all.

  * the file that gets judged has to be the ENTRY of the set. Scoring
    "a file of the set" scores the wrong file: the rubric's contract
    gate then compares that file with the entry the brief named and
    calls a correct deliverable broken.

So the tests below pin three things:

  1. the kernel's contract is the contract, and it wins over the
     thread row's declared spec;
  2. the entry of the set is the file that is judged, and a missing
     entry is an HONEST failure (a zero on the contract criterion,
     with the issue naming the file that is missing) rather than a
     crash or a score for some other file;
  3. the strings the contract says the deliverable must contain are
     judged -- on the ``structure`` criterion, like the eval briefs
     that declare ``required_elements``.

The eval-brief path (a thread whose title IS an eval brief) is pinned
here too: it is a different instrument and it must not move.

Note on the environment: ``app.main`` loads ``config/secrets.env`` at
import time, and that file carries a real control-plane API key on a
developer machine. The fixture removes it, so the endpoint is reached
the same way on every machine -- the same pattern
``tests/test_two_live_companies.py`` uses.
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

LEGACY_ID = "co-contract"

# The job folders (one deliverable each) and the threads that own them.
TASK_SET = "task-contract-set"
TASK_MANIFEST_WINS = "task-contract-manifest-wins"
TASK_SPEC_ONLY = "task-contract-spec-only"
TASK_MISSING_ENTRY = "task-contract-missing-entry"
TASK_CONTAINS_OK = "task-contract-contains-ok"
TASK_CONTAINS_MISSING = "task-contract-contains-missing"
TASK_BARE = "task-contract-bare"
TASK_EVAL = "task-contract-eval"

THREAD_SET = "thread-contract-set"
THREAD_MANIFEST_WINS = "thread-contract-manifest-wins"
THREAD_SPEC_ONLY = "thread-contract-spec-only"
THREAD_MISSING_ENTRY = "thread-contract-missing-entry"
THREAD_CONTAINS_OK = "thread-contract-contains-ok"
THREAD_CONTAINS_MISSING = "thread-contract-contains-missing"
THREAD_BARE = "thread-contract-bare"
THREAD_EVAL = "thread-contract-eval"

# The contract the kernel writes into its manifest sidecar.
KERNEL_CONTRACT = {
    "required_files": ["index.html", "styles.css", "app.js"],
    "entry": "index.html",
    "contains": ["Tico Coffee Roasters", "Order now"],
    "package_format": "zip",
}

# A deliverable that answers that contract: the entry, the stylesheet
# and the script, with the two declared strings in the page.
INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Tico Coffee Roasters</title>
</head>
<body>
  <h1>Tico Coffee Roasters</h1>
  <p>Order now</p>
</body>
</html>
"""

# The same page without one of the two declared strings.
INDEX_HTML_NO_ORDER = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Tico Coffee Roasters</title>
</head>
<body>
  <h1>Tico Coffee Roasters</h1>
</body>
</html>
"""

STYLES_CSS = "body { color: #1F1A17; }\n"
APP_JS = "console.log('tico');\n"

# The eval brief this job is running: the title is what the live
# scorer matches on, so the title is what the thread carries.
BRIEF_ID = "tico-logo"
BRIEF_TITLE = rubric.brief_by_id(BRIEF_ID)["title"]
EVAL_DELIVERABLE = """# Tico Coffee Roasters logo brief

## Concept

The mark is a single unbroken ring, drawn as a coffee bean seen edge
on, with the centre cut away by one narrow S-curve.

## Dimensions

The mark is drawn on a square grid of one hundred units and sits
inside a circle of ninety-two units, which leaves eight units of
quiet space on every side.

## Palette

The mark is drawn in one ink and, at most, one accent.

## Typography

The wordmark is set in a humanist sans serif with a single weight.

## On-Asset Text

The wordmark is set above the mark, centred on the same vertical
axis.
"""


class _RubricSpy:
    """Records what the endpoint handed to the rubric.

    The response shape is the score, the band and the criteria -- it
    never carries the brief the job was judged against (that is the
    point of the endpoint), so the only way to see what was judged is
    to watch the rubric being called.
    """

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __enter__(self) -> "_RubricSpy":
        import app.v2_api as v2_api

        self._module = v2_api._rubric()
        self._original = self._module.score
        spy = self

        def recording(brief, content, path=None, files=None):
            result = self._original(brief, content, path=path, files=files)
            spy.calls.append({
                "brief": brief,
                "content": content,
                "path": path,
                "files": files,
                "result": result,
            })
            return result

        self._module.score = recording
        return self

    def __exit__(self, *exc) -> None:
        self._module.score = self._original

    @property
    def call(self) -> dict:
        self.assert_one()
        return self.calls[-1]

    def assert_one(self) -> None:
        if len(self.calls) != 1:
            raise AssertionError(
                f"the rubric was called {len(self.calls)} times, expected 1")

    def issues(self) -> str:
        return " | ".join(self.call["result"].get("issues") or [])


class TestTheContractAndTheEntry(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        cls.company = data / "companies" / LEGACY_ID

        # The SET job: the three files, and the manifest sidecar that
        # carries the contract the kernel enforced.
        cls._write_job(TASK_SET, {
            "index.html": INDEX_HTML,
            "styles.css": STYLES_CSS,
            "app.js": APP_JS,
        }, contract=KERNEL_CONTRACT)

        # The same job, shipped before the kernel recorded a contract:
        # the manifest sidecar exists but says nothing about one.
        cls._write_job(TASK_SPEC_ONLY, {
            "index.html": INDEX_HTML,
            "styles.css": STYLES_CSS,
            "app.js": APP_JS,
        }, contract=None)

        # The kernel's contract names a file the job did NOT ship.
        cls._write_job(TASK_MANIFEST_WINS, {
            "index.html": INDEX_HTML,
            "styles.css": STYLES_CSS,
            "app.js": APP_JS,
        }, contract=dict(KERNEL_CONTRACT,
                         required_files=["index.html", "styles.css",
                                         "app.js", "favicon.ico"]))

        # The entry is missing: the job shipped the rest of the set.
        cls._write_job(TASK_MISSING_ENTRY, {
            "styles.css": STYLES_CSS,
            "app.js": APP_JS,
        }, contract=KERNEL_CONTRACT)

        # The same contract, judged against a page that has the
        # declared strings and one that does not.
        cls._write_job(TASK_CONTAINS_OK, {
            "index.html": INDEX_HTML,
            "styles.css": STYLES_CSS,
            "app.js": APP_JS,
        }, contract=KERNEL_CONTRACT)
        cls._write_job(TASK_CONTAINS_MISSING, {
            "index.html": INDEX_HTML_NO_ORDER,
            "styles.css": STYLES_CSS,
            "app.js": APP_JS,
        }, contract=KERNEL_CONTRACT)

        # A job that shipped a set and declared nothing at all.
        cls._write_job(TASK_BARE, {
            "index.html": INDEX_HTML,
            "styles.css": STYLES_CSS,
            "app.js": APP_JS,
        }, contract=None)

        # The eval job: the deliverable the eval brief asked for.
        cls._write_job(TASK_EVAL, {"tico-logo.md": EVAL_DELIVERABLE},
                       contract=None)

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
            # The product jobs. Their titles are NOT eval brief titles,
            # so they are judged against their own contract.
            s.add(Thread(
                id=THREAD_SET, title="a product job: the coffee landing page",
                brief="", assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_SET, state="done"))
            s.add(Thread(
                id=THREAD_MANIFEST_WINS,
                title="a product job: the coffee landing page, take two",
                brief="", assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_MANIFEST_WINS, state="done",
                deliverable_spec={"required_files": ["index.html"],
                                  "entry": "index.html"}))
            s.add(Thread(
                id=THREAD_SPEC_ONLY,
                title="a product job: the coffee landing page, take three",
                brief="", assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_SPEC_ONLY, state="done",
                deliverable_spec={"required_files": ["index.html",
                                                     "styles.css", "app.js"],
                                  "entry": "index.html"}))
            s.add(Thread(
                id=THREAD_MISSING_ENTRY,
                title="a product job: the coffee landing page, take four",
                brief="", assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_MISSING_ENTRY, state="done"))
            s.add(Thread(
                id=THREAD_CONTAINS_OK,
                title="a product job: the coffee landing page, take five",
                brief="", assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_CONTAINS_OK, state="done"))
            s.add(Thread(
                id=THREAD_CONTAINS_MISSING,
                title="a product job: the coffee landing page, take six",
                brief="", assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_CONTAINS_MISSING, state="done"))
            s.add(Thread(
                id=THREAD_BARE,
                title="a product job: the coffee landing page, take seven",
                brief="", assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_BARE, state="done"))
            # The eval job: the title IS an eval brief's title.
            s.add(Thread(
                id=THREAD_EVAL, title=BRIEF_TITLE, brief="the brief",
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_EVAL, state="done",
                deliverable_filename="tico-logo.md"))
            s.commit()

    @classmethod
    def _write_job(cls, task_id: str, files: dict[str, str],
                   contract: dict | None) -> None:
        """Write one job folder: the deliverable, and the manifest.

        The mtimes are set explicitly so the order the files are
        collected in is the same on every run.
        """
        jobs = cls.company / "workspace" / "jobs" / task_id
        jobs.mkdir(parents=True, exist_ok=True)
        stamp = 1_700_000_000.0
        for i, (name, body) in enumerate(files.items()):
            path = jobs / name
            path.write_text(body, encoding="utf-8")
            os.utime(path, (stamp + i, stamp + i))
        manifest = {
            "format": "zip",
            "package": "deliverable.zip",
            "file_count": len(files),
            "total_bytes": sum(len(b.encode("utf-8")) for b in files.values()),
            "version": 1,
            "files": [{"path": n, "size": len(b.encode("utf-8"))}
                      for n, b in files.items()],
        }
        if contract is not None:
            manifest["contract"] = contract
        sidecar = jobs / "deliverable.zip.manifest.json"
        sidecar.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        os.utime(sidecar, (stamp + len(files), stamp + len(files)))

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

        # The boot-time secrets loader exports the repo's
        # config/secrets.env, which carries a real API key on a
        # developer machine. The fixture is the same on every machine.
        os.environ.pop("AGENT_CORP_API_KEY", None)
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        return TestClient(app)

    def _score(self, thread_id: str):
        return self._client().get(f"/api/v2/threads/{thread_id}/score")

    @staticmethod
    def _criterion(data: dict, name: str) -> float:
        for criterion in data["criteria"]:
            if criterion["name"] == name:
                return float(criterion["score"])
        raise AssertionError(f"no {name!r} criterion in {data['criteria']}")

    # -- the kernel's contract is the contract -------------------------

    def test_a_set_job_with_the_kernel_contract_is_scored(self) -> None:
        """The contract lives in the kernel's manifest, so it is found.

        Before the fix the thread row carried no contract at all, so
        there was no brief, so the job was "unscored": the panel could
        not measure a landing page.
        """
        r = self._score(THREAD_SET)
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertTrue(data["scored"])
        self.assertEqual(1.0, self._criterion(data, "contract"))
        self.assertGreaterEqual(data["score"], 0.8)

    def test_the_brief_is_the_kernels_contract(self) -> None:
        """The entry, the set and the declared strings, as the kernel
        recorded them."""
        with _RubricSpy() as spy:
            self._score(THREAD_SET)
        brief = spy.call["brief"]
        self.assertEqual("index.html", brief["output_path"])
        self.assertEqual(["index.html", "styles.css", "app.js"],
                         brief["rubric"]["required_files"])
        self.assertEqual(["Tico Coffee Roasters", "Order now"],
                         brief["rubric"]["required_elements"])

    def test_the_entry_is_the_file_that_is_judged(self) -> None:
        """Not "a file of the set": the entry."""
        with _RubricSpy() as spy:
            self._score(THREAD_SET)
        self.assertEqual("index.html", spy.call["path"])
        self.assertIn("Tico Coffee Roasters", spy.call["content"])

    def test_the_declared_set_is_held_as_a_set(self) -> None:
        """The rubric asks whether every declared file is there, so the
        scorer has to hold them all."""
        with _RubricSpy() as spy:
            self._score(THREAD_SET)
        files = spy.call["files"]
        self.assertIsNotNone(files)
        self.assertEqual({"index.html", "styles.css", "app.js"},
                         set(files))

    def test_the_kernels_contract_wins_over_the_thread_spec(self) -> None:
        """The kernel enforced its contract; the thread row said
        something else. The kernel is what the job was held to."""
        r = self._score(THREAD_MANIFEST_WINS)
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertTrue(data["scored"])
        # The kernel's contract names favicon.ico, which was not
        # shipped. Had the thread row's spec won, this would be 1.0.
        self.assertEqual(0.0, self._criterion(data, "contract"))
        with _RubricSpy() as spy:
            self._score(THREAD_MANIFEST_WINS)
        self.assertIn("favicon.ico", spy.issues())

    def test_a_manifest_without_a_contract_leaves_the_thread_spec(self) -> None:
        """A manifest written before the kernel recorded the contract
        has no ``contract`` key -- that is not a crash, it is the
        thread's declared contract doing the work."""
        r = self._score(THREAD_SPEC_ONLY)
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertTrue(data["scored"])
        self.assertEqual(1.0, self._criterion(data, "contract"))
        with _RubricSpy() as spy:
            self._score(THREAD_SPEC_ONLY)
        self.assertEqual(["index.html", "styles.css", "app.js"],
                         spy.call["brief"]["rubric"]["required_files"])

    def test_a_job_with_no_contract_at_all_is_unscored_not_a_zero(self) -> None:
        """Nothing says what the job was asked for, so there is no
        measurement. A zero would say "this job is bad"."""
        r = self._score(THREAD_BARE)
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertFalse(data["scored"])
        self.assertIsNone(data["score"])
        self.assertEqual("unscored", data["band"])
        self.assertEqual([], data["criteria"])

    # -- the entry of the set ------------------------------------------

    def test_a_missing_entry_is_an_honest_failure(self) -> None:
        """The entry was not shipped. That is a broken job, and the
        rubric has to say WHICH file is missing -- not blame a file
        that was fine."""
        r = self._score(THREAD_MISSING_ENTRY)
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertTrue(data["scored"])
        self.assertEqual(0.0, self._criterion(data, "contract"))
        with _RubricSpy() as spy:
            self._score(THREAD_MISSING_ENTRY)
        self.assertIn("index.html", spy.issues())
        self.assertNotIn("styles.css", spy.issues())
        self.assertNotIn("app.js", spy.issues())

    def test_a_failed_gate_does_not_read_as_good(self) -> None:
        """v2.2.210. THE BAND IS THE VERDICT, NOT THE AVERAGE.

        The contract is a GATE: a job that did not ship every file it
        promised has not passed, whatever the average of the other five
        dimensions says. The number still shows and the criteria still
        show which one failed -- but the label does not say "good".
        """
        data = self._score(THREAD_MISSING_ENTRY).json()
        self.assertTrue(data["scored"])
        self.assertEqual(0.0, self._criterion(data, "contract"))
        self.assertEqual("poor", data["band"],
                         "a job that failed its contract reads as good")

    def test_a_job_that_meets_its_contract_is_banded_on_the_score(self) -> None:
        """The band still comes from the number when nothing failed."""
        data = self._score(THREAD_CONTAINS_OK).json()
        self.assertTrue(data["scored"])
        self.assertNotEqual("poor", data["band"])

    def test_a_missing_entry_is_not_scored_as_another_file(self) -> None:
        """The scorer must not hand the rubric some other file of the
        set and call it the deliverable."""
        with _RubricSpy() as spy:
            self._score(THREAD_MISSING_ENTRY)
        self.assertNotIn(spy.call["path"], ("styles.css", "app.js"))

    # -- the declared strings are judged -------------------------------

    def test_the_declared_strings_are_judged(self) -> None:
        """A deliverable that is missing one of the strings the
        contract names scores lower on ``structure`` than one that has
        it."""
        good = self._score(THREAD_CONTAINS_OK).json()
        bad = self._score(THREAD_CONTAINS_MISSING).json()
        self.assertTrue(good["scored"])
        self.assertTrue(bad["scored"])
        self.assertEqual(1.0, self._criterion(good, "structure"))
        self.assertLess(self._criterion(bad, "structure"), 1.0)
        self.assertLess(bad["score"], good["score"])

    # -- the eval-brief path is untouched -------------------------------

    def test_the_eval_brief_path_is_unchanged(self) -> None:
        """A thread whose title IS an eval brief's title is judged by
        that brief, with that brief's own criteria."""
        brief = rubric.brief_by_id(BRIEF_ID)
        expected = rubric.score(brief, EVAL_DELIVERABLE, path="tico-logo.md")
        r = self._score(THREAD_EVAL)
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertTrue(data["scored"])
        self.assertEqual(expected["total"], data["score"])
        with _RubricSpy() as spy:
            self._score(THREAD_EVAL)
        self.assertEqual(brief["id"], spy.call["brief"]["id"])
        self.assertEqual(brief["output_path"], spy.call["brief"]["output_path"])

    # -- the response is the score, not the brief ----------------------

    def test_the_response_shape_is_the_contract(self) -> None:
        data = self._score(THREAD_SET).json()
        # v2.2.276. The QUALITY BAR is part of the answer now: the bar
        # the customer set, and whether the score reached it.
        self.assertEqual({"score", "max_score", "band", "criteria",
                          "scored", "quality_bar", "meets_bar"},
                         set(data))
        for criterion in data["criteria"]:
            # "note" says what the criterion measured -- a criterion the
            # brief said nothing about says so. It is the difference
            # between a perfect measurement and five empty ones.
            self.assertEqual({"name", "score", "max", "note"}, set(criterion))

    def test_the_endpoint_never_leaks_the_brief(self) -> None:
        """The response is the score, not the contract it was judged
        against."""
        body = self._score(THREAD_SET).text
        self.assertNotIn("required_files", body)
        self.assertNotIn("required_elements", body)
        self.assertNotIn(json.dumps(KERNEL_CONTRACT), body)


if __name__ == "__main__":
    unittest.main()
