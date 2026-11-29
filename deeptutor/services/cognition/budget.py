"""Turn-level cognitive budget guardrails (Phase 5).

Deep cognition is optional spending. Verification and escalation are the two
calls a turn can skip without losing its answer, so they are what a budget
bounds first: when the turn's accumulated cost passes
``cognition.budget_turn_cost_usd``, those optional calls are declined with
a visible "budget" reason instead of silently running. The answer itself,
the loop and the tools are never touched.

``0`` (the default) disables the guardrail. Spend is read from the turn's
own :class:`~deeptutor.runtime.agentic.usage.UsageTracker`, so the figure
is exactly what the result envelope will report for the turn.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: Verdict returned when an optional deep call is declined by the budget.
BUDGET_REASON = "budget"


def turn_budget_usd() -> float:
    """The configured per-turn ceiling in USD; ``0.0`` means unlimited."""
    from deeptutor.services.config.runtime_settings import load_system_settings

    try:
        cognition = load_system_settings().get("cognition")
    except Exception:
        return 0.0
    if not isinstance(cognition, dict):
        return 0.0
    raw = cognition.get("budget_turn_cost_usd")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return max(value, 0.0)


def spent_usd(usage: Any) -> float:
    """Cost accumulated by the turn's tracker so far; ``0.0`` without a tracker."""
    if usage is None:
        return 0.0
    try:
        summary = usage.summary()
    except Exception:
        return 0.0
    if not summary:
        return 0.0
    try:
        return max(float(summary.get("total_cost_usd") or 0.0), 0.0)
    except (TypeError, ValueError):
        return 0.0


def optional_deep_call_allowed(usage: Any) -> tuple[bool, float]:
    """Whether an optional deep call (verify / escalate) may run this turn.

    Returns ``(allowed, spent_usd)``. Unlimited when the budget is ``0``,
    when settings are unreadable, or when no tracker is attached — every
    doubt resolves to "run", which is the pre-cognition behaviour.
    """
    budget = turn_budget_usd()
    spent = spent_usd(usage)
    if budget <= 0.0:
        return True, spent
    if spent >= budget:
        logger.debug("cognition budget: %.4f USD spent >= %.4f cap; optional call declined", spent, budget)
        return False, spent
    return True, spent


__all__ = ["BUDGET_REASON", "optional_deep_call_allowed", "spent_usd", "turn_budget_usd"]
