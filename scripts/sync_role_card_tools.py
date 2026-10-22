"""Rewrite each role card's `tools:` list from the allowlist.

v2.2.43. The role card's `tools:` list and the kernel's
``ROLE_TOOL_ALLOWLIST`` are two copies of one list, and they had
drifted:

* six cards listed ``read_messages`` -- a tool that does not exist;
* the Programmer's card listed ``shell``, ``apply_patch`` and
  ``submit_plan`` (which it does not have) and omitted
  ``update_task``, ``send_message`` and ``run_python`` (which it does);
* the Designer's card omitted ``read_file`` and the two image tools.

The rendered prompt says "You may use only: ..." from the card, so the
drift told the model to call tools the kernel rejects while hiding the
ones its own workflow steps require.

The allowlist is the source of truth -- it is what
``Agent._available_tools`` hands the model. This script brings the
cards into step, and a test keeps them there.
"""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel.prompts import ROLE_TOOL_ALLOWLIST  # noqa: E402

BASE = REPO / "agentkernel" / "agentkernel" / "role_cards"

TOOLS_RE = re.compile(r"^tools:.*(?:\n(?:[ \t]+-[^\n]*\n?)*)", re.MULTILINE)


def main() -> int:
    changed = 0
    for card_path in sorted(BASE.glob("*.yaml")):
        text = card_path.read_text(encoding="utf-8")
        role = ""
        for line in text.splitlines():
            if line.startswith("role:"):
                role = line.split(":", 1)[1].strip()
                break
        allowed = ROLE_TOOL_ALLOWLIST.get(role)
        if not allowed:
            print(f"skip {card_path.name}: no allowlist entry for {role!r}")
            continue
        tools = sorted(allowed)
        new_line = "tools: [" + ", ".join(tools) + "]\n"
        updated, n = TOOLS_RE.subn(new_line, text, count=1)
        if n != 1:
            print(f"WARN {card_path.name}: could not find a tools: line")
            continue
        if updated != text:
            card_path.write_text(updated, encoding="utf-8", newline="")
            print(f"updated {card_path.name}: {tools}")
            changed += 1
        else:
            print(f"ok      {card_path.name}: {tools}")
    print(f"{changed} card(s) updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
