# Architecture completeness matrix — 2026-12-02

Dated matrix preserves capability status, acceptance boundaries, integrated evidence; not current module/dependency map. Current implementation facts: read source; use bounded workflow in [`ARCHITECTURE.md`](ARCHITECTURE.md). “Implemented” limited to stated scope; test-module existence alone ≠ acceptance. Full requirement status: [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md).

| Capability | Current disposition | Integrated evidence and boundary |
|---|---|---|
| Text conversation turn | Implemented, provider- and acceptance-limited | `test_text_e2e_import_review_correct_recall_and_delete` spans synthetic import, extraction, review, controlled consolidation, retrieval, restart, correction and deletion; `test_cli_sessions.py` covers fake-provider start/resume/end. Neither is live quality or physical terminal acceptance. |
| Voice conversation | Partial; hardware-unverified | `tests/unit/test_voice_primitives.py` is fake/device-free component evidence. No physical acceptance; no echo cancellation; configured Whisper utterance-batched. |
| Text ingestion | Partial | Included in `test_text_e2e_workflow.py`; malformed/large-file acceptance incomplete. |
| Audio-file ingestion | Partial | Local adapter and timestamp storage tests exist; no integrated real-audio recognition/intelligibility acceptance. Raw audio not stored/uploaded. |
| Candidate extraction and review | Partial; semantic quality gates fail | `test_durable_extraction.py`, `test_async_conversation_extraction.py`, `test_text_e2e_workflow.py` cover control flow with synthetic/scripted providers. Do not prove semantic quality. |
| Retry/recovery | Partial; single-process scope | Durable and async integration tests cover retries, restart, idempotence, deletion during await. No cross-process lease; live-provider recovery unverified. |
| Atomic memory/provenance | Partial | Lifecycle/knowledge-graph integration tests cover selected source-linked paths; all representations not covered. |
| Consolidation/relationships | Partial; human decision retained | `test_memory_consolidation.py`, `test_memory_relationships.py`, `test_memory_evidence.py` cover controlled review/apply, rollback, restart, invalidation. Classification quality not accepted. |
| Hybrid retrieval | Implemented heuristic; quality uncalibrated | Unit retrieval tests and encrypted embedding storage tests cover mechanics; small historical synthetic benchmark ≠ broad retrieval acceptance. |
| Profile | Partial | Lifecycle tests check approved context and invalidation; current concerns/exercises not inferred. |
| Episodic session recap | Partial | Summary/restart/deletion tests; not semantic recap, not injected as cross-session context. |
| Cross-session active context | Partial; deterministic schema contract corrected | `test_active_context.py` covers migration preservation and every supported status on encrypted Windows storage, restart, deletion. |
| Longitudinal exploration lifecycle | Partial, default-off | `test_production_multisession_longitudinal_answer_correction_and_deletion` covers two sessions, answer/lifecycle/correction transitions, deletion, fresh-DB recovery with controlled responses; semantic quality untested. |
| Prompt/context construction | Partial | Orchestrator and budget tests assert ordering, provenance, omission behavior; token counts character estimates, not provider tokenization. |
| Storage/encryption | Implemented for tested Windows SQLCipher path; security scope partial | `test_encrypted_storage_plaintext.py` checks synthetic DB/WAL/FTS/sidecars/restart and wrong key. Does not establish OS temp, crash dumps, backup/security or secure erasure. |
| Provider abstraction / observability | Production calls normalized; provider-specific limits/retry counts and live parity remain partial | `test_provider_config.py` covers controlled SDK HTTP transport, retry, streaming, structured validation, per-operation config, concurrency, timeout/cancellation, capability limits, telemetry. Context estimates approximate; textgenhub cannot enforce output limits and may continue browser work after cancellation; SDK retry count may be unknown; no live calls or comparative quality harness. |
| Configuration/privacy gate | Implemented for declared settings; acceptance partial | Config/provider unit tests and CLI gate use fakes. UTF-8/3 estimate approximate; context-window limits unset by default, cannot establish provider-tokenizer acceptance. |
| Application/session lifecycle | Partial | `test_cli_sessions.py` and fresh invocation in text E2E use prompt/provider fakes; Windows CI full gate passed Python 3.12/3.13 (run `46946252458`). Keyboard-driven real terminal acceptance open. |
| Safety routing | Implemented as deterministic routing with non-clinical limitations | Unit synthetic regression recorded in `IMPLEMENTATION_STATUS.md`; not reliable crisis detector or clinical validation. |
| Deletion/retention | Partial | Windows integration checks post-delete assembled prompts, preserves independent provenance. `MEMORY_DEPENDENCY_MATRIX.md` records unsupported descendants; retention policy absent; local erase ≠ provider/physical erase. |
| Product end-to-end acceptance | Open | Synthetic text E2E spans ingestion/extraction/review/consolidation/retrieval/restart/correction/deletion; audio and simulated voice have separate fake-adapter integration. Voice hardware, terminal interaction, live semantic quality, human/clinical review, broader privacy review remain separate gates. |

## Evidence interpretation

- Most integrated-provider behavior injected or scripted. “Integrated” = app/storage components connected in deterministic test, not live model or physical device accepted.
- Encrypted-storage integration tests Windows/DPAPI-gated; unit tests monkeypatching SQLite/key setup do not prove encryption.
- R3.3 extraction distortions and 4V.R failures are future evaluation requirements, remain unresolved; this matrix authorizes no semantic change or live run.
