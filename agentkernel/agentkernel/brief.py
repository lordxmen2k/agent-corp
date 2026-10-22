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
