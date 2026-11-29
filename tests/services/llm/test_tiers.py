"""Contract tests for cognition tier resolution (Phase 1).

``resolve_tier_model`` maps fast/primary/deep to a concrete model. An unset
tier, blank value, or broken settings store must all collapse to the
primary model — tier resolution may never break a call that could have run
on the primary model.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from deeptutor.services.llm.tiers import TIERS, resolve_tier_model


def _config(model: str = "primary-model") -> SimpleNamespace:
    return SimpleNamespace(model=model)


def _settings(monkeypatch, cognition: dict | None) -> None:
    import deeptutor.services.config.runtime_settings as runtime_settings

    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": cognition} if cognition is not None else {},
    )


def test_primary_tier_returns_primary_model(monkeypatch) -> None:
    _settings(monkeypatch, {"deep_model": "deep-1"})

    assert resolve_tier_model("primary", config=_config()) == "primary-model"


def test_unset_tiers_fall_back_to_primary_model(monkeypatch) -> None:
    _settings(monkeypatch, None)

    assert resolve_tier_model("fast", config=_config()) == "primary-model"
    assert resolve_tier_model("deep", config=_config()) == "primary-model"


def test_configured_tier_model_wins(monkeypatch) -> None:
    _settings(monkeypatch, {"fast_model": "mini-1", "deep_model": "deep-1"})

    assert resolve_tier_model("fast", config=_config()) == "mini-1"
    assert resolve_tier_model("deep", config=_config()) == "deep-1"


def test_blank_tier_model_falls_back(monkeypatch) -> None:
    _settings(monkeypatch, {"deep_model": "   "})

    assert resolve_tier_model("deep", config=_config()) == "primary-model"


def test_settings_failure_never_breaks_the_call(monkeypatch) -> None:
    import deeptutor.services.config.runtime_settings as runtime_settings

    def boom():
        raise RuntimeError("settings unavailable")

    monkeypatch.setattr(runtime_settings, "load_system_settings", boom)

    assert resolve_tier_model("deep", config=_config()) == "primary-model"


def test_non_dict_settings_collapse_to_defaults(monkeypatch) -> None:
    import deeptutor.services.config.runtime_settings as runtime_settings

    monkeypatch.setattr(runtime_settings, "load_system_settings", lambda: {"cognition": "?"})

    assert resolve_tier_model("deep", config=_config()) == "primary-model"


def test_unknown_tier_is_rejected() -> None:
    with pytest.raises(ValueError):
        resolve_tier_model("turbo", config=_config())


def test_empty_tier_defaults_to_primary(monkeypatch) -> None:
    _settings(monkeypatch, None)

    assert resolve_tier_model("", config=_config()) == "primary-model"


def test_tier_names_are_stable() -> None:
    assert TIERS == ("fast", "primary", "deep")
