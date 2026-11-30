"""Contract tests for the ``cognition`` system-settings block (Phase 1).

Tier model names live under ``cognition`` in system settings, with
``DEEPTUTOR_COGNITION_FAST_MODEL`` / ``DEEPTUTOR_COGNITION_DEEP_MODEL``
process overrides. Defaults are blank strings — blank means "use the
primary model".
"""

from __future__ import annotations

from pathlib import Path

from deeptutor.services.config.runtime_settings import RuntimeSettingsService


def test_cognition_tier_defaults_are_blank(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.load_system(include_process_overrides=False)

    assert system["cognition"] == {
        "fast_model": "",
        "deep_model": "",
        "router_level": "rules",
        "verify": "off",
        "escalate": "off",
        "ledger": "off",
        "budget_turn_cost_usd": 0.0,
        "cache": "off",
    }


def test_cognition_router_level_normalizes(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.save_system({"cognition": {"router_level": "FULL"}})

    assert system["cognition"]["router_level"] == "full"
    assert (
        service.save_system({"cognition": {"router_level": "nonsense"}})["cognition"][
            "router_level"
        ]
        == "rules"
    )


def test_cognition_verify_normalizes(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.save_system({"cognition": {"verify": "DEEP"}})

    assert system["cognition"]["verify"] == "deep"
    assert (
        service.save_system({"cognition": {"verify": "always"}})["cognition"]["verify"]
        == "off"
    )


def test_cognition_escalate_normalizes(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.save_system({"cognition": {"escalate": "DEEP"}})

    assert system["cognition"]["escalate"] == "deep"
    assert (
        service.save_system({"cognition": {"escalate": "sometimes"}})["cognition"]["escalate"]
        == "off"
    )


def test_cognition_ledger_normalizes(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.save_system({"cognition": {"ledger": "ON"}})

    assert system["cognition"]["ledger"] == "on"
    assert (
        service.save_system({"cognition": {"ledger": "maybe"}})["cognition"]["ledger"]
        == "off"
    )


def test_cognition_budget_normalizes(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.save_system({"cognition": {"budget_turn_cost_usd": "0.25"}})

    assert system["cognition"]["budget_turn_cost_usd"] == 0.25
    assert service.save_system({"cognition": {"budget_turn_cost_usd": "lots"}})["cognition"][
        "budget_turn_cost_usd"
    ] == 0.0
    assert service.save_system({"cognition": {"budget_turn_cost_usd": -1}})["cognition"][
        "budget_turn_cost_usd"
    ] == 0.0


def test_cognition_cache_normalizes(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.save_system({"cognition": {"cache": "ON"}})

    assert system["cognition"]["cache"] == "on"
    assert service.save_system({"cognition": {"cache": "maybe"}})["cognition"]["cache"] == "off"


def test_cognition_tier_models_roundtrip_and_coerce(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.save_system({"cognition": {"fast_model": "mini-1", "deep_model": 123}})

    expected = {
        "fast_model": "mini-1",
        "deep_model": "123",
        "router_level": "rules",
        "verify": "off",
        "escalate": "off",
        "ledger": "off",
        "budget_turn_cost_usd": 0.0,
        "cache": "off",
    }
    assert system["cognition"] == expected
    assert service.load_system(include_process_overrides=False)["cognition"] == expected


def test_cognition_tier_models_env_override(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DEEPTUTOR_COGNITION_FAST_MODEL", raising=False)
    monkeypatch.delenv("DEEPTUTOR_COGNITION_DEEP_MODEL", raising=False)
    monkeypatch.delenv("DEEPTUTOR_COGNITION_ROUTER_LEVEL", raising=False)
    monkeypatch.delenv("DEEPTUTOR_COGNITION_VERIFY", raising=False)
    monkeypatch.delenv("DEEPTUTOR_COGNITION_ESCALATE", raising=False)
    monkeypatch.delenv("DEEPTUTOR_COGNITION_LEDGER", raising=False)
    monkeypatch.delenv("DEEPTUTOR_COGNITION_BUDGET_TURN_COST_USD", raising=False)
    monkeypatch.delenv("DEEPTUTOR_COGNITION_CACHE", raising=False)
    service = RuntimeSettingsService(tmp_path / "settings")
    service.save_system({"cognition": {"fast_model": "saved-fast"}})

    monkeypatch.setenv("DEEPTUTOR_COGNITION_DEEP_MODEL", "deep-from-env")
    monkeypatch.setenv("DEEPTUTOR_COGNITION_ROUTER_LEVEL", "full")
    monkeypatch.setenv("DEEPTUTOR_COGNITION_VERIFY", "deep")
    monkeypatch.setenv("DEEPTUTOR_COGNITION_ESCALATE", "deep")
    monkeypatch.setenv("DEEPTUTOR_COGNITION_LEDGER", "on")
    monkeypatch.setenv("DEEPTUTOR_COGNITION_BUDGET_TURN_COST_USD", "0.4")
    monkeypatch.setenv("DEEPTUTOR_COGNITION_CACHE", "on")
    system = service.load_system()

    assert system["cognition"]["deep_model"] == "deep-from-env"
    assert system["cognition"]["fast_model"] == "saved-fast"
    assert system["cognition"]["router_level"] == "full"
    assert system["cognition"]["verify"] == "deep"
    assert system["cognition"]["escalate"] == "deep"
    assert system["cognition"]["ledger"] == "on"
    assert system["cognition"]["budget_turn_cost_usd"] == 0.4
    assert system["cognition"]["cache"] == "on"


def test_cognition_block_survives_non_dict_garbage(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.save_system({"cognition": "not-a-dict"})

    assert system["cognition"] == {
        "fast_model": "",
        "deep_model": "",
        "router_level": "rules",
        "verify": "off",
        "escalate": "off",
        "ledger": "off",
        "budget_turn_cost_usd": 0.0,
        "cache": "off",
    }
