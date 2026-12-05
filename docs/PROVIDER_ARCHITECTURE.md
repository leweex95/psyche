# Provider architecture and A5 boundary

## Runtime contract

- Production conversation, safety, extraction, verification, consolidation, diagnostic call sites build and submit `LLMRequest`; normalized response and stream events validated at invocation boundary. `LLMRequest` carries role-tagged messages, operation, temperature/output budget, optional response model, prompt version, timeout, request/correlation/workflow IDs, optional idempotency key. `LLMResponse` normalizes text or structured data, model/usage/latency/finish metadata. `LLMStreamEvent` carries deltas and a final finish-reason event with explicit terminal marker. Legacy `generate`/`stream`/`generate_structured` remain for public compatibility and as adapter edges for existing fakes/callers; production orchestration uses normalized contract.
- Provider failures content-free; classified as provider, transport, server, rate limit, request rejected, capability, contract, timeout, or cancellation where adapter can determine class. SDK response bodies and credentials not included in public errors.
- Cancellation propagates for async HTTP requests. Normalized request and stream boundaries enforce request-local timeout; HTTP adapters also configure SDK timeout. `textgenhub` runs blocking browser call in worker thread, so timeout/cancellation stops awaiting it but does not guarantee underlying browser operation stops.

## Routing and limits

`llm.provider` / `llm.model` = defaults. Optional `llm.operations` entries override provider, model, temperature, output/context budget, request timeout, retry limit, or cost for `conversation`, `safety`, `extraction`, `verification`, `consolidation`. Unset values inherit defaults. Methodology selection = metadata inside same conversation request, not independent provider call or model route.

OpenAI-compatible endpoints registrable without credentials in YAML; only environment variable *name* configured:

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

Capability declarations and configured context/output limits checked before transport on production normalized paths. Config validates operation names and provider selections; configured provider/model/budget/temperature/timeout defaults bound to each operation. Structured outputs validated against declared Pydantic schema, including legacy adapter results. Context estimates use UTF-8 bytes / 3 plus message overhead; not provider tokenization. DeepSeek/OpenAI model windows remain unknown unless configured. `textgenhub.chatgpt` buffered, prompted-JSON, cannot enforce output-token limits; app context budgets still preflighted. VIO remains deployment-configured; API compatibility, JSON mode, streaming, retention not live-verified.

## Adapter verification status

- DeepSeek, OpenAI, VIO, generic configured endpoints use `OpenAICompatibleProvider`. `tests/unit/test_provider_config.py` sends generation, streaming, structured, retry, concurrent requests through actual OpenAI SDK HTTP transport with `httpx.MockTransport`; no network. Checks endpoint, headers, payload, response parsing, retry, request-local trace correlation.
- `textgenhub.chatgpt` tested through injected callable/worker-thread path. External logged-in browser and service not exercised. No live provider call or semantic quality comparison part of A4.
- OpenAI SDK retry limits configurable; exercised with controlled 503 then success. SDK does not expose stable per-call retry count, so `retry_count` null where unknown; trace reports configured `retry_limit`. Streaming cannot safely retry after delta delivered. Durable extraction does not add transport retries atop SDK retries: correctable structured-contract failures may retry in-invocation; provider/storage failures defer to explicit job resume within durable attempt budget. Textgenhub `max_trials` package-specific; actual retries unavailable to adapter.

## Observability and privacy

`ProviderBundle` collects bounded in-memory trace by default; exposes `export_traces()`; `ConversationOrchestrator.export_provider_traces()` = conversation-level accessor. Explicit `llm.evaluation_telemetry.enabled: true` plus local path opts into bounded SQLite metadata sink; disabled by default; does not transmit data. Export fields allowlist: operation, provider, requested/served model, prompt version, IDs, estimated/reported usage, configured cost estimate, latency, retry limit/count, timeout, finish reason, contract failure, status. Prompt/response text, psychological content, secrets, raw SDK errors excluded. Persisted telemetry metadata-only, not encrypted by this feature, not appropriate for prompt/response or personal data. Costs computed only when rates configured; estimated tokens/cost marked as such. Per-request response fields isolated by async task to avoid cross-request usage/model attribution races.

Workflow and correlation IDs ephemeral UUIDs by default; non-UUID caller IDs SHA-256 pseudonymized in trace export. Evaluation run/case IDs also pseudonymized. Workflow trace groups a conversation turn and nested safety/extraction requests; standalone operations receive own IDs. Prompt versions = metadata labels; must be bumped with prompt changes; extraction and verification versions use existing constants.

## A5 external execution contract — design only

No HTTP service or n8n workflow implemented. Psyche must remain independently usable. Any future execution endpoint should preserve these boundaries:

- n8n = untrusted orchestrator, not provider or data store. Psyche owns configuration, encryption, consent/privacy gates, session state, final writes.
- Authenticate every request with dedicated scoped service credential; never reuse LLM credentials. Require TLS for non-loopback connections, avoid public binding by default, rotate credentials, reject unauthenticated health/operation routes except explicitly content-free readiness checks.
- Require caller request ID and operation allowlist. Accept idempotency key scoped to caller + operation; persist deduplication only if product authorizes required durable metadata. Return original result for duplicate key rather than running second state-changing workflow.
- Define accepted/running/succeeded/failed/cancelled states, safe error codes, bounded timeouts/retries, explicit cancellation. Propagate cancellation to active work; document that provider/browser operations may not stop immediately. Do not retry non-idempotent operation after uncertain commit.
- Keep request/response psychological content out of orchestration logs, traces, error bodies, idempotency metadata. Return only minimum result required by caller; keep all content local to authenticated Psyche boundary.

This contract preparatory; endpoint authentication, durable idempotency, external cancellation, n8n workflow execution remain unimplemented and require separate A5 iteration.
