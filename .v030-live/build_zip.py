"""Build the deliverables ZIP.

For each company in /workspace/.v030-live/batch/:
- result.json (the run summary)
- messages.jsonl (full audit log)
- tasks.json + subtasks.json
- workspace/ (deliverables)
- FLOW.md (Mermaid sequence diagram + plain text timeline)
- DELIVERABLE.md (the final deliverable text + the answer the user wanted)
"""
import json
import sys
import zipfile
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent))
from build_flow_diagram import build_flow, load_messages


BATCH = Path("/workspace/.v030-live/batch")
ZIP_PATH = Path("/workspace/agent-corp-jobs-2026-10-14.zip")


def find_deliverable(workspace: Path) -> tuple[Path | None, str]:
    """Find the final deliverable file in the workspace."""
    if not workspace.exists():
        return None, ""
    # Look in jobs/<job_id>/ first
    jobs_dir = workspace / "jobs"
    if jobs_dir.exists():
        for job_dir in sorted(jobs_dir.iterdir(), reverse=True):
            # The Integrator's output is the final deliverable
            for name in ["deliverable.md", "monthly_report.md", "deliverable.txt"]:
                f = job_dir / name
                if f.exists():
                    return f, f.read_text()
            # Otherwise grab any .md
            md_files = sorted(job_dir.glob("*.md"), reverse=True)
            for f in md_files:
                return f, f.read_text()
    return None, ""


def find_all_outputs(workspace: Path) -> list[Path]:
    """Find all output files (deliverables, intermediate files)."""
    if not workspace.exists():
        return []
    return sorted(p for p in workspace.rglob("*.md") if p.is_file()) + \
           sorted(p for p in workspace.rglob("*.csv") if p.is_file())


def process_company(company_dir: Path) -> dict:
    """Process a single company's run, return the file map for the ZIP."""
    result_path = company_dir / "result.json"
    if not result_path.exists():
        return {}

    result = json.loads(result_path.read_text())
    name = result.get("name", company_dir.name)
    job = result.get("job", "")
    tagline = result.get("tagline", "")
    ptype = result.get("type", "")
    personas = result.get("personas", [])
    guardrails = result.get("guardrails", [])
    delivered = result.get("stages", {}).get("final", {}).get("delivered")
    meter = result.get("meter_final", {}).get("meter", {}) or {}
    tok = (meter.get("input_tokens", 0) or 0) + (meter.get("output_tokens", 0) or 0)
    msgs = result.get("bus_summary", {}).get("total_messages", 0)
    roles = sorted((result.get("bus_summary", {}) or {}).get("roles_active", []))
    duration = (result.get("total_duration_s")
                or result.get("duration_s")
                or result.get("stages", {}).get("final", {}).get("duration_s", 0))

    # Build the flow diagram
    messages_path = company_dir / "messages.jsonl"
    flow = {"mermaid": "(no messages)", "timeline": "(no messages)"}
    if messages_path.exists():
        messages = load_messages(messages_path)
        flow = build_flow(messages, name)

    # Find the deliverable
    deliverable_path, deliverable_text = find_deliverable(company_dir / "workspace")

    # Build the FLOW.md
    flow_md = f"""# {name}

**Type:** {ptype}
**Tagline:** {tagline}
**Job:** {job}
**Duration:** {duration:.0f}s
**Delivered:** {delivered}
**Messages:** {msgs}
**Tokens:** {tok:,}
**Roles active:** {roles}

## Personas

""" + "\n".join(f"- **{p.get('name','')}** — {p.get('description','')}" for p in personas) + """

## Guardrails

""" + "\n".join(f"- {g}" for g in guardrails) + f"""

## Flow diagram (Mermaid)

{flow['mermaid']}

## Plain-text timeline

{flow['timeline']}
"""
    (company_dir / "FLOW.md").write_text(flow_md)

    # Build the DELIVERABLE.md
    deliverable_md = f"""# {name} — Final Deliverable

**Job:** {job}
**Delivered:** {delivered}
"""
    if deliverable_path:
        deliverable_md += f"\n**File:** `{deliverable_path.relative_to(company_dir)}`\n\n"
        deliverable_md += "```\n" + deliverable_text + "\n```\n"
    else:
        deliverable_md += "\n*(no final deliverable file was produced — check the workspace/ dir for intermediate files)*\n"

    (company_dir / "DELIVERABLE.md").write_text(deliverable_md)

    return {
        "name": name,
        "delivered": delivered,
        "duration": duration,
        "messages": msgs,
        "tokens": tok,
        "roles": roles,
    }


def main():
    if not BATCH.exists():
        print(f"batch dir not found: {BATCH}")
        sys.exit(1)

    company_dirs = sorted(d for d in BATCH.iterdir() if d.is_dir())
    if not company_dirs:
        print("no company dirs found")
        sys.exit(1)

    summary = []
    for d in company_dirs:
        info = process_company(d)
        if info:
            summary.append(info)
            marker = "✓" if info["delivered"] else "✗"
            print(f"  {marker} {info['name']:30}  {info['duration']:>4.0f}s  "
                  f"{info['messages']:>4} msgs  {info['tokens']:>8,} tok  "
                  f"{len(info['roles'])} roles")

    # Build a top-level README
    readme = f"""# Agent Corp — Live Job Runs ({datetime.now().strftime('%Y-%m-%d')})

This ZIP contains the live run results for {len(summary)} companies.
Each company directory has:
- `result.json` — the full run summary (stages, meter, bus summary, errors)
- `messages.jsonl` — the complete message bus audit log
- `tasks.json` + `subtasks.json` — the task and subtask state at the end of the run
- `workspace/` — the company's working directory (briefs, intermediate files, deliverables)
- `agents/` — each agent's state.json (last thinking, last tool calls)
- `FLOW.md` — the job flow as a Mermaid sequence diagram + plain-text timeline
- `DELIVERABLE.md` — the final deliverable text

## Summary

| # | Company | Type | Delivered | Duration | Messages | Tokens | Roles |
|---|---------|------|-----------|----------|----------|--------|-------|
"""
    for i, s in enumerate(summary, 1):
        marker = "✓" if s["delivered"] else "✗"
        readme += (
            f"| {i} | [{s['name']}]({s['name'].lower().replace(' ', '_')}/) "
            f"| — | {marker} | {s['duration']:.0f}s | {s['messages']} | "
            f"{s['tokens']:,} | {len(s['roles'])} |\n"
        )

    (BATCH / "README.md").write_text(readme)

    # Now build the ZIP
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # Top-level README first
        zf.write(BATCH / "README.md", "README.md")
        for d in company_dirs:
            for f in sorted(d.rglob("*")):
                if f.is_file():
                    rel = f.relative_to(BATCH)
                    zf.write(f, str(rel))

    size_mb = ZIP_PATH.stat().st_size / 1024 / 1024
    print(f"\nWrote {ZIP_PATH} ({size_mb:.2f} MB)")
    print(f"Contains {len(summary)} companies + README + flow diagrams + deliverables")


if __name__ == "__main__":
    main()
