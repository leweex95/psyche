# A2 architectural completion register

Persistent execution register for model-independent architecture. Deterministic
acceptance uses synthetic fixtures, controlled provider outputs, and local
embedding execution only. LLM semantic quality, physical voice, human/clinical
review, and provider-side retention remain separate gates. Frozen labels/prompts
and feature defaults are unchanged. Record evidence and commit IDs only after
verification; CI status is not acceptance of behavior beyond its tests.

## P0 — Architectural correctness

| ID | Work / dependencies | Acceptance criteria | Evidence / commit / blocker |
|---|---|---|---|
| P0-01 / A1-G1 | Forward migration; no dependency | All supported active-context statuses are accepted by schema/API; old records, sources, events preserved; each status writes/lists/restarts on encrypted storage. | Implemented; `test_active_context_status_migration_preserves_existing_sources_and_events`, `test_every_supported_active_context_status_round_trips`, Windows-only `test_every_active_context_status_persists_in_encrypted_storage`; focused gate passed (43 passed, Windows DPAPI path ran). Commit pending. |
| P0-02 | Longitudinal lifecycle; depends on typed relation contract | Enforce lifecycle/category compatibility; require explicit target IDs, valid user-message provenance, unambiguous transitions; incompatible/ambiguous targets fail closed. | Typed question lifecycle and stable-ID type compatibility added; source-only multi-target correction/removal now fails closed. Focused longitudinal/exploration gate passed (68 passed); full coverage/production-turn validation remains. Commit pending. |
| P0-03 | Memory eligibility and representation consistency; depends on source/provenance rules | Pending, rejected, quarantined, unsupported, or partially supported claims stay out of ordinary retrieval; correction/deletion transactions update sources, events, FTS, embeddings, profiles, proposals, summaries, context, and longitudinal derivatives; restart/recovery verified. | Partial-support test asserts retrieval exclusion before explicit review and inclusion after approval (`test_partial_support_is_persisted_as_downgraded_pending_candidate`); lifecycle suites cover correction/deletion representations separately. Cross-representation production deletion/restart matrix remains open. |
| P0-04 | Quarantine/review gate; depends on P0-03 | Ordinary retrieval excludes any claim requiring unresolved human review; explicit review is required before eligible status; test retrieval and prompt payload. | Not started; tests/commit/blocker to record. |

## P1 — Memory subsystem integration

| ID | Work / dependencies | Acceptance criteria | Evidence / commit / blocker |
|---|---|---|---|
| P1-01 | Bounded graph retrieval; depends on P0-02/03 | Retrieve only eligible, typed, reviewed relations within configured limits; include source provenance; no deterministic inference of psychological relationships. | Added opt-in one-hop graph expansion (`retrieval.graph_neighbors`, default 0); requires accepted controlled relation, approved endpoint, and extant source evidence. `test_graph_retrieval_is_opt_in_bounded_reviewed_typed_and_provenance_linked` passed. No inferred relation creation. |
| P1-02 | Consolidation/correction production paths; depends on P0-03/04 | Controlled outputs traverse actual worker/review/apply/correction persistence; atomic rollback, invalidation, idempotency, and restart are observed. | Existing component/integration evidence; close workflow gaps. |
| P1-03 | Natural longitudinal formation; depends on production turn path and provenance gates | Controlled structured provider responses on real orchestrator turns create source-linked longitudinal state; no preseeded longitudinal rows; correction/deletion/restart tested. | `test_production_turn_forms_source_linked_longitudinal_memory_without_preseeding` passes with one controlled response and restart; semantic model quality remains untested. |
| P1-04 | Real local embeddings; depends on local model availability | Actual local embedding execution validated across ingestion, retrieval, cache invalidation, correction, deletion, and restart with synthetic data; no cloud LLM. | Expanded opt-in `test_real_local_embeddings_cover_synthetic_memory_lifecycle`; run authorized but result pending. |
| P1-05 | E2E-01…E2E-12; depends on relevant P0/P1 contracts | Each plan item is passed, failed, skipped, environment-blocked, or not implemented with exact test evidence. Include audio ingestion and simulated voice turn. | E2E-03 and E2E-11 now have synthetic integration tests; remaining gaps and boundaries are tracked in `DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md`. |

## P2 — Runtime and privacy

| ID | Work / dependencies | Acceptance criteria | Evidence / commit / blocker |
|---|---|---|---|
| P2-01 | Local deletion dependencies; depends on P0-03 | Close supported app-local descendants; identify and document unsupported links, backups, exports, physical erasure, and provider copies without overclaiming. | Dependency matrix documents process-local caches, unlinked assistant replies/legacy state, audit-text retention, exports/backups, and provider copies as residuals. Physical erasure is not testable here; app-local cross-representation matrix remains. |
| P2-02 | Provider-independent capability/context limits | Explicit capability and input/output context-limit contracts; estimation labels and fail-closed behavior tested without cloud calls. | Provider-neutral capability fields and preflight limit enforcement added; optional `llm.max_context_tokens` defaults to unset to preserve behavior. UTF-8/3 estimate is approximate; providers currently declare unknown context windows. Unknown-window acceptance remains blocked on provider-published limits/tokenizer contracts. |
| P2-03 | Safe assembled-payload inspection | Inspect synthetic assembled provider payload on demand; redact secrets/sensitive content as designed; no persistent plaintext logging or real personal data. | `ConversationOrchestrator.inspect_last_request_payload` provides redacted content only by explicit opt-in, otherwise structure/counts; in-memory only, with no logging or persistence. Synthetic test added. |
| P2-04 | Runtime lifecycle/recovery | Startup, shutdown, cancellation, config errors, provider failure, and storage recovery validated with controlled fakes and deterministic integration tests. | Existing CLI/worker/voice cancellation, provider failure, and migration/restart tests plus new simulated voice integration; need consolidated E2E matrix and remaining recovery-path review. |

## Deferred / out of scope

- Semantic prompt optimization, frozen-label changes, model-quality acceptance, and
  cloud-provider evaluation are deferred until multi-provider evaluation
  infrastructure and separately authorized human labels are available.
- n8n is not part of this iteration. No personal data, clinical acceptance claims,
  regex-based psychological inference, or default-on feature changes.
- Physical microphone/headphone acceptance and independent human/clinical review
  cannot be closed by deterministic offline tests.

## Evidence log

| Date | Commit | Verification | Result / skips / blockers |
|---|---|---|---|
| 2026-12-02 | `a746b0f` | A1 local full gate: 477 passed, 1 skipped; GitHub `verify` passed. | Audit-only baseline; no production implementation. |
| A2 | Pending | Add focused and full offline gates, exact test IDs, platform, CI run, and skipped count after execution. | Do not claim a capability complete until acceptance evidence is recorded. |
