# A2/A3 architectural acceptance register

Persistent execution register for model-independent architecture. Deterministic
acceptance uses synthetic fixtures, controlled provider outputs, and local
embedding execution only. LLM semantic quality, physical voice, human/clinical
review, and provider-side retention remain separate gates. Frozen labels/prompts
and feature defaults are unchanged. Record evidence and commit IDs only after
verification; CI status is not acceptance of behavior beyond its tests.

## P0 — Architectural correctness

| ID | Work / dependencies | Acceptance criteria | Evidence / commit / blocker |
|---|---|---|---|
| P0-01 / A1-G1 | Forward migration; no dependency | All supported active-context statuses are accepted by schema/API; old records, sources, events preserved; each status writes/lists/restarts on encrypted storage. | Passed on Windows: `test_active_context_status_migration_preserves_existing_sources_and_events`, `test_every_supported_active_context_status_round_trips`, `test_every_active_context_status_persists_in_encrypted_storage`; included in the full offline gate. |
| P0-02 | Longitudinal lifecycle; depends on typed relation contract | Enforce lifecycle/category compatibility; require explicit target IDs, valid user-message provenance, unambiguous transitions; incompatible/ambiguous targets fail closed. | Passed for deterministic contracts: typed question transitions, stable-ID type checks, ambiguous source-only removal/correction rejection, plus `test_production_multisession_longitudinal_answer_correction_and_deletion` across fresh DB/orchestrator instances. Semantic correctness of controlled provider labels is not established. |
| P0-03 | Memory eligibility and representation consistency; depends on source/provenance rules | Pending, rejected, quarantined, unsupported, or partially supported claims stay out of ordinary retrieval; correction/deletion transactions update supported descendants; restart/recovery verified. | Passed for supported app-local descendants: `test_source_deletion_preserves_independently_supported_memory_then_purges_derivatives`, `test_source_deletion_invalidates_only_dependencies_that_cite_deleted_evidence`, `test_restarted_encrypted_memory_state_assembles_only_approved_context`, embedding correction/deletion, summary/context/longitudinal/job tests. Independent provenance is preserved and the post-delete assembled prompt is checked. Residuals are listed in `MEMORY_DEPENDENCY_MATRIX.md` (unlinked assistant replies/state, process-local objects, audit text, exports/backups/provider copies, physical erasure). |
| P0-04 | Quarantine/review gate; depends on P0-03 | Ordinary retrieval excludes any claim requiring unresolved human review; explicit review is required before eligible status; test retrieval and prompt payload. | Passed: `test_quarantined_claim_is_absent_from_retrieval_and_assembled_prompt` verifies omission before explicit approval and inclusion after approval; `test_quarantined_claim_cannot_be_retrieved_related_or_consolidated` verifies retrieval/consolidation exclusion. |

## P1 — Memory subsystem integration

| ID | Work / dependencies | Acceptance criteria | Evidence / commit / blocker |
|---|---|---|---|
| P1-01 | Bounded graph retrieval; depends on P0-02/03 | Retrieve only eligible, typed, reviewed relations within configured limits; include source provenance; no deterministic inference of psychological relationships. | Passed: `test_graph_retrieval_is_opt_in_bounded_reviewed_typed_and_provenance_linked` covers opt-in bounds, accepted typed edges, source provenance, seed ranking, duplicate-neighbor suppression, invalidation, ineligible endpoints, and unused neighbor capacity. Default remains 0. |
| P1-02 | Consolidation/correction production paths; depends on P0-03/04 | Controlled outputs traverse classification/review/apply/correction persistence; atomic rollback, invalidation, idempotency, and restart are observed. | Passed for deterministic workflow: `test_text_e2e_import_review_correct_recall_and_delete` now includes controlled classification, explicit review/apply, relation invalidation on source deletion, and restart; `test_consolidation_apply_rolls_back_and_restarts_atomically` injects failure and verifies rollback then successful restart. No semantic classification acceptance. |
| P1-03 | Natural longitudinal formation; depends on production turn path and provenance gates | Controlled structured provider responses on real orchestrator turns create source-linked state without preseeded rows; multi-session answers, corrections, transitions, deletion and restart are tested. | Passed for architecture: `test_production_multisession_longitudinal_answer_correction_and_deletion` and existing source-linked production-turn tests cover formation, typed answer/lifecycle transitions, correction, source deletion, and fresh-DB recovery. Semantic model quality remains untested; default remains off. |
| P1-04 | Real local embeddings; depends on local model availability | Actual local embedding execution validated across ingestion, retrieval, cache invalidation, correction, deletion, and restart with synthetic data; no cloud LLM. | Passed separately on Windows/Python 3.13 with explicit opt-in: `PSYCHE_RUN_LOCAL_EMBEDDING_TESTS=1 python -m pytest tests/integration/test_local_embeddings.py` → 1 passed using the actual local multilingual model and synthetic SQLCipher/DPAPI storage. This does not establish semantic retrieval quality. |
| P1-05 | E2E-01…E2E-12; depends on relevant P0/P1 contracts | Each plan item has a scoped status and exact test evidence, including synthetic audio ingestion and simulated voice turn. | Executed matrix is in `DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md`. All 12 deterministic scenarios pass within stated scope; explicit residual blockers include cross-process extraction ownership, malformed/large import breadth, provider tokenizer/window unknowns, real STT/TTS hardware, semantic quality, and unsupported deletion descendants. |
| P1-06 / A3 | Integrated product path; depends on P0/P1 lifecycle contracts | 100 synthetic sessions through production conversation, extraction/review, embeddings/retrieval, consolidation, correction, deletion, restart, and controlled-provider failure/recovery paths; bounded resource measurements. | Passed on Windows/SQLCipher in `test_a3_integrated_product_acceptance_100_sessions` for both controlled structured-output shapes and `test_a3_provider_failure_interruption_restart_and_worker_shutdown`. Exact measurements and scope are in `DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md`; no semantic/model-quality acceptance. |

## P2 — Runtime and privacy

| ID | Work / dependencies | Acceptance criteria | Evidence / commit / blocker |
|---|---|---|---|
| P2-01 | Local deletion dependencies; depends on P0-03 | Close supported app-local descendants; identify unsupported links, backups, exports, physical erasure, and provider copies without overclaiming. | Supported deletion matrix passed in Windows integration tests, including independently supported memory/prompt preservation and relation/proposal/profile/embedding/summary/context/longitudinal/job invalidation. Unsupported descendants and process-local caches remain explicitly listed in `MEMORY_DEPENDENCY_MATRIX.md`; physical erasure and provider copies are not verifiable here. |
| P2-02 | Provider-independent capability/context limits | Explicit capability and input/output context-limit contracts; estimation labels and fail-closed behavior tested without cloud calls across applicable controlled generation paths. | Passed for OpenAI-compatible `generate`, `stream`, and fixed-budget structured paths: adapter preflight enforces configured/provider-declared limits before transport; `test_declared_provider_context_limit_blocks_all_openai_generation_paths`. Textgenhub has no controllable output budget and provider/model windows remain unknown; UTF-8/3 is approximate, so provider-specific window acceptance remains blocked. Default config remains unset. |
| P2-03 | Safe assembled-payload inspection | Inspect synthetic assembled provider payload on demand; no persistent plaintext logging or real personal data. | `inspect_last_request_payload` omits content by default and is ephemeral; `test_payload_inspection_is_ephemeral_redacted_and_content_opt_in` passes. Credential redaction is not personal-data anonymization; opted-in content can contain personal text and must remain local/not be logged or transmitted. |
| P2-04 | Runtime lifecycle/recovery | Startup, shutdown, cancellation, config errors, provider failure, and storage recovery validated with controlled fakes and deterministic integration tests. | A3 additionally injects a provider failure/retry, cancels an in-flight job, reopens SQLCipher storage, recovers the abandoned job through worker startup, and drains/releases worker ownership on shutdown. Cross-process extraction leasing, synchronous invalidation of already-held orchestrator objects, physical devices, and Python 3.12 acceptance remain unsupported/separate gates. |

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
| A2 follow-up | `2d43d76`; CI run `46933894210` passed | Windows / Python 3.13.9; focused modified-test sweep: 81 passed; final offline gate: 496 passed, 1 skipped, with ruff, compileall, and whitespace checks passing; authorized local-embedding opt-in: 1 passed (synthetic SQLite fixture, not SQLCipher). GitHub Actions `verify` passed for `2d43d76`; acceptance-record follow-up is documentation-only. | Do not claim A2 complete: documented blockers remain, even when deterministic scoped scenarios pass. |
| 2026-12-02 | `1f97e5b`; A3 CI not yet registered | Windows / Python 3.13.9; A3 acceptance: 3 passed; focused modified-test sweep: 51 passed, 1 opt-in test skipped; full offline gate: 499 passed, 1 skipped; ruff, compileall, whitespace checks passed; authorized local-embedding SQLCipher opt-in: 1 passed. | Python 3.12 is installed locally but has no test dependencies; its matrix result is pending. GitHub has not created a run/check for `1f97e5b`, so the older green run is not evidence for this commit. |
