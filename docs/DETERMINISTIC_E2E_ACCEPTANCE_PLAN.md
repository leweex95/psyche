# Deterministic end-to-end acceptance plan

## Purpose and constraints

Provide a repeatable, offline acceptance route for cross-component contracts using
synthetic text, `tmp_path`, injected providers, and scripted embeddings. This plan
does not establish LLM semantics, clinical quality, physical voice, secure erasure,
or provider behavior. Never use personal essays/transcripts/databases. Do not run
live-provider or opt-in real-embedding modes without separate authorization.

The existing broad baseline is
`tests/integration/test_text_e2e_workflow.py::test_text_e2e_import_review_correct_recall_and_delete`.
It is Windows-only because it uses SQLCipher/DPAPI and is provider/prompt injected.
Most individual acceptance checks below already have narrower tests; the plan
distinguishes existing integration coverage from new coverage needed.

## Acceptance sequence

| ID | Synthetic scenario and observable pass condition | Existing evidence / gap |
|---|---|---|
| E2E-01 Start, persist, restart, resume, end | New session stores the user and delivered assistant turn; EOF leaves it active; a fresh CLI/DB instance resumes with prior history; explicit end completes session and stores linked extractive recap. | `test_cli_sessions.py::test_cli_session_can_start_leave_open_resume_and_end`; `test_text_e2e_workflow.py`. Real keyboard/terminal interaction is separate M1 gate. |
| E2E-02 Optional text import → review → use | Hash deduplicates source; imported text creates pending source-span candidates; user approves/corrects; only approved corrected memory appears in assembled provider context; source chronology/span remain inspectable. | Broad path in `test_text_e2e_workflow.py`; expand malformed/large/encoding and duplicate-source cases. |
| E2E-03 Audio consent and local transcript contract | Inject a local transcriber with timestamped segments; refusal creates no DB source; confirmation stores transcript/segments and linked pending candidates; no raw audio enters storage/provider payload. | `tests/integration/test_audio_voice_workflows.py::test_audio_import_consent_transcript_segments_and_candidate_provenance` uses synthetic audio bytes and a fake local transcriber. SQLite fixture does not establish encryption or real STT. |
| E2E-04 Delivered-turn durable extraction | With async flag on, successful completed/delivered text turn creates one exact-message job; candidate remains pending; interruption, blank/failed response, duplicate delivery, or cloud-off creates no job. | `test_async_conversation_extraction.py` covers these contracts with scripted provider; not semantic quality. |
| E2E-05 Retry and restart recovery | Fail a chunk then retry within cap; restart abandoned job with exact source IDs; idempotent rerun creates no duplicate evidence; permanent failure is visible and source transcript remains. | `test_durable_extraction.py`, `test_async_conversation_extraction.py`; cross-process workers are explicitly unsupported. |
| E2E-06 Review/correction/consolidation | Rejected candidate does not resurface from same source-span; correction creates a version and invalidates derivative vectors/profile/proposals; relation/consolidation applies only after explicit user review. | `test_memory_lifecycle.py`, `test_memory_consolidation.py`, `test_memory_evidence.py`; semantic correctness remains outside deterministic pass criteria. |
| E2E-07 Context/retrieval boundary | Only approved memories enter retrieval; status/provenance/source label preserved; lexical fallback works when embedding is absent/fails; all context blocks respect budgets without truncating safety policy or records. | `test_memory_retriever.py`, `test_orchestrator.py`, `test_context_budget_atomic.py`; no provider-tokenizer/window assertion. |
| E2E-08 Cross-session lifecycle | Explicit active context and longitudinal items survive restart and appear only when eligible; lifecycle transitions cite a user message; closed/rejected/deleted items do not reappear through normal retrieval. | `test_active_context.py` covers all supported statuses, migration preservation, and encrypted-storage round trips; `test_longitudinal_memory_lifecycle.py::test_production_turn_forms_source_linked_longitudinal_memory_without_preseeding` covers controlled production-turn formation/restart; lifecycle and retrieval suites cover exclusions. |
| E2E-09 Deletion propagation | Delete one source; remove only unsupported descendants; preserve independently supported memory; invalidate FTS/vector/profile/summary/context/longitudinal/job derivatives; restart and verify deleted content is absent from search and assembled prompt. | Selected cases in `test_memory_lifecycle.py`, `test_active_context.py`, `test_longitudinal_memory_lifecycle.py`, encrypted storage integration. Use `MEMORY_DEPENDENCY_MATRIX.md` to mark unsupported paths, not assume completeness. |
| E2E-10 Encryption/failure boundary | Open synthetic encrypted DB, verify plaintext SQLite cannot read marker, WAL/FTS/sidecar checks pass, restart succeeds, wrong DPAPI key fails closed. | `test_encrypted_storage_plaintext.py`; Windows only. Does not prove OS-wide or secure-erasure properties. |
| E2E-11 Voice-turn simulation | Generated PCM and fake adapters exercise capture→transcript→shared orchestrator→stream→TTS→playback; interruption persists only fully consumed sentences and next captured turn survives. | `tests/integration/test_audio_voice_workflows.py::test_simulated_voice_turn_uses_shared_orchestrator_and_persists_after_playback` validates the completed path with fakes; `tests/unit/test_voice_primitives.py` covers interruption components. No physical acceptance. |
| E2E-12 Configuration and cloud gate | Invalid declared config fails validation; cloud-off prevents provider construction for start/resume/extraction; no credential is printed; declared environment overrides are deterministic. | `tests/unit/test_config.py`, `test_provider_config.py`, `test_cli_sessions.py`; no general provider capability discovery. |

## Execution and reporting

1. Use synthetic fixtures under pytest `tmp_path`; inject fake conversation,
   extraction, verification, embedding, audio, and clock dependencies.
2. Run focused existing targets through `python scripts/check.py` per
   `docs/AGENT_MAP.md`; then run the full gate once before a change is reported.
   The Windows SQLCipher paths must execute on Windows; a skipped test is not a
   pass.
3. Record each item as **passed**, **failed**, **skipped/environment-blocked**, or
   **not implemented**. Include interpreter/platform, commit, test IDs, fake/live
   status, and skipped count. Do not combine scripted provider output with semantic
   acceptance.
4. Keep semantic evaluation separate: use frozen synthetic/held-out labels,
   independent human adjudication, and a multi-provider evaluation harness before
   any semantic optimization. R3.3/4V.R defects remain acceptance requirements.
5. Python 3.12 is covered by the Windows CI matrix (run `46946252458`); physical
   voice, interactive terminal, broader security/privacy review, and
   human/clinical review remain separate gates. No deterministic suite substitutes.

## A2 execution matrix — 2026-12-02

Status is scoped to deterministic behavior exercised by synthetic fixtures and
controlled providers. “Passed” does not imply semantic/model-quality acceptance.

| ID | Status | Executed evidence | Remaining boundary |
|---|---|---|---|
| E2E-01 | Passed | `test_cli_session_can_start_leave_open_resume_and_end`; `test_text_e2e_import_review_correct_recall_and_delete` | Physical keyboard/terminal interaction remains separate. |
| E2E-02 | Passed (scoped) | `test_text_e2e_import_review_correct_recall_and_delete` covers import, source-linked extraction, explicit review, correction, retrieval and deletion. | Malformed/large-file/encoding breadth is not fully covered. |
| E2E-03 | Passed (synthetic adapter) | `test_audio_import_consent_transcript_segments_and_candidate_provenance` | No real STT accuracy, hardware, or encrypted-audio acceptance; raw audio is not persisted. |
| E2E-04 | Passed | `test_delivered_turn_enqueues_without_waiting_for_semantic_extraction`; `test_duplicate_voice_delivery_enqueues_one_job_and_interruption_enqueues_none`; provider-failure checks | Controlled provider output only; no extraction semantic acceptance. |
| E2E-05 | Passed (single-process scope) | `test_retry_recovers_after_successful_chunks`; `test_abandoned_running_recovery`; `test_restart_resumes_abandoned_job_with_exact_message_provenance`; deletion-during-provider-await checks | Cross-process leases/ownership are unsupported; do not run overlapping processes against one DB. |
| E2E-06 | Passed (controlled output) | `test_text_e2e_import_review_correct_recall_and_delete`; `test_consolidation_apply_rolls_back_and_restarts_atomically`; `test_apply_relationship_and_invalidation` | Classification correctness is not established by scripted output. |
| E2E-07 | Passed (deterministic scope) | `test_quarantined_claim_is_absent_from_retrieval_and_assembled_prompt`; `test_graph_retrieval_is_opt_in_bounded_reviewed_typed_and_provenance_linked`; context-budget and retrieval tests | No common provider tokenizer/window contract; estimates are labeled approximations. |
| E2E-08 | Passed (default-off longitudinal path) | `test_every_supported_active_context_status_round_trips`; `test_every_active_context_status_persists_in_encrypted_storage`; `test_production_multisession_longitudinal_answer_correction_and_deletion` | Semantic quality of provider-authored updates is outside this gate; longitudinal remains default-off. |
| E2E-09 | Passed for supported app-local descendants | `test_source_deletion_preserves_independently_supported_memory_then_purges_derivatives`; `test_source_deletion_invalidates_only_dependencies_that_cite_deleted_evidence`; `test_restarted_encrypted_memory_state_assembles_only_approved_context`; longitudinal/job/summary deletion tests | Process-local objects, unlinked assistant replies/legacy state, audit text, exports/backups, provider copies and physical erasure remain unsupported or unverified; see `MEMORY_DEPENDENCY_MATRIX.md`. |
| E2E-10 | Passed (Windows/DPAPI) | `test_encrypted_database_content_is_not_readable_as_plaintext_sqlite`; `test_database_wal_fts_and_sidecars_do_not_expose_synthetic_content`; `test_database_fails_safely_with_a_different_dpapi_protected_key` | Does not establish OS temp/crash-dump/backup security or secure erasure. |
| E2E-11 | Passed (simulated adapters) | `test_simulated_voice_turn_uses_shared_orchestrator_and_persists_after_playback`; `tests/unit/test_voice_primitives.py` interruption checks | No physical microphone, speaker, STT or TTS acceptance. |
| E2E-12 | Passed (declared config/provider contracts) | `test_cloud_processing_disabled_blocks_start_and_resume`; `tests/unit/test_provider_config.py`; config override tests | Textgenhub cannot enforce token output limits; provider-declared windows are unknown; no live provider call was made. |

The focused Windows integration sweep passed **167 tests** before the final test
additions; the A2 modified-test sweep passed **81 tests**, and the A2 full offline
gate passed **496 tests with 1 skipped**. The A3 focused sweep passed **51 tests
with 1 opt-in test skipped**; the canonical full offline gate then passed **499
tests with 1 skipped** (Ruff, compileall, and whitespace checks passed). Its three
acceptance cases passed separately. The authorized local-embedding opt-in passed
on synthetic SQLCipher/DPAPI storage (1 passed). Commit and current CI status are
recorded in `DEVELOPMENT_CHECKLIST.md`; no Actions run is yet registered for the
A3 commit, so its CI matrix remains pending. These results
are deterministic architectural evidence, not semantic/model-quality, clinical,
human-review, physical-voice, or complete product acceptance.

## A3 integrated product acceptance — 2026-12-02

The current CI gate runs 100 sessions with the structured response-model adapter
for capacity and eight sessions with the mapping adapter for format compatibility.
Both cases exercise selective retrieval, consolidation, correction, source deletion,
and restart against encrypted storage. The table below records the original
two 100-session runs as historical capacity evidence.

`tests/integration/test_product_memory_lifecycle.py` uses synthetic messages,
SQLCipher/DPAPI under `tmp_path`, a controlled conversation/extraction provider,
and deterministic token-hash vectors. It exercises 100 production orchestrator
turns, durable extraction, explicit memory approval, embedding persistence and
retrieval, controlled consolidation/review/apply, correction, source deletion,
fresh-handle payload invalidation, restart, and a separately injected provider
failure/interruption/restart/worker-shutdown path. The original measurements below
used 100 sessions per adapter. Synthetic vectors and controlled responses
establish deterministic workflow coverage.

| Controlled provider | Sessions | Storage growth | Retrieval p95 | Peak `tracemalloc` | Max context UTF-8 | Conversation calls | Extraction calls | Failures / approved duplicates |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Response model | 100 | 499,712 B | 26.470 ms | 1,258,446 B | 6,969 B | 101 | 100 | 0 / 0 |
| Mapping | 100 | 499,712 B | 25.804 ms | 1,033,210 B | 6,969 B | 101 | 100 | 0 / 0 |

Both runs met test limits: p95 retrieval <250 ms, context <128 KiB, traced peak
<128 MiB, and storage growth <8 MiB. The resilience test injected one controlled
provider failure (one failed call followed by one explicit job-resume call), then
cancelled an in-flight job, reopened the encrypted database, recovered the abandoned
job on worker startup, and drained/released worker ownership at shutdown. The local
multilingual embedding opt-in separately passed its synthetic SQLCipher ingestion/retrieval/correction/
deletion/restart lifecycle (1 passed). Measurements are local test-run samples,
not production capacity or service-level guarantees.

CI run `46946252458` passed the full Windows gate for exact SHA
`9f1617d4bab2155fa3ce0c8ca3f602808dde3cdd` on Python 3.12 and 3.13. This verifies
the automated runtime/test matrix, not keyboard-driven CLI acceptance. A3 does
not close Milestone 4 or POC acceptance: live provider/model quality,
human/clinical review, physical voice, cross-process worker leasing, and
documented deletion/privacy gaps remain separate blockers.

## A4.2 standalone product-maturity validation — 2026-12-03

The A4.2 validation reuses the A3 controlled 100-session SQLCipher workflows and
the production multi-session longitudinal answer/correction/deletion test. The
new opt-in benchmark adds 100 synthetic approved memories embedded by the actual
local multilingual model, paraphrased-query retrieval, an assembled production
conversation payload, encrypted-directory growth, retrieval timings, and process
working-set samples. It makes no cloud call and uses only `tmp_path` data.

Latest explicit opt-in run:

```text
PSYCHE_RUN_LOCAL_EMBEDDING_TESTS=1 python -m pytest -q -s tests/integration/test_local_embeddings.py
2 passed
```

| Model / workload | First embedding call | First retrieval | Warm retrieval p95 (20 calls) | SQLCipher-directory growth | Payload UTF-8 | Reported context status |
|---|---:|---:|---:|---:|---:|---|
| `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`; 100 synthetic approved memories | 21.566 ms | 108.943 ms | 182.193 ms | 405,504 B | 10,682 B | `unknown` |

Working-set samples were 657,084,416 B before the embedding call, 657,682,432 B
after model use, and 660,037,632 B after the workflow. These are whole-process
samples, not isolated model-footprint measurements. The target memory was found
in one paraphrased-query smoke; this is not a broad semantic-retrieval evaluation.
Times/storage are local samples, not capacity or SLO guarantees. Provider
tokenizer/context-window status remains unknown, and the payload stayed ephemeral.

The separately run focused provider/lifecycle suite passed 103 tests with 2
opt-in embedding tests skipped; the explicit local-embedding run passed both
tests. The full offline gate then passed 526 tests with 2 opt-in tests skipped
(Ruff, compileall, and whitespace checks passed). GitHub Actions run
`46993570167` passed for exact SHA `b4dc29d5b286e67d2db6869c29d46e37268af83a`
on Windows/Python 3.12 and 3.13. Keyboard-driven terminal acceptance,
live-provider behavior, semantic/model quality, and R5 physical voice remain
open; no n8n runtime or clinical acceptance is included.
