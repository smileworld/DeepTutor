"""Cognition service — the System 1 / System 2 routing brain (Phase 2).

The service owns the fast-tier triage that decides whether a chat-default
turn should run a deep capability instead. Routing policy, guards and
persistence live in ``deeptutor.runtime.capability_routing``; this package
owns the LLM-facing part only.
"""

from .escalation import escalation_model
from .ledger import (
    record_escalation,
    record_route_decision,
    record_verification,
)
from .router import CognitiveRouter, ROUTABLE_CAPABILITIES
from .verifier import verify_answer, verify_turn_answer

__all__ = [
    "CognitiveRouter",
    "ROUTABLE_CAPABILITIES",
    "escalation_model",
    "record_escalation",
    "record_route_decision",
    "record_verification",
    "verify_answer",
    "verify_turn_answer",
]
