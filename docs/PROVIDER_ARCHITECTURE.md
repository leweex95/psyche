# Provider architecture and A5 boundary

## Runtime contract

- Production conversation, safety, extraction, verification, consolidation, and
  diagnostic call sites build and submit `LLMRequest`; normalized response and stream
  events are validated at the invocation boundary. `LLMRequest` carries role-tagged messages, operation, temperature/output budget,
  optional response model, prompt version, timeout, request/correlation/workflow IDs,
  and optional idempotency key. `LLMResponse` normalizes text or structured data,
  model/usage/latency/finish metadata. `LLMStreamEvent` carries deltas and a final
  finish-reason event with an explicit terminal marker. Legacy
  `generate`/`stream`/`generate_structured` remain for public compatibility and as
  adapter edges for existing fakes/callers; production orchestration uses the
  normalized contract.
- Provider failures are content-free and classified as provider, transport,
  server, rate limit, request rejected, capability, contract, timeout, or cancellation
  where the adapter can determine the class. SDK response bodies and credentials
  are not included in public errors.
- Cancellation propagates for async HTTP requests. Normalized request and stream
  boundaries enforce request-local timeout; HTTP adapters also configure SDK timeout.
  `textgenhub` runs a blocking browser call in a worker thread, so timeout/cancellation
  stops awaiting it but does not guarantee that the underlying browser operation stops.

## Routing and limits

`llm.provider` / `llm.model` are defaults. Optional `llm.operations` entries override
provider, model, temperature, output/context budget, request timeout, retry limit, or
cost for `conversation`, `safety`, `extraction`, `verification`, and `consolidation`.
Unset values inherit defaults. Methodology selection is metadata inside the same
conversation request, not an independent provider call or model route.

OpenAI-compatible endpoints can be registered without credentials in YAML; only the
environment variable *name* is configured:

```yaml
llm:
  provider: local-compatible
  model: support-model
  http_adapters:
    local-compatible:
      base_url: https://provider.example/v1
      key_env: SUPPORT_LLM_API_KEY
      provider_name: Support provider
      max_retries: 2
      context_window_tokens: 32000
      max_output_tokens: 4096
      streaming: incremental
      structured_output: native_json
      output_control: enforced
      cost_per_1k_input_tokens: 0.20
      cost_per_1k_output_tokens: 0.80
  operations:
    safety:
      provider: local-compatible
      model: safety-model
      request_timeout_seconds: 12
```

Capability declarations and configured context/output limits are checked before
transport on production normalized paths. Config validates operation names and provider
selections; configured provider/model/budget/temperature/timeout defaults are bound to
each operation. Structured outputs are validated against the declared Pydantic schema,
including legacy adapter results. Context estimates use UTF-8 bytes / 3 plus message overhead; this is not
provider tokenization. DeepSeek/OpenAI model windows remain unknown unless configured.
`textgenhub.chatgpt` is buffered, prompted-JSON, and cannot enforce output-token
limits; app context budgets are still preflighted. VIO remains deployment-configured
and its API compatibility, JSON mode, streaming, and retention are not live-verified.

## Adapter verification status

- DeepSeek, OpenAI, VIO, and generic configured endpoints use
  `OpenAICompatibleProvider`. `tests/unit/test_provider_config.py` sends generation,
  streaming, structured, retry, and concurrent requests through the actual OpenAI SDK
  HTTP transport with `httpx.MockTransport`; no network is used. It checks endpoint,
  headers, payload, response parsing, retry, and request-local trace correlation.
- `textgenhub.chatgpt` is tested through its injected callable/worker-thread path.
  The external logged-in browser and service are not exercised. No live provider call
  or semantic quality comparison is part of A4.
- OpenAI SDK retry limits are configurable and exercised with a controlled 503 then
  success. The SDK does not expose a stable per-call retry count, so `retry_count` is
  null where unknown; the trace reports configured `retry_limit`. Streaming cannot
  safely retry after a delta is delivered. Durable extraction does not add transport
  retries on top of SDK retries: correctable structured-contract failures may retry
  in-invocation, while provider/storage failures defer to explicit job resume within
  the durable attempt budget. Textgenhub's `max_trials` is package-specific and actual
  retries are unavailable to the adapter.

## Observability and privacy

`ProviderBundle` collects a bounded in-memory trace by default and exposes
`export_traces()`; `ConversationOrchestrator.export_provider_traces()` is the
conversation-level accessor. Explicit `llm.evaluation_telemetry.enabled: true` plus a
local path opts into a bounded SQLite metadata sink; it is disabled by default and does
not transmit data. Export fields are an allowlist: operation, provider,
requested/served model, prompt version, IDs, estimated/reported usage, configured
cost estimate, latency, retry limit/count, timeout, finish reason, contract failure,
and status. Prompt/response text, psychological content, secrets, and raw SDK errors
are excluded. Persisted telemetry is metadata-only, not encrypted by this feature and
not appropriate for prompt/response or personal data. Costs are only computed when rates
are configured; estimated tokens/cost are marked as such. Per-request response fields
are isolated by async task to avoid cross-request usage/model attribution races.

Workflow and correlation IDs are ephemeral UUIDs by default; non-UUID caller IDs are
SHA-256 pseudonymized in trace export. Evaluation run/case IDs are also pseudonymized.
A workflow trace groups a
conversation turn and nested safety/extraction requests; standalone operations receive
their own IDs. Prompt versions are metadata labels and must be bumped with prompt
changes; the extraction and verification versions use their existing constants.

## A5 external execution contract — design only

No HTTP service or n8n workflow is implemented. Psyche must remain independently
usable. Any future execution endpoint should preserve these boundaries:

- Treat n8n as an untrusted orchestrator, not a provider or data store. Psyche owns
  configuration, encryption, consent/privacy gates, session state, and final writes.
- Authenticate every request with a dedicated scoped service credential; never reuse
  LLM credentials. Require TLS for non-loopback connections, avoid public binding by
  default, rotate credentials, and reject unauthenticated health/operation routes
  except explicitly content-free readiness checks.
- Require a caller request ID and operation allowlist. Accept an idempotency key scoped
  to caller + operation; persist deduplication only if the product authorizes the
  required durable metadata. Return the original result for a duplicate key rather
  than running a second state-changing workflow.
- Define accepted/running/succeeded/failed/cancelled states, safe error codes, bounded
  timeouts/retries, and explicit cancellation. Propagate cancellation to active work;
  document that provider/browser operations may not stop immediately. Do not retry a
  non-idempotent operation after an uncertain commit.
- Keep request/response psychological content out of orchestration logs, traces,
  error bodies, and idempotency metadata. Return only the minimum result required by
  the caller and keep all content local to the authenticated Psyche boundary.

This contract is preparatory; endpoint authentication, durable idempotency, external
cancellation, and n8n workflow execution remain unimplemented and require a separate
A5 iteration.
