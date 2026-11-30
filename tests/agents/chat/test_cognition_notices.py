"""The cognition trace notices speak the loop's language (Phase 5 i18n).

The verification and escalation notices resolve through the chat prompt
pack's ``notices`` section, with the English default as the fallback for
packs (mastery, …) that do not carry the keys.
"""

from __future__ import annotations

import pytest

from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline


@pytest.mark.parametrize(
    ("language", "expected", "status"),
    [
        ("en", "Answer verification: passed", "passed"),
        ("zh", "回答校验：passed", "passed"),
        ("en", "Answer verification: skipped", "skipped"),
        ("zh", "回答校验：skipped", "skipped"),
    ],
)
def test_verify_notice_follows_the_pack_language(language: str, expected: str, status: str) -> None:
    pipeline = AgenticChatPipeline(language=language)

    assert (
        pipeline._t("notices.cognition_verify_status", default="Answer verification: {status}", status=status)
        == expected
    )


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("en", "Exploration budget reached; escalating the final answer to deep-1."),
        ("zh", "探索轮次预算已用尽；最终回答升级由 deep-1 完成。"),
    ],
)
def test_escalation_notice_follows_the_pack_language(language: str, expected: str) -> None:
    pipeline = AgenticChatPipeline(language=language)

    assert (
        pipeline._t("notices.cognition_escalation", default="Escalating the final answer to {model}.", model="deep-1")
        == expected
    )


def test_packs_without_the_keys_fall_back_to_english() -> None:
    pipeline = AgenticChatPipeline(language="zh")
    pipeline._prompts = {"notices": {}}

    assert (
        pipeline._t("notices.cognition_verify_status", default="Answer verification: {status}", status="passed")
        == "Answer verification: passed"
    )
