"""Optional adapter to the control-plane catalog.

The agentkernel package is reusable on its own (no dependency on the
control plane), so this module imports `app.catalog` lazily and tolerates
``ImportError`` so the kernel can run without the control plane installed
(e.g. when used standalone in tests or in a single-process demo).

When the catalog IS importable, we expose three helpers the model_client
calls before each MiniMax request:

- ``supports_reasoning(model_id)`` — does this model have a separate
  reasoning/thinking pass?
- ``reasoning_default_on(model_id)`` — is reasoning ON by default for
  this model when ``thinking_mode == "auto"``?
- ``estimate_cost_usd(model_id, **usage)`` — USD estimate for billing.
"""
from __future__ import annotations

from typing import Any


def _catalog():
    """Lazy import so missing control plane doesn't break the kernel."""
    try:
        from app.catalog import (  # type: ignore
            by_id as _by_id,
            supports_reasoning as _supports_reasoning,
            reasoning_default_on as _reasoning_default_on,
            estimate_cost_usd as _estimate_cost_usd,
        )
        return {
            "by_id": _by_id,
            "supports_reasoning": _supports_reasoning,
            "reasoning_default_on": _reasoning_default_on,
            "estimate_cost_usd": _estimate_cost_usd,
        }
    except Exception:
        return None


def supports_reasoning(model_id: str) -> bool:
    """True if the catalog says this model supports a separate thinking pass."""
    cat = _catalog()
    if not cat:
        return False
    try:
        return bool(cat["supports_reasoning"](model_id))
    except Exception:
        return False


def reasoning_default_on(model_id: str) -> bool:
    """True if the catalog says this model defaults to reasoning ON."""
    cat = _catalog()
    if not cat:
        return False
    try:
        return bool(cat["reasoning_default_on"](model_id))
    except Exception:
        return False


def estimate_cost_usd(model_id: str, **usage: Any) -> float:
    """USD estimate for a single model call. Pass any of:

    input_tokens, output_tokens, cache_read_tokens, images,
    seconds, chars, hours, requests.
    """
    cat = _catalog()
    if not cat:
        return 0.0
    try:
        return float(cat["estimate_cost_usd"](model_id, **usage))
    except Exception:
        return 0.0