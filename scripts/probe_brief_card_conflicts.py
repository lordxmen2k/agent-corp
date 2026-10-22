"""Which briefs disagree with their role card about the required sections?

The brief is the contract the worker is measured against. A role card's
``required_sections`` is a DEFAULT. When the two disagree the brief can
never pass, because the deterministic check enforces the card.

This prints the comparison so the conflict is visible instead of
inferred from a failed job.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CARD_DIR = ROOT / "agentkernel" / "agentkernel" / "role_cards"

DECL = re.compile(r"required\s+sections", re.I)
HEADER = re.compile(r"^#{1,6}\s+(.+?)\s*$")


def declared_sections(text: str) -> list[str]:
    """The sections a brief declares, in its declaration block."""
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        if not DECL.search(line):
            continue
        out: list[str] = []
        for nxt in lines[i + 1:]:
            s = nxt.strip()
            if not s:
                if out:
                    break          # the block ended
                continue           # skip blank lines before the block
            m = HEADER.match(s)
            if not m:
                break
            out.append(m.group(1).strip())
        if out:
            return out
    return []


def card_sections(role: str) -> list[str]:
    p = CARD_DIR / f"{role.lower().replace(' ', '_')}.yaml"
    if not p.exists():
        return []
    body = p.read_text(encoding="utf-8")
    m = re.search(r"required_sections:\s*\[(.*?)\]", body)
    if not m:
        return []
    return [x.strip().strip("'\"") for x in m.group(1).split(",") if x.strip()]


def norm(items: list[str]) -> list[str]:
    return [str(x).strip().lower() for x in items]


def main() -> None:
    data = json.loads((ROOT / "evals" / "briefs.json").read_text(encoding="utf-8"))
    briefs = data["briefs"] if isinstance(data, dict) and "briefs" in data else data
    conflict = 0
    for b in briefs:
        role = b.get("role", "")
        want = declared_sections(b.get("brief", ""))
        card = card_sections(role)
        rubric = (b.get("rubric") or {}).get("required_sections") or []
        if not want:
            print(f"  {b['id']:<32} {role:<14} brief declares nothing")
            continue
        same_as_rubric = norm(want) == norm(rubric)
        overlap = set(norm(want)) & set(norm(card))
        missing = [x for x in norm(card) if x not in norm(want)]
        flag = "CONFLICT" if missing else "ok      "
        if missing:
            conflict += 1
        print(f"  {flag} {b['id']:<32} {role:<14} "
              f"brief={want} card_only={missing} rubric_match={same_as_rubric}")
    print(f"\n{conflict} of {len(briefs)} briefs declare sections their card does not.")


if __name__ == "__main__":
    main()
