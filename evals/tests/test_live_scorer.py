"""The scorer must see the WHOLE deliverable.

v2.2.73. The live landing page (job ``fd52ea79``) shipped three files --
``index.html``, ``styles.css``, ``app.js`` -- with a clean archive, and
the live eval scored it **0.85 and FAILED** with the issue "missing
file(s): index.html, styles.css, app.js".

The files were there. The scorer was the thing that could not see them.

``rubric.score`` takes the WHOLE deliverable as a ``files`` mapping when
the brief declares a set, and the contract gate asks "are all the
declared files there?". The live scorer fetched ONE file -- the entry --
and called ``rubric.score`` WITHOUT the mapping. So the gate saw one
file, decided the other two were missing, and every multi-file brief
failed no matter how good it was. The content checks only saw a third of
the deliverable as well (417 words instead of 1747).

A measurement instrument that under-reports is worse than no
instrument: it hides good work and hides real regressions behind a
number nobody trusts.

These tests fail on the old code.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evals"))
sys.path.insert(0, str(REPO / "scripts"))

import rubric  # noqa: E402
import score_live_threads as scorer  # noqa: E402


BRIEF = {
    "id": "ticoshop-landing-page",
    "title": "Build a landing page for Tico Coffee Roasters (HTML + CSS + JS)",
    "role": "Programmer",
    "output_path": "index.html",
    "rubric": {
        "required_files": ["index.html", "styles.css", "app.js"],
        "required_elements": ["Pricing"],
    },
}

HTML = "<html><body><h1>Pricing</h1></body></html>"
CSS = ".container { max-width: 1100px; }"
JS = "console.log('Pricing');"


def _deliverable_payload(files: dict[str, str]) -> dict:
    """What the product's deliverable endpoint returns for a set."""
    listed = []
    for name, content in files.items():
        listed.append({
            "name": name,
            "path": f"/data/companies/x/workspace/jobs/j1/{name}",
            "bytes": len(content),
            "content": content,
        })
    return {
        "found": True,
        "files": listed,
        "package": {"name": "deliverable.zip", "bytes": 1234},
        "manifest": {
            "format": "zip",
            "package": "deliverable.zip",
            "file_count": len(files),
            "total_bytes": sum(len(c) for c in files.values()),
            "files": [
                {"path": n, "size": len(c), "sha256": "0" * 64,
                 "kind": "text", "lines": 1}
                for n, c in files.items()
            ],
        },
        "state": "done",
    }


class _FakeApi:
    """A control plane that serves one thread's deliverable."""

    def __init__(self, deliverable: dict, raw: dict | None = None):
        self.deliverable = deliverable
        self.raw = raw or {}

    def __call__(self, url: str, timeout: float = 30.0):
        if url.endswith("/live"):
            return {
                "state": "done",
                "legacy_company_id": "c1",
                "legacy_task_id": "j1",
                "legacy_task_state": "delivered",
                "deliverables": self.raw.get("deliverables", []),
            }
        if url.endswith("/deliverable"):
            return self.deliverable
        if "/deliverables?path=" in url:
            return {"files": self.raw.get("listing", [])}
        if "/deliverables/raw?path=" in url:
            path = url.split("/deliverables/raw?path=", 1)[1]
            return self.raw.get(path, "")
        raise AssertionError(f"unexpected URL: {url}")


class TestTheScorerSeesTheWholeDeliverable(unittest.TestCase):
    def setUp(self):
        self._old_get = scorer._get
        self.thread = {"id": "t1", "title": BRIEF["title"],
                       "legacy_job_id": "j1"}

    def tearDown(self):
        scorer._get = self._old_get

    def _score(self, files: dict[str, str]) -> dict:
        scorer._get = _FakeApi(_deliverable_payload(files))
        return scorer._score_thread("http://x", BRIEF, self.thread)

    def test_a_complete_set_scores_a_full_marks_contract(self):
        result = self._score({"index.html": HTML, "styles.css": CSS,
                               "app.js": JS})
        self.assertEqual(1.0, result["scores"]["contract"],
                         "the contract gate must pass when every declared "
                         "file is there: %s" % result.get("issues"))
        self.assertTrue(result["passed"],
                        "a complete set must pass: %s" % result.get("issues"))

    def test_a_missing_file_still_fails_the_contract(self):
        """The gate must still be a gate."""
        result = self._score({"index.html": HTML, "styles.css": CSS})
        self.assertEqual(0.0, result["scores"]["contract"])
        self.assertIn("app.js", " ".join(result.get("issues") or []))
        self.assertFalse(result["passed"])

    def test_the_content_checks_see_the_whole_set(self):
        """Not only the gate: the checks must see all the files.

        The old scorer read the entry alone -- 417 words instead of
        1747 -- so a page whose copy lived in the script was scored as
        if the copy did not exist.
        """
        result = self._score({"index.html": HTML, "styles.css": CSS,
                               "app.js": JS})
        self.assertGreater(result["words"], len(HTML.split()),
                           "the scorer must read every file of the set")

    def test_the_package_sidecars_are_not_the_deliverable(self):
        """The archive and its manifest are the kernel's, not the client's."""
        payload = _deliverable_payload({"index.html": HTML, "styles.css": CSS,
                                        "app.js": JS})
        payload["files"].append({"name": "deliverable.zip", "bytes": 1234,
                                  "content": "PK\x03\x04binary"})
        payload["files"].append({"name": "deliverable.zip.manifest.json",
                                  "bytes": 20, "content": "{}"})
        scorer._get = _FakeApi(payload)
        files, _ = scorer._deliverable_files("http://x", "t1")
        self.assertEqual({"index.html", "styles.css", "app.js"},
                         set(files.keys()),
                         "the package sidecars must not be scored as part "
                         "of the deliverable")

    def test_a_document_brief_is_unchanged(self):
        """The twenty document briefs must behave exactly as before.

        A brief with no declared set keeps the single-file path, so the
        rubric gets no ``files`` mapping and the score is what it always
        was.
        """
        doc = {
            "id": "acme-pricing-page",
            "title": "Write the pricing page for Acme",
            "role": "Copywriter",
            "output_path": "acme-pricing.md",
            "rubric": {"required_sections": ["Pricing"]},
        }
        body = "# Acme\n\n## Pricing\n\nTen dollars a month.\n"
        scorer._get = _FakeApi(
            _deliverable_payload({"acme-pricing.md": body}),
            raw={"deliverables": [
                {"path": "jobs/j1/acme-pricing.md", "content": body}]},
        )
        result = scorer._score_thread("http://x", doc, self.thread)
        self.assertEqual(1.0, result["scores"]["structure"],
                         "a document brief must score as it always did")
        self.assertTrue(result["passed"], result.get("issues"))


if __name__ == "__main__":
    unittest.main()
