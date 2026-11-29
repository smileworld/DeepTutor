"""Pre-execution capability routing for explicit turn requests."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CapabilityRoute:
    requested_capability: str
    capability: str
    confidence: float
    strategy: str
    reason: str
    # cognition: execution hint for the routed turn ("fast" / "deep");
    # empty means "primary model, no tier applied".
    tier: str = ""

    def as_metadata(self) -> dict[str, Any]:
        return {
            "requested_capability": self.requested_capability,
            "capability": self.capability,
            "confidence": self.confidence,
            "strategy": self.strategy,
            "reason": self.reason,
            "auto_routed": self.auto_routed,
            "tier": self.tier,
        }

    @property
    def auto_routed(self) -> bool:
        return self.capability != self.requested_capability


# Deliberately narrow: an ambiguous mention of practice, a quiz, or an exam
# stays in chat. Only a request to generate a reusable question set routes to
# deep_question. Interactive requests such as "quiz me" stay in chat because
# deep_question is a static generator, not a turn-by-turn quiz runner.
_QUIZ_PATTERNS = (
    re.compile(
        r"\b(?:generate|create|make|write|give me|produce)\b[^.!?\n]{0,80}"
        r"\bquiz questions?\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:给我出|帮我出|生成|创建)[^.!?\n]{0,20}(?:测验|考试|测试)题?"),
)

_QUIZ_REASON = "The user explicitly asked to generate a quiz question set."

# cognition (Phase 2): capabilities the triage model may pick. The registry
# remains the real gate — request_preparer drops routes to capabilities it
# cannot resolve, so this tuple only bounds what the router may emit.
_TRIAGE_ROUTABLE = ("deep_solve", "deep_research", "deep_question")
_TRIAGE_MIN_CONFIDENCE = 0.75


def route_explicit_quiz_request(
    content: Any,
    requested_capability: Any,
    *,
    enabled: bool,
    workspace_mode: Any = "",
) -> CapabilityRoute | None:
    """Return a rule-based route before turn creation, or None to keep chat.

    The requested capability is retained even when routing does not occur so
    observability can distinguish an explicit chat selection from a missing one.

    A conversation held inside a workspace is never routed. A workspace is a
    standing commitment — a mastery path to advance, a document to stay in —
    and only some actions carry it: routing a mastery turn to the static quiz
    generator would drop the tutor loop, the objective map and the mastery
    gate, leaving the learner being taught from their materials while their
    path stands still. Learners in a workspace can still pick another action
    themselves; what they cannot do is have it picked for them.
    """
    requested = str(requested_capability or "chat")
    if not enabled or requested != "chat":
        return None
    if str(workspace_mode or "").strip():
        return None

    message = str(content or "").strip()
    if not message or not any(pattern.search(message) for pattern in _QUIZ_PATTERNS):
        return None

    return CapabilityRoute(
        requested_capability=requested,
        capability="deep_question",
        confidence=0.96,
        strategy="rule",
        reason=_QUIZ_REASON,
    )


def _cognition_router_level() -> str:
    """Read the cognition routing level: "rules" (default) or "full".

    Lazily read so a fresh install, a missing settings file, or a test that
    patches the loader without a cognition block all get "rules" — the
    previous behaviour, exactly.
    """
    from deeptutor.services.config.runtime_settings import load_system_settings

    try:
        cognition = load_system_settings().get("cognition")
    except Exception:
        return "rules"
    if not isinstance(cognition, dict):
        return "rules"
    level = str(cognition.get("router_level") or "rules").strip().lower()
    return level if level in ("rules", "full") else "rules"


async def route_cognitive_turn(
    content: Any,
    requested_capability: Any,
    *,
    enabled: bool,
    workspace_mode: Any = "",
) -> CapabilityRoute | None:
    """Generalized pre-execution routing (cognition Phase 2).

    Layer 1 is the existing explicit-request rule set (zero LLM calls).
    Layer 2 — only when ``cognition.router_level == "full"`` — asks the
    fast-tier triage model. Guards and failure semantics match the rule
    layer: an explicitly selected capability is never re-routed, a
    workspace turn is never re-routed, and any failure keeps chat.
    """
    requested = str(requested_capability or "chat")
    if not enabled or requested != "chat":
        return None
    if str(workspace_mode or "").strip():
        return None

    route = route_explicit_quiz_request(
        content,
        requested_capability,
        enabled=True,
        workspace_mode=workspace_mode,
    )
    if route is not None:
        return route

    if _cognition_router_level() != "full":
        return None

    message = str(content or "").strip()
    if not message:
        return None

    from deeptutor.services.cognition.router import CognitiveRouter

    try:
        decision = await CognitiveRouter().triage(message)
    except Exception:
        logger.debug("cognitive triage failed; keeping chat", exc_info=True)
        return None
    if not decision:
        return None
    capability = str(decision.get("capability") or "")
    try:
        confidence = float(decision.get("confidence") or 0.0)
    except (TypeError, ValueError):
        return None
    if capability not in _TRIAGE_ROUTABLE or confidence < _TRIAGE_MIN_CONFIDENCE:
        return None
    return CapabilityRoute(
        requested_capability=requested,
        capability=capability,
        confidence=confidence,
        strategy="triage",
        reason=str(decision.get("reason") or "")[:300],
        tier="deep",
    )


__all__ = ["CapabilityRoute", "route_cognitive_turn", "route_explicit_quiz_request"]
