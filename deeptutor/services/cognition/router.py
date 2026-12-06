"""Fast-tier LLM triage for the cognitive router (Phase 2, level "full").

The router decides whether a chat-default turn should run a deep
capability instead. It is deliberately conservative: a malformed reply,
unknown capability, or unparseable confidence yields ``None`` (stay in
chat). The triage call itself is one small completion on the fast tier —
temperature 0, capped output — because the router must keep System 1's
cost structure, not import System 2's.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from .prompts import TRIAGE_PROMPTS
from .priors import read_priors

logger = logging.getLogger(__name__)

ROUTABLE_CAPABILITIES = ("chat", "deep_solve", "deep_research", "deep_question")

_CJK = re.compile(r"[\u4e00-\u9fff]")
_MAX_TRIAGE_TOKENS = 320


def _parse_json_reply(text: str) -> dict[str, Any] | None:
    """Parse the model's JSON object, tolerating fenced or noisy output."""
    stripped = str(text or "").strip()
    if not stripped:
        return None
    candidate = stripped.removeprefix("```json").removeprefix("```")
    candidate = candidate.removesuffix("```").strip()
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        parsed = None
    if parsed is None:
        try:
            from json_repair import repair_json

            repaired = repair_json(candidate, return_objects=True)
            parsed = repaired if isinstance(repaired, dict) else None
        except Exception:
            parsed = None
    return parsed if isinstance(parsed, dict) else None


def _prompt_language(message: str) -> str:
    return "zh" if _CJK.search(message or "") else "en"


class CognitiveRouter:
    """One-shot triage classifier on the fast model tier."""

    async def triage(self, message: str, *, language: str = "") -> dict[str, Any] | None:
        """Classify one chat-default message.

        Returns the validated decision dict (``capability`` / ``difficulty``
        / ``grounding`` / ``confidence`` / ``reason``) or ``None`` when the
        reply is unusable. Provider/transport errors propagate — the caller
        (:func:`deeptutor.runtime.capability_routing.route_cognitive_turn`)
        keeps chat on any exception.
        """
        text = str(message or "").strip()
        if not text:
            return None

        from deeptutor.services.llm import get_token_limit_kwargs
        from deeptutor.services.llm import stream as llm_stream
        from deeptutor.services.llm.config import get_llm_config
        from deeptutor.services.llm.tiers import resolve_tier_model

        llm_cfg = get_llm_config()
        model = resolve_tier_model("fast", config=llm_cfg)
        prompt = TRIAGE_PROMPTS[language or _prompt_language(text)]
        # cognition: reference-only priors distilled from the decision ledger
        # (capability-level stats; never message content). Silent fallback.
        priors_hint = read_priors()
        if priors_hint:
            prompt = f"{prompt}\nPrior routing outcomes on this account (reference only):\n{priors_hint}\n"

        # Same request shape as the reason tool: temperature 0, capped output,
        # and the provider-appropriate token-limit key.
        call_kwargs: dict[str, Any] = {"temperature": 0.0}
        call_kwargs.update(get_token_limit_kwargs(model, _MAX_TRIAGE_TOKENS))

        chunks: list[str] = []
        async for chunk in llm_stream(
            prompt=f"Message: {text}",
            system_prompt=prompt,
            model=model,
            api_key=llm_cfg.api_key,
            base_url=llm_cfg.base_url,
            **call_kwargs,
        ):
            chunks.append(chunk)
        reply = "".join(chunks)

        decision = _parse_json_reply(reply)
        if decision is None:
            logger.debug("cognitive triage: unparseable reply (%.80s)", reply)
            return None
        capability = str(decision.get("capability") or "").strip()
        if capability not in ROUTABLE_CAPABILITIES:
            return None
        try:
            confidence = float(decision.get("confidence"))
        except (TypeError, ValueError):
            return None
        if not 0.0 <= confidence <= 1.0:
            return None
        return {
            "capability": capability,
            "difficulty": str(decision.get("difficulty") or "").strip(),
            "grounding": str(decision.get("grounding") or "").strip(),
            "confidence": confidence,
            "reason": str(decision.get("reason") or "").strip(),
        }


__all__ = ["CognitiveRouter", "ROUTABLE_CAPABILITIES"]
