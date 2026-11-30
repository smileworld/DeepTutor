"""Exact-match answer cache for history-free, tool-free chat turns (Phase 4).

A cache hit is replayed as a stream at the LLM client boundary, so the loop,
its events, persistence and accounting run exactly as if the model had
answered — one call, zero tokens, no protocol to imitate. Only responses
that never touched a tool and never produced reasoning are cached, and only
requests without any prior assistant/tool message (the conversation's first
turn; runtime context injections ride along as extra user messages and are
hashed into the key) are eligible. The key is the request fingerprint —
messages, tool schemas and provider route — so any change to the system
prompt, persona, memory or tool surface is a different key.

Off by default (``cognition.cache: "off"``; when off the client is not even
wrapped). Entries expire after ``TTL_SECONDS`` and the store is capped at
``MAX_ENTRIES`` (oldest evicted first). Stored answers are the user's own
data and live in the per-account user root, like session history.
"""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace
from typing import Any

logger = logging.getLogger(__name__)

TTL_SECONDS = 7 * 24 * 3600
MAX_ENTRIES = 500
_ACCEPTED_FINISH_REASONS = ("", "stop")


def _encoded(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def cache_path() -> Path:
    from deeptutor.multi_user.paths import get_owner_path_service

    return get_owner_path_service().get_user_root() / "cognition_cache.sqlite3"


def cache_enabled() -> bool:
    """``cognition.cache == "on"``; any settings failure means off."""
    from deeptutor.services.config.runtime_settings import load_system_settings

    try:
        cognition = load_system_settings().get("cognition")
    except Exception:
        return False
    return isinstance(cognition, dict) and str(cognition.get("cache") or "off").strip().lower() == "on"


def _text_only(content: Any) -> bool:
    """True when the user content carries no image / file parts."""
    if isinstance(content, str) or content is None:
        return True
    if isinstance(content, list):
        return all(
            isinstance(part, dict) and part.get("type", "text") == "text" for part in content
        )
    return False


def eligible(kwargs: dict[str, Any]) -> bool:
    """Only a streaming, history-free, text-only request with a model.

    "History-free" means no ``assistant`` or ``tool`` messages — the loop
    injects runtime context as extra ``user`` messages, and those are part
    of the key anyway, so they may stay. Any prior assistant/tool message
    means this is a follow-up turn whose answer depends on history: not
    eligible.
    """
    if not kwargs.get("stream"):
        return False
    if not str(kwargs.get("model") or "").strip():
        return False
    messages = kwargs.get("messages")
    if not isinstance(messages, list) or not messages:
        return False
    user_messages = 0
    for message in messages:
        if not isinstance(message, dict):
            return False
        role = message.get("role")
        if role == "system":
            continue
        if role == "user":
            user_messages += 1
            if not _text_only(message.get("content")):
                return False
            continue
        # assistant / tool / anything else: the answer depends on history.
        return False
    return user_messages >= 1


def request_key(kwargs: dict[str, Any]) -> str:
    payload = {
        "messages": kwargs.get("messages"),
        "tools": kwargs.get("tools") or [],
        "model": kwargs.get("model"),
        "temperature": kwargs.get("temperature"),
        "reasoning_effort": kwargs.get("reasoning_effort"),
    }
    return hashlib.sha256(_encoded(payload).encode("utf-8")).hexdigest()


def _connect(path: Path) -> sqlite3.Connection:
    from deeptutor.utils.secret_files import ensure_private_directory, ensure_private_file

    ensure_private_directory(path.parent)
    conn = sqlite3.connect(path, timeout=5)
    ensure_private_file(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""CREATE TABLE IF NOT EXISTS answer_cache (
        key TEXT PRIMARY KEY, created_at REAL NOT NULL, model TEXT NOT NULL,
        answer TEXT NOT NULL, hits INTEGER NOT NULL DEFAULT 0)""")
    return conn


def lookup(kwargs: dict[str, Any], *, path: Path | None = None, now: float | None = None) -> str | None:
    """Return a fresh cached answer for this exact request, or ``None``."""
    target = path or cache_path()
    if not target.exists():
        return None
    key = request_key(kwargs)
    stamp = time.time() if now is None else now
    try:
        with closing(_connect(target)) as conn, conn:
            row = conn.execute(
                "SELECT created_at, answer FROM answer_cache WHERE key = ?", (key,)
            ).fetchone()
            if row is None:
                return None
            created_at, answer = row
            if stamp - float(created_at) > TTL_SECONDS:
                conn.execute("DELETE FROM answer_cache WHERE key = ?", (key,))
                return None
            conn.execute("UPDATE answer_cache SET hits = hits + 1 WHERE key = ?", (key,))
            return str(answer)
    except Exception:
        logger.debug("answer cache lookup failed", exc_info=True)
        return None


def store(kwargs: dict[str, Any], answer: str, *, path: Path | None = None, now: float | None = None) -> bool:
    """Persist a tool-free, reasoning-free final answer; ``False`` when skipped."""
    text = str(answer or "").strip()
    if not text:
        return False
    target = path or cache_path()
    key = request_key(kwargs)
    stamp = time.time() if now is None else now
    try:
        with closing(_connect(target)) as conn, conn:
            conn.execute("DELETE FROM answer_cache WHERE created_at < ?", (stamp - TTL_SECONDS,))
            conn.execute(
                "INSERT OR REPLACE INTO answer_cache VALUES (?, ?, ?, ?, 0)",
                (key, stamp, str(kwargs.get("model") or ""), text),
            )
            conn.execute(
                """DELETE FROM answer_cache WHERE key NOT IN (
                    SELECT key FROM answer_cache ORDER BY created_at DESC, key LIMIT ?)""",
                (MAX_ENTRIES,),
            )
        return True
    except Exception:
        logger.debug("answer cache store failed", exc_info=True)
        return False


def entry_count(*, path: Path | None = None) -> int:
    target = path or cache_path()
    if not target.exists():
        return 0
    try:
        with closing(sqlite3.connect(f"{target.as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0])
    except Exception:
        return 0


class _RecordedResponse:
    """What a finished stream actually contained — the store-side gate."""

    def __init__(self) -> None:
        self.content: list[str] = []
        self.tool_calls = False
        self.reasoning = False
        self.finish_reason = ""

    def observe(self, chunk: Any) -> None:
        for choice in getattr(chunk, "choices", None) or []:
            delta = getattr(choice, "delta", None)
            if delta is not None:
                text = getattr(delta, "content", None)
                if isinstance(text, str) and text:
                    self.content.append(text)
                if getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None):
                    self.reasoning = True
                if getattr(delta, "tool_calls", None):
                    self.tool_calls = True
            reason = getattr(choice, "finish_reason", None)
            if reason:
                self.finish_reason = str(reason)

    @property
    def storeable(self) -> bool:
        return (
            bool("".join(self.content).strip())
            and not self.tool_calls
            and not self.reasoning
            and self.finish_reason in _ACCEPTED_FINISH_REASONS
        )


class _RecordingStream:
    """Pass-through stream that records what the model actually produced."""

    def __init__(self, inner: Any, on_finish) -> None:
        self.inner = inner
        self.record = _RecordedResponse()
        self._on_finish = on_finish
        self._iterator: Any = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def __aiter__(self) -> Any:
        return self

    async def __anext__(self) -> Any:
        if self._iterator is None:
            self._iterator = self.inner.__aiter__()
        try:
            chunk = await self._iterator.__anext__()
        except StopAsyncIteration:
            self._on_finish(self.record)
            raise
        self.record.observe(chunk)
        return chunk


def replay(answer: str):
    """A stream shaped like a provider's: one content chunk, then a finish
    chunk carrying a zero usage frame — one call, zero tokens, honestly
    accounted."""

    async def _stream():
        yield SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(content=answer, tool_calls=None),
                    finish_reason=None,
                    provider_specific_fields=None,
                )
            ],
            usage=None,
        )
        yield SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(content=None, tool_calls=None),
                    finish_reason="stop",
                    provider_specific_fields=None,
                )
            ],
            usage=SimpleNamespace(prompt_tokens=0, completion_tokens=0, total_tokens=0),
        )

    return _stream()


class CachedCompletions:
    """Wraps ``client.chat.completions``; eligible hits replay, misses record."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def create(self, **kwargs: Any) -> Any:
        if cache_enabled() and eligible(kwargs):
            answer = lookup(kwargs)
            if answer is not None:
                return replay(answer)
            response = await self._inner.create(**kwargs)
            return _RecordingStream(response, lambda record: store(kwargs, "".join(record.content)) if record.storeable else None)
        return await self._inner.create(**kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def maybe_wrap_client(client: Any) -> Any:
    """Wrap the client for caching; return it untouched when caching is off."""
    if not cache_enabled():
        return client
    client.chat.completions = CachedCompletions(client.chat.completions)
    return client


__all__ = [
    "MAX_ENTRIES",
    "TTL_SECONDS",
    "CachedCompletions",
    "cache_enabled",
    "cache_path",
    "eligible",
    "entry_count",
    "lookup",
    "maybe_wrap_client",
    "replay",
    "request_key",
    "store",
]
