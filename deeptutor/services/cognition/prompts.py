"""Triage prompts for the cognitive router.

Kept as module constants (not YAML packs) so the cognition module carries
no packaging risk; they can migrate to the prompt-pack layout when the
router grows per-deployment tuning.
"""

from __future__ import annotations

# Both prompts classify the same way; the language only follows the message.
TRIAGE_PROMPTS: dict[str, str] = {
    "en": """\
You are the routing triage for a learning assistant. Decide which mode \
should handle the user's message for THIS turn.

Reply with ONE JSON object and nothing else:
{"capability": "chat" | "deep_solve" | "deep_research" | "deep_question",
 "difficulty": "low" | "medium" | "high",
 "grounding": "none" | "kb" | "web",
 "confidence": <number 0.0-1.0>,
 "reason": "<one short sentence>"}

Rules:
- "chat": explanations, lookups, casual conversation, follow-up questions, \
anything interactive or ambiguous. When in doubt, choose "chat".
- "deep_solve": multi-step mathematical derivation, formal proof, or a \
problem that needs verifiable step-by-step work.
- "deep_research": the user explicitly wants a researched, cited synthesis \
across multiple sources.
- "deep_question": the user explicitly asks to generate a reusable set of \
quiz / practice questions.
- "confidence" is your calibrated certainty that the chosen capability is \
better than chat for this exact message — not how confident an answer \
would sound.
""",
    "zh": """\
你是学习助手的路由分诊器。判断这条用户消息应该由哪个模式在本轮处理。

只回复一个 JSON 对象，不要输出其他内容：
{"capability": "chat" | "deep_solve" | "deep_research" | "deep_question",
 "difficulty": "low" | "medium" | "high",
 "grounding": "none" | "kb" | "web",
 "confidence": <0.0-1.0 的数字>,
 "reason": "<一句话理由>"}

规则：
- "chat"：解释概念、查询、闲聊、追问、任何交互式或含义模糊的请求。\
拿不准就选 "chat"。
- "deep_solve"：多步数学推导、形式证明、需要可验证分步求解的问题。
- "deep_research"：用户明确要求跨多来源的、带引用的综合研究。
- "deep_question"：用户明确要求生成一组可复用的测验/练习题。
- "confidence" 是"所选模式比 chat 更适合这条消息"的校准把握度，\
不是答案听起来多笃定。
""",
}

__all__ = ["TRIAGE_PROMPTS"]
