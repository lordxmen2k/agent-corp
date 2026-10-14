"""Per-company cost & token meter.

Every ModelClient.call() funnels through here so CFO can quote jobs
and the dashboard can show live burn.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class CostLine:
    role: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_credits: float    # 1 credit = $0.001
    at: float


class Meter:
    """Thread-unsafe (we're all asyncio) meter with file-backed totals."""

    def __init__(self, path: Path, credit_multiplier: float = 1.0):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.credit_multiplier = credit_multiplier
        self._lines: list[CostLine] = []
        self._totals_input = 0
        self._totals_output = 0
        self._totals_credits = 0.0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._totals_input = int(data.get("input_tokens", 0))
            self._totals_output = int(data.get("output_tokens", 0))
            self._totals_credits = float(data.get("credits", 0.0))
        except Exception:
            self._totals_input = self._totals_output = 0
            self._totals_credits = 0.0

    def _save(self) -> None:
        self.path.write_text(
            json.dumps({
                "input_tokens": self._totals_input,
                "output_tokens": self._totals_output,
                "credits": self._totals_credits,
                "lines": [asdict(l) for l in self._lines[-500:]],  # keep last 500
            }, indent=2),
            encoding="utf-8",
        )

    def record(
        self,
        role: str,
        model: str,
        usage: Usage,
        cost_credits: float,
    ) -> None:
        line = CostLine(
            role=role,
            model=model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_credits=cost_credits,
            at=time.time(),
        )
        self._lines.append(line)
        self._totals_input += usage.input_tokens
        self._totals_output += usage.output_tokens
        self._totals_credits += cost_credits
        self._save()

    # ---- v3.7: budget enforcement ----

    def is_over_budget(self, quote_credits: float | None) -> bool:
        """True if the cumulative spend has exceeded the CFO's quote.
        quote_credits=None means no quote was set (no enforcement)."""
        if quote_credits is None or quote_credits <= 0:
            return False
        return self._totals_credits > quote_credits

    def task_spend(self, task_id: str | None = None) -> float:
        """Sum of credits spent on a specific task. If task_id is None,
        returns the total. (Filtering by task_id requires the cost
        lines to carry a task_id field, which the meter doesn't
        currently store — so this is a no-op that returns the total.)"""
        # v3.7: the meter doesn't currently tag lines by task_id. The
        # quote is enforced at the company level, not the task level.
        # Per-task spend tracking is a v0.8 item.
        return self._totals_credits

    # ---- reads ----

    @property
    def total_credits(self) -> float:
        return self._totals_credits

    @property
    def total_tokens(self) -> int:
        return self._totals_input + self._totals_output

    def snapshot(self) -> dict[str, Any]:
        return {
            "input_tokens": self._totals_input,
            "output_tokens": self._totals_output,
            "total_tokens": self._totals_input + self._totals_output,
            "credits": self._totals_credits,
            "recent": [asdict(l) for l in self._lines[-50:]],
        }
