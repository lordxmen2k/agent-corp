"""v2.2.366 -- A PIECE OWNS ONE FILE, AND THE BRIEF SAYS SO.

The COO's plan for a job is good: one piece per file the job owes, each
with its own assignment, its own requirements and its own output path. The
workers then went looking for the OTHER files of the set instead of writing
their own.

Measured on the operator's own live job (cc334418), 2026-11-30, on the
deployed build:

    read_file   35 calls -- five of them for the piece's OWN file
    write_file   5 calls -- none of them after the first look budget
    files        3 of the 6 the job owes
    pieces       2 of 7 FAILED; the CEO escalated to the owner twice

Every one of those reads was a dead end: the other files of the set ARE the
other pieces, so they are the work -- not on disk yet. The look budget went
on dead ends, the worker was refused every read from then on, and the piece
never reached ``write_file``.

So the brief (the ONE reader of a piece's assignment) now states the
contract the worker acts on: WHICH file this piece owes, and that the files
named as inputs are the other pieces' work -- not on disk yet, and not to be
read.

These tests fail on the old tree on the ASSERTION and not on an import.
"""

import unittest

from agentkernel import agent

#: A piece of the stock-dashboard job, as the COO planned it.
THE_DATA_LAYER = {
    "assignment": ("Build the Python data layer that pulls stock quotes "
                   "from Yahoo Finance."),
    "requirements": {
        "file": "data/fetcher.py inside jobs/cc334418/",
        "Functions: fetch_quotes(tickers=None) -> dict of ticker->quote; "
        "Raise a clear custom error StockFetchError.": None,
    },
    "inputs": ["data/fetcher.py"],
    "output_path": "jobs/cc334418-9e41-44d7-ab93-6493d067a718/data/fetcher.py",
    "quality_bar": 0.9,
}

#: The piece with nothing to read: the packaging script.
THE_PACKAGING = {
    "assignment": "Build a packaging script that produces the release archive.",
    "requirements": "Python stdlib-only script that bundles the deliverable.",
    "inputs": [],
    "output_path": "jobs/cc334418-9e41-44d7-ab93-6493d067a718/packaging/build.py",
}


def _render(spec):
    return agent._render_spec(spec)


class V2366APieceBriefSaysWhatItOwns(unittest.TestCase):
    def test_the_brief_names_the_file_the_piece_owes(self):
        """The ONE file this piece owes is named, and it is named FIRST."""
        text = _render(THE_DATA_LAYER)
        self.assertIn(
            "jobs/cc334418-9e41-44d7-ab93-6493d067a718/data/fetcher.py", text,
            "the brief does not name the file the piece owes")
        self.assertIn(
            "YOUR FILE", text,
            "the brief does not say which file this piece is about")
        head = text[:text.find("## assignment")]
        self.assertIn(
            "data/fetcher.py", head,
            "the file the piece owes is not in the brief BEFORE the "
            "assignment: the worker reads the brief from the top")

    def test_the_brief_says_the_inputs_are_the_other_pieces_files(self):
        """The inputs are named as what they are: other pieces' work."""
        text = _render(THE_DATA_LAYER)
        self.assertIn(
            "OTHER pieces", text,
            "the brief does not say that the inputs belong to other pieces")
        self.assertIn(
            "Do not read them", text,
            "the brief tells the worker to read the other files of the set")

    def test_the_brief_does_not_hand_over_a_bare_list_of_paths(self):
        """The old brief handed over '## inputs' and a list of paths."""
        text = _render(THE_DATA_LAYER)
        self.assertNotIn(
            "\n## inputs\n", text,
            "the brief still renders the inputs as a bare list of paths, "
            "which reads as 'read these'")
        self.assertIn("- data/fetcher.py", text,
                      "the input itself is gone from the brief")

    def test_a_piece_with_no_inputs_still_says_what_it_owes(self):
        """The contract is about the FILE, not about the inputs."""
        text = _render(THE_PACKAGING)
        self.assertIn("YOUR FILE", text,
                      "a piece with no inputs is not told which file it owes")
        self.assertIn(
            "jobs/cc334418-9e41-44d7-ab93-6493d067a718/packaging/build.py",
            text, "the file the piece owes is not named")
        self.assertNotIn(
            "OTHER pieces", text,
            "a piece with no inputs is told about the other pieces")

    def test_the_specs_own_words_are_not_taken_away(self):
        """The fix ADDS the contract. The model's words stay."""
        text = _render(THE_DATA_LAYER)
        self.assertIn("Build the Python data layer", text)
        self.assertIn("StockFetchError", text)
        self.assertIn("## output_path", text)
        self.assertIn("## quality_bar", text)

    def test_a_spec_with_no_file_is_left_alone(self):
        """A spec that is not a piece's is not given a file contract."""
        text = _render({"assignment": "Do the thing."})
        self.assertNotIn("YOUR FILE", text)
        self.assertNotIn("OTHER pieces", text)
        self.assertIn("## assignment", text)


if __name__ == "__main__":
    unittest.main()
