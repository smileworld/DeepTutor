"""Mid-turn escalation: let the deep tier take the final salvage call.

When the exploring loop exhausts its round budget (``_forced_finish`` with
reason ``"budget"``), System 1 has had its chance; the tool-free salvage
call can be handed to the deep tier so System 2 finishes what was started.
Only that one call switches models — the loop, its tool surface and its
history are untouched, and a failed deep salvage falls back to exactly the
graceful answer the loop already produces. Off by default
(``cognition.escalate: "off"``).

A salvage caused by an error (``reason == "error"``) is never escalated:
the failing step is the problem, not the model's depth, and burning deep
tokens on it would only hide that.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .budget import optional_deep_call_allowed

if TYPE_CHECKING:
    from deeptutor.core.context import UnifiedContext

_DEEP_TIER = "deep"


def escalation_model(
    context: "UnifiedContext",
    current_model: Any,
    *,
    reason: str,
    llm_config: Any = None,
    usage: Any = None,
) -> str | None:
    """Return the deep-tier model for the salvage call, or ``None``.

    ``None`` when escalation is off, the salvage was caused by an error, the
    turn's cost already passed the optional-call budget, the deep tier is
    unconfigured, it equals the model already in use, or the settings/tier
    resolution fails — every one of which means "finish on the configured
    model", exactly as before.
    """
    from deeptutor.services.config.runtime_settings import load_system_settings

    try:
        cognition = load_system_settings().get("cognition")
    except Exception:
        return None
    if not isinstance(cognition, dict):
        return None
    if str(cognition.get("escalate") or "off").strip().lower() != _DEEP_TIER:
        return None
    if reason != "budget":
        return None

    # cognition budget: escalation is optional spending too.
    allowed, _spent = optional_deep_call_allowed(usage)
    if not allowed:
        return None

    from deeptutor.services.llm.tiers import resolve_tier_model

    try:
        deep_model = resolve_tier_model(_DEEP_TIER, config=llm_config)
    except Exception:
        return None
    current = str(current_model or "")
    if not deep_model or deep_model == current:
        return None
    from .ledger import record_escalation

    record_escalation(context, from_model=current, to_model=deep_model, reason=reason)
    return deep_model


__all__ = ["escalation_model"]
