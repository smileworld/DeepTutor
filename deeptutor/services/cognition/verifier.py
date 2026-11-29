"""Adversarial answer verification for deep turns (Phase 3).

Runs after a deep-tier answer completes: one deep-tier call reviews the
answer against the question, using the failure-mode checklist distilled
from ``docs-for-dev/REASONING_SAFETY_CHECKLIST.md`` — weak-evidence
overconfidence, dropped constraints, internal inconsistency. The verdict
lands in the result envelope's ``metadata.verification``.

Verification must never fail a turn: provider or parse errors collapse to
a ``{"status": "skipped"}`` verdict, and the gate
(:func:`verify_turn_answer`) is off by default (``cognition.verify:
"off"``).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from .budget import BUDGET_REASON, optional_deep_call_allowed
from .ledger import record_verification
from .router import _parse_json_reply

if TYPE_CHECKING:
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.agentic.usage import UsageTracker

logger = logging.getLogger(__name__)

# Loop-based capabilities that are "deep" even without a routed tier hint.
_DEEP_LOOP_CAPABILITIES = ("deep_solve",)

_MAX_VERIFY_TOKENS = 700
_MAX_ISSUES = 5

_REVIEW_PROMPTS: dict[str, str] = {
    "en": """\
You are an adversarial reviewer for a learning assistant. Your job is to \
FIND FLAWS, not to praise. Check the assistant's answer against the \
student's question.

Check specifically:
1. Does the answer actually address the question that was asked?
2. Are the mathematical or logical steps internally consistent and \
correctly derived? Recompute them yourself.
3. Does the answer assert conclusions without the derivation or evidence \
to support them (overconfidence)?
4. Does the answer drop constraints or definitions stated in the question?
5. Does it claim citations, sources, or facts it cannot have?

Reply with ONE JSON object and nothing else:
{"verdict": "pass" | "fail",
 "confidence": <number 0.0-1.0>,
 "issues": ["<short, concrete issue>", ...],
 "notes": "<one sentence>"}

Be strict: "fail" when any check above is violated, otherwise "pass". \
An empty issues list with verdict "pass" is a normal result.
""",
    "zh": """\
你是学习助手的对抗式审查员。你的任务是挑错，不是夸奖。对照学生的问题\
审查助手的回答。

逐项检查：
1. 回答是否真正回应了所问的问题？
2. 数学或逻辑步骤是否内部一致、推导正确？自己重新算一遍。
3. 回答是否在没有推导或证据支持的情况下断言结论（过度自信）？
4. 回答是否丢掉了问题中给出的约束或定义？
5. 是否声称了它不可能拥有的引用、来源或事实？

只回复一个 JSON 对象，不要输出其他内容：
{"verdict": "pass" | "fail",
 "confidence": <0.0-1.0 的数字>,
 "issues": ["<简短、具体的问题>", ...],
 "notes": "<一句话总结>"}

从严判定：任一检查不满足即为 "fail"，否则 "pass"。verdict 为 "pass" 且 \
issues 为空是正常结果。
""",
}


def _review_language(context: "UnifiedContext") -> str:
    language = str(getattr(context, "language", "") or "").strip().lower()
    return "zh" if language.startswith("zh") else "en"


async def verify_answer(
    question: str,
    answer: str,
    *,
    language: str = "en",
    usage: "UsageTracker | None" = None,
) -> dict[str, Any]:
    """Adversarially review one (question, answer) pair on the deep tier.

    Returns ``{"status": "passed" | "failed", "confidence": float,
    "issues": [...], "notes": str}``. Unparseable or invalid replies become
    ``{"status": "skipped", "reason": ...}`` — a reviewer failure must never
    fail the turn it was reviewing.
    """
    from deeptutor.services.llm import stream as llm_stream
    from deeptutor.services.llm.config import get_llm_config
    from deeptutor.services.llm.tiers import resolve_tier_model

    llm_cfg = get_llm_config()
    model = resolve_tier_model("deep", config=llm_cfg)
    prompt = _REVIEW_PROMPTS.get(language) or _REVIEW_PROMPTS["en"]
    user_prompt = f"## Question\n{question}\n\n## Answer to review\n{answer}"

    chunks: list[str] = []
    async for chunk in llm_stream(
        prompt=user_prompt,
        system_prompt=prompt,
        model=model,
        api_key=llm_cfg.api_key,
        base_url=llm_cfg.base_url,
        temperature=0.0,
        max_tokens=_MAX_VERIFY_TOKENS,
    ):
        chunks.append(chunk)
    reply = "".join(chunks)

    if usage is not None:
        usage.add_estimated(
            input_chars=len(prompt) + len(user_prompt),
            output_chars=len(reply),
            agent_name="cognition",
            stage="verify",
            model=model,
        )

    review = _parse_json_reply(reply)
    if review is None:
        logger.debug("cognition verify: unparseable reply (%.80s)", reply)
        return {"status": "skipped", "reason": "unparseable review"}
    verdict = str(review.get("verdict") or "").strip().lower()
    if verdict not in ("pass", "fail"):
        return {"status": "skipped", "reason": "invalid verdict"}
    try:
        confidence = float(review.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.5
    confidence = min(max(confidence, 0.0), 1.0)
    issues_raw = review.get("issues")
    issues = [
        str(issue).strip()[:200]
        for issue in (issues_raw if isinstance(issues_raw, list) else [])
        if str(issue).strip()
    ][:_MAX_ISSUES]
    return {
        "status": "passed" if verdict == "pass" else "failed",
        "confidence": confidence,
        "issues": issues,
        "notes": str(review.get("notes") or "").strip()[:300],
        "reviewer_model": model,
    }


async def verify_turn_answer(
    context: "UnifiedContext",
    answer: str,
    *,
    usage: "UsageTracker | None" = None,
) -> dict[str, Any] | None:
    """Gate + verify: deep turns only, only when ``cognition.verify`` says so.

    Returns the verdict dict, or ``None`` when verification is off or the
    turn is not deep. Applies to loop-based deep turns: a routed tier of
    ``deep`` (from ``capability_route`` metadata) or a loop capability that
    is deep by nature (``deep_solve``).
    """
    from deeptutor.services.config.runtime_settings import load_system_settings

    try:
        cognition = load_system_settings().get("cognition")
    except Exception:
        return None
    if not isinstance(cognition, dict):
        return None
    mode = str(cognition.get("verify") or "off").strip().lower()
    if mode != "deep":
        return None

    route = context.metadata.get("capability_route")
    tier = str(route.get("tier") or "") if isinstance(route, dict) else ""
    capability = str(getattr(context, "active_capability", "") or "")
    if tier != "deep" and capability not in _DEEP_LOOP_CAPABILITIES:
        return None

    question = str(getattr(context, "user_message", "") or "").strip()
    text = str(answer or "").strip()
    if not question or not text:
        return None

    # cognition budget: a review is optional spending; decline visibly rather
    # than silently running past the turn's ceiling.
    allowed, spent = optional_deep_call_allowed(usage)
    if not allowed:
        verdict = {
            "status": "skipped",
            "reason": BUDGET_REASON,
            "spent_usd": round(spent, 6),
        }
        record_verification(context, verdict)
        return verdict

    try:
        verdict = await verify_answer(
            question, text, language=_review_language(context), usage=usage
        )
    except Exception:
        # A reviewer outage must never fail the reviewed turn.
        logger.debug("cognition verify failed; skipping", exc_info=True)
        verdict = {"status": "skipped", "reason": "reviewer error"}
    record_verification(context, verdict)
    return verdict


__all__ = ["verify_answer", "verify_turn_answer"]
