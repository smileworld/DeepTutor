"""Contract tests for the cognition decision ledger (Phase 4).

The ledger is the learning loop's data foundation — routes, verdicts and
escalations — under the usage ledger's privacy contract: hashes and
numbers only, never message text. Disabled by default; every writer
swallows its own errors.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import deeptutor.services.config.runtime_settings as runtime_settings
import deeptutor.services.cognition.ledger as ledger_mod
import deeptutor.services.llm as llm_pkg
import deeptutor.services.llm.config as llm_config_module
from deeptutor.runtime.capability_routing import CapabilityRoute
from deeptutor.services.cognition.escalation import escalation_model
from deeptutor.services.cognition.ledger import (
    KIND_ESCALATE,
    KIND_ROUTE,
    KIND_VERIFY,
    _append,
    decision_records,
    ledger_enabled,
    message_fingerprint,
    record_route_decision,
)
from deeptutor.services.cognition.verifier import verify_turn_answer

_FAR_FUTURE = 9e12


def _settings(monkeypatch, cognition: dict | None) -> None:
    monkeypatch.setattr(
        runtime_settings,
        "load_system_settings",
        lambda: {"cognition": cognition} if cognition is not None else {},
    )


def _ledger(monkeypatch, tmp_path: Path) -> Path:
    path = tmp_path / "cognition.sqlite3"
    monkeypatch.setattr(ledger_mod, "ledger_path", lambda: path)
    return path


def test_fingerprint_hashes_and_never_keeps_text() -> None:
    fingerprint = message_fingerprint("  Prove sqrt(2)  ")

    assert fingerprint["message_chars"] == len("Prove sqrt(2)")
    assert len(fingerprint["message_sha256"]) == 64
    assert "sqrt" not in str(fingerprint)


def test_ledger_disabled_by_default_and_on_garbage(monkeypatch) -> None:
    _settings(monkeypatch, {"deep_model": "x"})
    assert ledger_enabled() is False
    _settings(monkeypatch, {"ledger": "maybe"})
    assert ledger_enabled() is False
    _settings(monkeypatch, None)
    assert ledger_enabled() is False
    _settings(monkeypatch, {"ledger": "ON"})
    assert ledger_enabled() is True


def test_ledger_enabled_survives_settings_outage(monkeypatch) -> None:
    def boom():
        raise RuntimeError("down")

    monkeypatch.setattr(runtime_settings, "load_system_settings", boom)

    assert ledger_enabled() is False


def test_disabled_ledger_creates_no_file(monkeypatch, tmp_path: Path) -> None:
    path = _ledger(monkeypatch, tmp_path)
    _settings(monkeypatch, {"ledger": "off"})

    record_route_decision("hello", "chat", None)

    assert not path.exists()


def test_route_rows_roundtrip_and_privacy(monkeypatch, tmp_path: Path) -> None:
    path = _ledger(monkeypatch, tmp_path)
    _settings(monkeypatch, {"ledger": "on"})
    route = CapabilityRoute(
        requested_capability="chat",
        capability="deep_solve",
        confidence=0.9,
        strategy="triage",
        reason="multi-step proof",
        tier="deep",
    )

    record_route_decision(
        "Prove sqrt(2) is irrational", "chat", route, session_id="s1", turn_id="t1"
    )
    record_route_decision("hello there", "chat", None, session_id="s1", turn_id="t2")

    rows = decision_records(0, _FAR_FUTURE, kind=KIND_ROUTE, path=path)
    assert len(rows) == 2
    by_strategy = {row["strategy"]: row for row in rows}
    assert by_strategy["triage"]["capability"] == "deep_solve"
    assert by_strategy["triage"]["tier"] == "deep"
    assert by_strategy["triage"]["auto_routed"] is True
    assert by_strategy["triage"]["session_id"] == "s1"
    assert by_strategy["triage"]["turn_id"] == "t1"
    assert by_strategy["none"]["capability"] == "chat"
    assert by_strategy["none"]["auto_routed"] is False
    assert by_strategy["none"]["level"] == "rules"
    # Privacy: the message text never reaches the file, only its hash.
    assert b"irrational" not in path.read_bytes()
    assert b"hello there" not in path.read_bytes()


def test_payload_whitelist_drops_unknown_fields(tmp_path: Path) -> None:
    path = tmp_path / "cognition.sqlite3"

    _append(KIND_ROUTE, {"capability": "chat", "message_text": "SECRET"}, created_at=1.0, path=path)

    rows = decision_records(0, _FAR_FUTURE, path=path)
    assert rows[0]["capability"] == "chat"
    assert "message_text" not in rows[0]
    assert b"SECRET" not in path.read_bytes()


def test_time_window_and_kind_filter(tmp_path: Path) -> None:
    path = tmp_path / "cognition.sqlite3"

    _append(KIND_ROUTE, {"capability": "chat"}, created_at=10.0, path=path)
    _append(KIND_VERIFY, {"status": "passed"}, created_at=20.0, path=path)
    _append(KIND_ESCALATE, {"to_model": "deep-1"}, created_at=30.0, path=path)

    assert [row["kind"] for row in decision_records(15.0, 35.0, path=path)] == [
        KIND_VERIFY,
        KIND_ESCALATE,
    ]
    assert [row["kind"] for row in decision_records(0, 100, kind=KIND_ROUTE, path=path)] == [
        KIND_ROUTE
    ]
    assert decision_records(100, 200, path=path) == []


def test_missing_ledger_reads_empty(tmp_path: Path) -> None:
    assert decision_records(0, 100, path=tmp_path / "absent.sqlite3") == []


def test_duplicate_rows_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "cognition.sqlite3"

    _append(KIND_ROUTE, {"capability": "chat"}, created_at=5.0, session_id="s", path=path)
    _append(KIND_ROUTE, {"capability": "chat"}, created_at=5.0, session_id="s", path=path)

    assert len(decision_records(0, _FAR_FUTURE, path=path)) == 1


@pytest.mark.asyncio
async def test_verification_hook_records_the_verdict(monkeypatch, tmp_path: Path) -> None:
    path = _ledger(monkeypatch, tmp_path)
    _settings(monkeypatch, {"ledger": "on", "verify": "deep"})

    async def fake_stream(**kwargs):
        yield '{"verdict": "pass", "confidence": 0.9, "issues": []}'

    monkeypatch.setattr(llm_pkg, "stream", fake_stream)
    monkeypatch.setattr(
        llm_config_module,
        "get_llm_config",
        lambda: SimpleNamespace(model="gpt-4o-mini", api_key="k", base_url=None),
    )
    context = SimpleNamespace(
        user_message="Q",
        active_capability="deep_solve",
        metadata={"turn_id": "t1"},
        session_id="s1",
        language="en",
    )

    verdict = await verify_turn_answer(context, "A")

    assert verdict is not None and verdict["status"] == "passed"
    rows = decision_records(0, _FAR_FUTURE, kind=KIND_VERIFY, path=path)
    assert len(rows) == 1
    assert rows[0]["status"] == "passed"
    assert rows[0]["capability"] == "deep_solve"
    assert rows[0]["turn_id"] == "t1"
    assert rows[0]["session_id"] == "s1"


@pytest.mark.asyncio
async def test_escalation_hook_records_the_handoff(monkeypatch, tmp_path: Path) -> None:
    path = _ledger(monkeypatch, tmp_path)
    _settings(monkeypatch, {"ledger": "on", "escalate": "deep", "deep_model": "deep-1"})
    context = SimpleNamespace(
        active_capability="chat", metadata={"turn_id": "t9"}, session_id="s1"
    )

    model = escalation_model(
        context, "gpt-4o-mini", reason="budget", llm_config=SimpleNamespace(model="gpt-4o-mini")
    )

    assert model == "deep-1"
    rows = decision_records(0, _FAR_FUTURE, kind=KIND_ESCALATE, path=path)
    assert len(rows) == 1
    assert rows[0]["from_model"] == "gpt-4o-mini"
    assert rows[0]["to_model"] == "deep-1"
    assert rows[0]["reason"] == "budget"
    assert rows[0]["turn_id"] == "t9"


@pytest.mark.asyncio
async def test_turn_runtime_records_route_decisions(tmp_path: Path, monkeypatch) -> None:
    """The real turn path writes one route row per routed turn when the ledger is on."""
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore
    from deeptutor.services.session.turn_runtime import TurnRuntimeManager
    from tests.services.session.test_capability_routing import _configure_runtime

    _configure_runtime(monkeypatch, {"global_enabled": True}, tmp_path)
    path = tmp_path / "ledger" / "cognition.sqlite3"
    monkeypatch.setattr(ledger_mod, "ledger_enabled", lambda: True)
    monkeypatch.setattr(ledger_mod, "ledger_path", lambda: path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "routing.db"))
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please generate 3 quiz questions",
            "session_id": None,
            "capability": "chat",
            "tools": ["web_search"],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    assert turn["capability"] == "deep_question"
    rows = decision_records(0, _FAR_FUTURE, kind=KIND_ROUTE, path=path)
    assert len(rows) == 1
    assert rows[0]["capability"] == "deep_question"
    assert rows[0]["strategy"] == "rule"
    assert rows[0]["session_id"] == session["id"]
    # Privacy: the message text is not stored (the rule's fixed reason text is).
    assert b"Please generate 3" not in path.read_bytes()
