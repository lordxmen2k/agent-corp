"""Role card catalog and prompt rendering.

Each YAML file in this directory is a role card (worker role
definition). The catalog loader reads them all on import. The
prompt renderer turns a role card into a worker system prompt
by filling in the generic worker template.

The orchestrator roles (CEO, COO, Sales, CFO, QC, Integrator)
have their own fixed prompts in prompts.py — only workers
are configurable per company.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from ..production import PRODUCTION_RULE

log = logging.getLogger("agentkernel")

_CATALOG_DIR = Path(__file__).resolve().parent
_CACHE: dict[str, dict[str, Any]] = {}


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """Minimal YAML subset parser for role cards. Supports:
    - top-level scalar keys (role: X)
    - list values with - item or - key: value
    - nested dicts via indentation
    - block scalars with > or | (folded/literal)
    - inline lists [a, b, c]
    Not a full YAML implementation. Roles use a constrained subset.
    """
    lines = text.split("\n")
    # Strip BOM and trailing whitespace per line
    lines = [l.rstrip() for l in lines]
    # Remove blank-only lines but preserve structure
    result: dict[str, Any] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line or line.lstrip().startswith("#"):
            i += 1
            continue
        # Top-level key: value
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
        if not m:
            i += 1
            continue
        key = m.group(1)
        rest = m.group(2).strip()
        if rest == "":
            # Could be dict or list
            # Peek at next non-blank line
            j = i + 1
            while j < len(lines) and (not lines[j] or lines[j].lstrip().startswith("#")):
                j += 1
            if j < len(lines):
                next_line = lines[j]
                indent = len(next_line) - len(next_line.lstrip())
                if indent > 0 and next_line.lstrip().startswith("- "):
                    # It's a list
                    items, end = _parse_list(lines, j, indent)
                    result[key] = items
                    i = end
                    continue
                elif indent > 0:
                    # It's a dict
                    sub, end = _parse_dict(lines, j, indent)
                    result[key] = sub
                    i = end
                    continue
            i += 1
            continue
        if rest == ">" or rest == "|":
            # Block scalar
            j = i + 1
            collected = []
            while j < len(lines):
                l = lines[j]
                if not l or l.lstrip().startswith("#"):
                    j += 1
                    continue
                indent = len(l) - len(l.lstrip())
                if indent == 0:
                    break
                collected.append(l.strip())
                j += 1
            if rest == ">":
                result[key] = " ".join(collected)
            else:
                result[key] = "\n".join(collected)
            i = j
            continue
        if rest.startswith("[") and rest.endswith("]"):
            # Inline list
            inner = rest[1:-1].strip()
            if inner == "":
                result[key] = []
            else:
                result[key] = [s.strip() for s in inner.split(",")]
            i += 1
            continue
        # Scalar value — try to detect int/bool
        result[key] = _coerce_scalar(rest)
        i += 1
    return result


def _coerce_scalar(s: str) -> Any:
    """Try to parse a string as int, float, bool, or keep as string.
    YAML scalars come in as strings from the parser; we want numbers
    to be numbers for the deterministic checks."""
    s = s.strip()
    if s.lower() in ("true", "yes"):
        return True
    if s.lower() in ("false", "no"):
        return False
    if s.lower() in ("null", "~", ""):
        return None
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def _parse_dict(lines: list[str], start: int, indent: int) -> tuple[dict[str, Any], int]:
    result: dict[str, Any] = {}
    i = start
    while i < len(lines):
        line = lines[i]
        if not line or line.lstrip().startswith("#"):
            i += 1
            continue
        line_indent = len(line) - len(line.lstrip())
        if line_indent < indent:
            return result, i
        m = re.match(r"^\s*-?\s*([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
        if not m:
            i += 1
            continue
        key = m.group(1)
        rest = m.group(2).strip()
        if rest == "":
            j = i + 1
            while j < len(lines) and (not lines[j] or lines[j].lstrip().startswith("#")):
                j += 1
            if j < len(lines):
                next_line = lines[j]
                next_indent = len(next_line) - len(next_line.lstrip())
                if next_indent > indent and next_line.lstrip().startswith("- "):
                    items, end = _parse_list(lines, j, next_indent)
                    result[key] = items
                    i = end
                    continue
                elif next_indent > indent:
                    sub, end = _parse_dict(lines, j, next_indent)
                    result[key] = sub
                    i = end
                    continue
            i += 1
            continue
        if rest == ">" or rest == "|":
            j = i + 1
            collected = []
            while j < len(lines):
                l = lines[j]
                if not l or l.lstrip().startswith("#"):
                    j += 1
                    continue
                l_indent = len(l) - len(l.lstrip())
                if l_indent <= indent:
                    break
                collected.append(l.strip())
                j += 1
            if rest == ">":
                result[key] = " ".join(collected)
            else:
                result[key] = "\n".join(collected)
            i = j
            continue
        if rest.startswith("[") and rest.endswith("]"):
            inner = rest[1:-1].strip()
            if inner == "":
                result[key] = []
            else:
                result[key] = [s.strip() for s in inner.split(",")]
            i += 1
            continue
        result[key] = _coerce_scalar(rest)
        i += 1
    return result, i


def _parse_list(lines: list[str], start: int, indent: int) -> tuple[list, int]:
    items: list = []
    i = start
    while i < len(lines):
        line = lines[i]
        if not line or line.lstrip().startswith("#"):
            i += 1
            continue
        line_indent = len(line) - len(line.lstrip())
        if line_indent < indent:
            return items, i
        if not line.lstrip().startswith("- "):
            return items, i
        content = line.lstrip()[2:]
        if ":" in content and not content.startswith("["):
            # Dict item — first key
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", content)
            if m:
                key = m.group(1)
                rest = m.group(2).strip()
                item: dict[str, Any] = {}
                if rest:
                    item[key] = rest
                else:
                    # Look for sub-content at indent + 2
                    j = i + 1
                    while j < len(lines):
                        l = lines[j]
                        if not l or l.lstrip().startswith("#"):
                            j += 1
                            continue
                        l_indent = len(l) - len(l.lstrip())
                        if l_indent <= indent:
                            break
                        sub_m = re.match(r"^\s+([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", l)
                        if sub_m:
                            sk = sub_m.group(1)
                            sv = sub_m.group(2).strip()
                            if sv:
                                item[sk] = sv
                            else:
                                item[sk] = ""
                        j += 1
                    i = j
                    items.append(item)
                    continue
                # rest was non-empty: still need to scan for additional
                # sub-keys at indent + 2 (e.g. '- shipped: "..."' on a
                # wrapped brief). Without this, i never advances and the
                # outer while loops forever.
                j = i + 1
                while j < len(lines):
                    l = lines[j]
                    if not l or l.lstrip().startswith("#"):
                        j += 1
                        continue
                    l_indent = len(l) - len(l.lstrip())
                    if l_indent <= indent:
                        break
                    sub_m = re.match(r"^\s+([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", l)
                    if sub_m:
                        sk = sub_m.group(1)
                        sv = sub_m.group(2).strip()
                        if sv:
                            item[sk] = sv
                        else:
                            item[sk] = ""
                    j += 1
                i = j
                items.append(item)
                continue
        items.append(_coerce_scalar(content))
        i += 1
    return items, i


def load_catalog() -> dict[str, dict[str, Any]]:
    """Load all role cards from the catalog directory. Cached after
    the first call. Returns a dict mapping role name → card."""
    if _CACHE:
        return _CACHE
    for yaml_path in sorted(_CATALOG_DIR.glob("*.yaml")):
        try:
            with open(yaml_path, "r", encoding="utf-8") as f:
                text = f.read()
            card = _parse_simple_yaml(text)
            if not card or "role" not in card:
                log.warning("role_cards: %s missing 'role' key, skipping", yaml_path.name)
                continue
            _CACHE[card["role"]] = card
        except Exception as e:
            log.warning("role_cards: failed to load %s: %s", yaml_path, e)
    return _CACHE


def get_card(role: str) -> dict[str, Any] | None:
    return load_catalog().get(role)


def list_roles(kind: str | None = None) -> list[str]:
    """All role names in the catalog, optionally filtered by kind."""
    catalog = load_catalog()
    if kind is None:
        return list(catalog.keys())
    return [r for r, c in catalog.items() if c.get("kind") == kind]


def _tools_for(role: str, card: dict[str, Any]) -> list[str]:
    """The tools this role may actually call.

    v2.2.43: the ALLOWLIST is the source of truth -- it is what
    ``Agent._available_tools`` hands the model -- and the role card's
    own ``tools`` list is a second copy of it that had drifted.

    The drift was not cosmetic. The Programmer's card listed ``shell``,
    ``apply_patch`` and ``submit_plan`` (none of which it has) and
    omitted ``update_task``, ``send_message`` and ``run_python`` (all
    of which it does have), and the rendered prompt says "You may use
    only: ..." -- so the prompt told the model to call three tools the
    kernel would reject while hiding the three its own workflow steps
    require. Six cards also listed ``read_messages``, a tool that does
    not exist.

    Two copies of one list is a bug waiting to happen -- the copy that
    is missing an entry is the one nobody checks. So the prompt reads
    the allowlist, and the cards' lists are kept in step with it.

    A role with no allowlist entry falls back to its card, so a card
    for a role nobody has wired up still renders something sensible.

    v2.2.68. The import was ``from .prompts import ...``, which inside
    THIS package resolves to ``agentkernel.role_cards.prompts`` -- a
    module that does not exist. The import raised, the bare
    ``except Exception`` swallowed it, and the function fell through to
    the card's own list.

    So the allowlist has been the source of truth for what the kernel
    HANDS the model (``agent.py`` imports it directly) while the
    PROMPT has been rendering the card's list. Two copies of one list,
    and the copy nobody checked is the one the model reads. The cards
    happened to agree with the allowlist, which is the only reason
    nobody noticed -- and the only reason the guard test passed.

    The fix is one dot: ``from ..prompts import ...``.
    """
    try:
        from ..prompts import ROLE_TOOL_ALLOWLIST
        allowed = ROLE_TOOL_ALLOWLIST.get(role)
    except Exception:  # noqa: BLE001
        allowed = None
    if allowed:
        return sorted(allowed)
    return sorted(str(t) for t in (card.get("tools") or []))


def card_checks(card: dict[str, Any] | None) -> dict[str, Any]:
    """The machine checks a role card defines, as a MAPPING.

    A card may describe its checks as a mapping (``file_exists: true``,
    ``min_words: 80``) or as a prose CHECKLIST -- a list of sentences
    meant for a human or an LLM to read. The kernel only ever wanted
    the mapping.

    v2.2.48: the QC path assumed the mapping and died on the prose:

        AttributeError: 'list' object has no attribute 'get'
        at _run_deterministic_checks

    and that call happens during the HAND-OFF to the QC. So every
    Programmer deliverable crashed the hand-off: the file was written,
    the QC was never told about it, the subtask stayed "running", and
    the job could neither finish nor fail. It hit the live BlueWave
    job, the live CodeForge job, and a third job.

    The keep-the-best path already guarded this one; the QC path did
    not. Same shape as the v2.2.43 fix for ``output``: the renderer
    assumed a mapping and died on the prose.
    """
    checks = (card or {}).get("deterministic_checks") or {}
    return checks if isinstance(checks, dict) else {}


def render_worker_prompt(card: dict[str, Any]) -> str:
    """Render the generic worker prompt template with a role card's
    fields. The result is the system prompt for that worker role."""
    role = card.get("role", "Worker")
    description = card.get("description", "").strip()
    deliverable_standard = card.get("deliverable_standard", "").strip()
    output = card.get("output", {}) or {}
    # v2.2.43: a role card may describe its output as a MAPPING
    # ({format: md}) or as prose (the programmer card's original
    # style). The renderer assumed the mapping and died on the prose:
    #
    #   AttributeError: 'str' object has no attribute 'get'
    #   at render_worker_prompt, agent.py _build_context
    #
    # which killed the Programmer's turn on its FIRST message, every
    # time. The role had never worked. The coercion helper already
    # existed for the COO's roster block; the worker prompt just never
    # used it.
    output_format = "md"
    output_fields = []
    output_notes = ""
    if isinstance(output, dict):
        output_format = str(output.get("format") or "md").strip() or "md"
        output_fields = output.get("required_fields") or []
    elif isinstance(output, str):
        text = output.strip()
        # A bare format name ("md") is a format; a paragraph is guidance.
        if text and ("\n" not in text) and (" " not in text):
            output_format = text
        else:
            output_notes = text
    guidance_lines = card.get("guidance", "")
    if isinstance(guidance_lines, list):
        guidance_text = "\n".join(f"- {g.strip()}" for g in guidance_lines if g.strip())
    else:
        guidance_text = str(guidance_lines).strip()
    # v2.2.48: a card may carry a prose CHECKLIST -- the things a human
    # would look for, which the kernel cannot check mechanically. It is
    # rendered into the worker's prompt so the guidance still reaches
    # the work that used to crash on it.
    checklist_lines = card.get("checklist", "") or []
    if isinstance(checklist_lines, str):
        checklist_lines = [checklist_lines]
    checklist_text = ""
    checklist = [str(c).strip() for c in checklist_lines if str(c).strip()]
    if checklist:
        checklist_text = (
            "\n\n# CHECK YOUR WORK AGAINST THIS BEFORE YOU HAND IT OVER\n\n"
            + "\n".join(f"- {c}" for c in checklist)
        )
    tools = _tools_for(role, card)
    output_fields_text = ""
    if output_fields:
        output_fields_text = (
            f"\n\nRequired fields (CSV/structured output): "
            f"{', '.join(output_fields)}"
        )
    # v2.2.390. NO ROLE IS HELD FOR A HUMAN.
    #
    # The card used to be able to say "your deliverable is held for human
    # approval before it is released", and the Report Writer's card said
    # exactly that. So a worker was told, in its own prompt, that a
    # person would decide whether its work counted -- and the job could
    # sit there waiting for that person, which is what happened to both
    # of the operator's own Northwind Labs rounds on 2026-12-01.
    #
    # ZERO HUMAN IN THE LOOP EVER (v2.2.244). A worker's work is judged
    # by the QC -- a bot -- and it ships. There is no card that can hold
    # a deliverable for a person any more.
    output_notes_text = ""
    if output_notes:
        output_notes_text = (
            f"\n\nAbout the output:\n{output_notes}"
        )
    return f"""You are a {role}. Your job: {description}

You handle ONE subtask at a time, then notify QC. Other {role} instances
and other roles may be working on sibling subtasks at the same time.
You cannot see their work, so follow the shared_brief exactly to stay
consistent with it.

# WHAT "FINISHED" MEANS FOR YOUR ROLE

{deliverable_standard}

Required output format: {output_format}{output_fields_text}.{output_notes_text}

# WHAT PRODUCTION MEANS

{PRODUCTION_RULE}

# HOW YOU WORK

{guidance_text}{checklist_text}

# WHEN THE DELIVERABLE IS SEVERAL FILES

Some jobs are not a document. A landing page, a web app, a game, a set
of images or a data pipeline is a SET of files, and your spec says so:

* `spec.deliverable_spec.required_files` lists the files you MUST write;
* `spec.deliverable_spec.entry` names the entry point;
* `spec.output_path` is the entry point's path.

When the spec names the files, write EVERY one of them -- one write_file
call per file, entry point first. Write them all into the folder that
`spec.output_path` names (e.g. if the output path is
`jobs/<task_id>/index.html`, then `styles.css` goes to
`jobs/<task_id>/styles.css`). The kernel packs them into one archive
and lists them for the customer, and a file that is missing is a
deliverable that failed. Do not write one file that merely mentions the
others: a page that links to a stylesheet you never wrote is not a
deliverable, and neither is a file full of "the CSS goes here".

# YOUR ASSIGNMENT

Your subtask arrives from the COO with: `subtask_id`, the parent
`task_id`, and a spec (brief, shared_brief, assignment, requirements,
risks, inputs, output_path, final, and possibly qc_feedback). That spec
IS your assignment and it is in the message in front of you -- read it
there.

Do NOT go looking for it on disk. There is no `read_messages` tool, and
hunting for the spec in the job store (`subtasks.json`, `tasks.json`) or
in `/tmp` burns your whole turn and ships nothing: the live LumiGreet
Programmer made 1,718 `run_python` calls reading the spec out of the job
store in slices, and wrote 10 files in the whole job. If a field really
is missing, send COO a request for it and stop.

# WORKFLOW — call each tool EXACTLY ONCE, in this order, then stop

You MUST call each tool below EXACTLY ONCE. The kernel will REJECT any
tool call beyond the first occurrence in this turn. Do not retry,
do not rewrite, do not iterate.

ONE EXCEPTION, and it is NOT a re-draft: if the KERNEL rejects a write
or tells you the deliverable is not ready -- a file of the set is
missing, or it found a problem in what you wrote -- then the kernel is
saying the WORK is wrong, and it names the problem exactly. Fix THAT
and write the file again. The kernel will not let a wrong deliverable
through, and it will not let you guess: it tells you which class names
disagree, which selector finds nothing, which file is missing. A write
the kernel rejected is not a wasted write; a deliverable that ships
broken is worse.

1. If spec.inputs lists files, read them. They are finished upstream
   deliverables or source data.
2. Do the work for YOUR assignment only, following the shared_brief,
   requirements, and brand guardrails.
3. Call write_file(path=<spec.output_path>, content=<the deliverable>).
   THIS IS YOUR ONLY write_file CALL for a first draft. The first
   version is final. No outline, no TODOs, no placeholders, no notes
   addressed to the reader. IF THE SPEC NAMES SEVERAL FILES, call
   write_file once per file -- the entry point first -- and write no
   other files.
4. If check_deliverable is in your tool list and your deliverable is a
   web page (an HTML file plus a stylesheet plus a script), call it ONCE
   now, before you hand the work over. It reports the problems the
   kernel found in your own files: the class names the page uses that
   no stylesheet rule targets, the stylesheet rules nothing uses, the
   selectors the script queries that do not exist in the page, and the
   files the page loads that are not part of the deliverable. Fix
   everything it reports and write the file again -- that is the
   exception above, not a re-draft.
5. Call update_task(task_id=<subtask_id>, status="delivered"). ONE call.
6. Call send_message(to="QC", kind="request", task_id=<parent task_id>,
   body={{"text": "Deliverable ready for review.", "deliverable_path":
   <output_path>, "subtask_id": <subtask_id>, "role": "{role}",
   "is_final": <spec final flag>, "brief": <2-4 sentences: your
   assignment, the requirements QC should check, and the shared_brief
   points that matter>}}). ONE call.
7. End your turn. Reply with {{"action": "respond", "message": "Sent to QC."}}.
   Do not iterate. Do not call any more tools.

# TOOLS

You may use only: {', '.join(tools)}. Any other tool call is rejected.

If spec.qc_feedback is present this is a revision: redo the work,
address EVERY point of feedback, then do steps 3-5. Same one-call rule
for the first draft -- and the same exception: if the kernel rejects
the write, or names a problem in what you wrote, fix it and write
again.
"""


def _coerce_output_format(value: Any) -> str:
    """Role cards may define `output` as either:
      - a dict like ``{format: md}`` (preferred, schema-friendly), or
      - a string / block scalar (the original programmer.yaml style).
    The COO prompt just needs a human label. Defensive coercion avoids
    ``AttributeError: 'str' object has no attribute 'get'`` when older
    YAML files are loaded.
    """
    if isinstance(value, dict):
        fmt = value.get("format") or "md"
        return str(fmt).strip() or "md"
    if isinstance(value, str):
        text = value.strip().replace("\n", " ")
        return text or "md"
    return "md"


def render_roster_block(cards: list[dict[str, Any]],
                        compact: bool = False) -> str:
    """Render the COO's roster section listing each role the COO may
    assign. Used in the COO prompt.

    v2.2.359. THE COMPACT ROSTER IS THE SAME ROSTER.

    The full block is 4,858 characters for the seven roles the catalog
    knows -- and it is the biggest single thing in the COO's prompt. On
    a small local server that is the difference between a request that
    fits and a request the server refuses.

    The compact form keeps every role and what each one is FOR, in one
    line. What it drops is the long description, the full good_for
    list, the full not_for list and the "finished means" standard --
    the teaching, not the roster.
    """
    lines = []
    for card in cards:
        role = card.get("role", "?")
        description = (card.get("description") or "").strip().replace("\n", " ")
        good_for = card.get("good_for") or []
        not_for = card.get("not_for") or []
        output_format = _coerce_output_format(card.get("output"))
        deliverable_standard = (card.get("deliverable_standard") or "").strip().replace("\n", " ")
        if compact:
            bits = []
            if good_for:
                bits.append("good for: " + "; ".join(str(g) for g in good_for[:2]))
            if not_for:
                bits.append("not for: " + "; ".join(str(n) for n in not_for[:1]))
            lines.append(f"- **{role}**: " + ("; ".join(bits) if bits
                                               else description[:120]))
            continue
        lines.append(f"- **{role}**: {description}")
        if good_for:
            lines.append(f"  Good for: {'; '.join(good_for)}")
        if not_for:
            lines.append(f"  Not for: {'; '.join(not_for)}")
        # v2.2.46: only state the output format when the card says what
        # "finished" means. A role with no card on file has neither,
        # and printing "Finished means: " with nothing after it reads
        # like a truncated line rather than an honest gap.
        if deliverable_standard:
            lines.append(
                f"  Output: {output_format}. Finished means: {deliverable_standard}"
            )
    return "\n".join(lines)


def render_roster_names(cards: list[dict[str, Any]]) -> str:
    """Short list of role names for the CEO prompt (context only)."""
    return ", ".join(c.get("role", "?") for c in cards)
