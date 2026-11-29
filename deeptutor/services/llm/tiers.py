"""Cognition model tiers (fast / primary / deep) — System 1 / System 2 rails.

A tier resolves to a concrete model name. Tiers are configured in system
settings under ``cognition`` (``fast_model`` / ``deep_model``) with
``DEEPTUTOR_COGNITION_FAST_MODEL`` / ``DEEPTUTOR_COGNITION_DEEP_MODEL``
process overrides. An unset tier collapses to the primary model, so a
single-model deployment degrades gracefully — the same model with
different effort/temperature/round budgets, never an error.

Resolution order for a tier:
1. the ``cognition.<tier>_model`` system setting (or its env override);
2. the primary model from the LLM config.

Callers may still pass an explicit model name — that always wins; tiers
only fill the blank (see ``deeptutor.tools.reason``).
"""

from __future__ import annotations

from deeptutor.services.llm.config import LLMConfig, get_llm_config

TIERS = ("fast", "primary", "deep")


def resolve_tier_model(tier: str, *, config: LLMConfig | None = None) -> str:
    """Resolve the model for a cognition tier.

    ``primary`` (or an empty tier) resolves to the primary model. When no
    ``config`` is supplied the shared :func:`get_llm_config` is used, so an
    unconfigured deployment raises whatever it raises — callers that accept
    explicit model overrides should catch it the way
    :func:`deeptutor.tools.reason.reason` already does.
    """
    normalized = str(tier or "primary").strip().lower()
    if normalized not in TIERS:
        raise ValueError(f"Unknown cognition tier: {tier!r} (expected one of {TIERS})")
    cfg = config or get_llm_config()
    if normalized == "primary":
        return cfg.model
    tier_model = str(_tier_settings().get(f"{normalized}_model") or "").strip()
    return tier_model or cfg.model


def _tier_settings() -> dict:
    """Read the ``cognition`` system-settings block; failures → empty dict.

    Tier resolution must never break a call that could have run on the
    primary model, so settings errors collapse to the fallback instead of
    propagating.
    """
    from deeptutor.services.config.runtime_settings import load_system_settings

    try:
        settings = load_system_settings().get("cognition")
    except Exception:
        return {}
    return settings if isinstance(settings, dict) else {}


__all__ = ["TIERS", "resolve_tier_model"]
