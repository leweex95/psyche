# Agent map

Read this before exploring. It keeps coding-agent context small: find the owning module and focused tests here, then open only those ranges. Mandatory rules are in [`AGENTS.md`](../AGENTS.md); current status is in [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md). [`TEST_REPORT.md`](TEST_REPORT.md) is historical evidence, not current status.

## 30-second architecture

- Entry point: Typer app in `src/psyche/cli.py`. Commands load config, construct `Database` + provider at the boundary, and call `ConversationOrchestrator`.
- Config: `config/default.yaml` plus environment overrides in `src/psyche/config.py`. API keys are environment-only.
- Turn flow: persist user message -> deterministic safety override -> assemble bounded prompt -> provider stream/response -> persist delivered assistant message -> optional legacy candidate or opt-in durable asynchronous semantic extraction job.
- Prompt assembly: system safety/methodology policy, a separate user-role evidence message (profile, ranked approved memories, active context), then bounded recent history with the current turn last. Auto methodology is selected by the same model request via a leading validated metadata block that is stripped before text/voice delivery. See `ConversationOrchestrator._conversation_messages` and `methodology.py`.
- Storage: one SQLCipher database; Windows DPAPI protects the key. Tables cover sessions/messages, documents/segments, memories/provenance/relations, profiles, embeddings, active context, summaries, and FTS.
- Voice: local capture/VAD/faster-whisper/Piper. Only transcripts and bounded text context reach the provider. Physical acceptance is separate from unit tests.
- Evals: offline harnesses in `evals/`; live modes are opt-in and require explicit authorization.

## Quick actions (run from repo root)

```powershell
git status --short
python scripts/check.py                          # full local gate
python scripts/check.py tests/unit/<focused>.py  # focused test + static gates
python scripts/check.py --ci                     # exactly what GitHub Actions runs
```

`scripts/check.py` uses the interpreter that launched it, sets `PYTHONPATH=src`, and runs ruff -> pytest -> compileall -> whitespace checks. CI (`.github/workflows/checks.yml`) runs the same gates on every push; when CI is green, do not rerun the full suite locally. Use `.venv\Scripts\python.exe` if system `python` lacks deps; both currently work.

## Active development (do not touch without authorization)

Run `git status --short` first. Any modified or untracked file may be user work; never edit, reformat, or stage it without reading the diff and getting authorization. Known WIP areas include hybrid retrieval, durable extraction, semantic consolidation, and knowledge-graph work. Never edit, reformat, or stage untracked files without authorization.

## Repo map

| Area | Owning files | Focused tests |
|---|---|---|
| CLI / composition root | `src/psyche/cli.py`, `src/psyche/commands/memory_context.py` | `tests/unit/test_cli.py`, `tests/integration/test_cli_sessions.py`, `tests/integration/test_text_e2e_workflow.py` |
| Config / env overrides | `src/psyche/config.py`, `config/default.yaml` | `tests/unit/test_config.py`, `tests/unit/test_provider_config.py` |
| Safety policy | `src/psyche/safety.py`, `src/psyche/conversation/prompts.py` | `tests/unit/test_safety.py` |
| Conversation / context | `src/psyche/conversation/orchestrator.py`, `src/psyche/conversation/methodology.py`, `src/psyche/conversation/exploration.py` | `tests/unit/test_orchestrator.py`, `tests/unit/test_methodology.py`, `tests/unit/test_exploration_p0.py`, `tests/unit/test_exploration_lifecycle.py`, `tests/unit/test_active_context.py`, `tests/unit/test_context_budget_atomic.py` |
| Provider adapter / traces | `src/psyche/llm/base.py`, `src/psyche/llm/cloud.py`, `src/psyche/llm/textgenhub.py`, `src/psyche/llm/observability.py` | `tests/unit/test_provider_config.py`, `tests/unit/test_config.py` |
| Extraction / retrieval | `src/psyche/memory/extractor.py`, `src/psyche/memory/retriever.py`, `src/psyche/memory/durable_extraction.py`, `src/psyche/memory/extraction_worker.py`, `src/psyche/memory/verification.py` | `tests/unit/test_extraction_contract.py`, `tests/unit/test_extraction_worker.py`, `tests/unit/test_memory_retriever.py`, `tests/unit/test_claim_verification.py`, `tests/unit/test_verifier_contract.py`, `tests/integration/test_async_conversation_extraction.py`, `tests/integration/test_text_e2e_workflow.py`, `tests/integration/test_durable_extraction.py` |
| Semantic consolidation | `src/psyche/memory/consolidation.py`, `src/psyche/storage/database.py` | `tests/integration/test_consolidation_4b.py` |
| Local embeddings | `src/psyche/memory/embeddings.py` | `tests/unit/test_embeddings.py`, `tests/integration/test_memory_embedding_storage.py`, opt-in `tests/integration/test_local_embeddings.py` |
| Integrated A3 acceptance | `src/psyche/conversation/orchestrator.py`, `src/psyche/memory/durable_extraction.py`, `src/psyche/storage/` | `tests/integration/test_a3_product_acceptance.py` (Windows/SQLCipher, controlled providers and synthetic vectors) |
| Storage / encryption | `src/psyche/storage/database.py`, `src/psyche/storage/migrations.py`, `src/psyche/storage/longitudinal.py`, `src/psyche/storage/active_context.py`, `src/psyche/storage/sessions.py`, `src/psyche/storage/session_summaries.py`, `src/psyche/storage/encryption.py`, `src/psyche/storage/extraction_jobs.py`, `src/psyche/storage/extraction_jobs_mixin.py`, `src/psyche/storage/documents.py` | `tests/unit/test_storage_security.py`, `tests/integration/test_memory_lifecycle.py`, `tests/integration/test_encrypted_storage_plaintext.py`, `tests/unit/test_longitudinal_continuity.py`, `tests/unit/test_active_context.py`, `tests/unit/test_session_summaries.py` |
| Voice I/O | `src/psyche/voice/audio.py`, `src/psyche/voice/vad.py`, `src/psyche/voice/transcription.py`, `src/psyche/voice/synthesis.py`, `src/psyche/voice/playback.py`, `src/psyche/voice/queues.py`, `src/psyche/voice/pipeline.py`, `src/psyche/voice/events.py`, `src/psyche/voice/contracts.py` | `tests/unit/test_voice_primitives.py`, `tests/integration/test_audio_voice_workflows.py` (synthetic import + simulated turn; no hardware) |
| Physical voice acceptance runner | `scripts/voice_hardware_acceptance.py`, `docs/VOICE.md` | `scripts/check.py tests/unit/test_voice_primitives.py tests/unit/test_voice_diagnostics.py tests/integration/test_audio_voice_workflows.py`; opt-in physical Windows run only (requires human, devices, cached local models; no cloud provider) |
| Voice diagnostics | `src/psyche/voice/diagnostics.py` | `tests/unit/test_voice_diagnostics.py`, `tests/unit/test_cli.py` |
| Offline evals | `evals/runner.py`, `evals/run_conversations.py`, `evals/safety_regression.py`, `evals/safety_regression_cases.json`, `evals/longitudinal_eval.py`, `evals/longitudinal_r4_eval.py`, `evals/longitudinal_r4_dataset.json`, `evals/longitudinal_r4_manifest.json`, R3.1 extraction `evals/live_r3_harness.py`, R4.1 turn-path `evals/live_r4_harness.py`, R3.2 verifier contract `evals/live_r3_contract_diagnostic.py` + sanitized `evals/r3_2_contract_diagnostics.json`, 2026-12-02 live reevaluation `evals/r3_1_live_20261202.json` / `evals/r4_1_live_20261202.json` + review templates `evals/r3_1_review_20261202.json` / `evals/r4_1_review_20261202.json`, AI-assisted adjudication `evals/r3_1_adjudication_20261202.json` / `evals/r4_1_adjudication_20261202.json`, `evals/psychological_conversation_p1_scenarios.json`, `evals/conversation_moves.py`, `evals/exploration_state.py`, `evals/move_transition_scenarios.json`, `evals/memory_verification.py`, `evals/live_extraction_4v3.py`, `evals/live_extraction_4vd.py`, `evals/live_extraction_4vd_resume.py`, `evals/live_extraction_4vr.py`, `evals/heldout_4vr.py`, `evals/essay_annotation.py`, `evals/datasets_4vd_manifest.json`, `evals/datasets_4vd_frozen.json`, `evals/datasets_4vd_semantic_review.json`, `evals/datasets_4vr_manifest.json`, `evals/extraction_heldout_4vr.json`, version-2 `extraction_dataset.json` / `consolidation_dataset.json` / `retrieval_dataset.json` / `longitudinal_verification_dataset.json`, historical `evals/historical/4v2_placeholders/` and `evals/historical/4vd_v2_presemantic/`, `evals/extraction_dataset_reviewed_4v3r4.json`, extraction fixtures, scenarios, and `evals/longitudinal_dataset.json` | `tests/unit/test_eval_runner.py`, `tests/unit/test_safety_regression.py`, `tests/integration/test_longitudinal_eval.py`, `tests/unit/test_longitudinal_continuity.py`, `tests/unit/test_memory_verification.py`, `tests/unit/test_essay_annotation.py`, `tests/unit/test_live_r3_r4_harnesses.py`, `tests/unit/test_r3_contract_diagnostic.py`, `tests/unit/test_live_extraction_4vd.py`, `tests/unit/test_live_extraction_4vd_resume.py`, `tests/unit/test_live_extraction_4vr.py`, `tests/unit/test_heldout_4vr.py`, `tests/unit/test_extraction_contract.py`, `tests/integration/test_memory_verification_4v.py` |
| Unified evaluation execution / traceability | `src/psyche/evaluation/runner.py`, `evals/unified.py`, `evals/unified_datasets.json`, `docs/EVALUATION_FRAMEWORK.md`; reuses registered conversation, safety, and longitudinal evaluators | `tests/unit/test_unified_evaluation.py`, `tests/integration/test_unified_evaluation_integration.py`; existing evaluator rows above |
| Design and audit docs | `MEMORY_ARCHITECTURE.md`, `docs/ARCHITECTURE.md`, `docs/PROVIDER_ARCHITECTURE.md`, `docs/A1_ARCHITECTURAL_AUDIT_2026-12-02.md`, `docs/ARCHITECTURE_COMPLETENESS_MATRIX.md`, `docs/DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md`, `docs/DEVELOPMENT_CHECKLIST.md`, `docs/MEMORY_DEPENDENCY_MATRIX.md`, `docs/DECISIONS.md`, `docs/PRIVACY.md`, `docs/SAFETY.md`, `docs/R3_2_VERIFIER_CONTRACT.md`, `docs/R3_1_R4_1_LIVE_2026-12-02.md`, `docs/R3_3_SEMANTIC_ADJUDICATION_2026-12-02.md`, `docs/EVALUATION_FRAMEWORK.md` | — |

## Large-file navigation

Line numbers are hints; re-grep the symbol before trusting them. Never read these files end to end.

### `src/psyche/cli.py` (~1,235 lines)

```powershell
Select-String -Path src/psyche/cli.py -Pattern "^@app|^def "
```

| Approx. lines | Content |
|---:|---|
| 1-65 | imports, Typer app, `services`, `_require_cloud_processing` |
| 86-338 | `doctor`, provider probe, voice diagnostics |
| 339-582 | `audio check`, `audio transcribe-check`, `audio vad-check`, `voice setup` |
| 583-728 | `session start`, voice loop, `session resume` |
| 729-816 | `_run_chat`, `sessions list`, `sessions show` |
| 817-939 | `import`, `import-audio`, verbatim candidates |
| 940-1163 | all `memory ...` commands (memory-context commands live in `src/psyche/commands/memory_context.py`) |
| 1237-end | `export`, `delete-local-data` |

### `src/psyche/storage/database.py` (~1,073 lines)

```powershell
Select-String -Path src/psyche/storage/database.py -Pattern "^class |^    def "
```

| Group | Key methods |
|---|---|
| Connection, schema, migrations | `__init__`, `_invalidate_profiles`, `_purge_profiles_for_memory`; schema migrations moved to `MigrationsMixin` in `src/psyche/storage/migrations.py` |
| Sessions, messages, methodology | moved to `SessionMixin` in `src/psyche/storage/sessions.py` |
| Documents, segments | moved to `DocumentsMixin` in `src/psyche/storage/documents.py` |
| Memories, provenance, relations | `add_memory`, `add_memory_with_provenance`, `add_memory_source`, `propose_memory_relation`, `list_memory_relations`, `review_memory_relation`, `supersede_memory`, `set_memory_status`, `correct_memory` |
| Retrieval, correction, profiles | `list_memories`, `search_memories`, `get_memory`, `store_memory_embedding`, `get_memory_embedding`, `generate_memory_profile`, `get_current_memory_profile` |
| Extraction jobs | moved to `ExtractionJobsMixin` in `src/psyche/storage/extraction_jobs_mixin.py` |
| Sessions / active context / summaries | mixins `SessionMixin`, `ActiveContextMixin`, `SessionSummaryMixin` |

Line numbers are intentionally omitted. Use the method names above to grep. Schema migrations live in `src/psyche/storage/migrations.py`; session persistence in `src/psyche/storage/sessions.py`; document import/segments in `src/psyche/storage/documents.py`; extraction-job persistence in `src/psyche/storage/extraction_jobs_mixin.py`; active-context logic in `src/psyche/storage/active_context.py`; extractive session summaries in `src/psyche/storage/session_summaries.py`.

### `src/psyche/voice/pipeline.py` (~430 lines)

Voice pipeline orchestration: VAD → STT → orchestrator turn → TTS → playback. Use `rg`/grep for class/method names; do not read end to end.

### `tests/unit/test_voice_primitives.py` (~1,010 lines)

Tests are grouped by adapter/class. Use `-k` or grep the class/test name instead of reading the file.

## Test routing

| If you change | Run |
|---|---|
| CLI command wiring or interactive loop | `python scripts/check.py tests/unit/test_cli.py tests/integration/test_cli_sessions.py` |
| Config, env overrides, provider selection | `python scripts/check.py tests/unit/test_config.py tests/unit/test_provider_config.py` |
| Orchestrator, prompt assembly, methodology selection, budgets | `python scripts/check.py tests/unit/test_orchestrator.py tests/unit/test_methodology.py tests/unit/test_active_context.py tests/unit/test_context_budget_atomic.py` |
| Safety or methodology policy | `python scripts/check.py tests/unit/test_safety.py tests/unit/test_methodology.py` |
| Database schema, provenance, lifecycle | `python scripts/check.py tests/integration/test_memory_lifecycle.py tests/unit/test_session_summaries.py tests/unit/test_active_context.py` |
| Encryption or plaintext boundaries | `python scripts/check.py tests/unit/test_storage_security.py tests/integration/test_encrypted_storage_plaintext.py` |
| Extraction or retrieval | `python scripts/check.py tests/unit/test_extraction_contract.py tests/unit/test_extraction_worker.py tests/unit/test_heldout_4vr.py tests/unit/test_live_extraction_4vr.py tests/unit/test_memory_retriever.py tests/unit/test_verifier_contract.py tests/integration/test_async_conversation_extraction.py tests/integration/test_durable_extraction.py tests/integration/test_text_e2e_workflow.py` |
| Embeddings | `python scripts/check.py tests/unit/test_embeddings.py tests/integration/test_memory_embedding_storage.py` |
| Voice | `python scripts/check.py tests/unit/test_voice_primitives.py tests/unit/test_voice_diagnostics.py tests/integration/test_audio_voice_workflows.py` |
| Eval harnesses | `python scripts/check.py tests/unit/test_live_r3_r4_harnesses.py tests/unit/test_r3_contract_diagnostic.py tests/unit/test_eval_runner.py tests/integration/test_longitudinal_eval.py` |
| Before finishing | `python scripts/check.py` |

`scripts/check.py` runs ruff, the focused targets, compileall, and whitespace checks. The full suite is small; run it once at the end rather than repeatedly.

## Efficient edit protocol

1. Run `git status --short` and `git diff --stat`. Modified/untracked files may be user work; never revert or reformat them.
2. Locate symbols with grep/glob/`Select-String`, then read a 60-150 line window. Do not read whole large files or whole status docs.
3. Read only the docs whose claims your change affects. Do not re-read a file you just edited; use `git diff`.
4. Iterate with one focused test target. Run the full suite once before reporting.
5. Keep the diff minimal. No drive-by refactors, formatting, renames, or dependency additions.
6. Add or update only the tests that cover the changed contract. Prefer synthetic fixtures under `tmp_path`.
7. Report what was verified versus mocked, live, hardware-tested, or still unverified. Do not mark gates complete.
8. Append a dated `docs/PROGRESS.md` entry only for verified work; do not rewrite status tables or duplicate the same narrative across docs.

## Artifact hygiene

- Debug outputs (raw calls, score reports, case results, logs) and one-off analysis scripts are disposable. Keep them out of the repo or under `evals/results/` (gitignored scratch) and delete when done.
- Before keeping an eval artifact, confirm it is referenced by committed code, tests, or docs. Unreferenced files are deletion candidates; review `git status --short` regularly.
- Verification evidence cited by a doc must be retained or the citation removed in the same change.

## Never touch or run without explicit authorization

- `essay.md`, `.env`, `%USERPROFILE%\.psyche`, `*.db`, `*.key`, real transcripts, or any personal data.
- Live-provider commands or modes: `psyche doctor --provider`, `PSYCHE_EVAL_LIVE=1`, `--live-provider`, and the opt-in local-embedding test.
- Network calls, telemetry, cloud STT/TTS, or destructive commands such as `psyche delete-local-data`.

## Common recipes

### Add or change a CLI command

Add the Typer command in the matching `src/psyche/cli.py` group, keep business logic in the owning module, put SQL in `src/psyche/storage/database.py`, and call `_require_cloud_processing` before any provider construction. Add a focused test and run the CLI routing row.

### Change context assembly

Edit `ConversationOrchestrator._conversation_messages` in `src/psyche/conversation/orchestrator.py`. Preserve separate evidence labeling, configurable budgets, source attribution, and current-turn-last ordering. Budget complete records only via `_fit_blocks` (no mid-record truncation), keep user boundaries first, and append omissions to `last_context_omissions` with a reason. Keep the mandatory `SYSTEM_PROMPT` complete; an undersized safety budget must raise, never truncate policy text. Cover it in `tests/unit/test_orchestrator.py`, `tests/unit/test_active_context.py`, and `tests/unit/test_context_budget_atomic.py`.

### Change storage or memory behavior

Append a new migration step in `MigrationsMixin._migrate` (`src/psyche/storage/migrations.py`); never edit an existing step. Preserve provenance, pending-only review for model output, versioned corrections, and deletion propagation. Run the database and lifecycle rows.

### Change voice behavior

Keep audio local and adapters injectable. Unit tests use generated PCM and fakes; they do not establish device, intelligibility, or physical acceptance. Run the voice row and state that hardware verification remains separate.

## Invariants

- The current user turn is last; stored evidence stays in a separately labeled user-role message.
- `privacy.cloud_processing_allowed` is checked before provider construction or extraction.
- Secrets are environment-only and never printed.
- Raw audio is never uploaded or retained; STT/TTS stay local.
- Model-created memories remain pending until explicit user review.
- Semantic-verification audits are encrypted metadata, not retrieval evidence; partial-support claims require explicit review of recorded gaps before approval.
- The system safety policy is never truncated; safety budget exhaustion fails closed at assembly.
- Methodology prompts are guardrails, not clinical efficacy.
- Status docs distinguish implemented, mocked, live-provider, hardware-verified, and clinically reviewed.
