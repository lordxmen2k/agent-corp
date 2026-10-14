"""Build a flow diagram for a single company's run from messages.jsonl.

Output: a Mermaid sequence diagram + a text version of the same timeline.
The user can render the Mermaid in any tool that supports it, and the text
is the plain-English version of the same.
"""
import json
import sys
from pathlib import Path

def load_messages(p: Path) -> list[dict]:
    msgs = []
    with open(p) as f:
        for line in f:
            try:
                msgs.append(json.loads(line))
            except Exception:
                pass
    return msgs


def build_flow(messages: list[dict], company_name: str) -> dict:
    """Build a Mermaid sequence diagram + a plain-text timeline.

    We focus on the structural events:
    - OWNER → CEO (brief)
    - CEO → Sales, CFO (parallel fan-out, barrier)
    - Sales, CFO → CEO (replies, barrier complete)
    - CEO → COO (delegation)
    - COO → workers (plan)
    - workers → QC
    - QC → CEO
    - CEO → OWNER (delivered)
    """
    # Filter to just the meaningful events (drop thinking/status/tool_call to dashboard)
    events = []
    for m in messages:
        if m.get("from_role") == "DASHBOARD":
            continue
        if m.get("kind") in ("request", "response", "status") and m.get("body", {}).get("action") not in (
            "thinking", "calling_tool", "received event", "iteration",
        ):
            events.append(m)
        elif m.get("kind") in ("request", "response"):
            events.append(m)

    # Collect the roles
    roles = set()
    for m in messages:
        if m.get("from_role") and m.get("from_role") != "DASHBOARD":
            roles.add(m["from_role"])
        if m.get("to_role") and m.get("to_role") != "DASHBOARD":
            roles.add(m["to_role"])

    # Sort roles: OWNER first, then orchestrators, then workers
    orchestrators = ["CEO", "COO", "Sales", "CFO", "QC", "Integrator", "HARNESS"]
    workers = sorted(r for r in roles if r not in orchestrators and r != "OWNER")
    ordered = ["OWNER"] + [r for r in orchestrators if r in roles] + workers

    # Build the Mermaid sequence diagram
    mermaid = ["```mermaid", "sequenceDiagram", "    autonumber"]
    for r in ordered:
        mermaid.append(f"    participant {r}")
    mermaid.append("")

    # Add the events as arrows
    for m in messages:
        if m.get("from_role") == "DASHBOARD" or m.get("to_role") == "DASHBOARD":
            continue
        fr = m.get("from_role", "?")
        to = m.get("to_role", "?")
        if fr not in ordered or to not in ordered:
            continue
        body = m.get("body", {})
        kind = m.get("kind", "?")
        text = ""
        if isinstance(body, dict):
            raw = body.get("text", "") or body.get("note", "")
            text = str(raw) if raw else ""
        elif isinstance(body, str):
            text = body
        text = text.replace("\n", " ").replace('"', "'")[:80]
        if kind == "request":
            mermaid.append(f"    {fr}->>+{to}: {text}")
        elif kind == "response":
            mermaid.append(f"    {fr}-->>-{to}: {text}")
        elif kind == "status":
            if text and not text.startswith("iteration") and "thinking" not in text:
                mermaid.append(f"    {fr}->>{to}: {text}")
    mermaid.append("```")
    mermaid_text = "\n".join(mermaid)

    # Build the plain-text timeline
    timeline = []
    timeline.append(f"# {company_name} — job flow")
    timeline.append("")
    timeline.append(f"Total events: {len(messages)}")
    timeline.append(f"Roles active: {sorted(roles)}")
    timeline.append("")

    # Group events by minute
    if messages:
        t0 = min(m.get("timestamp", 0) for m in messages)
        cur_min = -1
        for m in messages:
            t = m.get("timestamp", 0) - t0
            minute = int(t // 60)
            if minute != cur_min:
                cur_min = minute
                timeline.append(f"## T+{minute:02d}:00")
            fr = m.get("from_role", "?")
            to = m.get("to_role", "?")
            if fr == "DASHBOARD" or to == "DASHBOARD":
                continue
            body = m.get("body", {})
            kind = m.get("kind", "?")
            text = ""
            if isinstance(body, dict):
                raw = body.get("text", "") or body.get("note", "")
                text = str(raw) if raw else ""
            text = text.replace("\n", " ").strip()[:120]
            if text:
                timeline.append(f"  **{fr} → {to}** ({kind}): {text}")

    timeline_text = "\n".join(timeline)

    return {
        "mermaid": mermaid_text,
        "timeline": timeline_text,
    }


def main():
    if len(sys.argv) < 2:
        print("usage: build_flow_diagram.py <messages.jsonl> [company_name]")
        sys.exit(1)
    p = Path(sys.argv[1])
    name = sys.argv[2] if len(sys.argv) > 2 else p.parent.name
    messages = load_messages(p)
    flow = build_flow(messages, name)
    print(flow["mermaid"])
    print()
    print(flow["timeline"])


if __name__ == "__main__":
    main()
