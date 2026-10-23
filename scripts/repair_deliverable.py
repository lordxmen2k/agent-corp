"""Repair a deliverable that another job overwrote.

v2.2.44. The live run wrote the Bolt brand voice guide over the already
shipped FlowSync landing page. The kernel archives the version it
replaces, so the shipped content is still on disk under
``<job>/.revisions/<name>.v-<n>.md``.

This script restores it -- but only if the archived copy matches the
content hash the QC recorded when it passed the subtask. A hash match
is proof the archived file IS the document that shipped; without it the
repair is refused, because guessing which draft was the real one is
exactly how a wrong file gets shipped.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

JOBS = Path("/data/companies/companies/cd08aa95e7e7/workspace/jobs")
TASKS = Path("/data/companies/companies/cd08aa95e7e7/tasks.json")
SUBS = Path("/data/companies/companies/cd08aa95e7e7/subtasks.json")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def main() -> int:
    task_id = sys.argv[1]
    folder = JOBS / task_id
    if not folder.is_dir():
        print(f"no job folder: {folder}")
        return 1

    subs = _load(SUBS)
    rows = subs.get("subtasks") if isinstance(subs, dict) else subs
    passed = []
    for sub in (rows or []):
        if str(sub.get("parent_id") or "") != task_id:
            continue
        path = str(sub.get("deliverable_path") or "")
        if not path:
            spec = sub.get("spec") or {}
            path = str(spec.get("output_path") or "")
        if path:
            passed.append((sub, path))
    if not passed:
        print("no subtask with a deliverable path")
        return 1

    for sub, rel in passed:
        target = folder / Path(rel).name
        archived = sorted((folder / ".revisions").glob("*.v-*.md"))
        print(f"\nsubtask {sub.get('id')} state={sub.get('state')} "
              f"path={rel}")
        print(f"  recorded qc hash: {sub.get('qc_content_hash')}")
        if not target.exists():
            print("  target missing")
            continue
        current = target.read_text(encoding="utf-8", errors="replace")
        print(f"  current: {len(current)} chars  "
              f"hash={_hash(current)[:16]}")
        for arc in archived:
            text = arc.read_text(encoding="utf-8", errors="replace")
            print(f"  archive {arc.name}: {len(text)} chars  "
                  f"hash={_hash(text)[:16]}")
        recorded = str(sub.get("qc_content_hash") or "")
        if not recorded:
            print("  no recorded hash -- refusing to guess")
            continue
        for arc in archived:
            text = arc.read_text(encoding="utf-8", errors="replace")
            # The kernel records a TRUNCATED hash (128 bits), so compare
            # on the prefix the record actually carries.
            if _hash(text).startswith(recorded):
                print(f"  MATCH: {arc.name} is the document the QC passed")
                if "--apply" in sys.argv:
                    shutil.copyfile(arc, target)
                    print(f"  restored {target}")
                else:
                    print("  (dry run -- pass --apply to restore)")
                return 0
        print("  no archive matches the recorded hash")
        print("  (note: a SET deliverable is fingerprinted over every file it "
              "contains, so its recorded value matches no single file. For a "
              "set, use the kernel's own fingerprint.)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
