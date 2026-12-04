# Agent map

Follow [agent rules](../AGENTS.md). Use owning paths below; resolve line ranges with Git or the parser.

```text
python -m scripts.agent_context voice-persistence
python -m scripts.agent_review --path PATH
python scripts/symbols.py --find persist_voice_response --callers
python scripts/check.py --changed --base main --plan --json
```

Use `scripts/symbols.py PATH SYMBOL --show` for ranges. `scripts/check.py --iterate` repeats focused tests; the canonical gate runs static checks and tests. Incomplete routing selects the full offline suite.

## Source owners

| Area | Owning files |
|---|---|
| CLI / composition root | `src/psyche/cli.py`, `src/psyche/commands/runtime.py`, `src/psyche/commands/memory_context.py` |
| Config / env overrides | `src/psyche/config.py`, `config/default.yaml` |
| Safety policy | `src/psyche/safety.py`, `src/psyche/conversation/prompts.py` |
| Conversation / context | `src/psyche/conversation/orchestrator.py`, `src/psyche/conversation/context_assembly.py`, `src/psyche/conversation/response_generation.py`, `src/psyche/conversation/safety_routing.py`, `src/psyche/conversation/exploration_lifecycle.py`, `src/psyche/conversation/turn_persistence.py`, `src/psyche/conversation/methodology.py`, `src/psyche/conversation/exploration.py` |
| Conversation extraction coordination | `src/psyche/conversation/extraction_coordinator.py` |
| Exploration owners | `src/psyche/conversation/exploration_state.py`, `src/psyche/conversation/exploration_transitions.py` |
| Provider adapter / traces | `src/psyche/llm/base.py`, `src/psyche/llm/cloud.py`, `src/psyche/llm/textgenhub.py`, `src/psyche/llm/observability.py`, `src/psyche/llm/errors.py` |
| Extraction / retrieval | `src/psyche/memory/extractor.py`, `src/psyche/memory/retriever.py`, `src/psyche/memory/durable_extraction.py`, `src/psyche/memory/extraction_worker.py`, `src/psyche/memory/verification.py` |
| Memory retrieval and relations | `src/psyche/storage/memory_retrieval.py`, `src/psyche/storage/memory_relations.py` |
| Semantic consolidation | `src/psyche/memory/consolidation.py`, `src/psyche/storage/consolidation_proposals.py` |
| Local embeddings | `src/psyche/memory/embeddings.py` |
| Storage / encryption | `src/psyche/storage/database.py`, `src/psyche/storage/migrations.py`, `src/psyche/storage/longitudinal.py`, `src/psyche/storage/active_context.py`, `src/psyche/storage/sessions.py`, `src/psyche/storage/session_summaries.py`, `src/psyche/storage/encryption.py`, `src/psyche/storage/extraction_jobs.py`, `src/psyche/storage/extraction_jobs_mixin.py`, `src/psyche/storage/documents.py` |
| Voice I/O | `src/psyche/voice/audio.py`, `src/psyche/voice/vad.py`, `src/psyche/voice/transcription.py`, `src/psyche/voice/synthesis.py`, `src/psyche/voice/playback.py`, `src/psyche/voice/queues.py`, `src/psyche/voice/pipeline.py`, `src/psyche/voice/events.py`, `src/psyche/voice/contracts.py` |
| Voice diagnostics and setup | `src/psyche/commands/voice.py`, `src/psyche/voice/diagnostics.py` |
| Unified evaluation | `src/psyche/evaluation/runner.py`, `evals/unified.py`. Packet: `eval-adapter` or `eval-resume`. |
| Graphify developer tooling | `scripts/graphify.ps1`, `.graphifyignore`, `docs/GRAPHIFY.md` |

Eval harnesses: [inventory](EVALUATION_FRAMEWORK.md#inventory-and-traceability). Physical voice: [acceptance](VOICE.md). A2/A3/A4: [plan](DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md). Memory deletion: [matrix](MEMORY_DEPENDENCY_MATRIX.md).

## Changes that cross a boundary

| Change | Entry point or invariant |
|---|---|
| CLI composition | `services`, `_require_cloud_processing`, and the owning command. Check cloud consent before constructing a provider. |
| Text and streaming turns | `ConversationOrchestrator._process_turn_impl`, `_stream_response_turn_impl`, `ResponseGeneration`, and `ExtractionCoordinator.complete_delivered_turn`. Clear pending state on cancellation; recheck source before persistence. |
| Context assembly | `context_assembly.py` owns `_conversation_messages` and `_fit_blocks`; `ExplorationLifecycle` owns retrieved state. Keep the current turn last, label evidence, preserve source attribution, and report budget omissions. Fit whole records with user boundaries prioritized. |
| Voice delivery | `VoiceTurnPipeline.process_utterance` and `TurnPersistence.persist_partial_voice_response`. Persist only the played prefix on partial delivery and keep delivery status distinct. |
| Storage or memory lifecycle | `MigrationsMixin._migrate`, `DocumentsMixin.delete_source`, and the memory matrix. Append migrations; preserve provenance and corrections; keep model-created memories pending review. Verification audits are encrypted metadata. Review recorded partial-support gaps. |
| Provider behavior | `provider_for`, `preflight_provider_request`, and `OperationProvider._finish`. Keep the normalized request contract and exclude content from trace metadata. |

## State and evidence

Claims: [status](IMPLEMENTATION_STATUS.md), [roadmap](ROADMAP.md), [checklist](DEVELOPMENT_CHECKLIST.md). Evidence: [progress](PROGRESS.md), [test report](TEST_REPORT.md), [A1 audit](A1_ARCHITECTURAL_AUDIT_2026-12-02.md).
