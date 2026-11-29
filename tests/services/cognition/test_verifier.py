"""Contract tests for the adversarial answer verifier (Phase 3).

``verify_answer`` reviews one (question, answer) pair on the deep tier and
must never fail the turn it reviews: unparseable or invalid reviews become
"skipped". ``verify_turn_answer`` gates on ``cognition.verify == "deep"``
and deep turns only, and records its cost on the turn's usage tracker
under the ``cognition`` / ``verify`` attribution row.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import deeptutor.services.config.runtime_settings as runtime_settings
import deeptutor.services.llm as llm_pkg
import deeptutor.services.llm.config as llm_config_module
from deeptutor.runtime.agentic.usage import UsageTracker
from deeptutor.services.cognition.verifier import verify_answer, verify_turn_answer


def _install_stream(monkeypatch, reply: str, deep_model: str = "deep-1") -> dict:
    captured: dict = {}

    async def fake_stream(**kwargs):
        captured.update(kwargs)
        yield reply

    monkeypatch.setattr(llm_pkg, "stream", fake_stream)
    monkeypatch.setattr(
        llm_config_module,
        "get_llm_config",
        lambda: SimpleNamespace(
            model="primary-1", api_key="test-key", base_url="https://fake.example"
        ),
    )
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": {"deep_model": deep_model, "verify": "deep"}},
    )
    return captured


def _context(
    *,
    message: str = "Prove sqrt(2) is irrational",
    capability: str = "",
    route: dict | None = None,
    language: str = "en",
) -> SimpleNamespace:
    return SimpleNamespace(
        user_message=message,
        active_capability=capability,
        metadata={"capability_route": route} if route is not None else {},
        language=language,
    )


_PASS_REPLY = (
    '{"verdict": "pass", "confidence": 0.9, "issues": [], "notes": "derivation checks out"}'
)
_FAIL_REPLY = (
    '{"verdict": "fail", "confidence": 0.85, "issues": ["Step 3 divides by zero", '
    '"drops the positivity constraint"], "notes": "derivation breaks midway"}'
)


@pytest.mark.asyncio
async def test_verify_answer_pass_verdict(monkeypatch) -> None:
    captured = _install_stream(monkeypatch, _PASS_REPLY)

    verdict = await verify_answer("Q", "A1\nA2")

    assert verdict["status"] == "passed"
    assert verdict["confidence"] == 0.9
    assert verdict["issues"] == []
    assert verdict["reviewer_model"] == "deep-1"
    # Deep tier carries the review; the question and answer ride the prompt.
    assert captured["model"] == "deep-1"
    assert "## Question\nQ" in captured["prompt"]
    assert "## Answer to review\nA1\nA2" in captured["prompt"]


@pytest.mark.asyncio
async def test_verify_answer_fail_verdict_collects_issues(monkeypatch) -> None:
    _install_stream(monkeypatch, _FAIL_REPLY)

    verdict = await verify_answer("Q", "A")

    assert verdict["status"] == "failed"
    assert len(verdict["issues"]) == 2
    assert verdict["notes"] == "derivation breaks midway"


@pytest.mark.asyncio
async def test_verify_answer_unparseable_reply_is_skipped(monkeypatch) -> None:
    _install_stream(monkeypatch, "The answer looks great to me!")

    verdict = await verify_answer("Q", "A")

    assert verdict["status"] == "skipped"
    assert verdict["reason"] == "unparseable review"


@pytest.mark.asyncio
async def test_verify_answer_invalid_verdict_is_skipped(monkeypatch) -> None:
    _install_stream(monkeypatch, '{"verdict": "maybe", "confidence": 0.5}')

    verdict = await verify_answer("Q", "A")

    assert verdict["status"] == "skipped"


@pytest.mark.asyncio
async def test_verify_answer_records_usage_under_cognition_verify(monkeypatch) -> None:
    _install_stream(monkeypatch, _PASS_REPLY)
    usage = UsageTracker(model="primary-1")

    await verify_answer("Q", "A fairly long answer body", usage=usage)

    rows = usage.summary()["breakdown"]
    verify_rows = [row for row in rows if row["agent_name"] == "cognition"]
    assert len(verify_rows) == 1
    assert verify_rows[0]["stage"] == "verify"
    assert verify_rows[0]["model"] == "deep-1"
    assert verify_rows[0]["estimated_calls"] == 1


@pytest.mark.asyncio
async def test_turn_gate_off_by_default(monkeypatch) -> None:
    _install_stream(monkeypatch, _PASS_REPLY)
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": {"verify": "off"}},
    )

    assert await verify_turn_answer(_context(capability="deep_solve"), "A") is None


@pytest.mark.asyncio
async def test_turn_gate_skips_non_deep_turns(monkeypatch) -> None:
    _install_stream(monkeypatch, _PASS_REPLY)  # settings say verify: deep

    assert await verify_turn_answer(_context(capability="chat"), "A") is None
    assert await verify_turn_answer(_context(capability="mastery_path"), "A") is None


@pytest.mark.asyncio
async def test_turn_gate_verifies_routed_deep_tier(monkeypatch) -> None:
    _install_stream(monkeypatch, _PASS_REPLY)

    verdict = await verify_turn_answer(
        _context(capability="chat", route={"tier": "deep", "capability": "deep_solve"}),
        "A",
    )

    assert verdict is not None
    assert verdict["status"] == "passed"


@pytest.mark.asyncio
async def test_turn_gate_verifies_deep_solve_capability(monkeypatch) -> None:
    _install_stream(monkeypatch, _PASS_REPLY)

    verdict = await verify_turn_answer(_context(capability="deep_solve"), "A")

    assert verdict is not None
    assert verdict["status"] == "passed"


@pytest.mark.asyncio
async def test_turn_gate_skips_empty_question_or_answer(monkeypatch) -> None:
    _install_stream(monkeypatch, _PASS_REPLY)

    assert await verify_turn_answer(_context(message="   "), "A") is None
    assert await verify_turn_answer(_context(capability="deep_solve"), "  ") is None


@pytest.mark.asyncio
async def test_turn_gate_keeps_answer_on_reviewer_outage(monkeypatch) -> None:
    async def broken(**kwargs):
        raise RuntimeError("provider down")
        yield  # pragma: no cover

    monkeypatch.setattr(llm_pkg, "stream", broken)
    monkeypatch.setattr(
        runtime_settings, "load_system_settings", lambda: {"cognition": {"verify": "deep"}}
    )

    verdict = await verify_turn_answer(_context(capability="deep_solve"), "A")

    assert verdict is not None
    assert verdict["status"] == "skipped"
    assert verdict["reason"] == "reviewer error"


@pytest.mark.asyncio
async def test_turn_gate_survives_settings_outage(monkeypatch) -> None:
    def boom():
        raise RuntimeError("settings unavailable")

    monkeypatch.setattr(runtime_settings, "load_system_settings", boom)

    assert await verify_turn_answer(_context(capability="deep_solve"), "A") is None


@pytest.mark.asyncio
async def test_chinese_context_uses_chinese_prompt(monkeypatch) -> None:
    captured = _install_stream(monkeypatch, _PASS_REPLY)

    await verify_turn_answer(_context(capability="deep_solve", language="zh"), "A")

    assert "对抗式审查员" in captured["system_prompt"]
