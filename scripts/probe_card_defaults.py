"""What do the role cards actually ask for, and do the shipped
deliverables satisfy their brief?

Two questions the v2.2.50 fix depends on:

1. Which cards define ``required_sections`` at all? A card that defines
   none has no DEFAULT, so the brief's declaration is the only
   contract there is.
2. Do the deliverables that already shipped contain the sections their
   brief declares? If they do, enforcing the brief's sections changes
   nothing for them. If they do not, enforcing it would break jobs
   that ship today.
"""
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel import brief  # noqa: E402

CARDS = REPO / "agentkernel" / "agentkernel" / "role_cards"


def card_sections(role: str) -> list[str] | None:
    p = CARDS / f"{role.lower().replace(' ', '_')}.yaml"
    if not p.exists():
        return None
    m = re.search(r"required_sections:\s*\[(.*?)\]",
                  p.read_text(encoding="utf-8"))
    if not m:
        return None
    return [x.strip().strip("'\"") for x in m.group(1).split(",") if x.strip()]


def main() -> None:
    data = json.loads((REPO / "evals" / "briefs.json").read_text(encoding="utf-8"))
    briefs = data["briefs"] if isinstance(data, dict) and "briefs" in data else data

    print("=== the card's default vs the brief's contract ===")
    for b in briefs:
        role = b.get("role", "")
        want = brief.declared_sections(b.get("brief", ""))
        card = card_sections(role)
        if card is None:
            card_txt = "(no card)"
        elif not card:
            card_txt = "(card, no list)"
        else:
            card_txt = str(card)
        extra = []
        if card:
            declared = {s.lower() for s in want}
            extra = [s for s in card if s.lower() not in declared]
        verdict = "CONFLICT" if extra else ("brief-only" if (card is not None
                                                            and not card and want)
                                            else "agree")
        print(f"  {b['id']:<32} {role:<14} card={card_txt}")
        print(f"  {'':<32} {'':<14} brief={want}  -> {verdict}")

    # The shipped deliverables.
    jobs = REPO / ".."
    live = Path("/data/companies/companies/cd08aa95e7e7/workspace/jobs")
    print("\n=== the shipped deliverables against their brief ===")
    if not live.exists():
        print("  (the live workspace is not mounted here -- run it in the container)")
        return
    for job in sorted(live.iterdir()):
        files = list(job.glob("*.md"))
        if not files:
            continue
        body = files[0].read_text(encoding="utf-8", errors="ignore").lower()
        hit = [b for b in briefs
               if b.get("output_path", "").split("/")[-1] == files[0].name]
        if not hit:
            continue
        want = brief.declared_sections(hit[0].get("brief", ""))
        missing = [s for s in want if s.lower() not in body]
        flag = "OK " if not missing else "MISSING"
        print(f"  {flag} {files[0].name:<34} missing={missing}")


if __name__ == "__main__":
    main()
