"""Contract tests for the turn-level cognitive budget (Phase 5).

Verification and escalation are optional deep spending; when the turn's
accumulated cost reaches ``cognition.budget_turn_cost_usd`` they are
declined with a visible "budget" reason, without calling the model. Every
doubt — unset budget, unreadable settings, no tracker — resolves to
"run", the pre-cognition behaviour.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import deeptutor.services.config.runtime_settings as runtime_settings
import deeptutor.services.llm as llm_pkg
import deeptutor.services.llm.config as llm_config_module
from deeptutor.runtime.agentic.usage import UsageTracker
from deeptutor.services.cognition.budget import (
    BUDGET_REASON,
    optional_deep_call_allowed,
    spent_usd,
    turn_budget_usd,
)
from deeptutor.services.cognition.escalation import escalation_model
from deeptutor.services.cognition.verifier import verify_turn_answer


def _settings(monkeypatch, cognition: dict | None) -> None:
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": cognition} if cognition is not None else {},
    )


class _Spent:
    def __init__(self, usd: float) -> None:
        self.usd = usd

    def summary(self) -> dict:
        return {"total_cost_usd": self.usd}


def _expensive_turn() -> UsageTracker:
    # gpt-4 is priced at 0.03 USD per 1k input tokens: 1000 prompt tokens = 0.03.
    usage = UsageTracker(model="gpt-4")
    usage.add_from_response(SimpleNamespace(prompt_tokens=1000, completion_tokens=0, total_tokens=1000))
    return usage


def _deep_context() -> SimpleNamespace:
    return SimpleNamespace(
        user_message="Prove it",
        active_capability="deep_solve",
        metadata={"turn_id": "t1"},
        session_id="s1",
        language="en",
    )


def test_budget_defaults_to_unlimited(monkeypatch) -> None:
    _settings(monkeypatch, None)

    assert turn_budget_usd() == 0.0
    assert optional_deep_call_allowed(_Spent(1_000.0)) == (True, 1000.0)
    assert optional_deep_call_allowed(None) == (True, 0.0)


def test_budget_reads_values_and_rejects_garbage(monkeypatch) -> None:
    _settings(monkeypatch, {"budget_turn_cost_usd": "0.25"})
    assert turn_budget_usd() == 0.25
    _settings(monkeypatch, {"budget_turn_cost_usd": "lots"})
    assert turn_budget_usd() == 0.0
    _settings(monkeypatch, {"budget_turn_cost_usd": -5})
    assert turn_budget_usd() == 0.0


def test_budget_survives_settings_outage(monkeypatch) -> None:
    def boom():
        raise RuntimeError("down")

    monkeypatch.setattr(runtime_settings, "load_system_settings", boom)

    assert turn_budget_usd() == 0.0
    assert optional_deep_call_allowed(_Spent(10.0))[0] is True


def test_optional_call_declined_once_spend_reaches_cap(monkeypatch) -> None:
    _settings(monkeypatch, {"budget_turn_cost_usd": 0.01})

    assert optional_deep_call_allowed(_Spent(0.005)) == (True, 0.005)
    assert optional_deep_call_allowed(_Spent(0.01)) == (False, 0.01)
    assert optional_deep_call_allowed(_Spent(0.5)) == (False, 0.5)


def test_real_tracker_spend_is_measured_in_usd(monkeypatch) -> None:
    _settings(monkeypatch, {"budget_turn_cost_usd": 0.02})

    assert spent_usd(_expensive_turn()) == pytest.approx(0.03)
    assert optional_deep_call_allowed(_expensive_turn())[0] is False


def test_spent_usd_tolerates_broken_trackers() -> None:
    class _Broken:
        def summary(self):
            raise RuntimeError("no summary")

    assert spent_usd(_Broken()) == 0.0
    assert spent_usd(SimpleNamespace(summary=lambda: None)) == 0.0
    assert spent_usd(SimpleNamespace(summary=lambda: {"total_cost_usd": "?"})) == 0.0


@pytest.mark.asyncio
async def test_verification_declined_by_budget_without_calling_the_model(monkeypatch) -> None:
    _settings(monkeypatch, {"verify": "deep", "budget_turn_cost_usd": 0.01})

    async def bomb(**kwargs):
        raise AssertionError("the reviewer must not run past the budget")
        yield  # pragma: no cover

    monkeypatch.setattr(llm_pkg, "stream", bomb)

    verdict = await verify_turn_answer(_deep_context(), "A", usage=_expensive_turn())

    assert verdict == {"status": "skipped", "reason": BUDGET_REASON, "spent_usd": pytest.approx(0.03)}


@pytest.mark.asyncio
async def test_verification_still_runs_under_budget(monkeypatch) -> None:
    _settings(monkeypatch, {"verify": "deep", "budget_turn_cost_usd": 0.5})

    async def fake_stream(**kwargs):
        yield '{"verdict": "pass", "confidence": 0.9, "issues": []}'

    monkeypatch.setattr(llm_pkg, "stream", fake_stream)
    monkeypatch.setattr(
        llm_config_module,
        "get_llm_config",
        lambda: SimpleNamespace(model="gpt-4", api_key="k", base_url=None),
    )

    verdict = await verify_turn_answer(_deep_context(), "A", usage=_expensive_turn())

    assert verdict is not None and verdict["status"] == "passed"


def test_escalation_declined_by_budget(monkeypatch) -> None:
    _settings(monkeypatch, {"escalate": "deep", "deep_model": "deep-1", "budget_turn_cost_usd": 0.01})
    context = SimpleNamespace(active_capability="chat", metadata={}, session_id="s1")
    config = SimpleNamespace(model="gpt-4o-mini")

    over = escalation_model(context, "gpt-4o-mini", reason="budget", llm_config=config, usage=_Spent(0.5))
    under = escalation_model(context, "gpt-4o-mini", reason="budget", llm_config=config, usage=_Spent(0.001))

    assert over is None
    assert under == "deep-1"
