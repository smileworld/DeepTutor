"""The reason tool speaks for System 2: it must resolve the deep tier.

The deep tier falls back to the primary model when unconfigured, and an
explicit ``model`` argument always wins (Phase 1 contracts).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import deeptutor.services.config.runtime_settings as runtime_settings
import deeptutor.services.llm as llm_pkg
import deeptutor.services.llm.config as llm_config_module
from deeptutor.tools.reason import reason


def _install(monkeypatch, cognition: dict | None, primary: str = "primary-1") -> dict:
    captured: dict = {}

    async def fake_stream(**kwargs):
        captured.update(kwargs)
        yield "deep answer"

    def fake_get_llm_config():
        return SimpleNamespace(
            model=primary, api_key="test-key", base_url="https://fake.example"
        )

    monkeypatch.setattr(llm_pkg, "stream", fake_stream)
    monkeypatch.setattr(llm_config_module, "get_llm_config", fake_get_llm_config)
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": cognition} if cognition is not None else {},
    )
    return captured


@pytest.mark.asyncio
async def test_reason_resolves_the_deep_tier(monkeypatch) -> None:
    captured = _install(monkeypatch, {"deep_model": "deep-1"})

    result = await reason(query="derive it")

    assert captured["model"] == "deep-1"
    assert result["model"] == "deep-1"
    assert "deep answer" in result["answer"]


@pytest.mark.asyncio
async def test_reason_falls_back_to_primary_model(monkeypatch) -> None:
    captured = _install(monkeypatch, None)

    result = await reason(query="derive it")

    assert captured["model"] == "primary-1"
    assert result["model"] == "primary-1"


@pytest.mark.asyncio
async def test_explicit_model_beats_the_tier(monkeypatch) -> None:
    captured = _install(monkeypatch, {"deep_model": "deep-1"})

    await reason(query="derive it", model="explicit-model")

    assert captured["model"] == "explicit-model"
