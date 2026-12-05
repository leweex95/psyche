# Provider architecture

## Request contract and routing

Production call sites build normalized `LLMRequest` values: role-tagged messages, operation, temperature/output budget, optional response schema, prompt version, timeout, request/correlation/workflow IDs and optional idempotency key. Adapters return normalized text/structured responses with model/usage/latency/finish metadata or stream events with terminal finish reason. Legacy `generate`/`stream`/`generate_structured` remain compatibility edges; orchestration uses the normalized contract. Errors are content-free and classified where known as provider, transport, server, rate limit, rejected request, capability, contract, timeout or cancellation; credentials, SDK bodies and psychological payloads are excluded.

`llm.provider` and `llm.model` set defaults. `llm.operations` can override provider, model, temperature, context/output budget, timeout, retry limit and cost for conversation, safety, extraction, verification and consolidation. Methodology selection is metadata in the conversation request, not another provider call. Configuration names environment variables, never secret values. Capability and configured context/output limits are checked before transport; output schemas are validated at invocation boundaries.

Context sizing is approximate (UTF-8 bytes / 3 plus message overhead), not provider tokenization. DeepSeek/OpenAI windows are unknown unless configured. `textgenhub.chatgpt` buffers, uses prompted JSON, has no streaming/JSON response mode, cannot enforce output-token limits or stop its underlying browser operation on cancellation, ignores temperature/token limits, and may print Node CLI logs. Its live behavior is unverified. VIO uses `VIO_BASE_URL`, `VIO_API_KEY`, `VIO_AGENT`; no endpoint/agent default, no other provider credential required. VIO streaming, JSON mode and retention remain unverified. Other adapter/capability declarations do not establish live service behavior.

## Failures, retries and routing

Timeout and cancellation are request-local at normalized boundaries; HTTP adapters also configure SDK timeout. Cancellation propagates for async HTTP. The blocking textgenhub worker can outlive cancellation of its await. Streaming must not retry after emitting deltas. Durable extraction does not layer transport retries over SDK retries; contract-correction retries are bounded, while provider/storage failures resume through the durable job budget. Unknown SDK retry counts remain unknown, not zero.

Safety uses a separate bounded structured pre-response request; it must route before ordinary generation/streaming. See [SAFETY.md](SAFETY.md). Provider failure classes and conservative fallback are acceptance concerns, not a basis for weakening safety.

## Adapter evidence and telemetry

OpenAI-compatible DeepSeek/OpenAI/VIO/generic endpoints are tested through the actual SDK with `httpx.MockTransport` (no network), covering generation, streaming, structured output, retries and correlation. `textgenhub` is tested with an injected worker callable; no logged-in browser/service was exercised. Adapter tests do not establish provider quality, retention, configured limits or live behavior. VIO endpoint/agent must be configured; streaming, JSON mode and retention are unverified.

Provider traces are bounded in-memory metadata. Optional `llm.evaluation_telemetry.enabled` persists allowlisted metadata to local SQLite; disabled by default and **not encrypted by this feature**. Fields may include operation, provider, requested/served model, IDs, estimated/reported usage, configured cost, latency, retry limit/count, timeout and status. Content, credentials and raw SDK errors are excluded. Exported identifiers and usage remain sensitive operational metadata. Costs are estimates only where rates are configured; per-call retry/usage fields may be unknown.

Workflow/correlation IDs default to ephemeral UUIDs; non-UUID caller IDs and evaluation run/case IDs are SHA-256 pseudonymized in exports. Workflow traces group turns with nested safety/extraction requests; standalone operations receive own IDs. Bump prompt-version labels with prompt changes. Per-request usage/model fields are isolated by async task; exact SDK retries may remain unknown.

## External execution boundary (design only)

No HTTP execution service or n8n workflow is implemented or authorized. Psyche must remain independently usable and own configuration, encryption, consent/privacy gates, session state and final writes. Any separately authorized design must treat orchestration as untrusted; do not public-bind by default, require TLS off loopback, use scoped credentials distinct from LLM keys, allow only named operations, and require caller request IDs. Idempotency is scoped to caller+operation; persist deduplication only if authorized and return original result for duplicate keys. Define accepted/running/succeeded/failed/cancelled states, safe errors, bounded timeouts/retries and explicit cancellation; propagate cancellation, while documenting that provider/browser work may not stop immediately. Readiness routes, if unauthenticated, must be content-free. Never place psychological content in logs, traces, errors or idempotency metadata. Do not retry state-changing work after uncertain commit.
