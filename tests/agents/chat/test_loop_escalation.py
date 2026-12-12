"""The budget-exhausted salvage call escalates to the deep tier (Phase 3).

Integration through the real agent loop: a tool round, then the round
budget runs out, then the tool-free salvage call. With
``cognition.escalate == "deep"`` that one call must run on the deep-tier
model, be visible as a ``cognition_escalation`` trace event, and still
produce the answer. With defaults, the salvage stays on the configured
model and no escalation event exists.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import deeptutor.services.config.runtime_settings as runtime_settings
from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
from deeptutor.agents.loop import agent_loop as agent_loop_mod
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEvent
from deeptutor.runtime.stream_bus import StreamBus
from tests.agents.chat.test_agent_loop import (
    _Registry,
    _answer_text,
    _async_llm_stream,
    _collect_bus_events,
    _llm_chunk,
)

_DEEP_ANSWER = "Deep salvage answer."


class _ToolThenSalvageClient:
    """Round 1 asks for a tool; the budget-exhausted salvage round answers."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        parent = self

        class _Completions:
            async def create(self, **kwargs):
                parent.calls.append(kwargs)
                if len(parent.calls) == 1:
                    return _async_llm_stream(
                        [
                            _llm_chunk(
                                tool_calls=[
                                    {
                                        "id": "call-1",
                                        "name": "web_search",
                                        "arguments": json.dumps({"query": "q"}),
                                    }
                                ]
                            )
                        ]
                    )
                return _async_llm_stream([_llm_chunk(content=_DEEP_ANSWER)])

        self.chat = SimpleNamespace(completions=_Completions())


async def _run(monkeypatch: pytest.MonkeyPatch, cognition: dict) -> tuple[list[dict], list[StreamEvent]]:
    client = _ToolThenSalvageClient()
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()
    pipeline._max_rounds = 1
    monkeypatch.setattr(agent_loop_mod, "MAX_SETTLEMENT_ROUNDS", 0)
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["web_search"])
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)
    monkeypatch.setattr(
        runtime_settings, "load_system_settings", lambda: {"cognition": cognition}
    )

    bus = StreamBus()
    events, consumer = await _collect_bus_events(bus)
    await pipeline.run(
        UnifiedContext(session_id="s1", user_message="Look up", enabled_tools=["web_search"]),
        bus,
    )
    await bus.close()
    await consumer
    return client.calls, events


def _escalation_events(events: list[StreamEvent]) -> list[StreamEvent]:
    return [
        event
        for event in events
        if (event.metadata or {}).get("trace_kind") == "cognition_escalation"
    ]


@pytest.mark.asyncio
async def test_budget_salvage_escalates_to_the_deep_tier(monkeypatch) -> None:
    calls, events = await _run(monkeypatch, {"escalate": "deep", "deep_model": "deep-1"})

    assert len(calls) == 2
    # The exploring round ran on the configured model; only the salvage moved.
    assert calls[0]["model"] == "gpt-4o-mini"
    assert calls[1]["model"] == "deep-1"
    # v1.7.6 keeps the tools mounted on the forced-finish round to reuse the
    # prompt-cache prefix; tool calls are not dispatched (annotate_failure=False).
    assert calls[1].get("tools") == calls[0].get("tools")
    # The escalation is visible in the trace, and the deep answer is the answer.
    escalations = _escalation_events(events)
    assert len(escalations) == 1
    assert escalations[0].metadata["model"] == "deep-1"
    assert _answer_text(events) == _DEEP_ANSWER


@pytest.mark.asyncio
async def test_budget_salvage_stays_on_the_configured_model_by_default(monkeypatch) -> None:
    calls, events = await _run(monkeypatch, {"deep_model": "deep-1"})

    assert len(calls) == 2
    assert calls[1]["model"] == "gpt-4o-mini"
    assert _escalation_events(events) == []
    assert _answer_text(events) == _DEEP_ANSWER
