"""v2.2.105 -- a revision must point the worker at the file the customer named.

The live failure this fixes
---------------------------
The Tico Coffee job ``fd52ea79`` took three change requests and failed
all three. Every one of them said the same thing:

    In styles.css the .hero-cta rule has no width rule ... Add the
    single declaration 'width: 100%' to that one rule and change nothing
    else.

The customer was talking about ``styles.css``. The assignment the worker
read said:

    1. WRITE TO THIS ONE PATH -- the SAME path the current version is on:
       jobs/<task id>/index.html
    ...
    The deliverable is a SET of files. Write EVERY one of them ...

So the worker rewrote ``index.html`` -- once per attempt, four times in
the live job -- and never touched the file the change was about. The
assignment also contradicted itself: "WRITE TO THIS ONE PATH" and then
"Write EVERY one of them".

The rule: the ONE path is the file the CUSTOMER NAMED, and the other
files of the set are named as the ones that must NOT change.

The tests below call the kernel the SAME way on both the old and the new
code, so the old code fails on the BEHAVIOUR and not on a missing name.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import changes  # noqa: E402

FILES = ["index.html", "styles.css", "app.js"]
TASK = "fd52ea79-0871-49cd-8aac-eff589c6f861"
OUT = "jobs/%s/index.html" % TASK

# The customer's words, verbatim, from the live change request.
CHANGE = (
    "In styles.css the .hero-cta rule has only a margin, so the button "
    "row does not fill the column. Add the single declaration "
    "'width: 100%' to that one rule and change nothing else: every "
    "other rule, every line of index.html and every line of app.js "
    "must stay exactly as they are."
)


class TargetFileTests(unittest.TestCase):
    def test_the_kernel_can_tell_which_file_the_customer_named(self):
        fn = getattr(changes, "_named_target_file", None)
        self.assertIsNotNone(
            fn,
            "the kernel must be able to tell which file of the set the "
            "customer's change is about")
        self.assertEqual(fn(CHANGE, FILES), "styles.css")

    def test_a_change_that_names_no_file_has_no_target(self):
        fn = getattr(changes, "_named_target_file", None)
        self.assertIsNotNone(fn)
        self.assertEqual(
            fn("make the button a bit rounder", FILES), "")

    def test_a_path_is_accepted_as_a_declared_file(self):
        fn = getattr(changes, "_named_target_file", None)
        self.assertIsNotNone(fn)
        self.assertEqual(
            fn("look at app.js please",
               ["jobs/x/index.html", "jobs/x/app.js"]),
            "app.js")


class RevisionBriefTests(unittest.TestCase):
    def brief(self, change=CHANGE):
        return changes._revision_brief(
            change, OUT, FILES, "", 1,
            company_id="cd08aa95e7e7", task_id=TASK)

    def test_the_brief_points_at_the_file_the_customer_named(self):
        text = self.brief()
        self.assertIn("jobs/%s/styles.css" % TASK, text,
                      "the brief must name the file the change is about")
        self.assertNotIn(
            "1. WRITE TO THIS ONE PATH -- the SAME path the current "
            "version is on:\n\n   jobs/%s/index.html" % TASK, text,
            "the brief must not point at the entry file for a change "
            "about another file")

    def test_the_brief_does_not_contradict_itself(self):
        text = self.brief()
        self.assertNotIn("Write EVERY one", text,
                         "'write to this one path' and 'write every one of "
                         "them' in the same assignment is how the worker "
                         "ended up rewriting the entry file")

    def test_the_other_files_are_named_as_the_ones_that_must_not_change(self):
        text = self.brief()
        self.assertIn("leave it exactly as it is", text)
        self.assertIn("index.html", text)
        self.assertIn("app.js", text)
        self.assertIn("THE FILE TO WRITE", text)

    def test_the_brief_says_which_file_the_change_is_about(self):
        text = self.brief()
        self.assertIn("The customer asked for a change in styles.css", text)

    def test_a_change_that_names_no_file_falls_back_to_the_entry(self):
        text = self.brief(change="make the button a bit rounder")
        self.assertIn("jobs/%s/index.html" % TASK, text)
        self.assertNotIn("THE FILE TO WRITE", text)


class RevisionSpecTests(unittest.TestCase):
    def spec(self, change=CHANGE):
        return changes._revision_spec(
            {
                "brief": "build a landing page",
                "output_path": OUT,
                "deliverable_spec": {
                    "required_files": FILES,
                    "entry": "index.html",
                },
            },
            change, OUT, 1,
            company_id="cd08aa95e7e7", task_id=TASK)

    def test_the_spec_records_the_target_file(self):
        spec = self.spec()
        self.assertEqual(spec.get("target_file"), "styles.css")
        self.assertIn("jobs/%s/styles.css" % TASK, spec.get("brief", ""))

    def test_the_spec_without_a_named_file_records_no_target(self):
        spec = self.spec(change="make the button a bit rounder")
        self.assertNotIn("target_file", spec)


if __name__ == "__main__":
    unittest.main()
