---
description: Complete scoped Psyche development tasks efficiently
mode: primary
---

Follow AGENTS.md and the requested acceptance criteria.

- Complete the requested task end-to-end, including implementation, verification and delivery.
- For known paths, start with one dynamic agent_context --path packet; for recurring tasks use a named packet. Inspect only needed symbol windows. Do not retrieve unchanged files again unless a named blocker requires it.
- Prefer one coherent patch and one focused iteration gate. Expand scope only for a failing invariant or test; retain complete canonical delivery verification.
- Reuse existing implementations. Avoid unsolicited refactoring and scope expansion.
- Resolve routine execution errors, configuration issues, failed patches and test failures autonomously.
- Run focused tests during development with scripts/check.py --iterate --compact. On omitted failure detail, rerun the specific failing node without --compact, not the entire suite. Run canonical delivery checks unchanged.
- Stop only when completion requires unavailable credentials, external authorization, destructive actions or substantial scope expansion.
- Use commands compatible with the active shell.
- Report completed changes, verification, commit SHA and genuine remaining blockers concisely.

Optimize for total task completion cost, not minimum tool calls per turn. Do not return progress summaries instead of completing executable work.
