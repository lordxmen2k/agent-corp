"""Keep the best draft (v2.2.32).

Why this module exists
----------------------
``write_file`` was write-once *per turn*, not per *quality*. A revision is a
new turn, so a revision could freely overwrite the pinned deliverable with a
worse draft. Live symptom on the verification run: a 19 003-byte draft that
passed every deterministic check was replaced by an 887-byte draft that was
missing required sections -- the job shipped the worse file because it was
written last.

So the pinned deliverable is not "the file the worker wrote last"; it is
**the best draft produced so far**. This module owns that decision:

* :func:`score_content` scores a draft against the role card's deterministic
  checks;
* :func:`compare` says which of two drafts is better;
* :func:`check_text` is the single source of truth for the text-level
  deterministic rules, shared with the QC path so the kernel and the rubric
  can never disagree about what "good" means.

Design rules
------------
1. A candidate that passes every check beats one that does not.
2. Between two passing candidates the longer one wins.
3. Between two failing candidates the one with fewer failures wins.
4. A TIE goes to the incoming candidate. A revision of equal quality must
   still take effect, otherwise a revision could never replace the draft QC
   rejected and the job would loop forever.
5. No draft is ever lost: a rejected candidate is written to a sidecar under
   ``<job>/.revisions/``.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

# Where rejected candidates and superseded versions are parked, relative to
# the job folder. It is a DOT directory so it never shows up in a deliverable
# listing, and it is a directory (not a file) so the auto-deliver watchdog's
# ``p.is_file()`` scan cannot pick it up as a deliverable.
REVISIONS_DIRNAME = ".revisions"

# How many times a worker may rewrite the SAME path within one turn.
#
# A rewrite is only permitted after keep-the-best REJECTED the previous
# candidate and told the model exactly what was wrong. That is a
# fix-your-draft loop with feedback, not the six-blind-rewrites-per-turn hole
# that v2.2.9 closed.
MAX_DRAFT_ATTEMPTS = int(os.environ.get("AGENT_MAX_DRAFT_ATTEMPTS", "3"))


# ---- unfilled template slots ---------------------------------------------
#
# Live symptom (the saltwater press kit, job 1b35506f): the brief demanded
# the founding year, the founders' names and the press contact, and supplied
# none of them. The worker did the only honest thing and left the fields
# empty -- "[FOUNDER ONE NAME]", "[EMAIL]", "[FOUNDING YEAR]" -- and the
# company SHIPPED it. The QC passed it and the eval scored it 1.000 on
# every dimension, because "no placeholders" was enforced by a list of five
# words (TODO, FIXME, placeholder, TBD, lorem ipsum) and none of those
# words is in "[EMAIL]".
#
# A word list cannot see a template. This rule can.

# A bracketed FIELD NAME: "[EMAIL]", "[FOUNDER ONE NAME]", "[TOWN, MAINE]",
# "[WHAT THEY DO: a hint]". This is the shape a template leaves behind when
# it ships unfilled.
#
# It requires the bracket to start with an upper-case letter, so a note to
# a human in prose -- "[pending client confirmation: which booking details
# PawPal lets you add or edit]" -- is NOT a slot. A slot is a field waiting
# for a value; a note is a sentence.
_TEMPLATE_SLOT = re.compile(
    r"\[([A-Z][A-Z0-9]*(?:[ ,.'&/()\-]+[A-Z0-9][A-Z0-9 ,.'&/()\-]*)*)"
    r"(?::[^\[\]]*)?\]"
)

# Markdown and code constructs that merely LOOK like a bracketed slot.
_FENCED_CODE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_MD_LINK = re.compile(r"\[[^\]\n]*\]\([^)\n]*\)")
_MD_REFDEF = re.compile(r"^[ \t]*\[[^\]\n]+\]:[ \t]+\S+.*$", re.MULTILINE)


_PROSE_SUFFIXES = (".md", ".markdown", ".txt", ".text", ".rst", ".adoc", ".org")

#: The suffixes of the files whose bytes are NOT text.
#:
#: v2.2.330. This list MOVED here from ``agent.py`` and it is now the ONE
#: list: "which files are binary" is a fact about a file, and the agent
#: module and the content-check module both need it. Two lists is how a
#: second definition quietly replaces the first.
BINARY_FILE_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".avif",
    ".pdf", ".zip", ".gz", ".tar", ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp3", ".mp4", ".webm", ".wasm",
)


def is_binary_path(path: str) -> bool:
    """True when the file's bytes are NOT text.

    v2.2.330. ONE reader for "this file is binary", so the agent module
    (which refuses to send a worker to a tool that cannot produce the
    bytes) and the content checks (which must not read a PNG as prose)
    cannot disagree.
    """
    text = str(path or "").strip().lower()
    return text.endswith(BINARY_FILE_SUFFIXES)



def is_prose_path(path: str) -> bool:
    """Is this deliverable PROSE, or is it code/data?

    v2.2.58. The word-count and required-section checks are PROSE
    checks: "the document must have at least 30 words" means something
    for a press kit and nothing at all for a stylesheet.

    The live symptom: the Programmer's card carries ``min_words: 30``,
    and that card is the one that builds landing pages. So a complete,
    correct ``app.js`` of twenty lines was failed by the reviewer with
    "word count 20 < min 30" -- a fact about prose, applied to a
    script. A check that cannot be right must not be run.

    A file with no extension counts as prose: that is what a document
    usually is, and the strict reading is the safe one there.
    """
    name = str(path or "").strip().lower()
    if not name:
        return True
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    if "." not in name:
        return True
    suffix = name[name.rfind("."):]
    return suffix in _PROSE_SUFFIXES


def find_template_slots(content: str) -> list[str]:
    """The unfilled template slots in a document.

    Returns the slot text, in the order it appears, without duplicates.
    Empty when the document is not a template.
    """
    text = content or ""
    # Strip the things that are not prose before looking for slots.
    text = _FENCED_CODE.sub(" ", text)
    text = _INLINE_CODE.sub(" ", text)
    text = _MD_LINK.sub(" ", text)
    text = _MD_REFDEF.sub(" ", text)

    found: list[str] = []
    seen: set[str] = set()
    for m in _TEMPLATE_SLOT.finditer(text):
        token = m.group(0).strip()
        if token in seen:
            continue
        seen.add(token)
        found.append(token)
    return found


@dataclass
class DraftScore:
    """How good a draft is, by the only objective measure we have."""

    ok: bool = True                  # passed every deterministic check
    failures: list[str] = field(default_factory=list)
    words: int = 0
    bytes: int = 0
    sections_found: int = 0
    checks_present: bool = False     # False = the role card defines no checks

    @property
    def rank(self) -> tuple[int, int, int]:
        """The sort key. Higher is better."""
        return (1 if self.ok else 0, -len(self.failures), self.words)
    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "failures": list(self.failures),
            "words": self.words,
            "bytes": self.bytes,
            "sections_found": self.sections_found,
            "checks_present": self.checks_present,
        }


def _line_at(content: str, index: int) -> str:
    """The line of ``content`` that contains ``index``."""
    start = content.rfind("\n", 0, index) + 1
    end = content.find("\n", index)
    if end == -1:
        end = len(content)
    return content[start:end]


# Words that turn a mention into a prohibition. A deliverable that says
# "no placeholder text" is stating the rule, not breaking it.
_PROHIBITION_MARKERS = (
    "no ", "not ", "never", "without", "avoid", "free of", "must not",
    "do not", "don't", "cannot", "can't", "zero ", "none of", "rather than",
)


def _prohibits_the_phrase(line: str, phrase: str) -> bool:
    """Is this mention of ``phrase`` a PROHIBITION of it?

    v2.2.74. The check exists to catch placeholder text in a
    deliverable. A deliverable that QUOTES the rule it is following --
    "No placeholder text of any kind: no "Lorem ipsum", no "Your text
    here"" -- is the opposite of the failure the check is for.

    The prohibition has to be in the same LINE: a line that says the
    phrase is banned is a rule; a line elsewhere in the document saying
    "banned: placeholder" does not launder a real placeholder.
    """
    low = line.lower()
    if phrase.lower() not in low:
        return False
    for marker in _PROHIBITION_MARKERS:
        if marker in low:
            # the marker must come BEFORE the phrase: "this is not a
            # placeholder" is a prohibition; "a placeholder is not
            # allowed here" is a description of the banned thing.
            if low.find(marker) < low.find(phrase.lower()):
                return True
    return False


def _is_a_markup_token(content: str, start: int, end: int) -> bool:
    """Is this occurrence of a banned phrase part of a MARKUP token?

    v2.2.352. THE WORD IS BANNED FOR PROSE, NOT FOR MARKUP.

    "placeholder" is an HTML ATTRIBUTE NAME and a CSS PSEUDO-ELEMENT.
    A stylesheet that styles ``::placeholder`` and a form that says
    ``placeholder="Acme Support"`` are real work -- and the ban failed
    them both, for the word in the middle of a token.

    So an occurrence inside a tag, after a colon (a CSS pseudo, a YAML
    or JSON key) or before an ``=`` (an attribute) is a MARKUP token and
    not an unfilled field. The word in prose -- "the placeholder text" --
    is still a failure.

    Live proof -- the NimbusDesk eval job (f7ae2aff), measured on the
    v2.2.351 build, 2026-11-25: the stylesheet's piece was auto-failed
    for "contains banned phrase: 'placeholder'" because it styled
    ``::placeholder``, and the file was correct.
    """
    before = content[:start]
    after = content[end:end + 1]
    # GLUED to the token around it: a CSS pseudo-element (``::placeholder``)
    # or a vendor-prefixed pseudo-class (``-ms-input-placeholder``) or a
    # quoted key (``"placeholder":``). The phrase is part of a larger
    # token, so it is not the word.
    #
    # A tag CLOSER is not a glue: ``<p>Lorem ipsum</p>`` is the visible
    # prose of the page, and the ban has to reach it.
    if before:
        _prev = before[-1]
        if (not _prev.isspace() and not _prev.isalnum()
                and _prev not in "_>"):
            return True
    # an attribute assignment: placeholder="..."
    if after == "=":
        return True
    return False


#: The comment syntax of a file type, by extension.
#:
#: v2.2.368. THE COMMENT SYNTAX IS THE FILE TYPE'S, NOT THE CHECKER'S.
#:
#: A ``#`` starts a comment in Python and a colour in CSS, so the checker
#: cannot guess: the extension decides. A file type with no entry here has
#: no comments the checker knows about, and nothing changes for it.
_COMMENT_SYNTAX: dict[str, tuple[str, ...]] = {
    ".css": ("block",),
    ".scss": ("block",),
    ".less": ("block",),
    ".html": ("html",),
    ".htm": ("html",),
    ".xml": ("html",),
    ".svg": ("html",),
    ".md": ("html",),
    ".markdown": ("html",),
    ".py": ("hash",),
    ".sh": ("hash",),
    ".bash": ("hash",),
    ".yaml": ("hash",),
    ".yml": ("hash",),
    ".toml": ("hash",),
    ".ini": ("hash",),
    ".cfg": ("hash",),
    ".rb": ("hash",),
    ".pl": ("hash",),
    ".php": ("block", "slash"),
    ".js": ("block", "slash"),
    ".mjs": ("block", "slash"),
    ".jsx": ("block", "slash"),
    ".ts": ("block", "slash"),
    ".tsx": ("block", "slash"),
    ".go": ("block", "slash"),
    ".rs": ("block", "slash"),
    ".java": ("block", "slash"),
    ".c": ("block", "slash"),
    ".h": ("block", "slash"),
    ".cpp": ("block", "slash"),
    ".hpp": ("block", "slash"),
    ".cs": ("block", "slash"),
}


def _comment_spans(content: str, path: str) -> list[tuple[int, int]]:
    """The source comments of this file, as (start, end) spans.

    v2.2.368. A COMMENT IS NOT THE DELIVERABLE.

    The banned-phrase check reads what the customer READS, and a comment
    is not read: it is a note to whoever opens the source. So the check
    needs to know where the comments are, and that is a property of the
    FILE TYPE -- which is why the extension decides and not the checker.

    A line comment only opens at the start of a line or after a space, so
    a ``#`` inside a string (``"#ffffff"``) and a ``//`` inside a URL
    (``https://``) do not swallow the rest of the line.
    """
    ext = os.path.splitext(str(path or ""))[1].lower()
    syntax = _COMMENT_SYNTAX.get(ext)
    if not syntax or not content:
        return []
    spans: list[tuple[int, int]] = []
    for kind in syntax:
        if kind == "block":
            i = 0
            while True:
                a = content.find("/*", i)
                if a < 0:
                    break
                b = content.find("*/", a + 2)
                if b < 0:
                    spans.append((a, len(content)))
                    break
                spans.append((a, b + 2))
                i = b + 2
        elif kind == "html":
            i = 0
            while True:
                a = content.find("<!--", i)
                if a < 0:
                    break
                b = content.find("-->", a + 4)
                if b < 0:
                    spans.append((a, len(content)))
                    break
                spans.append((a, b + 3))
                i = b + 3
        elif kind in ("hash", "slash"):
            opener = "#" if kind == "hash" else "//"
            for m in re.finditer(re.escape(opener), content):
                a = m.start()
                if a > 0 and not content[a - 1].isspace():
                    # A colour in a string, a URL, a word glued to it.
                    continue
                eol = content.find("\n", a)
                spans.append((a, len(content) if eol < 0 else eol))
    return spans


def _is_inside_a_span(spans: list[tuple[int, int]], pos: int) -> bool:
    """Is this position inside one of these spans?"""
    for a, b in spans:
        if a <= pos < b:
            return True
    return False


def check_text(content: str, checks: dict[str, Any], path: str = "") -> list[str]:
    """The text-level deterministic checks.

    Returns a list of failure messages; an empty list means everything
    passed. This is the SINGLE implementation of these rules -- the QC path
    (``tools._run_deterministic_checks``) reads the file and delegates here,
    and so does the keep-the-best scorer, so the two can never disagree.

    ALWAYS ON, regardless of what the role card asks for:

      - a deliverable may not be an UNFILLED TEMPLATE.

    That rule is on because the alternative was measured, not assumed: a
    press kit shipped with "[FOUNDER ONE NAME]" and "[EMAIL]" in it, the
    QC passed it, and the eval scored it 1.000 -- "no placeholders" was a
    list of five words and none of them was in "[EMAIL]". A role card that
    legitimately writes ABOUT templates can set ``allow_template_slots:
    true`` to opt out.

    Supported checks:
      - ``min_words`` / ``max_words``
      - ``no_banned_phrases``
      - ``required_sections``
      - ``csv_has_columns`` / ``row_count_equals_input`` (CSV only)

    ``file_exists`` is deliberately NOT handled here: this function is handed
    content that exists by definition.
    """
    failures: list[str] = []
    checks = checks or {}
    is_csv = str(path or "").lower().endswith(".csv")
    is_prose = is_prose_path(path)
    # v2.2.330. A BINARY FILE IS NOT SCANNED FOR TEMPLATE SLOTS.
    #
    # The slot rule is a PROSE rule: it looks for a bracketed FIELD NAME
    # ("[EMAIL]", "[FOUNDER ONE NAME]") that a template leaves behind.
    # A PNG has no fields -- but its bytes, read as text, are full of
    # bracketed runs of capitals by accident.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured on
    # the deployed v2.2.329 build, 2026-11-22. The deterministic check
    # failed the customer's own PWA icons:
    #
    #     deterministic check failed: frontend/public/icons/icon-192.png:
    #         contains unfilled template slot(s): [WR]
    #     deterministic check failed:
    #         frontend/public/icons/icon-maskable-512.png: contains
    #         unfilled template slot(s): [W:޾ŎbtdA֓S* 5`Q4>Ձw3o?1r٣]
    #
    # Those are the PNG's own bytes, not a template. The icon was a REAL
    # 512x512 PNG, and the check failed it for ever -- so the piece could
    # never pass, and the job could never ship the icons the customer
    # named. A check that cannot be right must not be run (v2.2.58).
    is_binary = is_binary_path(path)
    if (not is_csv and not is_binary
            and not checks.get("allow_template_slots")):
        slots = find_template_slots(content)
        if slots:
            shown = ", ".join(slots[:6])
            if len(slots) > 6:
                shown += f" (+{len(slots) - 6} more)"
            failures.append(f"contains unfilled template slot(s): {shown}")
    if not checks:
        return failures
    try:
        if is_csv:
            import csv as _csv
            from io import StringIO
            reader = _csv.DictReader(StringIO(content))
            rows = list(reader)
            cols = reader.fieldnames or []
            if checks.get("csv_has_columns"):
                required = checks["csv_has_columns"]
                missing = [c for c in required if c not in cols]
                if missing:
                    failures.append(f"CSV missing columns: {missing}")
            if checks.get("row_count_equals_input"):
                expected = checks.get("input_row_count", 0)
                if expected and len(rows) != expected:
                    failures.append(
                        f"CSV row count {len(rows)} != input {expected}"
                    )
            text = content.lower()
        else:
            text = content.lower()
        if checks.get("no_banned_phrases"):
            # v2.2.368. A COMMENT IS NOT THE DELIVERABLE.
            #
            # The word in a source comment is a note to whoever opens the
            # file, not something the customer reads -- so the ban does not
            # reach it. The template-slot rule above is NOT touched: a file
            # with "[FOUNDER ONE NAME]" in it, even in a comment, is still
            # a file with an unfilled field.
            #
            # Live proof -- the operator's own job (48f3ba8f), measured on
            # the deployed v2.2.367 build, 2026-11-30: the QC failed a
            # CORRECT stylesheet for "contains banned phrase: 'placeholder'",
            # because the word was in the file's design-notes comment
            # ("- #symbol  placeholder  "Enter ticker, e.g. AAPL""). The
            # same thing had happened on job cc334418.
            comment_spans = _comment_spans(content, path)
            for phrase in checks["no_banned_phrases"]:
                # Word boundary so "placeholder" does not match
                # "no placeholders".
                for match in re.finditer(
                        r"\b" + re.escape(str(phrase).lower()) + r"\b", text):
                    # v2.2.74: a deliverable that PROHIBITS the phrase is
                    # not violating it.
                    #
                    # Live proof: the Rainshadow Coffee copy deck said
                    #   "No placeholder text of any kind: no "Lorem
                    #    ipsum", no "Your text here", no TODO..."
                    # and the banned-phrase check failed it for
                    # containing "placeholder". The copywriter was
                    # obeying the brief, and the check punished it for
                    # saying so. A rule the worker can only trip by
                    # writing the rule down is a rule that punishes good
                    # work.
                    line = _line_at(content, match.start())
                    if _prohibits_the_phrase(line, str(phrase)):
                        continue
                    # v2.2.352. A MARKUP TOKEN IS NOT AN UNFILLED FIELD.
                    #
                    # "placeholder" is an HTML ATTRIBUTE NAME and a CSS
                    # PSEUDO-ELEMENT. The word in the middle of a token
                    # is not an unfilled template, and the check failed a
                    # correct stylesheet for it.
                    if _is_a_markup_token(content, match.start(),
                                          match.end()):
                        continue
                    if _is_inside_a_span(comment_spans, match.start()):
                        continue
                    failures.append(f"contains banned phrase: '{phrase}'")
                    break
        if checks.get("min_words") and not is_csv and is_prose:
            word_count = len(content.split())
            if word_count < checks["min_words"]:
                failures.append(
                    f"word count {word_count} < min {checks['min_words']}"
                )
        if checks.get("max_words") and not is_csv and is_prose:
            word_count = len(content.split())
            if word_count > checks["max_words"]:
                failures.append(
                    f"word count {word_count} > max {checks['max_words']}"
                )
        if checks.get("required_sections") and not is_csv and is_prose:
            for section in checks["required_sections"]:
                if str(section).lower() not in content.lower():
                    failures.append(f"missing required section: '{section}'")
    except Exception as e:  # noqa: BLE001
        failures.append(f"check error: {e}")
    return failures


def score_content(content: str, checks: dict[str, Any], path: str = "") -> DraftScore:
    """Score a draft's content against a role card's deterministic checks."""
    content = content or ""
    checks = checks or {}
    is_csv = str(path or "").lower().endswith(".csv")
    failures = check_text(content, checks, path=path)
    sections = 0
    for section in (checks.get("required_sections") or []):
        if str(section).lower() in content.lower():
            sections += 1
    return DraftScore(
        ok=not failures,
        failures=failures,
        words=0 if is_csv else len(content.split()),
        bytes=len(content.encode("utf-8", errors="ignore")),
        sections_found=sections,
        checks_present=bool(checks),
    )


def compare(a: DraftScore, b: DraftScore) -> int:
    """Compare two drafts.

    Returns > 0 when ``a`` is better, < 0 when ``a`` is STRICTLY WORSE, and
    0 when they tie. The caller keeps the existing draft only when the
    candidate is strictly worse.

    The rule, and why it is this rule:

    * **With deterministic checks**, the checks decide. A candidate that
      fails a check the existing draft passes is strictly worse, and is
      refused. Two candidates that are equally contract-valid TIE, and a
      tie goes to the incoming candidate -- otherwise a revision could
      never replace the draft QC rejected and the job would loop forever.
      Length is deliberately NOT part of this comparison: once both drafts
      satisfy the contract, "longer" is not evidence of quality, and the
      existing draft may well be one the QC already rejected.

    * **Without deterministic checks** there is no objective signal about
      the content, so the only thing we can protect is the size of the
      deliverable: a candidate shorter than the existing one is strictly
      worse.

    * The always-on rules (a deliverable may not be an unfilled template)
      apply to BOTH cases. They are failures like any other, so a clean
      draft always beats a template, whether or not the role card has
      checks of its own.
    """
    if a.ok != b.ok:
        return 1 if a.ok else -1
    if len(a.failures) != len(b.failures):
        return 1 if len(a.failures) < len(b.failures) else -1
    if a.checks_present and b.checks_present:
        return 0
    if a.words != b.words:
        return 1 if a.words > b.words else -1
    return 0


# ---- sidecar paths -------------------------------------------------------

def revisions_dir(base: Any, rel_path: str) -> Any:
    """The ``.revisions`` directory that belongs to ``rel_path``."""
    from pathlib import Path
    p = Path(base) / rel_path
    return p.parent / REVISIONS_DIRNAME


def _sidecar_name(rel_path: str, kind: str, n: int) -> str:
    """``<stem>.<kind>-<n><suffix>`` next to the deliverable's folder."""
    from pathlib import Path
    p = Path(rel_path)
    suffix = p.suffix or ".md"
    stem = p.stem or "deliverable"
    return f"{stem}.{kind}-{n}{suffix}"


def next_sidecar(base: Any, rel_path: str, kind: str) -> Any:
    """The next free sidecar path for ``rel_path``.

    ``kind`` is ``"candidate"`` for a rejected candidate and ``"v"`` for an
    archived previous version.
    """
    d = revisions_dir(base, rel_path)
    d.mkdir(parents=True, exist_ok=True)
    for n in range(1, 1000):
        cand = d / _sidecar_name(rel_path, kind, n)
        if not cand.exists():
            return cand
    return d / _sidecar_name(rel_path, kind, 999)


def is_revision_artifact(rel_path: str) -> bool:
    """True when a path is a sidecar, not a deliverable."""
    return REVISIONS_DIRNAME in str(rel_path or "").replace("\\", "/").split("/")
