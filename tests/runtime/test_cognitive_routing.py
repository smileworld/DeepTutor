"""Contract tests for generalized cognitive routing (Phase 2).

``route_cognitive_turn`` layers the existing explicit-request rules with an
optional fast-tier triage (``cognition.router_level == "full"``). The
legacy guards must hold in both layers: explicit capability selection is
never re-routed, workspace turns are never re-routed, and every failure
mode keeps chat.
"""

from __future__ import annotations

import pytest

import deeptutor.services.config.runtime_settings as runtime_settings
from deeptutor.runtime.capability_routing import (
    CapabilityRoute,
    route_cognitive_turn,
    route_explicit_quiz_request,
)


def _settings(monkeypatch, cognition: dict | None) -> None:
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": cognition} if cognition is not None else {},
    )


def _triage(monkeypatch, decision: dict | None | Exception) -> None:
    async def fake_triage(self, message: str, *, language: str = ""):
        if isinstance(decision, Exception):
            raise decision
        return decision

    monkeypatch.setattr(
        "deeptutor.services.cognition.router.CognitiveRouter.triage", fake_triage
    )


_FULL = {"router_level": "full"}
_RULES = {"router_level": "rules"}


@pytest.mark.asyncio
async def test_disabled_routing_never_routes(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(monkeypatch, AssertionError("triage must not run"))

    assert (
        await route_cognitive_turn("generate quiz questions", "chat", enabled=False) is None
    )


@pytest.mark.asyncio
async def test_explicit_capability_selection_is_never_re_routed(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(monkeypatch, AssertionError("triage must not run"))

    assert (
        await route_cognitive_turn("derive everything", "deep_solve", enabled=True) is None
    )


@pytest.mark.asyncio
async def test_workspace_turns_are_never_re_routed(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(monkeypatch, AssertionError("triage must not run"))

    assert (
        await route_cognitive_turn(
            "generate quiz questions", "chat", enabled=True, workspace_mode="mastery_path"
        )
        is None
    )


@pytest.mark.asyncio
async def test_rules_mode_routes_quiz_without_any_llm_call(monkeypatch) -> None:
    _settings(monkeypatch, _RULES)
    _triage(monkeypatch, AssertionError("triage must not run"))

    route = await route_cognitive_turn("Please generate 3 quiz questions", "chat", enabled=True)

    assert route is not None
    assert route.capability == "deep_question"
    assert route.strategy == "rule"
    assert route.tier == ""
    assert route.auto_routed is True


@pytest.mark.asyncio
async def test_rules_mode_keeps_chat_for_non_rule_messages(monkeypatch) -> None:
    _settings(monkeypatch, _RULES)
    _triage(monkeypatch, AssertionError("triage must not run"))

    assert await route_cognitive_turn("Solve x^2=4 step by step", "chat", enabled=True) is None
    assert await route_cognitive_turn("hello", "chat", enabled=True) is None


@pytest.mark.asyncio
async def test_full_mode_rule_layer_wins_over_triage(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(monkeypatch, {"capability": "deep_solve", "confidence": 0.99})

    route = await route_cognitive_turn("generate quiz questions", "chat", enabled=True)

    assert route is not None
    assert route.capability == "deep_question"
    assert route.strategy == "rule"


@pytest.mark.asyncio
async def test_full_mode_triage_routes_deep(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(
        monkeypatch,
        {"capability": "deep_solve", "confidence": 0.9, "reason": "multi-step proof"},
    )

    route = await route_cognitive_turn("Prove that sqrt(2) is irrational", "chat", enabled=True)

    assert route is not None
    assert route.capability == "deep_solve"
    assert route.strategy == "triage"
    assert route.tier == "deep"
    assert route.confidence == 0.9
    assert route.reason == "multi-step proof"
    assert route.auto_routed is True


@pytest.mark.asyncio
async def test_full_mode_low_confidence_stays_chat(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(monkeypatch, {"capability": "deep_solve", "confidence": 0.6})

    assert await route_cognitive_turn("Solve this", "chat", enabled=True) is None


@pytest.mark.asyncio
async def test_full_mode_chat_decision_is_kept(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(monkeypatch, {"capability": "chat", "confidence": 0.95})

    assert await route_cognitive_turn("what is a derivative", "chat", enabled=True) is None


@pytest.mark.asyncio
async def test_full_mode_unknown_capability_is_ignored(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(monkeypatch, {"capability": "deep_thing", "confidence": 0.95})

    assert await route_cognitive_turn("do the thing", "chat", enabled=True) is None


@pytest.mark.asyncio
async def test_full_mode_triage_failure_keeps_chat(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(monkeypatch, RuntimeError("provider down"))

    assert await route_cognitive_turn("derive it", "chat", enabled=True) is None


@pytest.mark.asyncio
async def test_full_mode_unparseable_decision_keeps_chat(monkeypatch) -> None:
    _settings(monkeypatch, _FULL)
    _triage(monkeypatch, None)

    assert await route_cognitive_turn("derive it", "chat", enabled=True) is None


@pytest.mark.asyncio
async def test_missing_cognition_block_means_rules(monkeypatch) -> None:
    _settings(monkeypatch, None)
    _triage(monkeypatch, AssertionError("triage must not run"))

    # Quiz phrase routes (rule layer); anything else stays chat.
    route = await route_cognitive_turn("给我出一套测验题", "chat", enabled=True)
    assert route is not None and route.capability == "deep_question"
    assert await route_cognitive_turn("Solve x^2=4", "chat", enabled=True) is None


def test_route_metadata_gains_tier_additively() -> None:
    route = CapabilityRoute(
        requested_capability="chat",
        capability="deep_solve",
        confidence=0.9,
        strategy="triage",
        reason="proof",
        tier="deep",
    )

    metadata = route.as_metadata()
    assert metadata["tier"] == "deep"
    # Legacy keys unchanged.
    legacy = CapabilityRoute(
        requested_capability="chat",
        capability="deep_question",
        confidence=0.96,
        strategy="rule",
        reason="quiz",
    )
    assert legacy.tier == ""
    assert legacy.as_metadata()["tier"] == ""


# ---------------------------------------------------------------------------
# Golden set — rules layer (deterministic, zero LLM calls). The full-mode
# golden set needs a live fast-tier model and lives in the manual eval
# harness, not CI.
# ---------------------------------------------------------------------------

_GOLDEN_RULES: list[tuple[str, str | None]] = [
    ("Please generate 3 quiz questions", "deep_question"),
    ("generate quiz questions about photosynthesis", "deep_question"),
    ("create me a quiz question set for chapter 4", "deep_question"),
    ("write quiz questions on integration by parts", "deep_question"),
    ("give me a quiz question set about the French Revolution", "deep_question"),
    ("帮我出一套微积分测验题", "deep_question"),
    ("生成一套考试题", "deep_question"),
    ("Quiz me on this chapter", None),
    ("Start a quiz", None),
    ("考考我", None),
    ("What is formative assessment?", None),
    ("Explain the Fourier transform intuitively", None),
    ("Solve x^2=4 step by step", None),
    ("hello", None),
    ("Practice more", None),
    ("Research transformer architectures and cite sources", None),
    ("Prove that sqrt(2) is irrational", None),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "expected"), _GOLDEN_RULES)
async def test_golden_rules_layer(message: str, expected: str | None, monkeypatch) -> None:
    _settings(monkeypatch, _RULES)
    _triage(monkeypatch, AssertionError("triage must not run"))

    route = await route_cognitive_turn(message, "chat", enabled=True)

    if expected is None:
        assert route is None, f"expected chat for {message!r}, got {route}"
    else:
        assert route is not None
        assert route.capability == expected
        # The rule layer is upstream-compatible: identical to the legacy entry.
        legacy = route_explicit_quiz_request(message, "chat", enabled=True)
        assert legacy is not None
        assert legacy.capability == route.capability
        assert legacy.strategy == route.strategy
