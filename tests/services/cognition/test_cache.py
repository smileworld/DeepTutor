"""Contract tests for the exact-match answer cache (Phase 4).

A hit is replayed at the LLM client boundary: the loop, its events and its
accounting run as if the model had answered, with zero provider calls.
Only tool-free, reasoning-free, single-user-turn requests take part; any
doubt is a miss.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import deeptutor.services.config.runtime_settings as runtime_settings
import deeptutor.services.cognition.cache as cache_mod
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.cognition import cache as cache_pkg
from tests.agents.chat.test_agent_loop import (
    _Registry,
    _answer_text,
    _async_llm_stream,
    _collect_bus_events,
    _llm_chunk,
)


def _settings(monkeypatch, cognition: dict | None) -> None:
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": cognition} if cognition is not None else {},
    )


def _request(**overrides) -> dict:
    base = {
        "model": "gpt-4o-mini",
        "stream": True,
        "messages": [
            {"role": "system", "content": "You are a tutor."},
            {"role": "user", "content": "What is a derivative?"},
        ],
        "tools": None,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# eligibility
# ---------------------------------------------------------------------------


def test_single_user_turn_with_system_is_eligible() -> None:
    assert cache_pkg.eligible(_request()) is True


def test_runtime_context_user_messages_are_still_eligible() -> None:
    # The loop injects runtime context as extra user messages; they are part
    # of the key, so they may ride along.
    injected = _request() | {
        "messages": [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "What is a derivative?"},
            {"role": "user", "content": "<runtime-context/>"},
            {"role": "user", "content": "<kb-seed/>"},
        ]
    }
    assert cache_pkg.eligible(injected) is True


def test_history_tool_messages_and_images_are_not_eligible() -> None:
    history = _request() | {
        "messages": [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "earlier"},
            {"role": "assistant", "content": "earlier answer"},
            {"role": "user", "content": "follow-up"},
        ]
    }
    assert cache_pkg.eligible(history) is False

    tool_turn = _request() | {
        "messages": [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": None, "tool_calls": []},
            {"role": "tool", "content": "result"},
        ]
    }
    assert cache_pkg.eligible(tool_turn) is False

    image = _request() | {
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "q"}, {"type": "image_url", "image_url": {"url": "x"}}]}
        ]
    }
    assert cache_pkg.eligible(image) is False

    text_parts = _request() | {
        "messages": [{"role": "user", "content": [{"type": "text", "text": "q"}, {"type": "text", "text": " more"}]}]
    }
    assert cache_pkg.eligible(text_parts) is True


def test_non_streaming_or_model_less_requests_are_not_eligible() -> None:
    assert cache_pkg.eligible(_request(stream=False)) is False
    assert cache_pkg.eligible(_request(model="")) is False
    assert cache_pkg.eligible({"messages": "nope"}) is False


# ---------------------------------------------------------------------------
# keys, storage, expiry
# ---------------------------------------------------------------------------


def test_key_is_stable_and_sensitive_to_prompt_tools_model() -> None:
    assert cache_pkg.request_key(_request()) == cache_pkg.request_key(_request())

    changed_system = _request() | {"messages": [{"role": "system", "content": "other"}, {"role": "user", "content": "q"}]}
    assert cache_pkg.request_key(changed_system) != cache_pkg.request_key(_request())

    with_tools = _request() | {"tools": [{"type": "function", "function": {"name": "web_search"}}]}
    assert cache_pkg.request_key(with_tools) != cache_pkg.request_key(_request())

    assert cache_pkg.request_key(_request(model="other")) != cache_pkg.request_key(_request())


def test_store_and_lookup_roundtrip_counts_hits(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite3"
    request = _request()

    assert cache_pkg.lookup(request, path=path) is None
    assert cache_pkg.store(request, "  A derivative is a rate of change.  ", path=path) is True
    assert cache_pkg.lookup(request, path=path) == "A derivative is a rate of change."
    assert cache_pkg.lookup(request, path=path) == "A derivative is a rate of change."
    assert cache_pkg.entry_count(path=path) == 1
    with cache_mod.closing(cache_mod.sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT hits FROM answer_cache").fetchone()[0] == 2


def test_blank_answers_are_never_stored(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite3"

    assert cache_pkg.store(_request(), "   ", path=path) is False
    assert cache_pkg.entry_count(path=path) == 0


def test_entries_expire_after_ttl(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite3"
    request = _request()
    cache_pkg.store(request, "old answer", path=path, now=1000.0)

    assert cache_pkg.lookup(request, path=path, now=1000.0 + cache_pkg.TTL_SECONDS - 1) == "old answer"
    assert cache_pkg.lookup(request, path=path, now=1000.0 + cache_pkg.TTL_SECONDS + 1) is None
    # Expired entries are purged on read.
    assert cache_pkg.entry_count(path=path) == 0


def test_store_is_capped_oldest_first(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(cache_pkg, "MAX_ENTRIES", 2)
    path = tmp_path / "cache.sqlite3"
    for index in range(3):
        request = _request() | {"messages": [{"role": "user", "content": f"q{index}"}]}
        cache_pkg.store(request, f"a{index}", path=path, now=1000.0 + index)

    assert cache_pkg.entry_count(path=path) == 2
    first = _request() | {"messages": [{"role": "user", "content": "q0"}]}
    last = _request() | {"messages": [{"role": "user", "content": "q2"}]}
    assert cache_pkg.lookup(first, path=path, now=1005.0) is None
    assert cache_pkg.lookup(last, path=path, now=1005.0) == "a2"


def test_lookup_on_missing_file_is_a_miss(tmp_path: Path) -> None:
    assert cache_pkg.lookup(_request(), path=tmp_path / "absent.sqlite3") is None


# ---------------------------------------------------------------------------
# store-side gate and replay shape
# ---------------------------------------------------------------------------


def _recorder(*chunks) -> cache_pkg._RecordedResponse:
    record = cache_pkg._RecordedResponse()
    for chunk in chunks:
        record.observe(chunk)
    return record


def test_only_clean_final_answers_are_storeable() -> None:
    clean = _recorder(_llm_chunk(content="answer"), _llm_chunk(finish_reason="stop"))
    assert clean.storeable is True
    assert _recorder(_llm_chunk(content="cut short"), _llm_chunk(finish_reason="length")).storeable is False
    assert _recorder(_llm_chunk(content=""), _llm_chunk(finish_reason="stop")).storeable is False
    assert _recorder(
        _llm_chunk(tool_calls=[{"id": "c1", "name": "web_search", "arguments": "{}"}]),
        _llm_chunk(finish_reason="tool_calls"),
    ).storeable is False
    assert _recorder(_llm_chunk(content="x", reasoning_content="thinking..."), _llm_chunk(finish_reason="stop")).storeable is False


@pytest.mark.asyncio
async def test_replay_stream_lookks_like_a_provider_answer() -> None:
    chunks = [chunk async for chunk in cache_pkg.replay("cached text")]

    assert len(chunks) == 2
    assert chunks[0].choices[0].delta.content == "cached text"
    assert chunks[1].choices[0].finish_reason == "stop"
    assert chunks[1].usage.total_tokens == 0


def test_maybe_wrap_client_is_identity_when_off(monkeypatch) -> None:
    _settings(monkeypatch, {"cache": "off"})
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace()))

    assert cache_pkg.maybe_wrap_client(client) is client
    _settings(monkeypatch, {"cache": "on"})
    assert isinstance(cache_pkg.maybe_wrap_client(client).chat.completions, cache_pkg.CachedCompletions)


# ---------------------------------------------------------------------------
# end to end through the real loop
# ---------------------------------------------------------------------------


class _CountingClient:
    def __init__(self) -> None:
        self.calls = 0
        parent = self

        class _Completions:
            async def create(self, **kwargs):
                parent.calls += 1
                return _async_llm_stream(
                    [
                        _llm_chunk(content="A derivative is a rate of change."),
                        _llm_chunk(
                            finish_reason="stop",
                            usage=SimpleNamespace(prompt_tokens=5, completion_tokens=3, total_tokens=8),
                        ),
                    ]
                )

        self.chat = SimpleNamespace(completions=_Completions())


@pytest.mark.asyncio
async def test_second_identical_turn_is_served_without_a_provider_call(monkeypatch, tmp_path: Path) -> None:
    from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline

    client = _CountingClient()
    monkeypatch.setattr("deeptutor.runtime.agentic.chain_client.build_chain_client", lambda *a, **k: client)
    _settings(monkeypatch, {"cache": "on"})
    path = tmp_path / "cache.sqlite3"
    monkeypatch.setattr(cache_pkg, "cache_path", lambda: path)

    async def run_turn() -> tuple[str, list]:
        pipeline = AgenticChatPipeline(language="en")
        pipeline.registry = _Registry()
        monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: [])
        bus = StreamBus()
        events, consumer = await _collect_bus_events(bus)
        await pipeline.run(
            UnifiedContext(session_id="s1", user_message="What is a derivative?", enabled_tools=[]),
            bus,
        )
        await bus.close()
        await consumer
        return _answer_text(events), events

    answer1, _ = await run_turn()
    assert client.calls == 1
    assert answer1 == "A derivative is a rate of change."
    assert cache_pkg.entry_count(path=path) == 1

    answer2, _ = await run_turn()
    assert client.calls == 1, "the second identical turn must not reach the provider"
    assert answer2 == "A derivative is a rate of change."

    # A different question is a different key: it reaches the provider.
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: [])
    bus = StreamBus()
    events, consumer = await _collect_bus_events(bus)
    await pipeline.run(
        UnifiedContext(session_id="s2", user_message="What is an integral?", enabled_tools=[]),
        bus,
    )
    await bus.close()
    await consumer
    assert client.calls == 2
    assert cache_pkg.entry_count(path=path) == 2


@pytest.mark.asyncio
async def test_cache_off_leaves_the_client_untouched(monkeypatch, tmp_path: Path) -> None:
    from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline

    client = _CountingClient()
    monkeypatch.setattr("deeptutor.runtime.agentic.chain_client.build_chain_client", lambda *a, **k: client)
    _settings(monkeypatch, {"cache": "off"})
    path = tmp_path / "cache.sqlite3"
    monkeypatch.setattr(cache_pkg, "cache_path", lambda: path)

    for _ in range(2):
        pipeline = AgenticChatPipeline(language="en")
        pipeline.registry = _Registry()
        monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: [])
        bus = StreamBus()
        events, consumer = await _collect_bus_events(bus)
        await pipeline.run(
            UnifiedContext(session_id="s1", user_message="What is a derivative?", enabled_tools=[]),
            bus,
        )
        await bus.close()
        await consumer

    assert client.calls == 2
    assert not path.exists()
