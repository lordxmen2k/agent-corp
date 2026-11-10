"""Regression tests: the eval set, the rubric, and the runner.

v2.2.36. Quality was never given a definition, so "did the company do the
job well?" was answered by a human reading a file and deciding. This
adds an objective measure: 20 briefs, a deterministic rubric, a runner,
and CI.

The rules these tests pin down:

* the eval set is 20 briefs, each with a rubric and a reference
  deliverable;
* the reference deliverable for every brief PASSES its own rubric --
  otherwise the rubric is unsatisfiable and the whole set is theatre;
* the rubric is a real test: a corrupted deliverable FAILS it;
* the rubric and the kernel agree, because they share the same check
  code. A file the kernel's deterministic QC would reject cannot score
  above the pass threshold on the matching brief;
* the live runner drives the REAL product path. It must not bypass the
  orchestrator.
"""
import importlib.util
import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EVALS_DIR = REPO_ROOT / "evals"

sys.path.insert(0, str(REPO_ROOT / "agentkernel"))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


rubric = _load("eval_rubric", EVALS_DIR / "rubric.py")
run_eval = _load("eval_run_eval", EVALS_DIR / "run_eval.py")


class TestTheEvalSet(unittest.TestCase):
    def setUp(self) -> None:
        self.briefs = rubric.load_briefs()

    def test_the_set_covers_the_shapes_it_must_cover(self) -> None:
        """v2.2.60: 23 -- the twenty documents plus THREE real freelance
        jobs: a landing page (three files, has to load), an interactive
        web app (a brew calculator) and a browser game (a canvas arcade
        game). The set is not documents-only any more, and the test says
        so.

        v2.2.88: the COUNT was hard-coded here, so every brief the set
        gained meant editing this test -- and a test that has to be
        edited whenever the thing it measures grows is a test that
        quietly stops being run. The invariant is the SHAPES, not the
        count: a landing page, an app and a game must be in the set, and
        so must the briefs that DISCRIMINATE (the ones a competent but
        imperfect agent does not score 1.000 on).
        """
        ids = {b["id"] for b in self.briefs}
        for required in ("ticoshop-landing-page",
                         "ticoshop-roast-calculator",
                         "ticoshop-drip-arcade"):
            self.assertIn(required, ids,
                          "the set must contain the real freelance shapes: "
                          "a landing page, an app and a game")
        for discriminating in ("kestrel-scope-proposal",
                               "northgate-migration-pack",
                               "lantern-offline-poster",
                               "cobalt-launch-plan",
                               "bar-sol-menu-pack"):
            self.assertIn(discriminating, ids,
                          "the set must contain briefs that discriminate: a "
                          "compliant but plausible deliverable must not "
                          "score full marks on them")

    def test_the_brief_ids_are_unique(self) -> None:
        ids = [b["id"] for b in self.briefs]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_brief_is_complete(self) -> None:
        for b in self.briefs:
            for field in ("id", "title", "role", "output_path", "brief",
                          "rubric"):
                self.assertTrue(b.get(field),
                                f"brief {b.get('id')} is missing {field}")
            self.assertIsInstance(b.get("requirements"), list)
            self.assertTrue(b["requirements"],
                            f"brief {b['id']} has no requirements")
            # v2.2.55: a document brief declares the sections it must
            # have; a SET brief declares the FILES it is made of. Both
            # are a contract, so both are required -- and the set
            # deliverable is measured in bytes, not words.
            is_set = bool(b["rubric"].get("required_files"))
            if is_set:
                self.assertIn("required_elements", b["rubric"])
                self.assertGreater(int(b["rubric"].get("min_bytes", 0)), 0)
            else:
                self.assertIn("required_sections", b["rubric"])
                self.assertGreater(int(b["rubric"].get("min_words", 0)), 0)
            self.assertIn("no_banned_phrases", b["rubric"])

    def test_the_set_contains_a_non_document_job(self) -> None:
        """The set must not be documents only.

        Twenty markdown briefs prove the company writes good prose and
        nothing else. At least one brief must be a job whose deliverable
        is a SET of files.
        """
        sets = [b for b in self.briefs if b["rubric"].get("required_files")]
        self.assertTrue(sets, "no brief delivers a set of files")
        for b in sets:
            self.assertGreater(len(b["rubric"]["required_files"]), 1)

    def test_the_roles_are_spread_across_the_roster(self) -> None:
        roles = {b["role"] for b in self.briefs}
        self.assertGreaterEqual(len(roles), 6,
                                "the eval set must cover more than one role")

    def test_the_output_paths_are_unique(self) -> None:
        """Two briefs must not claim the same FILE.

        v2.2.60: that check applies to the single-file briefs. A set
        deliverable's ``output_path`` is its ENTRY POINT, and it lives
        in the job's own folder (``jobs/<task_id>/``) -- so three
        briefs may each have an ``index.html`` without any of them
        colliding. What must not happen is two briefs writing the same
        document into the same place.
        """
        single = [b for b in self.briefs
                  if not b["rubric"].get("required_files")]
        paths = [b["output_path"] for b in single]
        self.assertEqual(len(paths), len(set(paths)))
        for b in self.briefs:
            if b["rubric"].get("required_files"):
                self.assertNotIn("/", b["output_path"],
                                 "a set deliverable's entry is a file name "
                                 "inside the job folder")

    def test_every_brief_has_a_reference_deliverable(self) -> None:
        for b in self.briefs:
            path = rubric.expected_path(b)
            self.assertTrue(path.exists(),
                            f"brief {b['id']} has no reference deliverable")
            self.assertGreater(path.stat().st_size, 400,
                               f"the reference deliverable for {b['id']} "
                               f"is too small to be real content")

    def test_the_reference_file_name_matches_the_contract(self) -> None:
        for b in self.briefs:
            is_set = bool(b["rubric"].get("required_files"))
            if is_set:
                # v2.2.55: a set deliverable's reference is a FOLDER.
                #
                # v2.2.256. And the entry point of the reference is the
                # file the CONTRACT NAMES as its entry -- ``output_path``
                # -- and it is one of the contract's own files. It used
                # to be "the first file in the list", which for the
                # LumiGreet contract is package.json while the
                # contract's entry is compose.yaml.
                want = Path(str(b.get("output_path") or "")).name
                self.assertTrue(want, f"{b['id']} names no output path")
                self.assertEqual(rubric.expected_path(b).name, want)
                self.assertIn(want, b["rubric"]["required_files"],
                              f"{b['id']}: the entry is not in the contract")
                self.assertEqual(
                    rubric.expected_path(b).parent.name, b["id"])
                continue
            self.assertEqual(rubric.expected_path(b).name,
                             f"{b['id']}.md")
            self.assertTrue(b["output_path"].endswith(".md"))


class TestTheFixtureMode(unittest.TestCase):
    def test_every_reference_deliverable_passes_its_own_rubric(self) -> None:
        """If this fails, the rubric is unsatisfiable and the set is
        theatre."""
        briefs = rubric.load_briefs()
        results = run_eval.run_fixture(briefs)
        self.assertEqual(len(results), len(briefs))
        failed = [(r["id"], r["issues"]) for r in results if not r["passed"]]
        self.assertEqual(failed, [],
                         f"these reference deliverables fail their own "
                         f"rubric: {failed}")

    def test_the_summary_is_complete(self) -> None:
        briefs = rubric.load_briefs()
        results = run_eval.run_fixture(briefs)
        summary = rubric.aggregate(results)
        self.assertEqual(summary["briefs"], len(briefs))
        self.assertEqual(summary["passed"], len(briefs))
        self.assertEqual(summary["pass_rate"], 1.0)
        for d in rubric.DIMENSIONS:
            self.assertIn(d, summary["dimensions"])

    def test_a_corrupted_deliverable_fails(self) -> None:
        """The rubric has to be able to fail, or it measures nothing."""
        brief = rubric.brief_by_id("codeforge-readme")
        good = rubric.expected_path(brief).read_text(encoding="utf-8")
        self.assertTrue(rubric.score(brief, good, path="codeforge-readme.md")
                        ["passed"])
        broken = good.replace("## Installation", "## Something Else")
        broken = broken.replace("pip install", "pip get")
        result = rubric.score(brief, broken, path="codeforge-readme.md")
        self.assertFalse(result["passed"])
        self.assertTrue(result["issues"])

    def test_a_placeholder_is_caught(self) -> None:
        brief = rubric.brief_by_id("acme-pricing-page")
        content = ("# Pricing\n\n## Overview\nTODO: fill this in later.\n"
                   * 40)
        result = rubric.score(brief, content, path="acme-pricing-page.md")
        self.assertFalse(result["passed"])
        self.assertIn("banned phrase", " ".join(result["issues"]).lower())

    def test_a_missing_section_is_a_hard_gate(self) -> None:
        """The kernel does not score a missing section, it FAILS the
        subtask. The rubric must not be more forgiving than the QC."""
        brief = rubric.brief_by_id("codeforge-readme")
        content = rubric.expected_path(brief).read_text(encoding="utf-8")
        content = content.replace("## Troubleshooting", "## Notes")
        result = rubric.score(brief, content, path="codeforge-readme.md")
        self.assertLess(result["scores"]["structure"], 1.0)
        self.assertIn("structure", result["failed_gates"])
        self.assertFalse(result["passed"],
                         "a missing required section must not pass, however "
                         "high the weighted total is")

    def test_the_gates_are_the_kernel_checks(self) -> None:
        brief = rubric.brief_by_id("acme-pricing-page")
        good = rubric.expected_path(brief).read_text(encoding="utf-8")
        result = rubric.score(brief, good, path="acme-pricing-page.md")
        self.assertEqual(sorted(result["gates"]), ["contract", "fidelity",
                                                   "structure", "substance"])
        self.assertEqual(result["failed_gates"], [])

    def test_the_wrong_file_name_is_caught(self) -> None:
        brief = rubric.brief_by_id("acme-pricing-page")
        content = rubric.expected_path(brief).read_text(encoding="utf-8")
        result = rubric.score(brief, content, path="something-else.md")
        self.assertLess(result["scores"]["contract"], 1.0)
        self.assertIn("asked for", " ".join(result["issues"]))


class TestTheRubricAgreesWithTheKernel(unittest.TestCase):
    def test_a_file_the_kernel_rejects_scores_below_the_threshold(self) -> None:
        """The rubric and the QC share their check code, so they cannot
        disagree about what is acceptable."""
        from agentkernel.drafts import check_text
        brief = rubric.brief_by_id("tico-logo")
        broken = "# Logo\n\nTODO: add the palette.\n"
        failures = check_text(broken, {
            "min_words": brief["rubric"]["min_words"],
            "required_sections": brief["rubric"]["required_sections"],
            "no_banned_phrases": brief["rubric"]["no_banned_phrases"],
        }, path="tico-logo.md")
        self.assertTrue(failures, "the kernel should reject this file")
        result = rubric.score(brief, broken, path="tico-logo.md")
        self.assertFalse(result["passed"])

    def test_the_rubric_uses_the_kernel_check_code(self) -> None:
        import inspect
        from agentkernel.drafts import check_text
        src = inspect.getsource(rubric)
        self.assertIn("check_text", src,
                      "the rubric must use the kernel's own check code")


class TestTheRubricRejectsATemplate(unittest.TestCase):
    """A blank form is not a deliverable, and the rubric must say so.

    Live symptom (job 1b35506f): a press kit with "[FOUNDER ONE NAME]",
    "[EMAIL]" and 19 more unfilled fields shipped, and this rubric scored
    it 1.000 on every dimension. "no placeholders" was a list of five
    words, and none of them was in "[EMAIL]".
    """

    TEMPLATE = (
        "## Company\n\nSaltwater Creative makes ceramic tableware.\n\n"
        "## Boilerplate\n\nSaltwater Creative is a studio on the Maine coast.\n\n"
        "## Founders\n\n[FOUNDER ONE NAME], [TITLE] -- [WHAT THEY DO]\n\n"
        "## Key Facts\n\n- Founded: [FOUNDING YEAR]\n"
        "- Email: [EMAIL]\n- Phone: [PHONE]\n\n"
        "## Contact\n\nPress: [PRESS CONTACT NAME], [EMAIL]\n"
    )

    def test_a_template_fails_the_fidelity_gate(self) -> None:
        brief = rubric.brief_by_id("saltwater-press-kit")
        result = rubric.score(brief, self.TEMPLATE,
                              path="saltwater-press-kit.md")
        self.assertFalse(result["passed"],
                         "a template must not pass the rubric")
        self.assertIn("fidelity", result["failed_gates"])
        self.assertEqual(result["scores"]["fidelity"], 0.0)

    def test_a_template_scores_below_the_threshold(self) -> None:
        brief = rubric.brief_by_id("saltwater-press-kit")
        result = rubric.score(brief, self.TEMPLATE,
                              path="saltwater-press-kit.md")
        self.assertLess(result["total"], result["threshold"])

    def test_the_reference_deliverable_still_passes(self) -> None:
        """The rule must not be so broad that a good deliverable fails."""
        brief = rubric.brief_by_id("saltwater-press-kit")
        content = rubric.expected_path(brief).read_text(encoding="utf-8")
        result = rubric.score(brief, content, path="saltwater-press-kit.md")
        self.assertTrue(result["passed"], f"{result['issues']}")


class TestTheEvalSetHasNoTemplates(unittest.TestCase):
    """Dataset hygiene.

    A reference deliverable that is itself a template teaches the rubric
    that a template is acceptable. The brand-voice reference shipped 27
    "[VERIFY]" markers and the eval set called that fine.
    """

    def test_no_reference_deliverable_has_an_unfilled_field_slot(self) -> None:
        from agentkernel.drafts import find_template_slots
        offenders: list[str] = []
        for brief in rubric.load_briefs():
            path = rubric.expected_path(brief)
            if not path.exists():
                continue
            slots = find_template_slots(path.read_text(encoding="utf-8"))
            if slots:
                offenders.append(f"{brief['id']}: {slots[:4]}")
        self.assertEqual(offenders, [],
                         "a reference deliverable must not be a template")

    def test_the_scan_script_agrees(self) -> None:
        """The scanner the ops scripts use must not miss a slot."""
        from agentkernel.drafts import find_template_slots
        script = REPO_ROOT / "scripts" / "scan_template_slots.py"
        self.assertTrue(script.exists(), "the scanner script should exist")
        text = (REPO_ROOT / "evals" / "expected" / "saltwater-press-kit.md")
        self.assertEqual(find_template_slots(text.read_text(encoding="utf-8")), [])


class _FakeResponse:
    def __init__(self, data):
        self._data = data

    def read(self):
        if isinstance(self._data, bytes):
            return self._data
        return json.dumps(self._data).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestTheLiveMode(unittest.TestCase):
    """The live runner must drive the REAL product path."""

    def setUp(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.raw_paths: list[str] = []
        self.brief = rubric.brief_by_id("acme-pricing-page")
        self.content = rubric.expected_path(self.brief).read_text(
            encoding="utf-8")

    def _fake_urlopen(self, req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        method = getattr(req, "method", "GET")
        self.calls.append((method, url))
        if url.endswith("/dispatch"):
            # The real dispatch can answer BEFORE the thread is attached
            # to the legacy job: {"state": "lost", "live": false}, with no
            # ids at all. The runner has to take the ids from the live
            # view instead.
            return _FakeResponse({"thread_id": "th-1", "state": "lost",
                                  "live": False})
        if "/api/v2/threads" in url and method == "POST":
            return _FakeResponse({"id": "th-1",
                                  "deliverable_filename": "acme-pricing-page.md"})
        if url.endswith("/live"):
            return _FakeResponse({"state": "done",
                                  "legacy_task_state": "delivered",
                                  "legacy_company_id": "co-1",
                                  "legacy_task_id": "job-1"})
        if "/deliverables?" in url:
            # The real API returns the path RELATIVE TO THE WORKSPACE.
            # A fake that returned a bare name would hide the bug where
            # the runner joins the folder onto an already-joined path.
            return _FakeResponse({"files": [
                {"path": "jobs/job-1/acme-pricing-page.md", "size": 1234},
            ]})
        if "/deliverables/raw?" in url:
            self.raw_paths.append(url.split("path=")[-1])
            return _FakeResponse(self.content)
        raise AssertionError(f"unexpected request: {method} {url}")

    def test_the_live_mode_uses_the_product_path(self) -> None:
        import urllib.request
        from unittest.mock import patch

        async def go():
            with patch("urllib.request.urlopen", self._fake_urlopen):
                return await __import__("asyncio").get_event_loop().run_in_executor(
                    None, lambda: run_eval.run_live(self.brief, timeout_s=5.0, poll_s=0.01))

        import asyncio
        result = asyncio.run(go())
        methods = {m for m, _ in self.calls}
        urls = " ".join(u for _, u in self.calls)
        # It opens a thread, dispatches it, and reads the deliverable
        # back -- the real path, not a direct model call.
        self.assertIn("POST", methods)
        self.assertIn("/api/v2/threads", urls)
        self.assertIn("/dispatch", urls)
        self.assertIn("/deliverables/raw?", urls)
        self.assertTrue(result["passed"],
                        f"the delivered file should pass: {result['issues']}")
        self.assertEqual(result["scores"]["contract"], 1.0)

    def test_the_deliverable_is_fetched_at_the_path_the_api_returned(self) -> None:
        """The API returns a workspace-relative path, and it is already
        the path to fetch. Joining the job folder onto it again asks for a
        file that does not exist, and the runner then waits out its whole
        timeout with an empty deliverable."""
        import asyncio
        from unittest.mock import patch

        async def go():
            with patch("urllib.request.urlopen", self._fake_urlopen):
                return await asyncio.get_event_loop().run_in_executor(
                    None, lambda: run_eval.run_live(self.brief, timeout_s=5.0, poll_s=0.01))

        asyncio.run(go())
        self.assertTrue(self.raw_paths, "the deliverable was never fetched")
        for p in self.raw_paths:
            self.assertEqual(p, "jobs/job-1/acme-pricing-page.md")
            self.assertNotIn("jobs/job-1/jobs/job-1", p)

    def test_a_draft_is_not_scored_before_the_job_ships(self) -> None:
        """The file appears when the worker writes it -- BEFORE the QC has
        ruled on it. Scoring then measures a draft, and a draft the QC
        rejected is exactly what the eval must not pass."""
        import asyncio
        from unittest.mock import patch

        states = ["working:qc_review", "working:qc_review", "done"]
        calls = {"n": 0}
        real_urlopen = self._fake_urlopen

        def fake(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/live"):
                calls["n"] += 1
                state = states[min(calls["n"] - 1, len(states) - 1)]
                if state == "done":
                    return _FakeResponse({
                        "state": "done", "legacy_task_state": "delivered",
                        "legacy_company_id": "co-1", "legacy_task_id": "job-1"})
                return _FakeResponse({
                    "state": state, "legacy_company_id": "co-1",
                    "legacy_task_id": "job-1"})
            return real_urlopen(req, timeout)

        async def go():
            with patch("urllib.request.urlopen", fake):
                return await asyncio.get_event_loop().run_in_executor(
                    None, lambda: run_eval.run_live(self.brief, timeout_s=30.0, poll_s=0.01))

        result = asyncio.run(go())
        # The file was only fetched once the job was done.
        self.assertTrue(self.raw_paths)
        self.assertEqual(calls["n"], 3,
                         "the runner should have polled until the job was done")
        self.assertTrue(result["passed"])
        self.assertEqual(result["state"], "done")

    def test_a_job_that_never_ships_is_a_failure_not_a_score(self) -> None:
        import asyncio
        from unittest.mock import patch

        real_urlopen = self._fake_urlopen

        def fake(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/live"):
                return _FakeResponse({
                    "state": "working:qc_review", "legacy_company_id": "co-1",
                    "legacy_task_id": "job-1"})
            return real_urlopen(req, timeout)

        async def go():
            with patch("urllib.request.urlopen", fake):
                return await asyncio.get_event_loop().run_in_executor(
                    None, lambda: run_eval.run_live(self.brief, timeout_s=1.0, poll_s=0.05))

        result = asyncio.run(go())
        self.assertFalse(result["passed"])
        self.assertIn("did not ship", " ".join(result["issues"]))
        self.assertEqual(self.raw_paths, [],
                         "a draft must not be fetched before the job ships")

    def test_the_live_mode_never_calls_a_model_directly(self) -> None:
        src = (EVALS_DIR / "run_eval.py").read_text(encoding="utf-8")
        for banned in ("minimax", "MINIMAX_API_KEY", "model_client",
                       "openai", "anthropic"):
            self.assertNotIn(banned, src,
                             f"the live runner must not bypass the "
                             f"orchestrator ({banned})")


class TestTheLiveTimeoutCoversARealJob(unittest.TestCase):
    """A timeout shorter than the thing it measures does not measure it.

    Measured from the company task history, the nine jobs that shipped
    took 397..1732 s, and a job with a QC rejection and a revision runs
    longer still. The live mode's default was 900 s -- shorter than four
    of the nine -- so it reported "the job did not ship" for jobs that
    were still working.
    """

    def test_the_default_timeout_outlasts_the_slowest_delivered_job(self) -> None:
        slowest_delivered_s = 1732
        self.assertGreaterEqual(
            run_eval.DEFAULT_LIVE_TIMEOUT, slowest_delivered_s,
            "the live mode's default timeout must cover a real job, or it "
            "reports failures that are only patience running out")

    def test_a_timeout_is_not_reported_as_a_dead_job(self) -> None:
        """Waiting too long and the job dying are different findings."""
        import asyncio
        from unittest.mock import patch

        brief = rubric.brief_by_id("acme-pricing-page")

        def fake(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/dispatch"):
                return _FakeResponse({"thread_id": "th-1", "state": "lost",
                                      "live": False})
            if "/api/v2/threads" in url and getattr(req, "method", "GET") == "POST":
                return _FakeResponse({"id": "th-1"})
            if url.endswith("/live"):
                return _FakeResponse({
                    "state": "working:qc_review",
                    "legacy_company_id": "co-1", "legacy_task_id": "job-1"})
            raise AssertionError(f"unexpected request: {url}")

        async def go():
            with patch("urllib.request.urlopen", fake):
                return await asyncio.get_event_loop().run_in_executor(
                    None, lambda: run_eval.run_live(brief, timeout_s=1.0,
                                                    poll_s=0.05))

        result = asyncio.run(go())
        self.assertFalse(result["passed"])
        self.assertTrue(result["timed_out"])
        self.assertIn("timeout", " ".join(result["issues"]))
        # It still says where the job got to -- that is useful -- but it
        # does not claim the job died.
        self.assertIn("last state: working:qc_review", " ".join(result["issues"]))

    def test_a_dead_job_is_reported_as_dead(self) -> None:
        import asyncio
        from unittest.mock import patch

        brief = rubric.brief_by_id("acme-pricing-page")

        def fake(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/dispatch"):
                return _FakeResponse({"thread_id": "th-1", "state": "lost",
                                      "live": False})
            if "/api/v2/threads" in url and getattr(req, "method", "GET") == "POST":
                return _FakeResponse({"id": "th-1"})
            if url.endswith("/live"):
                return _FakeResponse({
                    "state": "failed", "legacy_company_id": "co-1",
                    "legacy_task_id": "job-1"})
            raise AssertionError(f"unexpected request: {url}")

        async def go():
            with patch("urllib.request.urlopen", fake):
                return await asyncio.get_event_loop().run_in_executor(
                    None, lambda: run_eval.run_live(brief, timeout_s=5.0,
                                                    poll_s=0.01))

        result = asyncio.run(go())
        self.assertFalse(result["passed"])
        self.assertFalse(result["timed_out"])
        self.assertIn("state: failed", " ".join(result["issues"]))
        self.assertNotIn("timeout", " ".join(result["issues"]),
                         "a dead job must not be reported as a timeout")


class TestAttachingToAnExistingJob(unittest.TestCase):
    """A job that outlives the runner can still be scored.

    Re-dispatching it would waste a job to measure a job that already
    exists -- and the Copywriter may be busy for twenty minutes.
    """

    def setUp(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.brief = rubric.brief_by_id("acme-pricing-page")
        self.content = rubric.expected_path(self.brief).read_text(
            encoding="utf-8")

    def _fake_urlopen(self, req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        method = getattr(req, "method", "GET")
        self.calls.append((method, url))
        if url.endswith("/live"):
            return _FakeResponse({"state": "done",
                                  "legacy_task_state": "delivered",
                                  "legacy_company_id": "co-1",
                                  "legacy_task_id": "job-1"})
        if "/deliverables?" in url:
            return _FakeResponse({"files": [
                {"path": "jobs/job-1/acme-pricing-page.md", "size": 1234}]})
        if "/deliverables/raw?" in url:
            return _FakeResponse(self.content)
        raise AssertionError(f"unexpected request: {method} {url}")

    def test_attaching_does_not_dispatch_a_second_job(self) -> None:
        import asyncio
        from unittest.mock import patch

        async def go():
            with patch("urllib.request.urlopen", self._fake_urlopen):
                return await asyncio.get_event_loop().run_in_executor(
                    None, lambda: run_eval.run_live(
                        self.brief, timeout_s=5.0, poll_s=0.01,
                        thread_id="th-existing"))

        result = asyncio.run(go())
        self.assertTrue(result["passed"], f"{result['issues']}")
        self.assertTrue(result["attached"])
        self.assertEqual(result["thread_id"], "th-existing")
        methods = {m for m, _ in self.calls}
        self.assertNotIn("POST", methods,
                         "attaching must not open or dispatch a new job")
        urls = " ".join(u for _, u in self.calls)
        self.assertNotIn("/dispatch", urls)

    def test_the_cli_exposes_the_attach_flag(self) -> None:
        src = (EVALS_DIR / "run_eval.py").read_text(encoding="utf-8")
        self.assertIn("--attach", src)


if __name__ == "__main__":
    unittest.main()

