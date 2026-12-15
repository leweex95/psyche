"""Shared evaluation context and provider event-loop lifecycle."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from psyche.evaluation.runner import RequestGate


@dataclass
class SuiteContext:
    provider: Any
    config: Any
    live: bool
    cases: list[dict[str, Any]]
    dataset_path: Path
    dataset_payload: Any = None
    gate: RequestGate | None = None
    instrumented: Any = None
    embedding_provider: Any = None
    extra: dict[str, Any] = field(default_factory=dict)
    controlled: bool = False


def _suite_loop(context: SuiteContext):
    """Return (creating if needed) the run's persistent event loop."""
    loop = context.extra.get("event_loop")
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        context.extra["event_loop"] = loop
    return loop


def _run_suite_coroutine(context: SuiteContext, coroutine):
    """Run one suite coroutine on the run's persistent loop.

    A live provider owns one async HTTP client. Running each case with
    ``asyncio.run`` closes that loop while pooled connections remain bound to
    it, so the next case fails immediately when it reuses a stale connection.
    """
    return _suite_loop(context).run_until_complete(coroutine)


def _close_suite_context(context: SuiteContext | None) -> None:
    if context is None:
        return
    corpus = context.extra.pop("retrieval_corpus", None)
    if corpus is not None:
        directory, db, _dataset_ids = corpus
        try:
            db.close()
        finally:
            directory.cleanup()
    loop = context.extra.pop("event_loop", None)
    if loop is None:
        return
    try:
        client = getattr(context.provider, "client", None)
        close = getattr(client, "close", None)
        if callable(close) and not loop.is_closed():
            loop.run_until_complete(close())
    except Exception:
        pass
    finally:
        if not loop.is_closed():
            loop.close()
