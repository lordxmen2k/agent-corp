"""A FILE THAT STOPS IN THE MIDDLE OF A LINE IS NOT A DELIVERABLE (v2.2.322).

Found LIVE on the customer's own job, measured on the deployed v2.2.321
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED
-------------

The provider cut two of the thirty files the customer named off in the
middle of an expression. ``frontend/src/App.tsx`` ended at::

    value={token

and ``tests/e2e/flows.spec.ts`` ended at::

    const pwned = await page.evaluate(() => (window as unknown as Record<string,

The project's own typecheck reports six errors in the first and one in
the second. They are not deliverables; they are the first half of two files.

AND THE QC PASSED ONE OF THEM
-----------------------------

The measurement that matters is in the piece's own record. The file on
disk and the verdict agree, byte for byte::

    ON DISK  bytes=32815  sha256=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22
    passed   id=1c40e6ae  qc_file_hash=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22

So the QC judged the TRUNCATED bytes and passed them, and the kernel
recorded that verdict as final. The customer would have received a file
that does not compile, and the kernel had no opinion about it at all.

WHY NOTHING CAUGHT IT
---------------------

Because there is no check for it. ``static_check`` reads HTML and CSS;
``drafts`` reads prose and CSV; ``imagecheck`` reads pictures. A
TypeScript file is read by NONE of them -- the grep for ``tsc``,
``eslint``, ``ast.parse`` and ``compile(`` across the kernel returns
nothing outside the test suite. The model reviewer cannot compile the
file either, and a file that stops mid-expression reads like a file that
ends a little early.

THE RULE
--------

**A file that stops in the middle of a line is not a deliverable.** A
source file whose brackets do not balance does not parse, in any of the
languages the kernel ships, and a file that does not parse is not
something a customer can run.

WHAT THIS CHECK DOES NOT CLAIM
------------------------------

It reads the file's OWN BYTES. It is a structural check, not a compiler,
and it is deliberately one-sided:

* it says nothing when it cannot read the file with confidence (the scan
  ended inside a string or a comment -- an apostrophe in a line of JSX
  text looks exactly like an unclosed quote), because a check that
  guesses is a check that sends a good file round the loop for ever;
* it says nothing about a file that was cut off exactly at a token
  boundary, because a complete-looking file is a complete-looking file.

So the project's own compiler remains the authority on whether the code
is RIGHT. This check only answers whether the file is WHOLE.

THE SCANNER IS ABOUT THE LANGUAGE, NOT ABOUT THE TEXT
------------------------------------------------------

A reader that assumes one language's syntax reads another language's
code as code, and that is how a reader invents defects. Measured on
this repository's own 532 source files, the first three versions of this
scanner reported 10 files as broken and every one of the reports was
the scanner's fault:

* ``//`` is a LINE COMMENT in JavaScript and FLOOR DIVISION in Python.
  Reading ``len(words) // 2)`` as a comment swallowed the closing
  bracket and the file with it.
* ``#`` is a COMMENT in Python, Ruby and the shell -- and a comment that
  holds an apostrophe is how a reader loses a whole file.
* a ``/`` after an ``=`` opens a REGEX LITERAL in JavaScript and is a
  division everywhere else.

So the comment syntaxes, the regex literal and the string rules are
chosen by the file's SUFFIX, and the suffix is the only thing the reader
looks at to decide.

ONE READER
----------

``incomplete_reason`` is the only place that answers "is this text a
whole file?", and ``file_incomplete_reason`` is the only place that
answers it about a file on disk. The QC, the owed-file reader and the
write gate all ask the same reader, so they cannot disagree about which
files are broken.
"""

from __future__ import annotations

from pathlib import Path

#: The file kinds whose SOURCE TEXT is read for completeness.
#:
#: Deliberately NOT here: ``.json``, ``.yaml``, ``.yml``, ``.md``,
#: ``.txt``, ``.html``, ``.css``, ``.xml`` and ``.svg``. Their structure
#: is not bracket structure, and the checks that already read them
#: (the manifest check, the draft check, the image check) are better at
#: them than a bracket counter.
SOURCE_SUFFIXES: frozenset[str] = frozenset({
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".py", ".go", ".rs", ".java", ".kt", ".kts", ".cs",
    ".rb", ".php", ".swift", ".scala",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".m", ".mm",
    ".sh", ".bash", ".zsh", ".sql", ".vue", ".svelte",
})

#: The biggest file the reader will read.
MAX_SOURCE_BYTES = 4 * 1024 * 1024

#: The bracket that closes each opener.
_OPENERS: dict[str, str] = {"(": ")", "{": "}", "[": "]"}

#: The brackets that close something.
_CLOSERS: frozenset[str] = frozenset({")", "}", "]"})

#: The languages in which a ``/`` can open a REGEX LITERAL.
#:
#: v2.2.322. This is a JavaScript fact, and getting it wrong is not a
#: small thing. A scanner that treats every ``/`` after an ``=`` as the
#: start of a regex swallows the rest of a PYTHON file looking for the
#: closing ``/`` -- and the file's brackets go with it, so a whole file
#: that is perfectly fine is reported as broken.
_REGEX_LITERAL_LANGUAGES: frozenset[str] = frozenset({
    ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
})

#: The languages in which ``//`` and ``/* ... */`` are COMMENTS.
#:
#: NOT Python: there ``//`` is floor division, and a reader that treats
#: it as a comment swallows the rest of the line -- closing brackets and
#: all. That was 5 of the 10 false positives this reader produced on
#: the repo's own source.
_SLASH_COMMENT_LANGUAGES: frozenset[str] = frozenset({
    ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
    ".go", ".rs", ".java", ".kt", ".kts", ".cs", ".scala",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".m", ".mm",
    ".swift", ".php", ".vue", ".svelte", ".sql",
})

#: The languages in which a ``#`` starts a COMMENT.
#:
#: A comment that holds an apostrophe is a scanner's disaster: the ``#``
#: is not a string delimiter, so a reader that does not know about it
#: opens a string at the apostrophe and swallows the code after it --
#: brackets and all.
_HASH_COMMENT_LANGUAGES: frozenset[str] = frozenset({
    ".py", ".rb", ".sh", ".bash", ".zsh", ".php",
})

#: The languages in which a ``--`` starts a COMMENT.
_DASH_COMMENT_LANGUAGES: frozenset[str] = frozenset({".sql"})

#: The languages in which ``<!--`` starts a COMMENT.
_HTML_COMMENT_LANGUAGES: frozenset[str] = frozenset({".vue", ".svelte"})

#: A ``/`` after one of these cannot be a division, so in a language with
#: regex literals it opens one.
#:
#: v2.2.322. ``<``, ``>`` and ``}`` are NOT in this list, and that is not
#: an oversight -- they are the JSX characters. A JSX closing tag is
#: ``</p>`` and a self-closing tag ends ``/>``; both put a ``/`` where a
#: reader that is looking for a regex literal will not expect one, and
#: the reader swallows the rest of the file looking for the closing
#: ``/``. Measured on the customer's own ``frontend/src/App.tsx``: the
#: reader lost its way at the ``</p>`` on line 610 and again at the
#: ``/>`` of the input on line 777, and reported the file as whole.
_CANNOT_END_AN_EXPRESSION: frozenset[str] = frozenset(
    "(,=:[!&|?{;+-*%~^")

#: The words after which a ``/`` opens a regex literal.
_KEYWORDS_BEFORE_A_REGEX: frozenset[str] = frozenset({
    "return", "typeof", "case", "in", "of", "do", "else", "yield",
    "await", "new", "delete", "void", "instanceof", "throw",
})


def _suffix_of(name: str) -> str:
    """The lower-case suffix of a file name, with the dot."""
    text = str(name or "").replace("\\", "/")
    text = text.split("?", 1)[0].split("#", 1)[0]
    if "/" in text:
        text = text.rsplit("/", 1)[-1]
    dot = text.rfind(".")
    if dot < 0:
        return ""
    return text[dot:].lower()


def is_source_file(name: str) -> bool:
    """True when ``name`` names a SOURCE file.

    The decision is made from the file's NAME alone -- the same kind of
    decision the other readers make -- so the QC, the owed-file reader
    and the write gate all agree about which files are source.
    """
    return _suffix_of(name) in SOURCE_SUFFIXES


def _skip_regex(text: str, start: int) -> int:
    """The index just past the regex literal at ``start``, or -1."""
    i = start + 1
    n = len(text)
    in_class = False
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "\n":
            return -1
        if in_class:
            if ch == "]":
                in_class = False
        elif ch == "[":
            in_class = True
        elif ch == "/":
            i += 1
            while i < n and text[i].isalpha():
                i += 1
            return i
        i += 1
    return -1


def _scan(text: str, suffix: str = "") -> tuple[list[str], bool]:
    """The brackets still open at the end, and whether the scan RELIED.

    ``reliable`` is False when the scan could not read the file with
    confidence -- it ended inside a string or a comment. In that case the
    bracket count means nothing, and the caller must not claim anything.

    ``suffix`` says which LANGUAGE this is, and the language decides the
    comment syntaxes, the regex literal and the string rules.
    """
    slash_comments = suffix in _SLASH_COMMENT_LANGUAGES
    hash_comments = suffix in _HASH_COMMENT_LANGUAGES
    dash_comments = suffix in _DASH_COMMENT_LANGUAGES
    html_comments = suffix in _HTML_COMMENT_LANGUAGES
    regex_literals = suffix in _REGEX_LITERAL_LANGUAGES

    stack: list[str] = []
    i = 0
    n = len(text)
    prev = ""   # the last significant character
    word = ""   # the word being read
    while i < n:
        ch = text[i]
        if hash_comments and ch == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
            word = ""
            continue
        if dash_comments and ch == "-" and text[i:i + 2] == "--":
            j = text.find("\n", i)
            i = n if j < 0 else j
            word = ""
            continue
        if html_comments and text[i:i + 4] == "<!--":
            j = text.find("-->", i + 4)
            if j < 0:
                return stack, False
            i = j + 3
            word = ""
            continue
        if slash_comments and ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                j = text.find("\n", i)
                i = n if j < 0 else j
                word = ""
                continue
            if nxt == "*":
                j = text.find("*/", i + 2)
                if j < 0:
                    return stack, False
                i = j + 2
                word = ""
                continue
        if ch in "\"'`":
            # A TRIPLE-quoted string is one string. Python's docstrings
            # are the common case, and a reader that reads ``"""`` as an
            # empty string followed by an open one loses the whole file.
            triple = text[i:i + 3]
            if len(triple) == 3 and triple[1] == ch and triple[2] == ch:
                j = text.find(triple, i + 3)
                if j < 0:
                    return stack, False
                i = j + 3
                prev = ch
                word = ""
                continue
            j = i + 1
            closed = False
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == ch:
                    j += 1
                    closed = True
                    break
                j += 1
            if not closed:
                return stack, False
            i = j
            prev = ch
            word = ""
            continue
        if ch == "/" and regex_literals and (
                not prev or prev in _CANNOT_END_AN_EXPRESSION
                or word in _KEYWORDS_BEFORE_A_REGEX):
            j = _skip_regex(text, i)
            if j < 0:
                return stack, False
            i = j
            prev = "/"
            word = ""
            continue
        if ch in _OPENERS:
            stack.append(ch)
        elif ch in _CLOSERS:
            if stack:
                stack.pop()
        if ch == "\n":
            word = ""
        elif ch.isalnum() or ch == "_":
            word += ch
        elif not ch.isspace():
            word = ""
        if not ch.isspace():
            prev = ch
        i += 1
    return stack, True


def incomplete_reason(text: str, name: str = "") -> str:
    """The reason the text is not a WHOLE file, or "" when it is.

    The empty string is the honest answer for a file the reader could not
    read with confidence: a check that guesses sends a good file round
    the loop for ever.
    """
    if not text:
        return ""
    stack, reliable = _scan(text, _suffix_of(name))
    if not reliable or not stack:
        return ""
    opener = stack[-1]
    return (
        "the file is not a whole file: it ends with %d unclosed bracket(s) "
        "(the last one is %r, never closed)"
        % (len(stack), opener)
    )


def incomplete_reason_for_content(content: str, name: str = "") -> str:
    """The reason the content is not a whole file, or "" when it is."""
    if not is_source_file(name):
        return ""
    return incomplete_reason(content, name)


def file_incomplete_reason(path: str | Path) -> str:
    """The reason the file on disk is not a whole file, or "" when it is.

    A file that is not there, a file that is not a source file, a file
    that cannot be read and a file that is too big to read all answer the
    same way: this check has nothing to say about them.
    """
    try:
        p = Path(path)
        if not p.is_file():
            return ""
        if p.stat().st_size > MAX_SOURCE_BYTES:
            return ""
        raw = p.read_bytes()
    except OSError:
        return ""
    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 -- a broken mount is not a crash
        return ""
    return incomplete_reason_for_content(text, p.name)
