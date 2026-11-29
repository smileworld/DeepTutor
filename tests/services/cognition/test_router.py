"""Contract tests for the fast-tier triage classifier (Phase 2).

The router parses one small JSON reply from the fast tier. Anything the
policy cannot trust — malformed JSON, unknown capability, unparseable or
out-of-range confidence — yields ``None`` (stay in chat). Provider errors
propagate so the routing entry can keep chat on any exception.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import deeptutor.services.llm as llm_pkg
import deeptutor.services.llm.config as llm_config_module
import deeptutor.services.config.runtime_settings as runtime_settings
from deeptutor.services.cognition.router import CognitiveRouter, _parse_json_reply


def _install_stream(monkeypatch, reply: str, captured: dict | None = None) -> None:
    async def fake_stream(**kwargs):
        if captured is not None:
            captured.update(kwargs)
        yield reply

    def fake_get_llm_config():
        return SimpleNamespace(
            model="primary-1", api_key="test-key", base_url="https://fake.example"
        )

    monkeypatch.setattr(llm_pkg, "stream", fake_stream)
    monkeypatch.setattr(llm_config_module, "get_llm_config", fake_get_llm_config)
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": {"fast_model": "fast-1"}},
    )


@pytest.mark.asyncio
async def test_triage_parses_a_clean_reply(monkeypatch) -> None:
    captured: dict = {}
    _install_stream(
        monkeypatch,
        '{"capability": "deep_solve", "difficulty": "high", "grounding": "none", '
        '"confidence": 0.9, "reason": "multi-step proof"}',
        captured,
    )

    decision = await CognitiveRouter().triage("Prove sqrt(2) is irrational")

    assert decision == {
        "capability": "deep_solve",
        "difficulty": "high",
        "grounding": "none",
        "confidence": 0.9,
        "reason": "multi-step proof",
    }
    # Fast tier is used for the triage call itself.
    assert captured["model"] == "fast-1"
    assert captured["temperature"] == 0.0
    assert "Message: Prove sqrt(2) is irrational" in captured["prompt"]


@pytest.mark.asyncio
async def test_triage_strips_json_fences(monkeypatch) -> None:
    _install_stream(
        monkeypatch,
        '```json\n{"capability": "chat", "confidence": 0.8, "reason": "casual"}\n```',
    )

    decision = await CognitiveRouter().triage("what is up")

    assert decision is not None
    assert decision["capability"] == "chat"
    assert decision["confidence"] == 0.8


@pytest.mark.asyncio
async def test_triage_repairs_trailing_junk(monkeypatch) -> None:
    _install_stream(
        monkeypatch,
        '{"capability": "deep_research", "confidence": 0.88, "reason": "wants synthesis"}.',
    )

    decision = await CognitiveRouter().triage("research and cite this topic")

    assert decision is not None
    assert decision["capability"] == "deep_research"


@pytest.mark.asyncio
async def test_triage_rejects_garbage(monkeypatch) -> None:
    _install_stream(monkeypatch, "I think this is a great question!")

    assert await CognitiveRouter().triage("hello") is None


@pytest.mark.asyncio
async def test_triage_rejects_unknown_capability(monkeypatch) -> None:
    _install_stream(monkeypatch, '{"capability": "super_mode", "confidence": 0.99}')

    assert await CognitiveRouter().triage("do the thing") is None


@pytest.mark.asyncio
async def test_triage_rejects_bad_confidence(monkeypatch) -> None:
    _install_stream(monkeypatch, '{"capability": "deep_solve", "confidence": "sure"}')
    assert await CognitiveRouter().triage("derive it") is None

    _install_stream(monkeypatch, '{"capability": "deep_solve", "confidence": 1.5}')
    assert await CognitiveRouter().triage("derive it") is None


@pytest.mark.asyncio
async def test_triage_empty_message_never_calls_the_model(monkeypatch) -> None:
    async def bomb(**kwargs):
        raise AssertionError("the model must not be called for an empty message")
        yield  # pragma: no cover - makes this an async generator

    monkeypatch.setattr(llm_pkg, "stream", bomb)

    assert await CognitiveRouter().triage("   ") is None


@pytest.mark.asyncio
async def test_triage_provider_errors_propagate(monkeypatch) -> None:
    async def broken(**kwargs):
        raise RuntimeError("provider down")
        yield  # pragma: no cover

    monkeypatch.setattr(llm_pkg, "stream", broken)

    with pytest.raises(RuntimeError):
        await CognitiveRouter().triage("derive it")


@pytest.mark.asyncio
async def test_triage_uses_the_chinese_prompt_for_cjk_messages(monkeypatch) -> None:
    captured: dict = {}
    _install_stream(
        monkeypatch, '{"capability": "chat", "confidence": 0.9}', captured
    )

    await CognitiveRouter().triage("帮我证明根号2是无理数")

    assert "路由分诊器" in captured["system_prompt"]


def test_parse_json_reply_contract() -> None:
    assert _parse_json_reply("") is None
    assert _parse_json_reply("[]") is None  # not an object
    assert _parse_json_reply("null") is None
    assert _parse_json_reply('{"a": 1}') == {"a": 1}
