"""v2.2.90 -- a deliverable must be INTERNALLY CONSISTENT, and the check
must not cry wolf.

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

v2.2.90: the checker learned to MATCH, not to look up
-----------------------------------------------------
The first version of this check asked the wrong question. It asked
"is there a rule whose selector mentions this class NAME?", and the
live Tico Coffee page (job ``fd52ea79``) answered NO for twelve
classes -- ten of which were styled anyway, through their parent
(``.field input``) or through their tag (``input[type=email]``).

Ten false positives are worse than no check. A checker that says "you
have no rule for ``field-input``" sends the worker off writing a rule
it does not need, and that is exactly what burned the revision turn
on that job.

So the question is now the one a browser asks: DOES THIS ELEMENT
MATCH THIS SELECTOR? The matcher in this module answers it for the
selector forms a landing page actually uses -- type, class, id,
attribute, descendant, child, adjacent sibling, groups -- and IGNORES
the forms it does not understand (pseudo-classes and pseudo-elements)
rather than guessing. A rule that matches nothing is still a dead
rule; a class some rule matches is not an unstyled class; and the
rename hint never proposes a rename for a class that is styled through
its parent.

v2.2.101: a revision is judged against the version it changes
-----------------------------------------------------------
The gate this module implements is right for a FIRST delivery and wrong
for a REVISION, and the live defect is a job that could not ship.

The customer delivered version of a landing page already had 8 CSS
rules for classes the page never used (``.btn``, ``.wordmark-name``,
``.hero-cta``, ...) and 29 page classes with no rule at all. The
customer then opened the "Changes" area and asked for ONE small edit.
The gate refused the revision's hand-off over those PRE-EXISTING
problems and told the worker "the deliverable does NOT hang together
yet ... Fix every problem below". The worker then spent 30 tool calls
trying to rewrite the whole stylesheet, hit the tool cap, and the
revision could never ship.

A revision can never ship when the delivered version it is based on
already has a problem. So the rule is: a revision is judged against
the version it was asked to change. A problem ALREADY in that version
is the delivered version's problem, not the revision's -- the
revision's scope is the customer's change and nothing else. A problem
the revision INTRODUCES is the revision's problem, and is still
reported.

So ``handoff_problems`` and ``new_findings`` take an optional
``baseline``: the delivered version the revision starts from. The
revision's problems are the problems it has that the baseline does
not already have. A revision that FIXES a baseline problem is not
punished for it.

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
    "handoff_problems",
    "new_findings",
    "production_findings",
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


def _parse_attrs(text: str) -> dict[str, str]:
    """The attributes of one tag, lowercased."""
    out: dict[str, str] = {}
    for am in _ATTR_RE.finditer(text or ""):
        name = (am.group(1) or "").lower()
        out[name] = _first(am.group(2) or "", am.group(3) or "",
                           am.group(4) or "")
    return out


def _parse_tags(html: str) -> list[tuple[str, dict[str, str]]]:
    """Every tag in the page, with its attributes."""
    out: list[tuple[str, dict[str, str]]] = []
    for m in _TAG_RE.finditer(html or ""):
        out.append(((m.group(1) or "").lower(), _parse_attrs(m.group(2) or "")))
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
# An at-rule with no block of its own -- ``@charset``, ``@import``,
# ``@namespace`` -- is a STATEMENT. Left in, it would swallow the first
# real rule of the sheet, because its ``;`` comes before the rule's
# ``{``.
_CSS_STATEMENT_RE = re.compile(r"@[-\w]+[^;{]*;")


# --------------------------------------------------------------------------
# the matcher
# --------------------------------------------------------------------------
#
# WHY A MATCHER AND NOT A NAME LOOKUP
# -----------------------------------
# The live Tico Coffee page (job ``fd52ea79``) taught this the hard way.
# The check asked "is there a rule whose selector mentions the class
# NAME 'field-input'?" and the answer was no -- so the check listed
# twelve classes as unstyled, and ten of them were styled anyway,
# through their parent (``.field input``) or through their tag
# (``input[type=email]``).
#
# Ten false positives are worse than no check at all. A checker that
# says "you have no rule for field-input" sends the worker off writing
# a rule it does not need -- which is exactly what burned the revision
# turn on that job.
#
# So the check now asks the question a browser asks: DOES THIS ELEMENT
# MATCH THIS SELECTOR? The matcher below answers it for the selector
# forms a landing page actually uses, and IGNORES the forms it does not
# understand rather than guessing.

# The page as a TREE. The matcher needs to know an element's ancestors
# and its siblings, not just its own attributes: ``.field input`` is
# decided by the input's parent, and ``h2 + p`` by the paragraph's
# preceding sibling.
_HTML_SCAN_RE = re.compile(
    r"<!--.*?-->"
    r"|</\s*([a-zA-Z][\w-]*)\s*>"
    r"|<([a-zA-Z][\w-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*?)(/?)>",
    re.S,
)

# Tags that never have children.
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})

# A tag that closes an open tag of its own kind when the author forgot
# the closing tag. Real HTML is written that way all the time.
_AUTO_CLOSE = {
    "li": ("li",),
    "dt": ("dt", "dd"),
    "dd": ("dt", "dd"),
    "p": ("p",),
    "option": ("option",),
    "optgroup": ("option", "optgroup"),
    "tr": ("tr", "td", "th"),
    "td": ("td", "th"),
    "th": ("td", "th"),
    "thead": ("tbody", "thead", "tfoot", "tr", "td", "th"),
    "tbody": ("tbody", "thead", "tfoot", "tr", "td", "th"),
    "tfoot": ("tbody", "thead", "tfoot", "tr", "td", "th"),
}

# A block-level tag closes an open ``<p>``.
_CLOSES_P = frozenset({
    "address", "article", "aside", "blockquote", "details", "div", "dl",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hgroup", "hr", "main", "menu", "nav", "ol",
    "p", "pre", "section", "table", "ul",
})


class _Node:
    """One element of the page, as the matcher sees it."""

    __slots__ = ("tag", "attrs", "classes", "ident", "parent", "previous",
                 "last_child")

    def __init__(self, tag: str, attrs: dict[str, str] | None = None,
                 classes: tuple[str, ...] = (), ident: str = "",
                 parent: "_Node | None" = None) -> None:
        self.tag = tag
        self.attrs = attrs if attrs is not None else {}
        self.classes = frozenset(classes)
        self.ident = ident
        self.parent = parent
        self.previous: "_Node | None" = None
        self.last_child: "_Node | None" = None


def _html_nodes(html: str) -> list[_Node]:
    """Every element of the page, with its parent and its siblings.

    The flat tag list the rest of this module uses cannot answer "who
    is this element's parent?". This one can.
    """
    root = _Node("#document")
    stack = [root]
    out: list[_Node] = []
    for m in _HTML_SCAN_RE.finditer(html or ""):
        if m.group(0).startswith("<!--"):
            continue
        closing = m.group(1)
        if closing:
            tag = closing.lower()
            for i in range(len(stack) - 1, 0, -1):
                if stack[i].tag == tag:
                    del stack[i:]
                    break
            continue
        tag = (m.group(2) or "").lower()
        attrs = _parse_attrs(m.group(3) or "")
        self_closing = bool(m.group(4))
        closes = _AUTO_CLOSE.get(tag)
        if closes:
            for i in range(len(stack) - 1, 0, -1):
                if stack[i].tag in closes:
                    del stack[i:]
                    break
        if tag in _CLOSES_P and len(stack) > 1 and stack[-1].tag == "p":
            stack.pop()
        parent = stack[-1]
        node = _Node(tag, attrs, _class_tokens(attrs.get("class", "")),
                     attrs.get("id", "").strip(), parent)
        node.previous = parent.last_child
        parent.last_child = node
        out.append(node)
        if tag not in _VOID_TAGS and not self_closing:
            stack.append(node)
    return out


# An at-rule whose body holds real rules. A rule inside ``@media`` is a
# rule: the media query decides WHEN the rule applies, and the selector
# decides WHAT it applies to.
_DESCEND_AT_RULES = frozenset({
    "media", "supports", "container", "layer", "scope", "document",
})

_AT_NAME_RE = re.compile(r"@([-\w]+)")


def _skip_block(text: str, brace: int) -> int:
    """The index just past the ``}`` that closes the ``{`` at ``brace``."""
    depth = 1
    j = brace + 1
    n = len(text)
    while j < n and depth:
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
        j += 1
    return j


def _inline_style_blocks(html: str) -> str:
    """The CSS a page carries in its own ``<style>`` blocks.

    v2.2.90. A page may style itself: ``<style>`` inside the HTML is a
    real stylesheet, and the browser applies it exactly like an external
    one. A checker that only reads ``styles.css`` reports a class styled
    by an inline rule as unstyled -- the same false positive the
    matcher exists to kill, just one level deeper.
    """
    out: list[str] = []
    for m in re.finditer(r"<style[^>]*>(.*?)</style>", html or "",
                         re.IGNORECASE | re.DOTALL):
        block = m.group(1)
        if block and block.strip():
            out.append(block)
    return "\n".join(out)


def _css_rules(css_text: str) -> list[tuple[str, str]]:
    """The stylesheet as ``(selector list, declaration block)`` pairs.

    Comments and ``url(...)`` are stripped first: a comment that says
    "see index.html" is not a selector, and neither is the ``.html``
    inside ``url("index.html")``.

    A block that holds no selectors at all -- ``@font-face``,
    ``@keyframes``, ``@page`` -- is skipped: ``0%`` and ``from`` are not
    class names, and reporting them would be the same false positive
    the matcher exists to kill.
    """
    text = _CSS_COMMENT_RE.sub(" ", css_text or "")
    text = _CSS_URL_RE.sub(" ", text)
    text = _CSS_STATEMENT_RE.sub(" ", text)
    rules: list[tuple[str, str]] = []
    inside: list[bool] = []      # True = a block whose rules count
    prelude_start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "{":
            prelude = text[prelude_start:i].strip()
            if prelude.startswith("@"):
                at = _AT_NAME_RE.match(prelude)
                key = at.group(1).lower() if at else ""
                if key in _DESCEND_AT_RULES:
                    inside.append(True)
                    prelude_start = i + 1
                    i += 1
                    continue
                i = _skip_block(text, i)
                prelude_start = i
                continue
            end = _skip_block(text, i)
            if prelude and (not inside or inside[-1]):
                rules.append((prelude, text[i + 1:end - 1]))
            prelude_start = end
            i = end
            continue
        if ch == "}":
            if inside:
                inside.pop()
            prelude_start = i + 1
            i += 1
            continue
        i += 1
    return rules


# The pieces of ONE compound selector: ``.farm-card``, ``#hero``,
# ``input``, ``[data-open]``, ``[type="email"]``.
_CLASS_TOKEN_RE = re.compile(r"\.(-?[_a-zA-Z][\w-]*)")
_ID_TOKEN_RE = re.compile(r"#([_a-zA-Z][\w-]*)")
_TYPE_TOKEN_RE = re.compile(r"([a-zA-Z][\w-]*)")
_NAME_RE = re.compile(r"[-\w]+")
_ATTR_COND_RE = re.compile(
    r"""\s*([a-zA-Z_:][-\w:.]*)\s*(?:([~^$*|]?=)\s*(?:"([^"]*)"|'([^']*)'|([^\s\]]*)))?\s*"""
)


class _Compound:
    """The conditions ONE element must meet to match a compound selector.

    ``input.field-input[data-x]`` is one compound: an element matches
    it only when it is an ``input`` AND carries ``field-input`` AND
    has ``data-x``.

    Pseudo-classes are NOT conditions. ``:hover`` and ``::before`` say
    something about WHEN or WHAT, not about WHICH element, and the
    element is styled either way.
    """

    __slots__ = ("tag", "classes", "ids", "attrs", "universal")

    def __init__(self, tag: str = "", classes=(), ids=(), attrs=(),
                 universal: bool = False) -> None:
        self.tag = tag
        self.classes = tuple(classes)
        self.ids = tuple(ids)
        self.attrs = tuple(attrs)
        self.universal = universal

    def matches(self, node: _Node) -> bool:
        if self.tag and node.tag != self.tag:
            return False
        for name in self.classes:
            if name not in node.classes:
                return False
        for name in self.ids:
            if node.ident != name:
                return False
        for name, op, value in self.attrs:
            if name not in node.attrs:
                return False
            if op is None:
                continue
            actual = node.attrs[name]
            if op == "=":
                if actual != value:
                    return False
            elif op == "~=":
                if value not in actual.split():
                    return False
            elif op == "|=":
                if actual != value and not actual.startswith(value + "-"):
                    return False
            elif op == "^=":
                if not actual.startswith(value):
                    return False
            elif op == "$=":
                if not actual.endswith(value):
                    return False
            elif op == "*=":
                if value not in actual:
                    return False
        if (not self.tag and not self.universal and not self.classes
                and not self.ids and not self.attrs):
            # A compound that is nothing but a pseudo (``:root``,
            # ``::placeholder``) describes no ordinary element. The
            # root element is the one thing it can match.
            return node.tag == "html"
        return True


def _parse_attr_condition(text: str) -> tuple[str, str | None, str | None]:
    """``[data-open]`` -> ``("data-open", None, None)``;
    ``[type="email"]`` -> ``("type", "=", "email")``."""
    m = _ATTR_COND_RE.match(text or "")
    if not m:
        return ("", None, None)
    name = (m.group(1) or "").lower()
    op = m.group(2)
    if op is None:
        return (name, None, None)
    value = _first(m.group(3) or "", m.group(4) or "", m.group(5) or "")
    return (name, op, value)


def _skip_parens(text: str, start: int) -> int:
    """The index just past the ``)`` that closes the ``(`` at ``start``."""
    depth = 0
    j = start
    n = len(text)
    while j < n:
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return n


def _parse_compound(text: str) -> _Compound:
    """One compound selector: the conditions a single element must meet."""
    tag = ""
    universal = False
    classes: list[str] = []
    ids: list[str] = []
    attrs: list[tuple[str, str | None, str | None]] = []
    i = 0
    n = len(text or "")
    while i < n:
        ch = text[i]
        if ch == "*":
            universal = True
            i += 1
            continue
        if ch == ".":
            m = _CLASS_TOKEN_RE.match(text, i)
            if not m:
                break
            classes.append(m.group(1))
            i = m.end()
            continue
        if ch == "#":
            m = _ID_TOKEN_RE.match(text, i)
            if not m:
                break
            ids.append(m.group(1))
            i = m.end()
            continue
        if ch == "[":
            j = text.find("]", i)
            if j < 0:
                break
            attrs.append(_parse_attr_condition(text[i + 1:j]))
            i = j + 1
            continue
        if ch == ":":
            # A pseudo-class or a pseudo-element. It says something
            # about WHEN or WHAT, not about WHICH element, so it is
            # skipped -- but it must not break the parse.
            j = i + 1
            if j < n and text[j] == ":":
                j += 1
            m = _NAME_RE.match(text, j)
            if not m:
                break
            i = m.end()
            if i < n and text[i] == "(":
                i = _skip_parens(text, i)
            continue
        m = _TYPE_TOKEN_RE.match(text, i)
        if m:
            tag = m.group(1).lower()
            i = m.end()
            continue
        i += 1
    return _Compound(tag, classes, ids, attrs, universal)


def _split_group(text: str) -> list[str]:
    """``".a, .b"`` -> ``[".a", ".b"]``. A comma inside brackets or
    parentheses is not a separator."""
    out: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in text or "":
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            out.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    out.append("".join(buf))
    return [part.strip() for part in out if part.strip()]


def _split_compounds(selector: str) -> list[tuple[str, str]]:
    """One selector -> its compounds and the combinators between them.

    The combinator is stored with the compound it PRECEDES: ``""`` for
    the first, ``" "`` for a descendant, ``">"`` for a child, ``"+"``
    for an adjacent sibling, ``"~"`` for a general sibling.
    """
    parts: list[tuple[str, str]] = []
    buf: list[str] = []
    depth = 0
    combinator = ""
    i = 0
    n = len(selector or "")

    def flush() -> None:
        nonlocal buf, combinator
        text = "".join(buf).strip()
        buf = []
        if text:
            parts.append((combinator, text))
            combinator = " "

    while i < n:
        ch = selector[i]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        if depth == 0 and ch in ">+~":
            flush()
            combinator = ch
            i += 1
            continue
        if depth == 0 and ch.isspace():
            j = i
            while j < n and selector[j].isspace():
                j += 1
            if j < n and selector[j] in ">+~":
                # The whitespace belongs to the combinator, not to a
                # descendant relation.
                i = j
                continue
            flush()
            i = j
            continue
        buf.append(ch)
        i += 1
    flush()
    return parts


def _compile_selectors(rules) -> list[list[tuple[str, _Compound]]]:
    """The stylesheet as a list of selectors, ready to be matched."""
    out: list[list[tuple[str, _Compound]]] = []
    for selector_list, _decls in rules:
        for selector in _split_group(selector_list):
            parts = [(combinator, _parse_compound(text))
                     for combinator, text in _split_compounds(selector)]
            if parts:
                out.append(parts)
    return out


def _matches(parts: list[tuple[str, _Compound]], node: _Node) -> bool:
    """Does this element match this selector?"""
    if not parts:
        return False
    combinator, compound = parts[-1]
    if not compound.matches(node):
        return False
    rest = parts[:-1]
    if not rest:
        return True
    if combinator == " ":
        parent = node.parent
        while parent is not None:
            if _matches(rest, parent):
                return True
            parent = parent.parent
        return False
    if combinator == ">":
        parent = node.parent
        return parent is not None and _matches(rest, parent)
    if combinator == "+":
        sibling = node.previous
        return sibling is not None and _matches(rest, sibling)
    if combinator == "~":
        sibling = node.previous
        while sibling is not None:
            if _matches(rest, sibling):
                return True
            sibling = sibling.previous
        return False
    return False


def _styled_classes(nodes: list[_Node],
                    selectors: list[list[tuple[str, _Compound]]]) -> set[str]:
    """Every class carried by an element that some rule really matches.

    This is the question the page actually asks. ``.field input``
    styles the ``<input class="field-input">`` inside ``.field``, even
    though no rule names ``field-input``.
    """
    out: set[str] = set()
    for node in nodes:
        for parts in selectors:
            if _matches(parts, node):
                out |= node.classes
                break
    return out


def _classes_of_rules(rules) -> set[str]:
    """The class names the SELECTORS of these rules name."""
    out: set[str] = set()
    for selector_list, _decls in rules:
        for selector in _split_group(selector_list):
            for _combinator, text in _split_compounds(selector):
                out |= set(_parse_compound(text).classes)
    return out


def _css_classes(css_text: str) -> set[str]:
    """Every class the stylesheet has a RULE for.

    Only the SELECTORS are read. A class name inside a declaration
    (``content: ".x"``) or inside an attribute selector
    (``[class~="x"]``) is not a class the page has to use, and
    reporting it would be the same false positive the matcher exists
    to kill.
    """
    return _classes_of_rules(_css_rules(css_text))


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


def check_web_set(files: dict[str, str],
                   extra_names: set[str] | None = None) -> list[Finding]:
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

    v2.2.90: "has no rule of its own" is decided by MATCHING, not by
    looking the name up. A class is styled when some rule matches an
    element that carries it -- through an ancestor (``.field input``),
    through the element's type (``h2``) or through one of its
    attributes (``input[type=email]``). The live page had ten classes
    that were styled that way and the check called them unstyled; the
    ten were false positives, and a worker that believes them goes and
    writes rules the page does not need.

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
    # v2.2.268. THE DELIVERABLE IS WHAT SHIPS.
    #
    # ``files`` is the DECLARED set -- the files the brief named. The
    # deliverable is bigger than that: the customer's archive is built
    # from the job folder, so a file the folder carries IS in the
    # deliverable even when the brief never named it.
    # ``extra_names`` carries those names, and a page that links to one
    # of them is not a 404.
    names = set(files) | set(extra_names or ())

    # The stylesheet, read once: the rules, the selectors they compile
    # to, and the class names those selectors name.
    rules_by_file = {n: _css_rules(files.get(n) or "") for n in css_files}
    all_rules = [rule for rules in rules_by_file.values() for rule in rules]
    selectors = _compile_selectors(all_rules)
    css_classes = _classes_of_rules(all_rules)
    js_text = "\n".join(files.get(n) or "" for n in js_files)
    js_mentions = _js_class_mentions(js_text)

    used_classes: set[str] = set()
    dead_classes: set[str] = set()
    unstyled_classes: set[str] = set()

    for html_name in html_files:
        html = files.get(html_name) or ""
        html_classes = _html_classes(html)
        inline = _inline_styled(html)
        page_ids = _html_ids(html)
        used_classes |= set(html_classes)
        used_classes |= js_mentions

        # 1. A class the page uses with no rule that reaches it. A
        #    WARNING on its own -- the element may be styled by a rule
        #    for its parent, for its tag or for one of its attributes.
        #
        #    v2.2.90: the rule is no longer "is the class NAME in the
        #    stylesheet?". It is "does some rule MATCH an element that
        #    carries the class?" -- the question a browser asks. The
        #    live page had ten classes that were styled through their
        #    parent or their tag and the old check called them
        #    unstyled; a worker that believes it goes and writes rules
        #    the page does not need.
        #
        #    It is still only a WARNING, and it is still suppressed
        #    when the name is related to a class the stylesheet DOES
        #    style, because that is the usual explanation.
        if css_files:
            # v2.2.90: a page may carry its styles IN the page, in a
            # ``<style>`` block. Those rules style the page just as
            # well, so the matcher has to see them -- otherwise a class
            # styled by an inline rule is reported as unstyled, which is
            # the same false positive the matcher exists to kill.
            page_selectors = selectors
            page_css_classes = css_classes
            inline_css = _inline_style_blocks(html)
            if inline_css:
                inline_rules = _css_rules(inline_css)
                page_selectors = selectors + _compile_selectors(inline_rules)
                page_css_classes = css_classes | _classes_of_rules(inline_rules)
            styled = _styled_classes(_html_nodes(html), page_selectors)
            for name in sorted(html_classes):
                if name in inline or name in styled:
                    continue
                unstyled_classes.add(name)
                if any(_related(name, c) for c in page_css_classes):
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
            # v2.2.260. A ROOT-ABSOLUTE LINK NAMES A FILE IN THE SERVED
            # ROOT, AND THE SOURCE LAYOUT IS NOT THE SERVED LAYOUT.
            #
            # The page is at frontend/index.html and the manifest at
            # frontend/public/manifest.webmanifest. After the build both
            # are served from the same root, so "/manifest.webmanifest"
            # IS the file the deliverable declares. The checker looked
            # for "manifest.webmanifest" at the ROOT, did not find it,
            # and refused the hand-over with "that file is not part of
            # the deliverable" -- for a file that is part of it.
            #
            # Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the
            # hand-over of frontend/index.html was refused over and over
            # with "the page loads '/manifest.webmanifest' with <link> but
            # that file is not part of the deliverable, so the browser gets
            # a 404".
            #
            # A root-absolute link therefore matches a declared file by
            # its NAME. A link to a file the deliverable does not declare
            # at all -- "/icon.svg" -- is still a real 404, and still an
            # error.
            if rel.startswith("/"):
                leaf = rel.rsplit("/", 1)[-1]
                if leaf and any(n.rsplit("/", 1)[-1] == leaf for n in names):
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
    #
    #    v2.2.90: the class names are read from the RULES, not from the
    #    raw text, so a class inside a declaration or inside an
    #    attribute selector is not mistaken for a rule.
    if css_files and html_files:
        for css_name in css_files:
            for name in sorted(_classes_of_rules(rules_by_file.get(css_name) or [])):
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
    #
    #    v2.2.90: the unstyled classes come from the MATCHER, so the
    #    hint never proposes a rename for a class that is styled
    #    through its parent or its tag.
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


# --------------------------------------------------------------------------
# the revision gate
# --------------------------------------------------------------------------
#
# v2.2.101 -- a revision is judged against the version it changes
#
# THE LIVE SYMPTOM
# ----------------
# A customer delivered version of a landing page already had 8 CSS rules
# for classes the page never used (``.btn``, ``.wordmark-name``,
# ``.hero-cta``, ...) and 29 page classes with no rule at all. The
# customer then opened the "Changes" area and asked for ONE small edit.
#
# The gate refused the revision's hand-off -- over those PRE-EXISTING
# problems, not over anything the revision did -- and told the worker
# "the deliverable does NOT hang together yet ... Fix every problem
# below". The worker then spent 30 tool calls trying to rewrite the
# whole stylesheet, hit the tool cap, and the revision could never
# ship.
#
# A revision can never ship when the delivered version it is based on
# already has a problem. The gate was judging a revision by a standard
# it could never meet, because the standard belonged to somebody else.
#
# THE RULE
# --------
# A revision is judged against the version it was asked to change.
#
# * A problem ALREADY in that version is the DELIVERED version's
#   problem, not the revision's. The revision's scope is the
#   customer's change and nothing else.
# * A problem the revision INTRODUCES is the revision's problem, and
#   is still reported -- loudly, in the same words as before.
# * A revision that FIXES a baseline problem is not punished for it.
#   The problem is gone; a gone problem is not reported.
#
# So both entry points take an optional ``baseline``: the delivered
# version the revision starts from. The revision's problems are the
# problems it has that the baseline does not already have.
#
# The difference is taken on the ``detail`` string, so BOTH sides must
# come from this same checker -- the detail is the sentence the worker
# reads, and it is what makes "the same problem" recognisable.
#
# ONE deciding place. ``new_findings`` is where the rule lives, and
# ``handoff_problems`` is defined in terms of it. The kernel has two
# call sites -- the automatic hand-off, which wants every finding, and
# the worker's own hand-off, which wants the blocking problems only --
# and both apply the SAME baseline rule, so neither of them filters on
# its own.
#
# ONLY AN ERROR IS SUBTRACTED. A warning is ADVICE: it never blocked a
# hand-off before this rule existed, and it must not start blocking one
# now. So a warning is always reported, even when the baseline has the
# same warning.
#
# Two shapes of baseline the gate must survive, because the callers
# hand it both:
#
# * a baseline that is NOT a web set (only ``index.html``) yields no
#   error findings of its own, so nothing is subtracted;
# * an EMPTY baseline yields no error findings either, so the revision
#   is judged exactly as it was before the baseline existed.
#
# A baseline that is not a web set may still carry a finding of its
# own -- a page that loads a stylesheet the baseline does not hold is
# a missing asset -- but that detail belongs to the baseline, and only
# a detail present on BOTH sides is subtracted.


def new_findings(files: dict[str, str],
                 baseline: dict[str, str] | None = None,
                 extra_names: set[str] | None = None) -> list[Finding]:
    """The findings of ``files``, minus the ones the baseline already had.

    With no ``baseline``, this is EVERY finding of ``check_web_set(files)``
    -- errors and warnings, in the order the checker returns them.

    With a ``baseline`` -- the delivered version the revision was asked
    to change -- a finding is dropped ONLY when it is an ERROR whose
    ``detail`` the baseline already has among its own error findings. A
    problem the baseline already had belongs to the baseline; a problem
    the revision introduced belongs to the revision.

    A WARNING is never dropped. It is advice, it never blocked a
    hand-off before the baseline existed, and it must not start
    blocking one now.

    The order is the order of ``files``' own findings, so the revision
    still reads its problems in the order they should be fixed.
    """
    findings = check_web_set(files, extra_names)
    if baseline is None:
        return list(findings)
    known = {f.detail for f in errors_of(check_web_set(baseline, extra_names))}
    return [f for f in findings
            if not (f.severity == "error" and f.detail in known)]


def production_findings(files: dict[str, str],
                         brief_text: str,
                         extra_names: set[str] | None = None) -> list[Finding]:
    """The findings about a set that is a PICTURE of the product.

    v2.2.223. THE DETERMINISTIC HALF OF THE PRODUCTION BAR.

    The prompt half (``production.PRODUCTION_RULE``) tells the worker and
    the reviewer what a production product is. This is the half that does
    not need a model: the brief says what the product is made of, and the
    FILES say whether they are made of it.

    Live proof -- the LumiGreet job (69d124c5), measured on the v2.2.223
    build. The customer's plan names an API server, PostgreSQL, a
    scheduler, hosting, CI and end-to-end tests. The brief that came out
    of the documents named six CLIENT-SIDE files, and the crew built six
    client-side files: a page that calls an API nobody wrote. Nothing in
    the kernel said "that is not the product", because the rule lived
    nowhere a checker could reach it.

    ONE deciding place: ``production.production_findings`` holds the rule
    and this only shapes its sentences as findings. The hand-off gate
    (``tools._deliverable_consistency``) asks this one, so the worker that
    hands the set over and the reviewer that reads it get the same
    answer.

    Empty for a job whose brief says the product is a static page, and
    empty for a brief that names nothing this check can judge -- the
    check never invents a contract the customer did not ask for.

    v2.2.273. ``extra_names`` are the names of the files the DELIVERABLE
    ships. A Dockerfile that ships is proof of a container build, whatever
    the contract's file list says.

    v2.2.295. THE FINDING NAMES THE FILE. A finding that names no file
    is a problem with the set as a whole, and only the piece that ships
    the set can fix it -- but the shipper cannot fix a file it was never
    told the name of. So the bar names the declared file that has to
    carry the proof, and the finding goes to the piece that owns it.
    """
    from .production import production_findings_named as _details
    return [
        Finding(kind="not_a_product", severity="error", detail=detail,
                file=file)
        for detail, file in _details(files, brief_text, extra_names)
    ]


def handoff_problems(files: dict[str, str],
                     baseline: dict[str, str] | None = None) -> list[str]:
    """The problems that must be fixed before this set is handed to the QC.

    Plain sentences, one per problem, in the order they should be
    fixed. An empty list means the set may be handed over. A warning
    is never in the list: only a defect is.

    Never invents a contract for a set that is not a web set. A set
    with no page, or with a page and no stylesheet, has nothing this
    check knows how to judge -- so it says nothing.

    This is the ONE place a worker is told what is wrong with its own
    deliverable. The kernel's automatic hand-off already refuses to
    pass a broken set on; a worker that hands its set over ITSELF must
    be held to the same rule, or the rule has a door in it.

    v2.2.101 -- the BASELINE. The optional ``baseline`` is the
    delivered version this set is a revision of. When it is given, a
    problem the baseline already had is NOT reported: it is the
    delivered version's problem, and the revision's scope is the
    customer's change and nothing else. A problem the revision
    introduced IS reported.

    The rule itself lives in ``new_findings`` -- the one deciding
    place -- so the automatic hand-off and this one cannot drift apart.
    This function only picks the blocking half out of it.

    Without a baseline the behaviour is exactly what it always was:
    every error detail, in the same order.
    """
    if not files:
        return []
    kinds = {_split_kind(name) for name in files}
    if "html" not in kinds or "css" not in kinds:
        return []
    return [f.detail for f in new_findings(files, baseline)
            if f.severity == "error"]
