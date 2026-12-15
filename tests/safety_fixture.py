"""Explicit test-only isolation of preexisting safety-disabled non-safety fixtures.

These tests exercise downstream persistence, context and voice contracts, not
safety. Do not use this in safety acceptance or production code.
"""
from psyche.conversation.safety_routing import SafetyDecision, SafetyRouting


def isolate_disabled_safety_for_non_safety_test(monkeypatch):
    original = SafetyRouting.evaluate

    async def evaluate(self, provider, *, enabled, **kwargs):
        if not enabled:
            return SafetyDecision(None, None, None)
        return await original(self, provider, enabled=enabled, **kwargs)

    monkeypatch.setattr(SafetyRouting, "evaluate", evaluate)
