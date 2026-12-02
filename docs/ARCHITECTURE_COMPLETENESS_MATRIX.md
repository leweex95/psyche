# A1 architecture completeness matrix — 2026-12-02

This matrix traces requested capabilities through production paths and existing
integrated evidence. “Implemented” is limited to the stated scope; test-module
existence alone is not acceptance. Full requirement status remains in
[`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md); architecture diagrams are
in [`ARCHITECTURE.md`](ARCHITECTURE.md).

| Capability | Current disposition | Production path / contract | Integrated evidence and boundary |
|---|---|---|---|
| Text conversation turn | Implemented, provider- and acceptance-limited | `cli.py::session_start` → `ConversationOrchestrator._process_turn` → persisted user message → safety/context/provider → persisted visible assistant response | `test_text_e2e_workflow.py` exercises synthetic import-to-conversation; `test_cli_sessions.py` exercises fake-provider start/resume/end. Neither is live quality or physical terminal acceptance. |
| Voice conversation | Partial; hardware-unverified | `cli.py::_run_voice_async` → `VoiceTurnPipeline` → local mic/VAD/STT → shared orchestrator → local Piper/queue/player | `tests/unit/test_voice_primitives.py` is fake/device-free component evidence. No physical acceptance; no echo cancellation; configured Whisper is utterance-batched. |
| Text ingestion | Partial | `cli.py::import_file` → UTF-8 document hash/dedup → source-linked verbatim pending candidates | Included in `test_text_e2e_workflow.py`; malformed/large-file acceptance is incomplete. |
| Audio-file ingestion | Partial | `cli.py::import_audio` requires consent → local Whisper → encrypted transcript/segments/timestamps → pending verbatim candidates | Local adapter and timestamp storage tests exist; no integrated real-audio recognition/intelligibility acceptance. Raw audio is not stored/uploaded. |
| Candidate extraction and review | Partial; semantic quality gates fail | Explicit `memory extract` or opt-in async delivered-turn jobs → durable extractor/verification → pending candidates → explicit review | `test_durable_extraction.py`, `test_async_conversation_extraction.py`, and `test_text_e2e_workflow.py` cover control flow with synthetic/scripted providers. They do not prove semantic quality. |
| Retry/recovery | Partial; single-process scope | SQLCipher jobs/chunks, fingerprinting, bounded retry, transaction, startup resume, source deletion guards | Durable and async integration tests cover retries, restart, idempotence, and deletion during await. No cross-process lease; live-provider recovery is unverified. |
| Atomic memory/provenance | Partial | `Database` memory/provenance methods, review status, correction versions, FTS and embedding invalidation | Lifecycle/knowledge-graph integration tests cover selected source-linked paths; all representations are not covered. |
| Consolidation/relationships | Partial; human decision retained | Exact-match paths plus structured proposals; explicit review/application; typed relations and chronology | `test_consolidation_4b.py`, `test_knowledge_graph_4a.py`, `test_memory_verification_4v.py`; no semantic automatic merge or graph retrieval. |
| Hybrid retrieval | Implemented heuristic; quality uncalibrated | `Database.search_memories` combines FTS5 candidates and optional local vector candidates; `rank_memories` applies configured heuristic/fallback | Unit retrieval tests and encrypted embedding storage tests cover mechanics; a small historical synthetic benchmark is not broad retrieval acceptance. |
| Profile | Partial | Deterministic profile generated from approved memories with source IDs/version | Lifecycle tests check approved context and invalidation; current concerns/exercises are not inferred. |
| Episodic session recap | Partial | `SessionSummaryMixin.end_session` stores up to four verbatim user excerpts with message/span dependencies | Summary/restart/deletion tests; not a semantic recap and not injected as cross-session context. |
| Cross-session active context | Partial; schema contract defect | Explicit user add/update/status/delete; separate bounded prompt context; source links/events | `test_active_context.py` covers explicit add/update/`completed`/restart/deletion. It does not cover all allowed statuses; see audit G1. |
| Longitudinal exploration lifecycle | Partial, default-off | Orchestrator state validation and source-bound persistence; encrypted longitudinal items/status events; local semantic retrieval | Unit continuity/lifecycle tests and `test_longitudinal_eval.py`; provider responses/vectors are scripted, not live semantic acceptance. |
| Prompt/context construction | Partial | `_conversation_messages` combines complete safety/method policy, approved profile/memories, curated active context, exploration and recent transcript in bounded, labeled blocks | Orchestrator and budget tests assert ordering, provenance, omission behavior; token counts are character estimates, not provider tokenization. |
| Storage/encryption | Implemented for tested Windows SQLCipher path; security scope partial | `Database` + forward migrations + SQLCipher key protected by Windows DPAPI | `test_encrypted_storage_plaintext.py` checks synthetic DB/WAL/FTS/sidecars/restart and wrong key. Does not establish OS temp, crash dumps, backup/security or secure erasure. |
| Provider abstraction | Partial | `LLMProvider` generation/stream/structured methods; OpenAI-compatible and textgenhub adapters; provider chosen at CLI boundary | `test_provider_config.py` covers configuration/fakes. Existing live DeepSeek evidence is provider-specific; no comparative multi-provider quality harness. |
| Configuration/privacy gate | Implemented for declared settings; acceptance partial | Pydantic config from defaults/local YAML and explicit env overrides; cloud-processing gate before provider construction | Config/provider unit tests and CLI gate test use fakes; provider capability/window discovery is not generic. |
| Application/session lifecycle | Partial | CLI services own config/DB; session start/resume; EOF leaves text session open; explicit end persists extractive recap; worker and DB closed in `finally` | `test_cli_sessions.py` and fresh invocation in text E2E use prompt/provider fakes. Keyboard-driven real terminal and Python 3.12 acceptance remain open. |
| Safety routing | Implemented as deterministic routing with non-clinical limitations | Orchestrator safety assessment before ordinary response; deterministic safe response/routing | Unit synthetic regression recorded in `IMPLEMENTATION_STATUS.md`; not a reliable crisis detector or clinical validation. |
| Deletion/retention | Partial | Source-specific invalidation across selected memories, FTS/vectors, profiles, summaries, context, longitudinal state, jobs | Lifecycle and dependency tests cover selected paths. `MEMORY_DEPENDENCY_MATRIX.md` records unsupported descendants; retention policy absent; local erase != provider/physical erase. |
| Product end-to-end acceptance | Open | No one production acceptance runner spans every subsystem and environment | Synthetic text E2E is the broadest integrated path; voice hardware, terminal interaction, live semantic quality, human/clinical review and broader privacy review remain separate gates. |

## Evidence interpretation

- Most integrated-provider behavior is injected or scripted. “Integrated” here
  means app/storage components are connected in a deterministic test, not that a
  live model or physical device was accepted.
- Encrypted-storage integration tests are Windows/DPAPI-gated; unit tests that
  monkeypatch SQLite/key setup do not prove encryption.
- R3.3 extraction distortions and 4V.R failures are future evaluation requirements
  and remain unresolved; this matrix authorizes no semantic change or live run.
