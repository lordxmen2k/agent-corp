"""v2.2.68 -- a deliverable must be INTERNALLY CONSISTENT.

The live failure this fixes
---------------------------
The Tico Coffee Roasters landing page (job ``fd52ea79``) was built by
one Programmer in one turn: ``index.html`` + ``styles.css`` + ``app.js``.
The Programmer wrote the three files in three separate tool calls, and
the three files did not agree with each other:

* the page used ``class="container"``; the stylesheet styled ``.wrap``
* the page used ``class="site-nav"`` / ``.site-nav-list``; the
  stylesheet styled ``.primary-nav``
* the page used ``class="farm"``; the stylesheet styled ``.farm-card``

Three class names, three files, three different vocabularies. The page
the customer would have published had NO max-width column, NO working
navigation styling and NO farm-card styling. The QC found all three --
and the QC is right to fail it -- but the cost was enormous: the
revision turn burned 16 model iterations and 30 tool calls trying to
re-derive the mismatch by brute force (grepping both files by hand),
and it had still written nothing when the turn's tool cap was near.

That is the shape of the bug: the worker had no cheap way to KNOW that
its own deliverable did not hang together, so it spent its whole
budget trying to find out. A checker that takes 5 milliseconds ends
that.

So the kernel checks it, before the reviewer ever sees it:

* every class the page uses has a rule in the deliverable's stylesheet
* every selector the script queries exists in the page
* every file the page links to is part of the deliverable

The three checks are deliberately narrow. A false positive costs the
worker one edit; a false negative ships a broken page to the customer.

Why this is a kernel check and not a prompt
--------------------------------------------
Because the prompt already said it ("a page that references a
stylesheet or script you did not write is not finished"), and the page
still shipped broken. A rule the model can only remember is not a rule.
This module is the rule.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "Finding",
    "check_web_set",
    "format_findings",
    "errors_of",
]


# --------------------------------------------------------------------------
# findings
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    """One thing wrong with the deliverable.

    ``severity`` is ``"error"`` (the deliverable is broken as it
    stands) or ``"warn"`` (it works, but something looks off and the
    author probably wants to know).
    """

    kind: str
    severity: str
    detail: str
    file: str = ""

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "severity": self.severity,
            "detail": self.detail,
            "file": self.file,
        }

    def __str__(self) -> str:  # pragma: no cover - trivial
        where = f" [{self.file}]" if self.file else ""
        return f"{self.detail}{where}"


# --------------------------------------------------------------------------
# the parsing
# --------------------------------------------------------------------------

# A tag with attributes that may contain ">" inside quotes.
_TAG_RE = re.compile(r"<([a-zA-Z][\w-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>")
_ATTR_RE = re.compile(
    r"""([a-zA-Z_:][-\w:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))"""
)
# A class selector in CSS. The name may contain "-", so ".farm-card" is
# ONE class and not the class "farm" -- which is exactly the confusion
# the live page had.
_CSS_CLASS_RE = re.compile(r"\.(-?[_a-zA-Z][\w-]*)")
# A local asset the page pulls in.
_LINK_RE = re.compile(
    r"""<link\b[^>]*?\bhref\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_SCRIPT_RE = re.compile(
    r"""<script\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_IMG_RE = re.compile(
    r"""<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
# The script asks the DOM for something.
_JS_SELECTOR_RE = re.compile(
    r"""(?:querySelectorAll|querySelector|closest|matches)\s*\(\s*(?:"([^"]*)"|'([^']*)')"""
)
_JS_BY_ID_RE = re.compile(
    r"""getElementById\s*\(\s*(?:"([^"]*)"|'([^']*)')""")
_JS_CLASSLIST_RE = re.compile(
    r"""classList\.(?:add|remove|toggle|replace)\s*\(\s*(?:"([^"]*)"|'([^']*)')"""
)
_JS_CLASSNAME_RE = re.compile(r"""className\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_JS_SETATTR_CLASS_RE = re.compile(
    r"""setAttribute\s*\(\s*["']class["']\s*,\s*(?:"([^"]*)"|'([^']*)')""")
_JS_ID_ASSIGN_RE = re.compile(r"""\.id\s*=\s*(?:"([^"]*)"|'([^']*)')""")

_EXTERNAL = ("http://", "https://", "//", "data:", "mailto:", "tel:",
             "javascript:", "blob:", "#")


def _first(*groups: str) -> str:
    for g in groups:
        if g:
            return g
    return ""


def _parse_tags(html: str) -> list[tuple[str, dict[str, str]]]:
    """Every tag in the page, with its attributes."""
    out: list[tuple[str, dict[str, str]]] = []
    for m in _TAG_RE.finditer(html or ""):
        tag = (m.group(1) or "").lower()
        attrs: dict[str, str] = {}
        for am in _ATTR_RE.finditer(m.group(2) or ""):
            name = (am.group(1) or "").lower()
            attrs[name] = _first(am.group(2) or "", am.group(3) or "",
                                 am.group(4) or "")
        out.append((tag, attrs))
    return out


def _class_tokens(value: str) -> list[str]:
    return [t for t in re.split(r"\s+", value or "") if t]


def _html_classes(html: str) -> dict[str, list[str]]:
    """Class name -> the tags that carry it."""
    out: dict[str, list[str]] = {}
    for tag, attrs in _parse_tags(html):
        for name in _class_tokens(attrs.get("class", "")):
            out.setdefault(name, [])
            if tag not in out[name]:
                out[name].append(tag)
    return out


def _html_ids(html: str) -> set[str]:
    out: set[str] = set()
    for _tag, attrs in _parse_tags(html):
        value = attrs.get("id", "").strip()
        if value:
            out.add(value)
    return out


def _inline_styled(html: str) -> set[str]:
    """Classes whose element carries an inline ``style`` attribute.

    An element with its own ``style=`` is styled, whatever the
    stylesheet says -- so it is not an unstyled-class defect.
    """
    out: set[str] = set()
    for _tag, attrs in _parse_tags(html):
        if "style" not in attrs:
            continue
        for name in _class_tokens(attrs.get("class", "")):
            out.add(name)
    return out


_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_CSS_URL_RE = re.compile(r"url\(\s*(?:\"|')?[^)]*?\)?\s*\)", re.I)


def _css_classes(css_text: str) -> set[str]:
    """Every class the stylesheet has a rule for.

    Comments and ``url(...)`` are stripped first: a comment that says
    "see index.html" is not a class selector, and neither is the
    ``.html`` inside ``url("index.html")``. Both would otherwise show
    up as a class the page has to use.
    """
    text = _CSS_COMMENT_RE.sub(" ", css_text or "")
    text = _CSS_URL_RE.sub(" ", text)
    out: set[str] = set()
    for m in _CSS_CLASS_RE.finditer(text):
        name = m.group(1)
        if name:
            out.add(name)
    return out


def _js_class_mentions(js_text: str) -> set[str]:
    """Every class the script names: queries, toggles, and created ones."""
    out: set[str] = set()
    for rx in (_JS_CLASSLIST_RE, _JS_CLASSNAME_RE, _JS_SETATTR_CLASS_RE):
        for m in rx.finditer(js_text or ""):
            for name in _class_tokens(_first(*m.groups())):
                out.add(name)
    # A script often builds markup as a string literal; those classes
    # exist on the page even though the HTML file never mentions them.
    for m in re.finditer(r"""class\s*=\s*(?:"([^"]*)"|'([^']*)')""", js_text or ""):
        for name in _class_tokens(_first(*m.groups())):
            out.add(name)
    return out


def _js_queried_classes(js_text: str) -> list[str]:
    """The classes the script asks the DOM for."""
    out: list[str] = []
    for m in _JS_SELECTOR_RE.finditer(js_text or ""):
        selector = _first(*m.groups())
        for part in selector.split(","):
            for token in re.findall(r"\.([_a-zA-Z][\w-]*)", part):
                if token not in out:
                    out.append(token)
    return out


def _js_queried_ids(js_text: str) -> list[str]:
    """The ids the script asks the DOM for."""
    out: list[str] = []
    for m in _JS_BY_ID_RE.finditer(js_text or ""):
        value = _first(*m.groups()).strip()
        if value and value not in out:
            out.append(value)
    return out


def _js_created_ids(js_text: str) -> set[str]:
    """The ids the script CREATES.

    ``getElementById`` is routinely used as "get it, or make it" -- the
    reference landing page does exactly that for ``form-status``. An id
    the script creates is not a broken selector.
    """
    out: set[str] = set()
    for m in _JS_ID_ASSIGN_RE.finditer(js_text or ""):
        value = _first(*m.groups()).strip()
        if value:
            out.add(value)
    for m in re.finditer(
            r"""setAttribute\s*\(\s*["']id["']\s*,\s*(?:"([^"]*)"|'([^']*)')""",
            js_text or ""):
        value = _first(*m.groups()).strip()
        if value:
            out.add(value)
    return out


def _local_refs(html: str) -> list[tuple[str, str]]:
    """The local files the page pulls in: (tag, url)."""
    out: list[tuple[str, str]] = []
    for rx, tag in ((_LINK_RE, "link"), (_SCRIPT_RE, "script"),
                    (_IMG_RE, "img")):
        for m in rx.finditer(html or ""):
            url = _first(*m.groups()).strip()
            if url:
                out.append((tag, url))
    return out


def _is_external(url: str) -> bool:
    low = url.strip().lower()
    return not low or low.startswith(_EXTERNAL)


def _related(a: str, b: str) -> bool:
    """Do two class names look like the same thing spelled two ways?

    ``field-input`` and ``field``; ``hero-title`` and ``hero``;
    ``section-contact`` and ``contact-wrap``. Class names in real
    stylesheets are built from a shared vocabulary, so a shared token
    means the two names are about the same thing.
    """
    if a == b:
        return True
    at = [t for t in re.split(r"[-_]+", a or "") if t]
    bt = [t for t in re.split(r"[-_]+", b or "") if t]
    for x in at:
        for y in bt:
            if len(x) >= 3 and len(y) >= 3:
                if x == y or x.startswith(y) or y.startswith(x):
                    return True
    return False


def _split_kind(name: str) -> str:
    low = (name or "").lower()
    if low.endswith((".html", ".htm")):
        return "html"
    if low.endswith(".css"):
        return "css"
    if low.endswith((".js", ".mjs", ".cjs")):
        return "js"
    return "other"


# --------------------------------------------------------------------------
# the check
# --------------------------------------------------------------------------


def check_web_set(files: dict[str, str]) -> list[Finding]:
    """Check a web deliverable SET for internal consistency.

    ``files`` maps a file NAME (as the deliverable declares it) to its
    content. A set with no HTML file, or no stylesheet, is not a web
    set this check knows about and produces no findings -- the check
    never invents a contract the brief did not ask for.

    What is an ERROR and what is only a WARNING, and why
    -------------------------------------------------
    The unambiguous ERROR is a **dead rule**: the stylesheet has a rule
    for a class that no element in the page has. That rule applies to
    nothing, so the styling the author wrote never reaches the page.
    It is not a matter of taste -- the rule is inert.

    A class the page uses with no rule of its own is NOT an error: the
    element may inherit everything it needs from its parent, or be
    styled by a rule for its tag (``.field input`` styles an input
    inside ``.field`` whether or not the input carries a class). The
    live "good" landing page has ``<span class="nav-toggle__label">Menu
    </span>`` with no rule for it and looks right -- the button around
    it carries the styling. Blocking that would be a false positive on
    a page that works, so it is a WARNING, and it is suppressed
    entirely when the class name is related to a class the stylesheet
    does style, which is the usual explanation.

    The other two errors are unambiguous too: a selector that finds
    nothing, and a file the page loads that is not in the deliverable.

    The live Tico Coffee job shows all of this. Its page had two dead
    rules -- ``.contact-wrap`` (so the contact column never got its
    44rem width) and ``.wordmark-name`` (so the wordmark was never
    styled) -- and twelve classes with no rule of their own, ten of
    which were styled through a parent or an element type. The two
    dead rules are the defect; the twelve are a distraction, and a
    checker that listed them as problems would send the worker off
    adding rules it does not need.
    """
    if not files:
        return []
    kinds = {name: _split_kind(name) for name in files}
    html_files = [n for n, k in kinds.items() if k == "html"]
    css_files = [n for n, k in kinds.items() if k == "css"]
    js_files = [n for n, k in kinds.items() if k == "js"]
    if not html_files:
        return []

    findings: list[Finding] = []
    names = set(files)

    used_classes: set[str] = set()
    dead_classes: set[str] = set()
    unstyled_classes: set[str] = set()

    for html_name in html_files:
        html = files.get(html_name) or ""
        html_classes = _html_classes(html)
        inline = _inline_styled(html)
        page_ids = _html_ids(html)
        used_classes |= set(html_classes)

        css_text = "\n".join(files.get(n) or "" for n in css_files)
        css_classes = _css_classes(css_text)
        js_text = "\n".join(files.get(n) or "" for n in js_files)
        js_mentions = _js_class_mentions(js_text)
        used_classes |= js_mentions

        # 1. A class the page uses with no rule of its own. A WARNING on
        #    its own -- the element may be styled by a rule for its
        #    parent or for its tag. It is suppressed when the name is
        #    related to a class the stylesheet DOES style, because that
        #    is the usual explanation and the worker would otherwise go
        #    and add a rule it does not need.
        if css_files:
            for name in sorted(html_classes):
                if name in css_classes or name in inline:
                    continue
                unstyled_classes.add(name)
                if any(_related(name, c) for c in css_classes):
                    continue
                findings.append(Finding(
                    kind="unstyled_class",
                    severity="warn",
                    detail=(
                        f"the page uses class {name!r} but no stylesheet rule "
                        f"targets it"
                    ),
                    file=html_name,
                ))

        # 2. A selector that finds nothing. An ERROR: the script's
        #    behaviour silently does not happen.
        known = set(html_classes) | js_mentions
        for name in _js_queried_classes(js_text):
            if name in known:
                continue
            findings.append(Finding(
                kind="broken_selector",
                severity="error",
                detail=(
                    f"the script queries {name!r} but no element in the page "
                    f"has that class, so the query finds nothing"
                ),
                file=(js_files[0] if js_files else html_name),
            ))
        created_ids = _js_created_ids(js_text)
        for ident in _js_queried_ids(js_text):
            if ident in page_ids or ident in created_ids:
                continue
            findings.append(Finding(
                kind="broken_selector",
                severity="error",
                detail=(
                    f"the script asks for the element with id {ident!r} but "
                    f"the page has no such id"
                ),
                file=(js_files[0] if js_files else html_name),
            ))

        # 3. A file the page loads that is not in the deliverable. An
        #    ERROR: the browser gets a 404.
        base = html_name.rsplit("/", 1)[0] if "/" in html_name else ""
        for tag, url in _local_refs(html):
            if _is_external(url):
                continue
            rel = url.split("?")[0].split("#")[0].strip()
            if not rel:
                continue
            if rel.startswith("/"):
                candidate = rel.lstrip("/")
            elif base:
                candidate = base + "/" + rel
            else:
                candidate = rel
            candidate = re.sub(r"/+", "/", candidate).lstrip("./")
            if candidate in names:
                continue
            if rel in names:
                continue
            findings.append(Finding(
                kind="missing_asset",
                severity="error",
                detail=(
                    f"the page loads {rel!r} with <{tag}> but that file is "
                    f"not part of the deliverable, so the browser gets a 404"
                ),
                file=html_name,
            ))

    # 5. The stylesheet rules nothing uses. That is the ERROR: an inert
    #    rule means the styling never reaches the page.
    if css_files and html_files:
        for css_name in css_files:
            for name in sorted(_css_classes(files.get(css_name) or "")):
                if name in used_classes:
                    continue
                dead_classes.add(name)
                findings.append(Finding(
                    kind="dead_selector",
                    severity="error",
                    detail=(
                        f"the stylesheet has a rule for {name!r} but nothing "
                        f"in the page uses that class, so the rule applies to "
                        f"nothing"
                    ),
                    file=css_name,
                ))

    # 6. The rename candidates: the page uses a class with no rule, and
    #    the stylesheet has a dead rule with a related name. Naming the
    #    pair turns "these two files disagree" into an edit.
    if dead_classes and unstyled_classes:
        pairs: list[str] = []
        for dead in sorted(dead_classes):
            for unstyled in sorted(unstyled_classes):
                if _related(dead, unstyled):
                    pairs.append(f"{unstyled!r} <-> {dead!r}")
        if pairs:
            findings.insert(0, Finding(
                kind="class_mismatch",
                severity="error",
                detail=(
                    "the page and the stylesheet disagree about class names. "
                    "The page uses "
                    f"{', '.join(sorted(unstyled_classes))} and the "
                    f"stylesheet styles {', '.join(sorted(dead_classes))}, "
                    "which the page never uses, so those rules apply to "
                    "nothing. Use ONE vocabulary across the HTML, the CSS and "
                    "the JS. The likely pairs are: "
                    + "; ".join(pairs[:8])
                ),
                file=",".join(css_files) or ",".join(html_files),
            ))
    return findings


def errors_of(findings: list[Finding]) -> list[Finding]:
    """Only the findings that make the deliverable broken."""
    return [f for f in findings if f.severity == "error"]


def format_findings(findings: list[Finding], limit: int = 20) -> str:
    """The findings as one message a worker can act on."""
    errors = errors_of(findings)
    warns = [f for f in findings if f.severity != "error"]
    lines: list[str] = []
    if errors:
        lines.append(f"{len(errors)} problem(s) that make this deliverable "
                     f"broken:")
        for f in errors[:limit]:
            lines.append(f"  - {f.detail} [{f.file}]")
        if len(errors) > limit:
            lines.append(f"  ... and {len(errors) - limit} more")
    if warns:
        lines.append(f"{len(warns)} thing(s) to look at:")
        for f in warns[:limit]:
            lines.append(f"  - {f.detail} [{f.file}]")
        if len(warns) > limit:
            lines.append(f"  ... and {len(warns) - limit} more")
    if not lines:
        lines.append("the deliverable is internally consistent")
    return "\n".join(lines)
