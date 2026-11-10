"""v2.2.272: THE FILE LIST IS THE DELIVERABLE.

    "All this is your garbage, nothing works:"

WHAT THE CUSTOMER SAW. The LumiGreet job (8d350c8a) listed 8,507
files, and 8,331 of them came from ``node_modules`` -- the customer's
file list was the dependency tree. And the three files the contract
named with a HIDDEN name were not in the list at all:

    .env.example
    .github/workflows/ci.yml
    .github/workflows/deploy.yml

So the quality score could not find them either, and the contract
criterion read 0.

THE RULES. The kernel's own names are not the deliverable
(``agentkernel.package.EXCLUDED_NAMES``), and a file the CONTRACT names
is the deliverable whatever its name looks like.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agentkernel"))
sys.path.insert(0, str(ROOT / "control-plane"))

from app.thread_dispatch import _collect_workspace_deliverables  # noqa: E402

DECLARED = [".env.example", ".github/workflows/ci.yml", "frontend/index.html"]


class TestTheFileList(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.job = Path(self.tmp.name)
        (self.job / ".github" / "workflows").mkdir(parents=True)
        (self.job / ".github" / "workflows" / "ci.yml").write_text(
            "name: ci\n", encoding="utf-8")
        (self.job / ".env.example").write_text("POSTGRES_PASSWORD=\n",
                                               encoding="utf-8")
        (self.job / "frontend").mkdir()
        (self.job / "frontend" / "index.html").write_text("<html/>",
                                                          encoding="utf-8")
        (self.job / "node_modules" / "pino").mkdir(parents=True)
        (self.job / "node_modules" / "pino" / "index.js").write_text(
            "1;\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_dependency_tree_is_not_in_the_list(self) -> None:
        """THE FIX. The customer's file list is their files."""
        files = _collect_workspace_deliverables(str(self.job),
                                                 declared=DECLARED)
        names = {f["name"] for f in files}
        self.assertNotIn("index.js", names)
        self.assertFalse([n for n in names if "node_modules" in n])

    def test_the_declared_hidden_files_are_in_the_list(self) -> None:
        """THE FIX. The contract's files are the deliverable."""
        files = _collect_workspace_deliverables(str(self.job),
                                                 declared=DECLARED)
        names = {f["name"] for f in files}
        self.assertIn(".env.example", names)
        self.assertIn("ci.yml", names)
        self.assertIn("index.html", names)

    def test_a_hidden_file_that_was_not_declared_is_not_listed(self) -> None:
        """THE FIX. The rule is not "hidden files ship"."""
        (self.job / ".env").write_text("POSTGRES_PASSWORD=secret\n",
                                       encoding="utf-8")
        files = _collect_workspace_deliverables(str(self.job),
                                                 declared=DECLARED)
        names = {f["name"] for f in files}
        self.assertNotIn(".env", names)

    def test_without_a_contract_the_old_rule_still_holds(self) -> None:
        """THE FIX. The kernel's sidecars are still not deliverables."""
        files = _collect_workspace_deliverables(str(self.job))
        names = {f["name"] for f in files}
        self.assertIn("index.html", names)
        self.assertNotIn(".env.example", names)
        self.assertNotIn("ci.yml", names)


if __name__ == "__main__":
    unittest.main()
