"""Scan the eval reference deliverables for unfilled template slots.

An unfilled slot is a bracketed ALL-CAPS token like [FOUNDER ONE NAME] or
[EMAIL]. Markdown links and citations are not slots, so they are excluded.
"""
import re
import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1] / "evals"

# A slot: a bracketed run of 2+ words, or a single ALL-CAPS word of 3+
# letters, optionally with a short lowercase hint after a colon.
SLOT = re.compile(
    r"\[([A-Z][A-Z0-9]*(?:[ ,.'&/()-]*[A-Z0-9][A-Z0-9 ,.'&/()-]*)*)\]"
)
HINTED = re.compile(r"\[([^\]]*:[^\]]*)\]")

# Markdown constructs that are NOT slots.
MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\([^)]*\)")
CITATION = re.compile(r"\[[0-9]+\]")
CHECKBOX = re.compile(r"\[( |x|X)\]")
CODE_SPAN = re.compile(r"`[^`]*`")


def slots_in(text: str) -> list[str]:
    stripped = CODE_SPAN.sub(" ", text)
    stripped = MARKDOWN_LINK.sub(" ", stripped)
    stripped = CITATION.sub(" ", stripped)
    stripped = CHECKBOX.sub(" ", stripped)
    found = []
    for m in SLOT.finditer(stripped):
        tok = m.group(1).strip()
        if len(tok) < 2:
            continue
        found.append(m.group(0))
    for m in HINTED.finditer(stripped):
        found.append(m.group(0))
    return found


def main() -> int:
    total = 0
    bad = 0
    for p in sorted((EVALS / "expected").glob("*.md")):
        text = p.read_text(encoding="utf-8")
        found = slots_in(text)
        total += 1
        if found:
            bad += 1
            print(f"{p.name:<34} {len(found):>3} slot(s): "
                  f"{', '.join(dict.fromkeys(found))[:120]}")
    print(f"\n{total} reference deliverables, {bad} contain unfilled slots")
    return 0


if __name__ == "__main__":
    sys.exit(main())
