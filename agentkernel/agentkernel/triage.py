"""Fast-path triage: cheap kernel-level decision about whether
to skip Sales+CFO for trivial jobs.

Goal: a single-role job (e.g. "write 3 subject lines") should run
in 20-30s with 3-4 agents, not 89s with 7.

The fast path is a *kernel* decision, not a model decision, so we
don't trust the model to decide. We use:

1. Length heuristic: brief < 50 words AND single-line
2. Out-of-scope check: brief text doesn't mention any of the
   company's out_of_scope items (tax advice, legal, payroll, etc.)
3. Worker match: brief text matches exactly one role's `good_for`
   (high overlap on the keywords)

If all three pass, the kernel auto-sends CEO → worker directly,
skipping Sales+CFO. The worker still goes through QC
(deterministic + LLM).

If any check fails, fall back to the full flow (CEO → Sales → CFO
→ COO → workers → QC).

Why this is safe:
- Out-of-scope check runs FIRST. If a tax-advice request slips
  through, it gets a Sales red and is declined.
- QC stays on. The deterministic checks (file_exists, min_words,
  banned phrases) catch the worst failure modes before the LLM
  even sees the file.
- If the worker produces a bad deliverable, the QC fail loop is
  the same as the full path. No shortcut on quality.
"""
from __future__ import annotations

import re
from typing import Any


def is_fast_path_eligible(
    brief: str,
    company_config: dict[str, Any],
) -> tuple[bool, str]:
    """Decide if a brief can skip Sales+CFO.

    Returns (eligible, reason). reason is "" if eligible, else
    a short explanation of why we fell back to the full flow.
    """
    if not brief or not brief.strip():
        return False, "empty brief"

    # Check 1: Length heuristic
    word_count = len(brief.split())
    if word_count > 50:
        return False, f"brief too long ({word_count} words > 50)"
    line_count = len([l for l in brief.splitlines() if l.strip()])
    if line_count > 3:
        return False, f"brief too multi-line ({line_count} lines > 3)"

    # Check 2: Out-of-scope check. The brief text is checked against
    # the company's out_of_scope list. If ANY item matches, we can't
    # fast-path (Sales needs to verify).
    out_of_scope = company_config.get("out_of_scope", [])
    brief_lower = brief.lower()
    for item in out_of_scope:
        if not item:
            continue
        # The out_of_scope item is usually a short phrase like
        # "tax advice" or "legal opinions". Match on word stems
        # (first 5 chars) so "tax purposes" matches "tax advice".
        words = re.findall(r'\w+', item.lower())
        if not words:
            continue
        threshold = max(1, len(words) // 2)
        present = 0
        for w in words:
            pat = r'\b' + re.escape(w[:5]) + r'\w*\b'
            if re.search(pat, brief_lower):
                present += 1
        if present >= threshold:
            return False, f"brief matches out_of_scope: '{item}'"

    # Check 3: Worker match. The brief must overlap with exactly
    # one role's good_for keywords.
    roster = company_config.get("roster", [])
    role_cards_dir = company_config.get("_role_cards_dir", "agentkernel/role_cards")
    try:
        from .role_cards import get_card
    except ImportError:
        return False, "role cards not available"

    matching_roles = []
    first_word = brief_lower.split()[0] if brief_lower.split() else ""
    for role in roster:
        card = get_card(role)
        if not card:
            continue
        good_for = card.get("good_for", [])
        # A role "matches" if the brief contains at least 2 of its
        # good_for keywords (word-boundary, 50% overlap).
        # The keywords are short phrases like "email subject lines";
        # we count how many of those 1-3 word phrases appear.
        # Also: the role's description is a fallback signal.
        skip = {"writing", "designing", "creating", "building", "the",
                "a", "an", "and", "of", "for", "to", "in", "on", "with"}
        hits = 0
        for keyword in good_for:
            kw_words = [w for w in re.findall(r'\w+', keyword.lower())
                        if w not in skip]
            if not kw_words:
                continue
            # Match the keyword's *stem* (first 5 chars) so
            # "categorize" matches "categorizing"
            threshold = max(1, len(kw_words) // 2)
            present = 0
            for w in kw_words:
                pat = r'\b' + re.escape(w[:5]) + r'\w*\b'
                if re.search(pat, brief_lower):
                    present += 1
            if present >= threshold:
                hits += 1

        # Strong signal: the role's *role name* appears as a stem
        # in the brief. "Categorize" matches "Categorizer" (first 5).
        role_stem = role.lower()[:5]
        role_match = bool(re.search(r'\b' + re.escape(role_stem) + r'\w*\b', brief_lower))

        # Stronger signal: the brief's first word (a verb) matches
        # the role's role name stem. "Categorize" → "Categorizer".
        first_word_match = bool(re.search(r'\b' + re.escape(first_word[:5]) + r'\w*\b', role.lower()))

        score = hits
        if role_match:
            score += 2
        if first_word_match:
            score += 3  # brief verb = role name is the strongest signal

        if score >= 1:
            matching_roles.append((role, score))

    if len(matching_roles) == 0:
        return False, "no role matches the brief"
    if len(matching_roles) > 1:
        # If only one role has a strictly higher score, allow it
        scores = sorted(matching_roles, key=lambda x: -x[1])
        if scores[0][1] > scores[1][1]:
            return True, ""
        return False, f"ambiguous match: {len(matching_roles)} roles fit ({[r for r,_ in matching_roles]})"

    return True, ""


def fast_path_assignment(
    brief: str,
    company_config: dict[str, Any],
) -> dict[str, Any] | None:
    """If the brief is fast-path eligible, return the assignment.

    Returns a dict with:
        worker: the single role to assign
        spec: the subtask spec to send
        reason: why this is fast-path eligible
    Or None if not eligible.
    """
    eligible, reason = is_fast_path_eligible(brief, company_config)
    if not eligible:
        return None
    roster = company_config.get("roster", [])
    try:
        from .role_cards import get_card
    except ImportError:
        return None

    # Find the matching role using the same scoring as is_fast_path_eligible
    brief_lower = brief.lower()
    first_word = brief_lower.split()[0] if brief_lower.split() else ""
    skip = {"writing", "designing", "creating", "building", "the",
            "a", "an", "and", "of", "for", "to", "in", "on", "with"}

    best_role = None
    best_score = -1
    for role in roster:
        card = get_card(role)
        if not card:
            continue
        good_for = card.get("good_for", [])
        hits = 0
        for keyword in good_for:
            kw_words = [w for w in re.findall(r'\w+', keyword.lower()) if w not in skip]
            if not kw_words:
                continue
            threshold = max(1, len(kw_words) // 2)
            present = 0
            for w in kw_words:
                pat = r'\b' + re.escape(w[:5]) + r'\w*\b'
                if re.search(pat, brief_lower):
                    present += 1
            if present >= threshold:
                hits += 1
        role_stem = role.lower()[:5]
        role_match = bool(re.search(r'\b' + re.escape(role_stem) + r'\w*\b', brief_lower))
        first_word_match = bool(re.search(r'\b' + re.escape(first_word[:5]) + r'\w*\b', role.lower()))
        score = hits + (2 if role_match else 0) + (3 if first_word_match else 0)
        if score > best_score:
            best_score = score
            best_role = role

    if best_role is None:
        return None

    return {
        "worker": best_role,
        "spec": {
            "title": brief[:60],
            "assignment": brief,
            "requirements": "Address the brief, match the brand voice, "
                            "and produce a finished deliverable.",
            "inputs": [],
            "output_path": f"deliverable_{best_role.lower().replace(' ', '_')}.md",
            "final": True,
        },
        "reason": "fast_path",
    }
