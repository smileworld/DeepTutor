"""Ledger → L2 priors distillation (Phase 4 learning loop).

The ledger is hash-only, so priors are capability-level aggregates. The
write path must replace the previous section atomically and never touch
anything else in the L2 chat doc; the read path feeds the triage prompt's
reference-only hint. Everything degrades to "no priors" on failure.
"""

from __future__ import annotations

import pytest

import deeptutor.services.cognition.priors as priors_module
from deeptutor.services.cognition.priors import (
    PRIORS_SECTION,
    distill,
    distill_and_write,
    format_summary,
    read_priors,
    write_priors,
)
from deeptutor.services.memory.document import Document, parse


def _record(
    requested: str = "chat",
    capability: str = "chat",
    confidence: float | None = None,
    auto: bool = False,
    kind: str = "route",
) -> dict:
    return {
        "kind": kind,
        "requested_capability": requested,
        "capability": capability,
        "strategy": "triage" if auto else "quiz_rule",
        "confidence": confidence,
        "auto_routed": auto,
    }


class FakeStore:
    """In-memory stand-in for MemoryStore's read/overwrite pair."""

    def __init__(self) -> None:
        self.saved: str | None = None

    def read_doc(self, layer, key):  # noqa: ANN001
        return parse(self.saved) if self.saved else Document(title="Chat memory")

    async def overwrite_doc(self, layer, key, md):  # noqa: ANN001
        self.saved = md


# ── distill ───────────────────────────────────────────────────────────────


def test_distill_aggregates_pairs_reroutes_and_confidence() -> None:
    records = [
        _record("quiz", "deep_question", confidence=0.9, auto=True),
        _record("quiz", "deep_question", confidence=0.8, auto=True),
        _record("chat", "chat"),
        _record("chat", "chat", confidence=0.4),
    ]

    summary = distill(records)

    assert summary["route_turns"] == 4
    assert summary["rerouted"] == 2
    assert summary["stayed"] == 2
    assert summary["pairs"][0] == {
        "requested": "chat",
        "capability": "chat",
        "count": 2,
        "mean_confidence": 0.4,
        "min_confidence": 0.4,
    }
    assert summary["pairs"][1]["requested"] == "quiz"
    assert summary["pairs"][1]["mean_confidence"] == 0.85
    assert summary["pairs"][1]["min_confidence"] == 0.8


def test_distill_ignores_non_route_records_and_empty_input() -> None:
    assert distill([]) == {
        "route_turns": 0,
        "rerouted": 0,
        "stayed": 0,
        "mean_confidence": None,
        "pairs": [],
    }
    mixed = [_record(), _record(kind="verify"), _record(kind="escalate")]
    assert distill(mixed)["route_turns"] == 1


# ── format_summary ────────────────────────────────────────────────────────


def test_format_summary_renders_window_counts_and_pairs() -> None:
    summary = distill(
        [
            _record("quiz", "deep_question", confidence=0.9, auto=True),
            _record("chat", "chat"),
        ]
    )
    window = (1767225600.0, 1767830400.0)  # 2026-01-01 .. 2026-01-08 UTC

    text = format_summary(summary, window=window)

    assert text.startswith("Routing decisions 2026-01-01..2026-01-08: 2 turns (1 rerouted, 1 stayed).")
    assert "- chat (kept): 1 turns" in text
    assert "- quiz -> deep_question: 1 turns (confidence mean 0.9, min 0.9)" in text


def test_format_summary_caps_pairs() -> None:
    records = [
        _record(f"cap{i}", f"deep_{i}") for i in range(20)
    ]

    text = format_summary(distill(records))

    assert text.count("\n- ") == 12


# ── write / read ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_write_priors_replaces_the_previous_section() -> None:
    store = FakeStore()

    assert await write_priors(["one", "two"], store=store) is True
    doc = parse(store.saved)
    entries = doc.section_entries(PRIORS_SECTION)
    assert [entry.text for entry in entries] == ["one", "two"]
    assert all("cognition:" in ref for entry in entries for ref in entry.refs)

    assert await write_priors(["replaced"], store=store) is True
    doc = parse(store.saved)
    assert [entry.text for entry in doc.section_entries(PRIORS_SECTION)] == ["replaced"]


@pytest.mark.asyncio
async def test_write_priors_swallows_store_errors() -> None:
    class BrokenStore(FakeStore):
        async def overwrite_doc(self, layer, key, md):  # noqa: ANN001
            raise RuntimeError("disk full")

    assert await write_priors(["x"], store=BrokenStore()) is False


@pytest.mark.asyncio
async def test_read_priors_joins_written_entries() -> None:
    store = FakeStore()
    await write_priors(["line one", "line two"], store=store)

    assert read_priors(store=store) == "line one\nline two"


@pytest.mark.asyncio
async def test_read_priors_caps_length() -> None:
    store = FakeStore()
    await write_priors([f"line {i} padding padding padding" for i in range(120)], store=store)

    assert len(read_priors(store=store)) == 1200


def test_read_priors_missing_section_or_doc_is_empty() -> None:
    from deeptutor.services.memory.document import Entry, serialize

    store = FakeStore()
    doc = Document(title="Chat memory")
    doc.section_entries("Preferences").append(
        Entry(id="m_AAAAAAAAAAAAAAAAAAAAAAAAAA", section="Preferences", text="unrelated")
    )
    store.saved = serialize(doc)
    assert read_priors(store=store) == ""
    assert read_priors(store=FakeStore()) == ""


# ── glue ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_distill_and_write_round_trip(monkeypatch) -> None:
    monkeypatch.setattr(
        priors_module,
        "decision_records",
        lambda start, end, kind=None, path=None: [
            _record("quiz", "deep_question", confidence=0.95, auto=True),
            _record("chat", "chat"),
        ],
    )
    store = FakeStore()

    result = await distill_and_write(0.0, 1000.0, store=store)

    assert result is not None
    assert result["written"] is True
    assert result["summary"]["route_turns"] == 2
    assert "Prior" not in result["text"]  # the wrapper wording lives in the router
    assert "2026-01-01" not in result["text"]  # window start 0.0 renders as 1970
    doc = parse(store.saved)
    assert read_priors(store=store) == result["text"]


@pytest.mark.asyncio
async def test_distill_and_write_empty_window_writes_nothing(monkeypatch) -> None:
    monkeypatch.setattr(
        priors_module,
        "decision_records",
        lambda start, end, kind=None, path=None: [],
    )
    store = FakeStore()

    assert await distill_and_write(0.0, 1000.0, store=store) is None
    assert store.saved is None


# ── triage prompt injection ───────────────────────────────────────────────


def _install_stream(monkeypatch, reply: str, captured: dict) -> None:
    from types import SimpleNamespace

    import deeptutor.services.config.runtime_settings as runtime_settings
    import deeptutor.services.llm as llm_pkg
    import deeptutor.services.llm.config as llm_config_module

    async def fake_stream(**kwargs):
        captured.update(kwargs)
        yield reply

    monkeypatch.setattr(llm_pkg, "stream", fake_stream)
    monkeypatch.setattr(
        llm_config_module,
        "get_llm_config",
        lambda: SimpleNamespace(
            model="primary-1", api_key="sk-test", base_url="https://fake.example"
        ),
    )
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": {"fast_model": "fast-1"}},
    )


_REPLY = (
    '{"capability": "deep_question", "difficulty": "high", '
    '"grounding": "none", "confidence": 0.9, "reason": "quiz request"}'
)


@pytest.mark.asyncio
async def test_triage_prompt_gains_priors_hint(monkeypatch) -> None:
    from deeptutor.services.cognition import router as router_module
    from deeptutor.services.cognition.router import CognitiveRouter

    captured: dict = {}
    _install_stream(monkeypatch, _REPLY, captured)
    monkeypatch.setattr(
        router_module, "read_priors", lambda: "- quiz -> deep_question: 12 turns"
    )

    decision = await CognitiveRouter().triage("Generate a quiz about cells")

    assert decision is not None
    assert "Prior routing outcomes on this account (reference only):" in captured["system_prompt"]
    assert "- quiz -> deep_question: 12 turns" in captured["system_prompt"]


@pytest.mark.asyncio
async def test_triage_prompt_is_untouched_without_priors(monkeypatch) -> None:
    from deeptutor.services.cognition import router as router_module
    from deeptutor.services.cognition.prompts import TRIAGE_PROMPTS
    from deeptutor.services.cognition.router import CognitiveRouter

    captured: dict = {}
    _install_stream(monkeypatch, _REPLY, captured)
    monkeypatch.setattr(router_module, "read_priors", lambda: "")

    decision = await CognitiveRouter().triage("Hello there")

    assert decision is not None
    assert captured["system_prompt"] == TRIAGE_PROMPTS["en"]
