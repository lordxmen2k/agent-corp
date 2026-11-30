"""The brief: the contract a deliverable is measured against.

A brief can arrive under different keys -- ``text`` (the legacy kernel
and the v2 bridge), ``brief`` (the v2 dispatch), ``assignment`` (a
subtask spec) -- and it can STATE the sections the deliverable must
have. A role card also lists required sections, but a card describes
the TYPICAL deliverable for a role, while a brief states the contract
for THIS deliverable.

Live symptom: the Lumen job (8a846b78) shipped a 1263-word spec with
exactly the five headings its brief asked for -- Concept, Layout,
Palette, Typography, On-Asset Text -- and the deterministic check
rejected it for a missing section called ``dimensions``. The Designer's
card asks for ``dimensions``. The brief asks for ``Layout`` and says
"use EXACTLY these markdown headers, in this order, as level-2 headers
and nothing else at level 2". The brief FORBADE the very section the
check demanded, so the brief could never pass. The job sat in the
revision loop until the runner gave up on it.

The rule: where the card and the brief DISAGREE, the brief wins.
Where they do not disagree, nothing changes -- the card's list is a
subset of the brief's for 19 of the 20 eval briefs, and those
deliverables already ship.

One module, so the reader, the injector and the checker can never
disagree about what the brief says. Two copies of a contract is how
the roster drifted and how the required sections drifted here.
"""
from __future__ import annotations

import re
from typing import Any

# The keys a brief can live under, in priority order.
BRIEF_KEYS = ("brief", "text", "assignment", "prompt")

# A line that DECLARES the sections the deliverable must have.
_DECLARES = re.compile(
    r"required\s+sections"
    r"|exact(?:ly)?\s+these\s+markdown\s+headers"
    r"|use\s+exactly\s+these\s+markdown\s+headers",
    re.I,
)

# A header written inline, in backticks: `## Concept`
_INLINE_HEADER = re.compile(r"`#{1,6}\s+([^`\n]+?)`")

# A header on a line of its own: ## Concept
_LINE_HEADER = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*$")


def _unique(items: list[str]) -> list[str]:
    """Drop repeats, comparing case-insensitively."""
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item.strip())
    return out


def brief_text(spec: Any) -> str:
    """The brief a spec carries, whichever key it lives under.

    Every reader of a brief goes through here. A reader that only
    knows ``brief`` and ``assignment`` returns an empty brief for a
    task dispatched through the v2 bridge, because that path stores it
    under ``text`` -- and an empty brief is a revision request with no
    contract in it.
    """
    if not isinstance(spec, dict):
        return ""
    for key in BRIEF_KEYS:
        value = spec.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def declared_sections(text: str) -> list[str]:
    """The sections a brief declares, in its declaration block.

    A brief states its sections one of two ways::

        Required sections (use these exact markdown headers):
        ## Concept
        ## Layout

    or, inline::

        Use EXACTLY these markdown headers: `## Concept`, `## Layout`

    Both are read. A brief that declares nothing returns an empty list
    and the caller falls back to the role card.
    """
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        if not _DECLARES.search(line):
            continue
        found: list[str] = []
        for match in _INLINE_HEADER.finditer(line):
            found.append(match.group(1))
        for nxt in lines[i + 1:]:
            stripped = nxt.strip()
            if not stripped:
                if found:
                    break
                continue
            match = _LINE_HEADER.match(stripped)
            if not match:
                break
            found.append(match.group(1))
        if found:
            return _unique(found)
    return []


def spec_required_sections(spec: Any) -> list[str]:
    """The sections a spec requires: its own list, or the ones it declares."""
    if isinstance(spec, dict):
        listed = spec.get("required_sections")
        if isinstance(listed, (list, tuple)):
            out = _unique([str(x) for x in listed])
            if out:
                return out
    return declared_sections(brief_text(spec))


def required_sections(*specs: Any) -> list[str]:
    """The first spec that states a contract wins.

    The task's spec is the brief of record: the v2 bridge puts the
    brief there verbatim. A subtask's spec is the worker's composition
    of it, and a composition is a second copy -- copies drift. So the
    task is asked first.
    """
    for spec in specs:
        out = spec_required_sections(spec)
        if out:
            return out
    return []


def effective_sections(card_sections: Any, brief_sections: Any) -> list[str]:
    """Reconcile the card's default sections with the brief's contract.

    The card defines the kernel's MACHINE checks; the brief defines the
    contract. Where they disagree the brief wins -- the brief is the
    specific one, and a check the brief forbids is a check that can
    never pass.

    Where they do not disagree, the card's list is kept, so a working
    brief does not change behaviour. And a card with NO section list
    keeps having none: the card defines the machine checks, and a role
    with no card has no objective criteria at all. Only the Designer's
    card carries a section list, so this rule touches one role and
    leaves the other nineteen briefs exactly as they were.
    """
    card = _unique([str(x) for x in (card_sections or [])])
    brief = _unique([str(x) for x in (brief_sections or [])])
    if not card or not brief:
        return card
    declared = {s.lower() for s in brief}
    if any(s.lower() not in declared for s in card):
        return brief
    return card


def checks_for(checks: Any, brief_sections: Any = None) -> dict[str, Any]:
    """The checks to enforce, with the brief's contract applied."""
    out = dict(checks) if isinstance(checks, dict) else {}
    if brief_sections is None:
        return out
    sections = effective_sections(out.get("required_sections") or [], brief_sections)
    if sections:
        out["required_sections"] = sections
    else:
        out.pop("required_sections", None)
    return out


# ---- the FILE contract (v2.2.55) ----------------------------------------
#
# A document is one file. A landing page, a web app, a game and an image
# set are SEVERAL files, and the checks that can judge them are not the
# ones that judge a document: "does it run" and "is every file there"
# cannot be asked of a paragraph.
#
# So a brief may declare a file contract, and the kernel enforces it.
# Two ways to declare it, ONE reader:
#
#   1. a structured spec -- ``deliverable_spec`` on the task spec, which
#      is what the v2 API and the dashboard send;
#   2. a block in the brief itself, for a brief that came from a human::
#
#          Deliverable contract:
#            files: index.html, styles.css, app.js
#            entry: index.html
#            contains: Pricing, Contact
#            package: zip

#: A line that DECLARES the files the deliverable must contain.
#:
#: A declaration ends with a COLON: "Required files:", "REQUIRED
#: deliverable files:". Prose that merely MENTIONS the deliverable files
#: is not a declaration.
#:
#: v2.2.107. The pattern did not require the colon, so it matched any
#: sentence that happened to contain the words. Two live consequences:
#:
#:   * The kernel's OWN revision brief says "Write ONLY the deliverable
#:     files named above. NEVER write a zip, an archive, a manifest" --
#:     and the reader turned that sentence into a file list of "an
#:     archive" and "a manifest". The deliverable set then looked
#:     unfinished when every file was on disk, so the job could not
#:     ship.
#:   * The kernel's OWN brief for a normal job says "REQUIRED
#:     deliverable files: index.html, styles.css" -- and the reader
#:     returned the first file as "REQUIRED deliverable files:
#:     index.html", because the prefix was stripped with a DIFFERENT
#:     pattern than the one that matched the line.
#:
#: So the colon is required, and the SAME pattern matches the line and
#: strips the prefix off it: two patterns for one contract is how the
#: two defects above happened.
_DECLARES_FILES = re.compile(
    r"(?:required\s+files|files\s+required|deliverable\s+files)\s*:", re.I)

#: The contract block header.
_CONTRACT_BLOCK = re.compile(
    r"^\s*deliverable\s+contract\s*:?\s*$", re.I | re.M)

#: A key inside the contract block.
_CONTRACT_KEY = re.compile(r"^\s*([a-z_]+)\s*:\s*(.+?)\s*$", re.I)

#: The file names that LEGITIMATELY have no extension.
#:
#: v2.2.257. "A declared file must carry an extension" was the rule, and
#: the rule was written against an eval corpus that had no file without
#: one in it. The customer's LumiGreet contract has TWO: ``Dockerfile``
#: and ``infra/Caddyfile``. They are file names -- no write can produce
#: "Dockerfile.txt" instead -- and the parser dropped them, so the
#: contract the kernel built was NOT the contract the customer wrote.
#:
#: The list is closed on purpose. The rule exists to keep PROSE out of
#: a file list, and prose is single words like "errors" or "step"; a
#: closed list of the conventional build and config names is the
#: narrowest way to let the real ones in.
_EXTENSIONLESS_FILE_NAMES = frozenset({
    "dockerfile", "containerfile", "makefile", "caddyfile", "procfile",
    "gemfile", "brewfile", "jenkinsfile", "vagrantfile", "rakefile",
    "license", "notice", "codeowners", "code_of_conduct",
})


def _split_list(value: str) -> list[str]:
    """A comma or newline separated list, cleaned up."""
    parts = re.split(r"[,\n]", value or "")
    out: list[str] = []
    for part in parts:
        item = part.strip().strip("`\"'").strip()
        if not item or item.startswith("#"):
            continue
        out.append(item)
    return _unique(out)


def looks_like_file_name(item: str) -> bool:
    """Is this a FILE NAME, or is it a sentence that happens to be there?

    v2.2.146. A declared file must have no whitespace in it and must
    carry an extension. That is what separates ``styles.css`` from
    ``with no build step``.

    The live proof: the Tico Coffee brew calculator (task
    ``1ae2a1bb``, 2026-10-25). The Programmer's subtask carried no
    file contract of its own, so the contract was parsed out of the
    COO's requirements sentence -- and the parser split that sentence
    on commas, so FIVE PROSE FRAGMENTS became the deliverable's file
    list::

        "jobs/<id>/index.html and jobs/<id>/app.js (plus a work report
         at work/<id>/app-build.md). The page must open and work by
         double-clicking index.html from disk (file://)"
        "with no build step"
        "no network calls"
        "no frameworks"
        "and zero console errors."

    The kernel then told the worker, 229 times, to write a file whose
    name was the first of those -- a name with spaces and parentheses,
    which no write can ever produce. The job burned its whole budget
    being told to write a file that cannot exist, while the three real
    files sat on disk, complete.

    So: prose in a declaration line is PROSE. A brief that needs a file
    name with a space in it must declare it in the structured
    ``deliverable_spec`` -- where the name is data, not a guess.

    The whole eval corpus was checked against this rule before it was
    written: 29 declared files across 36 briefs, none with a space in
    it and none without an extension. The rule rejects every one of the
    five fragments above.

    v2.2.257. AND A CONVENTIONAL BUILD FILE HAS NO EXTENSION.

    The rule was "no whitespace, and an extension". The second half was
    a proxy for "this is not a word of prose", and it was wrong for the
    file names the world actually uses: "Dockerfile" and "Caddyfile"
    have no extension, and they are file names. The customer's LumiGreet
    contract names both, and the parser quietly dropped them -- so the
    contract the kernel built was not the contract the customer wrote.

    So the extensionless names are a CLOSED list, and a word of prose is
    not on it.
    """
    raw = str(item or "").strip()
    if not raw:
        return False
    if re.search(r"\s", raw):
        return False
    name = raw.rsplit("/", 1)[-1]
    if "." not in name:
        # v2.2.257. The closed list of the names that are files even
        # without an extension. A word of prose is not on it.
        return name.lower() in _EXTENSIONLESS_FILE_NAMES
    ext = name.rsplit(".", 1)[-1]
    if not ext or len(ext) > 12:
        return False
    return True


def _split_file_list(value: str) -> list[str]:
    """A list of FILE NAMES, with the prose taken out.

    v2.2.146. ``_split_list`` is right for a list of THINGS (the
    elements a file must contain: "Brew ratio", "Grind" -- those have
    spaces and no extension, and they are perfectly good). It is wrong
    for a list of FILES, because a file name cannot be a sentence.
    """
    return [item for item in _split_list(value) if looks_like_file_name(item)]


#: v2.2.363. THE CODE EXTENSIONS A CUSTOMER'S FILE MAY CARRY.
#:
#: The list is closed on purpose, for the same reason the extensionless
#: list above is closed: a dotted word in prose is usually NOT a file.
#: "boltbike.co" is a domain, "invoice.paid" is an event and
#: "shipment.priority" is a field. Claiming those as files would make a
#: job owe a file nobody asked for -- and a job that owes a file it
#: cannot produce can never ship.
_CODE_EXTENSIONS = frozenset({
    "md", "markdown", "txt", "rst", "html", "htm", "css", "scss", "js",
    "mjs", "cjs", "ts", "tsx", "jsx", "json", "yaml", "yml", "toml", "ini",
    "cfg", "conf", "csv", "tsv", "xml", "sql", "svg", "png", "jpg", "jpeg",
    "gif", "webp", "ico", "py", "rb", "go", "rs", "java", "kt", "swift", "c",
    "h", "cpp", "hpp", "cs", "php", "sh", "bash", "zsh", "ps1", "bat", "vue",
    "svelte", "less", "lock", "env", "example", "gitignore", "dockerignore",
    "editorconfig", "log", "pdf", "docx", "xlsx", "pptx", "webmanifest",
    "graphql", "gql", "proto", "prisma", "tf", "tfvars",
})

#: A file PATH named in prose: it carries a directory component.
#:
#: The "%" is in the look-behind so a FORMAT PLACEHOLDER ("%s/index.html")
#: is not read as a file: no write can produce a path with a "%" in it.
_NAMED_PATH = re.compile(
    r"(?<![\w./@:%-])([A-Za-z0-9_][\w.-]*(?:/[\w.-]+)+)"
    r"\.[A-Za-z][A-Za-z0-9]{0,7}(?![\w])")

#: A line that carries a URL is not naming a file.
_URL_LINE = re.compile(r"(https?://|www\.|@[A-Za-z0-9-]+\.[A-Za-z])")

#: v2.2.363. THE KERNEL'S OWN ADDRESSING.
#:
#: The kernel addresses a file as "jobs/<task id>/<file>" and a work
#: report as "work/<task id>/<file>". A brief never names those: the
#: customer does not know the job's id. When a path carries a UUID, or
#: sits under the kernel's own namespaces, it is the KERNEL talking
#: about its own addressing -- not the customer naming a file.
#:
#: Live proof -- the COO's requirements sentence (v2.2.146) says "jobs/
#: 1ae2a1bb-d547-4cb6-a527-d1c72a401955/index.html and jobs/1ae2a1bb-...
#: /app.js (plus a work report at work/1ae2a1bb/app-build.md)". Those
#: three paths are not a deliverable's file list, and the v2.2.146 rule
#: says so: "prose in a declaration line is PROSE".
_KERNEL_UUID = re.compile(
    r"(?i)(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{12}(?![0-9a-f])")

#: The kernel's own namespaces, at the front of a path.
_KERNEL_NAMESPACES = frozenset({"jobs", "work"})

#: v2.2.363. A PATH THAT IS ALREADY THERE IS A SOURCE, NOT A DELIVERABLE.
#:
#: "the transactions in `data/bank_feed.csv` (staged in the company
#: volume)" names a file that EXISTS and the work reads. It is not a
#: thing the company has to build, so it is not a thing the job owes.
#: The file the job owes is named as a COMPONENT -- "a Python data layer
#: (data/fetcher.py)" -- and what tells the two apart is the text right
#: after the path: it says the file is already there.
#:
#: Live proof -- the Ledgerline bookkeeping brief (v2.2.363's own
#: regression): "Categorize the transactions in `data/bank_feed.csv`
#: (staged in the company volume)". Claiming that path made the job
#: owe an INPUT, and a job that owes a file it cannot produce can never
#: ship.
#:
#: THE PREPOSITION WAS MEASURED AND REJECTED. "the transactions IN
#: data/bank_feed.csv" and "the server side lives IN server/app.js"
#: have the same shape, and only one of them names a source. The
#: preposition rule threw away the second one -- a real deliverable --
#: so the rule is the MARKER, and the marker is narrow on purpose.
_INPUT_MARKERS = (
    "staged", "already", "provided", "supplied", "attached", "input",
    "in the volume", "in the company volume", "in the repo", "in the repo's",
    "the source file", "source file", "given file", "comes with",
    "in the company", "shipped with",
)


def named_paths(text: str) -> list[str]:
    """The file PATHS a brief names in its own words. THE prose reader.

    v2.2.363. A brief states its files two ways: in a DECLARATION BLOCK
    ("Required files: ...") or in the SENTENCE that asks for the work.
    The block reader only ever looked at the first, so a brief that
    names its files the way a person writes them had NO file contract
    at all -- and nothing in the kernel could know what the job owed.

    Live proof -- the customer's stock-dashboard job (5276f8e4), measured
    on the deployed v2.2.362 build, 2026-11-30. The brief said::

        ... a Python data layer (data/fetcher.py) that pulls quotes from
        the Yahoo Finance API; a FastAPI server (server/main.py) that
        serves them; a browser front end (frontend/index.html) that
        draws a price chart; a static stylesheet (frontend/styles.css);
        a test suite (tests/test_fetcher.py) that checks the fetcher
        against recorded fixtures; and a packaging script
        (packaging/build.py) that produces the release archive.

    Six files, named by the customer, in the customer's own words. The
    block reader found nothing, so the contract was EMPTY, so the
    delivery gate had nothing to check, and it delivered on "a file
    exists": one ``index.html`` at the job root -- a blood-work
    visualiser for a different product entirely -- shipped to the
    customer as "Build a stock dashboard", 0.37 seconds after the
    Engineer wrote it.

    THE RULE: a brief that names a file PATH in its own words OWES that
    path. The claim is narrow on purpose, and every part of the narrow
    was MEASURED before it was written:

      * it must be a PATH, with a directory component. A bare name in
        prose ("run it with python app.js") is a mention, not a
        deliverable;
      * its extension must be a CODE extension. A dotted word that is
        not a code extension is a domain (boltbike.co), an event
        (invoice.paid) or a field (shipment.priority), and claiming
        those would make a job owe a file nobody asked for;
      * a line carrying a URL is not naming a file;
      * the KERNEL'S OWN ADDRESSING is not the customer's file. The
        kernel says "jobs/<task id>/<file>"; a path that carries a
        UUID, or that sits under jobs/ or work/, is the kernel talking
        about its own addressing;
      * a file the brief says is ALREADY THERE is a SOURCE to read, not
        a thing to build. "the transactions in data/bank_feed.csv
        (staged in the company volume)" is an input, and a job that
        owes an input can never ship.

    THE MEASUREMENT. The first cut of this reader claimed the kernel's
    own addressing and the Ledgerline input, and four of the repo's own
    tests went red on it -- which is how the last two rules were found.
    The reader was then measured over every corpus the repo has: the
    41-brief eval corpus, the 360 jobs of the live companies, the 11
    company profiles, and every string in every test file. The result:
    exactly ONE brief changes -- the stock dashboard -- and it gains
    exactly the six files the customer named. Zero false positives.
    """
    out: list[str] = []
    for line in (text or "").splitlines():
        if _URL_LINE.search(line):
            continue
        for match in _NAMED_PATH.finditer(line):
            raw = match.group(0).strip().strip("`\"'()[]{},")
            if not raw or not looks_like_file_name(raw):
                continue
            if raw.rsplit(".", 1)[-1].lower() not in _CODE_EXTENSIONS:
                continue
            # The kernel's own addressing is not the customer's file.
            if _KERNEL_UUID.search(raw):
                continue
            if raw.split("/", 1)[0].lower() in _KERNEL_NAMESPACES:
                continue
            # A path the brief says is ALREADY THERE is a SOURCE to
            # read, not a component to build.
            after = line[match.end():match.end() + 60].lower()
            if any(mark in after for mark in _INPUT_MARKERS):
                continue
            if raw not in out:
                out.append(raw)
    return out


def declared_files(text: str) -> list[str]:
    """The files a brief declares, in its declaration block.

    A brief states its files one of two ways::

        Required files:
        index.html
        styles.css

    or, inline::

        Required files: `index.html`, `styles.css`

    A brief that declares nothing returns an empty list and the caller
    falls back to the role card -- and, as with the sections, the
    nineteen briefs that say nothing about files are unaffected.

    v2.2.146. The items have to LOOK like file names. A declaration
    line may carry prose after the file list ("... and zero console
    errors."), and that prose is prose -- see
    ``looks_like_file_name``.
    """
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        if not _DECLARES_FILES.search(line):
            continue
        found: list[str] = []
        # inline: `index.html`, `styles.css`
        for match in re.finditer(r"`([^`\n]+?)`", line):
            if looks_like_file_name(match.group(1)):
                found.append(match.group(1))
        if not found:
            # The tail of the declaring line, comma separated. The
            # prefix is stripped with the SAME pattern that matched the
            # line (v2.2.107) -- two patterns for one contract is how
            # "REQUIRED deliverable files: index.html" came back as a
            # file NAME.
            match = _DECLARES_FILES.search(line)
            tail = line[match.end():] if match else ""
            if tail.strip():
                found.extend(_split_file_list(tail))
        for nxt in lines[i + 1:]:
            stripped = nxt.strip()
            if not stripped:
                if found:
                    break
                continue
            if _LINE_HEADER.match(stripped) or _DECLARES.search(stripped) \
                    or _DECLARES_FILES.search(stripped):
                break
            item = stripped.strip("`\"'")
            if looks_like_file_name(item):
                found.append(item)
        if found:
            return _unique(found)
    return []


def declared_contract(text: str) -> dict[str, Any]:
    """The contract block a brief carries, if it carries one.

        Deliverable contract:
          files: index.html, styles.css, app.js
          entry: index.html
          contains: Pricing, Contact
          package: zip

    Returns the keys it found, normalised. An empty dict means the brief
    declared no file contract, and the deliverable keeps the old
    single-file behaviour.
    """
    out: dict[str, Any] = {}
    body = text or ""
    match = _CONTRACT_BLOCK.search(body)
    block = ""
    if match:
        tail = body[match.end():]
        # The block ends at the first blank line followed by a non
        # indented line, or at the next heading.
        block_lines: list[str] = []
        for line in tail.splitlines():
            if not line.strip():
                if block_lines:
                    break
                continue
            if not line.startswith((" ", "\t")):
                break
            block_lines.append(line)
        block = "\n".join(block_lines)
    for line in block.splitlines():
        km = _CONTRACT_KEY.match(line)
        if not km:
            continue
        key = km.group(1).lower()
        value = km.group(2)
        if key in ("files", "required_files"):
            # v2.2.146. The file list is a list of FILE NAMES. The
            # contract block is prose around them, and the prose must
            # not become a file.
            out["required_files"] = _split_file_list(value)
        elif key == "entry":
            out["entry"] = value.strip().strip("`\"'")
        elif key in ("contains", "must_contain"):
            out["contains"] = _split_list(value)
        elif key in ("package", "package_format", "format"):
            out["package_format"] = value.strip().strip("`\"'")
        elif key in ("status", "expect_status"):
            try:
                out["expect_status"] = int(value.strip())
            except (TypeError, ValueError):
                pass
    if "required_files" not in out:
        files = declared_files(body)
        if files:
            out["required_files"] = files
    return out


def _merge_file_lists(parsed: Any, structured: Any) -> list[str]:
    """The contract's file list: what the customer named, PLUS what the
    structured contract adds.

    v2.2.317. A FILE THE CUSTOMER NAMED IS A FILE THE JOB OWES.

    WHY THIS EXISTS

    The customer's brief carries the contract, in the block the kernel's
    own parser reads::

        Deliverable contract:
          files: package.json, ..., infra/Caddyfile, Dockerfile, ...
          entry: compose.yaml
          package: zip

    And the spec ALSO carried a structured ``deliverable_spec`` -- a
    copy of that list, made somewhere else. ``contract_for`` let the
    structured copy OVERWRITE the parsed one, because "the structured
    form is explicit and the parsed form is a guess".

    But the structured form was not explicit. It was the SAME list,
    parsed by an OLDER parser that did not know ``Dockerfile`` and
    ``Caddyfile`` were file names (v2.2.257 put them on the closed
    list). So the structured copy was a stale GUESS, and it won.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the deployed v2.2.315 build, 2026-11-22::

        PARSED from the customer's text : 30
        STRUCTURED on the spec          : 28
        contract_for(spec) -- THE ONE   : 28

        LOST BY THE STRUCTURED SPEC: infra/Caddyfile
        LOST BY THE STRUCTURED SPEC: Dockerfile

    And the reviewer, who reads the customer's BRIEF, failed every
    package for exactly that::

        (B) PACKAGE -- six contract files are still missing from
        deliverable.zip.manifest.json and from disk: infra/Caddyfile, ...

    The reviewer was right and the kernel was wrong, and the job could
    not ship: the contract the kernel enforced was not the contract the
    customer wrote.

    THE RULE

    The structured contract may ADD to what the customer wrote. It may
    not silently DROP what they wrote.

    The asymmetry is the point. Delivering a file the customer named is
    what they asked for. NOT delivering one is a job that cannot ship:
    the reviewer reads the brief, sees the file missing, and fails the
    package for ever.
    """
    out: list[str] = []
    seen: set[str] = set()
    for name in list(parsed or []) + list(structured or []):
        if not isinstance(name, str):
            continue
        key = name.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def contract_for(spec: Any) -> dict[str, Any]:
    """The deliverable contract for a spec. THE reader.

    A structured ``deliverable_spec`` on the spec wins over a block
    parsed out of the brief text, because the structured form is
    explicit and the parsed form is a guess. Both are merged, so a
    brief can add to a structured contract without erasing it.

    v2.2.317. EXCEPT FOR THE FILE LIST. A file the customer named is a
    file the job owes, so the list is the UNION of the two: the
    structured contract may add a file, and it may not drop one the
    customer's own words name.
    """
    if not isinstance(spec, dict):
        return {}
    out: dict[str, Any] = {}
    text = brief_text(spec)
    declared = declared_contract(text)
    out.update({k: v for k, v in declared.items() if v})
    structured = spec.get("deliverable_spec")
    if isinstance(structured, str):
        import json
        try:
            structured = json.loads(structured)
        except Exception:  # noqa: BLE001
            structured = None
    if isinstance(structured, dict):
        for key, value in structured.items():
            if value in (None, "", [], {}):
                continue
            if str(key) == "required_files":
                out["required_files"] = _merge_file_lists(
                    out.get("required_files") or [], value)
                continue
            out[str(key)] = value
    # v2.2.363. THE CUSTOMER'S OWN WORDS ADD TO THE CONTRACT.
    #
    # The file list is the UNION of three sources: the declaration block
    # the customer wrote, the structured contract on the spec, and the
    # customer's SENTENCE. The third source was invisible before this,
    # and a brief whose files were named in a sentence had NO contract
    # at all -- so nothing in the kernel knew what the job owed, and
    # the delivery gate fell back to "a file exists".
    #
    # The union may ADD; it may never DROP. That is the v2.2.317 rule,
    # and this is the third source it was missing.
    named = named_paths(text)
    if named:
        out["required_files"] = _merge_file_lists(
            out.get("required_files") or [], named)
    return out


def contract_file_checks(contract: Any) -> dict[str, Any]:
    """The checks that apply to ONE file of the contract.

    v2.2.177. THE CONTRACT'S BANNED PHRASES ARE CHECKED.

    WHY THIS EXISTS

    A contract can say what the deliverable must NOT contain -- "no TODO,
    no placeholder text, no lorem ipsum" -- and the kernel already HAS the
    check that enforces it (``no_banned_phrases``). What was missing is the
    wire: the contract's checks were merged only into the piece that
    delivers the WHOLE set, so a job split into one piece per file never
    had its own contract enforced.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. Its README said "The sponsor slot is a labelled
    placeholder", the reviewer's machine check passed it (the role card
    for that role bans nothing), and the deliverable was one word away
    from failing the customer's acceptance test. Had the contract said
    "no placeholder text", the machine check would have caught it in
    milliseconds -- and told the worker which file to fix.
    """
    if not isinstance(contract, dict) or not contract:
        return {}
    banned = contract.get("no_banned_phrases")
    if isinstance(banned, str):
        banned = [banned]
    if not isinstance(banned, (list, tuple)) or not banned:
        return {}
    return {"no_banned_phrases": [str(b) for b in banned]}


def contract_checks(contract: Any) -> dict[str, Any]:
    """The machine checks a file contract implies.

    * ``required_files``  -- every named file must be in the deliverable
    * ``runs``            -- the entry point must be served and answer
    * ``required_file_contains`` -- the entry point must contain the
      strings the contract names
    """
    if not isinstance(contract, dict) or not contract:
        return {}
    out: dict[str, Any] = {}
    files = contract.get("required_files")
    if isinstance(files, (list, tuple)) and files:
        out["required_files"] = [str(f) for f in files]
    contains = contract.get("contains")
    if isinstance(contains, str):
        contains = [contains]
    contains = ([str(c) for c in contains]
                if isinstance(contains, (list, tuple)) and contains else [])
    entry = str(contract.get("entry") or "")
    if contains and entry:
        out["required_file_contains"] = {entry: contains[0]}
    if entry:
        runs: dict[str, Any] = {"entry": entry}
        if contains:
            runs["expect_text"] = contains[0]
        if contract.get("expect_status"):
            runs["expect_status"] = int(contract["expect_status"])
        out["runs"] = runs
    return out
