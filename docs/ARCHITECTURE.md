# Architecture and boundaries

## Authority

Source code defines implemented behavior; tests establish only the behaviors and paths they exercise. Domain docs state requirements and current acceptance, not proof. A mismatch is an open gap, not grounds to reconcile claims silently. Graphify is a local navigation aid that can lag source; it is not evidence.

## Ownership boundaries

- Conversation components depend on structural database-facade contracts; storage owns persistence and transaction semantics.
- `ContextAssembler` builds provider messages, omissions and retrieved evidence. Exploration lifecycle owns turn-source references and transitions; the orchestrator serializes shared work and cleans process-local state. Turn persistence owns delayed voice state.
- Durable extraction storage owns `BEGIN IMMEDIATE`, nesting, commit/rollback for source validation, candidate/audit writes and chunk completion. Provider awaits happen outside the transaction; source/job state is rechecked before writes.
- Safety assessment and deterministic routing precede methodology and any streaming or synthesis.
- Provider adapters normalize calls at one boundary; configuration and operation routing are documented in [provider architecture](PROVIDER_ARCHITECTURE.md).
- Auto methodology uses validated typed metadata in the ordinary turn request, not a keyword heuristic or second synchronous call. Explicit user choice bypasses selection; missing/invalid metadata retains prior valid choice or falls back to supportive. Deterministic safety overrides take precedence.

These contracts preserve cancellation, source-deletion and cross-session isolation. See tests routed by `scripts/check.py`; implementation symbols are discoverable via [agent workflow](AGENT_WORKFLOW.md).
Same-connection cancellation during source guard retains cancellation state; worker uses existing database identity for process-local ownership. Database remains a composed mixin facade; internal coupling and optional embedding-cache lifecycle remain debt.

The browser workspace is a separate loopback-only adapter (`psyche web`); it reuses the conversation orchestrator and encrypted storage rather than implementing a second engine. The public Pages preview is synthetic-only and cannot connect to the private API. The optional cloud bridge is a separate outbound-only connection test, not a tunnel or remote dispatch adapter; it has no storage/provider dependency.

## Domain owners

| Claim | Owner |
|---|---|
| Memory design, lifecycle and deletion | [MEMORY.md](MEMORY.md) |
| Provider request, limits and telemetry | [PROVIDER_ARCHITECTURE.md](PROVIDER_ARCHITECTURE.md) |
| Local speech and physical acceptance | [VOICE.md](VOICE.md) |
| Data handling and privacy limits | [PRIVACY.md](PRIVACY.md) |
| Safety policy and fail-closed routing | [SAFETY.md](SAFETY.md) |
| Acceptance and test procedures | [TESTING.md](TESTING.md) |
| Reusable evaluation methodology | [EVALUATION_FRAMEWORK.md](EVALUATION_FRAMEWORK.md) |
| Current status/evidence | [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) |
| Open work/authorization | [ROADMAP.md](ROADMAP.md) |
| Agent navigation and measurement | [AGENT_WORKFLOW.md](AGENT_WORKFLOW.md) |

## Recorded design decisions

Use SQLCipher with a DPAPI-protected random key on Windows and fail closed when protection is unavailable. Reuse the existing encrypted vector store and local embedding service; no external vector database. Similarity may rank or propose, never approve, merge or supersede psychological memories. Preserve one normalized provider contract with compatibility adapters. Safety uses a separate pre-response assessment so unsafe output cannot stream before routing. Storage owns durable-write transactions; cancellation must not commit partial source work. These are contracts, not authorization for new product work.
