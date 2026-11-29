"""Durable ledger of cognition decisions — routes, verifications, escalations.

The learning loop's memory (Phase 4) starts with data: every routing
decision, review verdict and escalation is appended to a per-account
SQLite ledger so router accuracy can be measured against outcomes,
thresholds tuned on real traffic, and priors distilled later.

Same privacy contract as the LLM usage ledger: identifiers, hashes and
numeric measurements only. The message text never enters the database —
only its SHA-256 and length. The triage ``reason`` is stored because it is
already durable in the session's ``capability_route`` metadata; review
``issues`` are not (they quote the answer), only their count is.

Off by default (``cognition.ledger: "off"``). Every writer swallows its
own errors: accounting must never break a turn.
"""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.capability_routing import CapabilityRoute

logger = logging.getLogger(__name__)

KIND_ROUTE = "route"
KIND_VERIFY = "verify"
KIND_ESCALATE = "escalate"
_KINDS = (KIND_ROUTE, KIND_VERIFY, KIND_ESCALATE)

_PAYLOAD_FIELDS: dict[str, frozenset[str]] = {
    KIND_ROUTE: frozenset(
        {
            "message_sha256",
            "message_chars",
            "requested_capability",
            "capability",
            "strategy",
            "confidence",
            "reason",
            "tier",
            "auto_routed",
            "level",
        }
    ),
    KIND_VERIFY: frozenset(
        {"status", "confidence", "issues_count", "reviewer_model", "capability", "reason"}
    ),
    KIND_ESCALATE: frozenset({"from_model", "to_model", "reason", "capability"}),
}


def ledger_path() -> Path:
    from deeptutor.multi_user.paths import get_owner_path_service

    return get_owner_path_service().get_user_root() / "cognition.sqlite3"


def ledger_enabled() -> bool:
    """``cognition.ledger == "on"``; any settings failure means off."""
    from deeptutor.services.config.runtime_settings import load_system_settings

    try:
        cognition = load_system_settings().get("cognition")
    except Exception:
        return False
    return isinstance(cognition, dict) and str(cognition.get("ledger") or "off").strip().lower() == "on"


def message_fingerprint(message: Any) -> dict[str, Any]:
    """Hash + length of the normalized message; the text itself is never kept."""
    text = str(message or "").strip()
    return {
        "message_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "message_chars": len(text),
    }


def _append(
    kind: str,
    payload: dict[str, Any],
    *,
    session_id: str = "",
    turn_id: str = "",
    created_at: float | None = None,
    path: Path | None = None,
) -> None:
    from deeptutor.utils.secret_files import ensure_private_directory, ensure_private_file

    target = path or ledger_path()
    ensure_private_directory(target.parent)
    fields = _PAYLOAD_FIELDS[kind]
    with closing(sqlite3.connect(target, timeout=5)) as conn, conn:
        ensure_private_file(target)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS cognition_events (
            event_id TEXT PRIMARY KEY, created_at REAL NOT NULL, kind TEXT NOT NULL,
            session_id TEXT NOT NULL, turn_id TEXT NOT NULL, payload_json TEXT NOT NULL)""")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cognition_events_time ON cognition_events(created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cognition_events_kind ON cognition_events(kind, created_at)"
        )
        event_id = hashlib.sha1(
            f"{kind}|{created_at}|{session_id}|{turn_id}|{json.dumps(payload, sort_keys=True)}".encode()
        ).hexdigest()
        conn.execute(
            "INSERT OR IGNORE INTO cognition_events VALUES (?, ?, ?, ?, ?, ?)",
            (
                event_id,
                created_at,
                kind,
                session_id,
                turn_id,
                json.dumps({k: v for k, v in payload.items() if k in fields}, allow_nan=False),
            ),
        )


def _record(kind: str, payload: dict[str, Any], *, session_id: str, turn_id: str) -> None:
    if not ledger_enabled():
        return
    try:
        _append(kind, payload, session_id=session_id, turn_id=turn_id, created_at=time.time())
    except Exception:
        logger.debug("cognition ledger write failed", exc_info=True)


def _turn_ids(context: "UnifiedContext") -> tuple[str, str]:
    metadata = getattr(context, "metadata", None) or {}
    return (
        str(getattr(context, "session_id", "") or ""),
        str(metadata.get("turn_id") or "") if isinstance(metadata, dict) else "",
    )


def record_route_decision(
    message: Any,
    requested_capability: Any,
    route: "CapabilityRoute | None",
    *,
    session_id: str = "",
    turn_id: str = "",
) -> None:
    """Log one routing outcome — including "stayed in chat" (route None)."""
    from deeptutor.runtime.capability_routing import _cognition_router_level

    requested = str(requested_capability or "chat")
    payload: dict[str, Any] = {
        **message_fingerprint(message),
        "requested_capability": requested,
        "capability": route.capability if route is not None else requested,
        "strategy": route.strategy if route is not None else "none",
        "confidence": route.confidence if route is not None else None,
        "reason": (route.reason if route is not None else "")[:200],
        "tier": route.tier if route is not None else "",
        "auto_routed": route.auto_routed if route is not None else False,
        "level": _cognition_router_level(),
    }
    _record(KIND_ROUTE, payload, session_id=session_id, turn_id=turn_id)


def record_verification(context: "UnifiedContext", verdict: dict[str, Any]) -> None:
    session_id, turn_id = _turn_ids(context)
    issues = verdict.get("issues")
    payload = {
        "status": str(verdict.get("status") or ""),
        "confidence": verdict.get("confidence"),
        "issues_count": len(issues) if isinstance(issues, list) else 0,
        "reviewer_model": str(verdict.get("reviewer_model") or ""),
        "capability": str(getattr(context, "active_capability", "") or ""),
        "reason": str(verdict.get("reason") or "")[:200],
    }
    _record(KIND_VERIFY, payload, session_id=session_id, turn_id=turn_id)


def record_escalation(
    context: "UnifiedContext", *, from_model: str, to_model: str, reason: str
) -> None:
    session_id, turn_id = _turn_ids(context)
    payload = {
        "from_model": str(from_model or ""),
        "to_model": str(to_model or ""),
        "reason": str(reason or ""),
        "capability": str(getattr(context, "active_capability", "") or ""),
    }
    _record(KIND_ESCALATE, payload, session_id=session_id, turn_id=turn_id)


def decision_records(
    start_at: float,
    end_at: float,
    *,
    kind: str | None = None,
    path: Path | None = None,
) -> list[dict[str, Any]]:
    """Read ledger events in ``[start_at, end_at)``; empty when no ledger exists."""
    target = path or ledger_path()
    if not target.exists():
        return []
    with closing(sqlite3.connect(f"{target.as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'cognition_events'"
        ).fetchone():
            return []
        if kind is not None:
            rows = conn.execute(
                """SELECT event_id, created_at, kind, session_id, turn_id, payload_json
                   FROM cognition_events WHERE created_at >= ? AND created_at < ? AND kind = ?
                   ORDER BY created_at, event_id""",
                (start_at, end_at, kind),
            )
        else:
            rows = conn.execute(
                """SELECT event_id, created_at, kind, session_id, turn_id, payload_json
                   FROM cognition_events WHERE created_at >= ? AND created_at < ?
                   ORDER BY created_at, event_id""",
                (start_at, end_at),
            )
        return [
            {
                "event_id": event_id,
                "created_at": created_at,
                "kind": row_kind,
                "session_id": session,
                "turn_id": turn,
                **json.loads(raw),
            }
            for event_id, created_at, row_kind, session, turn, raw in rows
        ]


__all__ = [
    "KIND_ESCALATE",
    "KIND_ROUTE",
    "KIND_VERIFY",
    "decision_records",
    "ledger_enabled",
    "ledger_path",
    "message_fingerprint",
    "record_escalation",
    "record_route_decision",
    "record_verification",
]
