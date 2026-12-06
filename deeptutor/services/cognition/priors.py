"""Ledger → L2 memory routing priors (Phase 4 learning loop).

The decision ledger is hash-only by privacy contract: it can never teach
content-level rules, but it does accumulate capability-level evidence —
which requested capability ends up where, and how confident the triage
was. This module distills those aggregates deterministically (no LLM in
the loop) and writes them back as one replaceable ``Routing priors``
section of the user's L2 chat memory, from where the triage prompt reads
them as a reference-only hint.

Every step degrades to "no priors": an empty window writes nothing, and
any store error is swallowed. The L2 consolidator is free to prune the
section later — ``deeptutor cognition distill`` rewrites it on demand.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from .ledger import KIND_ROUTE, decision_records

if TYPE_CHECKING:
    from pathlib import Path

    from deeptutor.services.memory.store import MemoryStore

logger = logging.getLogger(__name__)

PRIORS_SECTION = "Routing priors"
_PRIORS_REF = "cognition:cognition.sqlite3"  # snapshot-form ref to the ledger
_MAX_PAIRS = 12  # the hint stays bounded even on heavy traffic
_MAX_HINT_CHARS = 1200


def distill(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate route decisions into capability-level statistics."""
    turns = 0
    rerouted = 0
    confidences: list[float] = []
    pairs: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records or []:
        if record.get("kind") != KIND_ROUTE:
            continue
        turns += 1
        if record.get("auto_routed"):
            rerouted += 1
        confidence = record.get("confidence")
        numeric = isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
        if numeric:
            confidences.append(float(confidence))
        key = (
            str(record.get("requested_capability") or "chat"),
            str(record.get("capability") or "chat"),
        )
        bucket = pairs.setdefault(key, {"count": 0, "confidences": []})
        bucket["count"] += 1
        if numeric:
            bucket["confidences"].append(float(confidence))

    pair_rows: list[dict[str, Any]] = []
    for (requested, capability), bucket in sorted(
        pairs.items(), key=lambda item: (-item[1]["count"], item[0])
    ):
        confs = bucket["confidences"]
        pair_rows.append(
            {
                "requested": requested,
                "capability": capability,
                "count": bucket["count"],
                "mean_confidence": round(sum(confs) / len(confs), 3) if confs else None,
                "min_confidence": round(min(confs), 3) if confs else None,
            }
        )
    return {
        "route_turns": turns,
        "rerouted": rerouted,
        "stayed": turns - rerouted,
        "mean_confidence": round(sum(confidences) / len(confidences), 3) if confidences else None,
        "pairs": pair_rows,
    }


def format_summary(summary: dict[str, Any], *, window: tuple[float, float] | None = None) -> str:
    """Render the aggregate as the bounded, human-readable hint text."""
    turns = summary.get("route_turns", 0)
    if window is not None:
        span = (
            f"{time.strftime('%Y-%m-%d', time.gmtime(window[0]))}"
            f"..{time.strftime('%Y-%m-%d', time.gmtime(window[1]))}: "
        )
    else:
        span = ""
    lines = [
        f"Routing decisions {span}{turns} turns "
        f"({summary.get('rerouted', 0)} rerouted, {summary.get('stayed', 0)} stayed)."
    ]
    for pair in summary.get("pairs", [])[:_MAX_PAIRS]:
        requested, capability, count = pair["requested"], pair["capability"], pair["count"]
        label = f"{capability} (kept)" if requested == capability else f"{requested} -> {capability}"
        if pair.get("mean_confidence") is not None:
            lines.append(
                f"- {label}: {count} turns "
                f"(confidence mean {pair['mean_confidence']}, min {pair['min_confidence']})"
            )
        else:
            lines.append(f"- {label}: {count} turns")
    return "\n".join(lines)


async def write_priors(lines: list[str], *, store: "MemoryStore | None" = None) -> bool:
    """Replace the ``Routing priors`` section of the L2 chat doc, atomically."""
    try:
        from deeptutor.services.memory.document import serialize
        from deeptutor.services.memory.ops import AddOp
        from deeptutor.services.memory.ops import apply as apply_ops
        from deeptutor.services.memory.store import MemoryStore

        store = store or MemoryStore()
        doc = store.read_doc("L2", "chat")
        for entry in list(doc.section_entries(PRIORS_SECTION)):
            doc.remove(entry.id)
        ops = [
            AddOp(section=PRIORS_SECTION, text=line, refs=[_PRIORS_REF]) for line in lines if line
        ]
        report = apply_ops(doc, ops)
        if not report.accepted:
            logger.debug("cognition priors rejected: %s", report.reason)
            return False
        await store.overwrite_doc("L2", "chat", serialize(doc))
        return True
    except Exception:
        logger.debug("cognition priors write failed", exc_info=True)
        return False


def read_priors(*, store: "MemoryStore | None" = None) -> str:
    """The prior hint for the triage prompt; empty when unavailable."""
    try:
        from deeptutor.services.memory.store import MemoryStore

        store = store or MemoryStore()
        doc = store.read_doc("L2", "chat")
        texts = [entry.text for entry in doc.section_entries(PRIORS_SECTION) if entry.text]
        return "\n".join(texts).strip()[:_MAX_HINT_CHARS]
    except Exception:
        return ""


async def distill_and_write(
    start_at: float,
    end_at: float,
    *,
    path: "Path | None" = None,
    store: "MemoryStore | None" = None,
) -> dict[str, Any] | None:
    """Distill the ledger window and write the priors; ``None`` when empty."""
    try:
        records = decision_records(float(start_at), float(end_at), kind=KIND_ROUTE, path=path)
    except Exception:
        logger.debug("cognition priors read failed", exc_info=True)
        return None
    summary = distill(records)
    if summary["route_turns"] <= 0:
        return None
    text = format_summary(summary, window=(float(start_at), float(end_at)))
    written = await write_priors(text.split("\n"), store=store)
    return {"summary": summary, "text": text, "written": written}


__all__ = [
    "PRIORS_SECTION",
    "distill",
    "distill_and_write",
    "format_summary",
    "read_priors",
    "write_priors",
]
