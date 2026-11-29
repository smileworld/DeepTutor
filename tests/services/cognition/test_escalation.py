"""Contract tests for mid-turn escalation policy (Phase 3).

``escalation_model`` decides whether the budget-exhausted salvage call is
handed to the deep tier. Every doubt — off, error-caused salvage, same
model, unconfigured tier, settings outage — resolves to ``None``: finish
on the configured model exactly as before.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import deeptutor.services.config.runtime_settings as runtime_settings
from deeptutor.services.cognition.escalation import escalation_model


def _settings(monkeypatch, cognition: dict | None) -> None:
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": cognition} if cognition is not None else {},
    )


def _config(model: str = "gpt-4o-mini") -> SimpleNamespace:
    return SimpleNamespace(model=model)


def test_off_by_default(monkeypatch) -> None:
    _settings(monkeypatch, {"deep_model": "deep-1"})

    assert escalation_model(SimpleNamespace(), "gpt-4o-mini", reason="budget") is None
    _settings(monkeypatch, None)
    assert escalation_model(SimpleNamespace(), "gpt-4o-mini", reason="budget") is None


def test_budget_salvage_escalates_to_a_different_deep_model(monkeypatch) -> None:
    _settings(monkeypatch, {"escalate": "deep", "deep_model": "deep-1"})

    model = escalation_model(
        SimpleNamespace(), "gpt-4o-mini", reason="budget", llm_config=_config()
    )

    assert model == "deep-1"


def test_escalation_setting_is_case_insensitive(monkeypatch) -> None:
    _settings(monkeypatch, {"escalate": "Deep", "deep_model": "deep-1"})

    assert (
        escalation_model(
            SimpleNamespace(), "gpt-4o-mini", reason="budget", llm_config=_config()
        )
        == "deep-1"
    )


def test_error_salvage_is_never_escalated(monkeypatch) -> None:
    _settings(monkeypatch, {"escalate": "deep", "deep_model": "deep-1"})

    assert (
        escalation_model(
            SimpleNamespace(), "gpt-4o-mini", reason="error", llm_config=_config()
        )
        is None
    )


def test_same_model_needs_no_escalation(monkeypatch) -> None:
    _settings(monkeypatch, {"escalate": "deep", "deep_model": "gpt-4o-mini"})

    assert (
        escalation_model(
            SimpleNamespace(), "gpt-4o-mini", reason="budget", llm_config=_config()
        )
        is None
    )


def test_unset_deep_tier_falls_back_to_primary_and_declines(monkeypatch) -> None:
    # No deep_model configured: the tier resolves to the primary model, which
    # is already in use, so there is nothing to escalate to.
    _settings(monkeypatch, {"escalate": "deep"})

    assert (
        escalation_model(
            SimpleNamespace(), "gpt-4o-mini", reason="budget", llm_config=_config()
        )
        is None
    )


def test_settings_outage_declines(monkeypatch) -> None:
    def boom():
        raise RuntimeError("settings unavailable")

    monkeypatch.setattr(runtime_settings, "load_system_settings", boom)

    assert escalation_model(SimpleNamespace(), "gpt-4o-mini", reason="budget") is None


def test_unresolvable_llm_config_declines(monkeypatch) -> None:
    _settings(monkeypatch, {"escalate": "deep", "deep_model": "deep-1"})

    def boom():
        raise RuntimeError("no model configured")

    # tiers.py binds get_llm_config at import time, so patch its own reference.
    monkeypatch.setattr("deeptutor.services.llm.tiers.get_llm_config", boom)

    assert escalation_model(SimpleNamespace(), "gpt-4o-mini", reason="budget") is None


@pytest.mark.parametrize("garbage", ["always", "", "deep-ish", None])
def test_unknown_escalate_values_decline(monkeypatch, garbage) -> None:
    _settings(monkeypatch, {"escalate": garbage, "deep_model": "deep-1"})

    assert (
        escalation_model(
            SimpleNamespace(), "gpt-4o-mini", reason="budget", llm_config=_config()
        )
        is None
    )
