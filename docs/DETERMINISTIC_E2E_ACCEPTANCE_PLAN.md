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
| E2E-06 Review/correction/consolidation | Rejected candidate does not resurface from same source-span; correction creates a version and invalidates derivative vectors/profile/proposals; relation/consolidation applies only after explicit user review. | `test_memory_lifecycle.py`, `test_consolidation_4b.py`, `test_memory_verification_4v.py`; semantic correctness remains outside deterministic pass criteria. |
| E2E-07 Context/retrieval boundary | Only approved memories enter retrieval; status/provenance/source label preserved; lexical fallback works when embedding is absent/fails; all context blocks respect budgets without truncating safety policy or records. | `test_memory_retriever.py`, `test_orchestrator.py`, `test_context_budget_atomic.py`; no provider-tokenizer/window assertion. |
| E2E-08 Cross-session lifecycle | Explicit active context and longitudinal items survive restart and appear only when eligible; lifecycle transitions cite a user message; closed/rejected/deleted items do not reappear through normal retrieval. | `test_active_context.py` covers all supported statuses, migration preservation, and encrypted-storage round trips; `test_longitudinal_continuity.py::test_production_turn_forms_source_linked_longitudinal_memory_without_preseeding` covers controlled production-turn formation/restart; lifecycle and retrieval suites cover exclusions. |
| E2E-09 Deletion propagation | Delete one source; remove only unsupported descendants; preserve independently supported memory; invalidate FTS/vector/profile/summary/context/longitudinal/job derivatives; restart and verify deleted content is absent from search and assembled prompt. | Selected cases in `test_memory_lifecycle.py`, `test_active_context.py`, `test_longitudinal_continuity.py`, encrypted storage integration. Use `MEMORY_DEPENDENCY_MATRIX.md` to mark unsupported paths, not assume completeness. |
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
5. Physical voice, interactive terminal, Python 3.12, security/privacy review, and
   human/clinical review are separate gates; no deterministic suite substitutes.

## Current audit disposition

This plan is a scenario register, not yet executed as one suite. E2E-03 and the
completed simulated E2E-11 voice turn now have dedicated synthetic integration
tests; neither establishes real STT/TTS or physical hardware acceptance. Deletion
across every derivative and all twelve E2E scenarios are not closed by one
integrated run.
