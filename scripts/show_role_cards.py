"""Print the loaded role cards, to prove the YAML still parses."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agentkernel"))

from agentkernel.role_cards import load_catalog  # noqa: E402

for role, card in sorted(load_catalog().items()):
    std = str(card.get("deliverable_standard", ""))[:80].replace("\n", " ")
    print(f"{role:<16} std={std}")
