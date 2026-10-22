"""Audit every shipped deliverable for another job's content.

v2.2.44. The cross-job write bug replaced the FlowSync landing page
with the Bolt brand voice guide, and NOTHING noticed: the job still
said "delivered". A silent corruption needs a detector.

The check is job-aware. Each job folder belongs to a task, and the
task's title says which brief it is. The deliverable of that job may
mention that brief's subject and must not mention ANOTHER brief's
subject. A generic word like "Co" (from "Bolt Bicycle Co.") matches
half the corpus, so only distinctive subjects are used.

Usage: audit_contamination.py [briefs.json] [tasks.json]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

JOBS = Path("/data/companies/companies/cd08aa95e7e7/workspace/jobs")
BRIEFS = Path("/tmp/briefs.json")
TASKS = Path("/data/companies/companies/cd08aa95e7e7/tasks.json")

# Words that appear in a brief title but identify nothing.
GENERIC = {
    "write", "design", "translate", "the", "for", "and", "brand",
    "voice", "messaging", "guide", "user", "manual", "excerpt",
    "english", "spanish", "landing", "page", "logo", "company",
    "reference", "compliance", "checklist", "quarterly", "filing",
    "workflow", "pricing", "integration", "release", "notes",
    "instagram", "captions", "course", "outline", "dashboard",
    "spec", "case", "study", "social", "calendar", "client",
    "readme", "press", "kit", "documentation", "api", "realtime",
    "operations", "platform", "reengagement", "sequence", "reconcile",
    "python", "function", "data", "retention", "internal", "follow",
    "matter", "involves", "source", "freelance", "illustration",
    "package", "cooking", "build", "document", "connection",
    "connecting", "crm", "email", "emails", "writing", "generator",
    "minimalist", "wallet", "engagement", "reconcile", "reconciliation",
}


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _subjects(briefs: list[dict]) -> dict[str, str]:
    """Distinctive subject word -> the brief that owns it.

    Two rules keep the signal clean:

    * a subject must be a PROPER NOUN in the brief title (capitalised).
      Lowercase words like "useful" or "launch" appear everywhere;
    * a subject claimed by more than one brief is AMBIGUOUS and is
      dropped -- "Analytics" is in both the Acme pricing page and the
      Lumen dashboard spec, so seeing it tells you nothing.

    Without both rules the audit is noise: a generic word like "Co"
    (from "Bolt Bicycle Co.") matches half the corpus.
    """
    claims: dict[str, set[str]] = {}
    for brief in briefs:
        title = str(brief.get("title") or "")
        brief_id = str(brief.get("id"))
        for word in set(re.findall(r"[A-Z][A-Za-z0-9]+", title)):
            if len(word) < 4 or word.lower() in GENERIC:
                continue
            claims.setdefault(word, set()).add(brief_id)
    return {word: next(iter(owners))
            for word, owners in claims.items() if len(owners) == 1}


def main() -> int:
    briefs_path = Path(sys.argv[1]) if len(sys.argv) > 1 else BRIEFS
    tasks_path = Path(sys.argv[2]) if len(sys.argv) > 2 else TASKS
    data = _load(briefs_path)
    briefs = data.get("briefs") if isinstance(data, dict) else data
    briefs = briefs or []
    subjects = _subjects(briefs)
    by_title = {str(b.get("title") or ""): str(b.get("id")) for b in briefs}
    print(f"{len(briefs)} briefs, {len(subjects)} distinctive subjects\n")

    tasks_data = _load(tasks_path)
    tasks = tasks_data.get("tasks") if isinstance(tasks_data, dict) else tasks_data
    title_of = {}
    for task in tasks or []:
        title_of[str(task.get("id"))] = str(task.get("title") or "")

    bad = 0
    checked = 0
    for folder in sorted(JOBS.iterdir()):
        if not folder.is_dir():
            continue
        own_brief = by_title.get(title_of.get(folder.name, ""))
        if own_brief is None:
            continue
        for path in sorted(folder.glob("*.md")):
            checked += 1
            head = path.read_text(encoding="utf-8", errors="replace")[:800]
            foreign = sorted({
                word for word, owner in subjects.items()
                if owner != own_brief
                and re.search(rf"\b{re.escape(word)}\b", head)
            })
            if foreign:
                bad += 1
                print(f"CONTAMINATED {folder.name}/{path.name}  "
                      f"(job = {own_brief})")
                print(f"    foreign subjects: {foreign}")
    print(f"\nchecked {checked} deliverable(s) in {len(title_of)} job(s)")
    print(f"{bad} contaminated deliverable(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
