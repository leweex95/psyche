# Agent map

[Agent rules](../AGENTS.md) govern work. Use the owning files below and ask Git or the parser for current paths and line ranges.

```text
python -m scripts.agent_context voice-persistence
python -m scripts.agent_review --path PATH
python scripts/symbols.py --find persist_voice_response --callers
python scripts/check.py --changed --base main --plan --json
```

Use `scripts/symbols.py PATH SYMBOL --show` for current source. Use `scripts/check.py --iterate` with explicit targets or a complete `--changed` route for fast repeat tests. The canonical command still runs the static and selected test gates. Unmapped paths and missing test files select the full default offline suite.

## Source owners

| Area | Owning files |
|---|---|
| CLI / composition root | `src/psyche/cli.py`, `src/psyche/commands/runtime.py`, `src/psyche/commands/memory_context.py` |
| Config / env overrides | `src/psyche/config.py`, `config/default.yaml` |
| Safety policy | `src/psyche/safety.py`, `src/psyche/conversation/prompts.py` |
| Conversation / context | `src/psyche/conversation/orchestrator.py`, `src/psyche/conversation/context_assembly.py`, `src/psyche/conversation/methodology.py`, `src/psyche/conversation/exploration.py` |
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

For other offline or live eval harnesses, start with the [eval inventory](EVALUATION_FRAMEWORK.md#inventory-and-traceability). For physical voice preparation, see [voice acceptance](VOICE.md). Use [the acceptance plan](DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md) for A2/A3/A4 gates and [the memory matrix](MEMORY_DEPENDENCY_MATRIX.md) for deletion dependencies.

## Changes that cross a boundary

| Change | Entry point or invariant |
|---|---|
| CLI composition | `services`, `_require_cloud_processing`, and the owning command. Check cloud consent before constructing a provider. |
| Text and streaming turns | `ConversationOrchestrator._process_turn_impl`, `_stream_response_turn_impl`, and `_complete_delivered_turn`. Clear pending state on cancellation and recheck source existence before persistence. |
| Context assembly | `context_assembly.py` owns `_conversation_messages` and `_fit_blocks`. Keep current user turn last, evidence separately labeled, source attribution intact, and budget omissions explicit. Fit whole records with user boundaries prioritized. |
| Voice delivery | `VoiceTurnPipeline.process_utterance` and `ConversationOrchestrator.persist_partial_voice_response`. Persist only the played prefix on partial delivery and keep delivery status distinct. |
| Storage or memory lifecycle | `MigrationsMixin._migrate`, `DocumentsMixin.delete_source`, and the memory matrix. Append migrations forward, keep provenance and versioned corrections, and hold model-created memories pending explicit review. Verification audits are encrypted metadata. Partial support requires review of recorded gaps. |
| Provider behavior | `provider_for`, `preflight_provider_request`, and `OperationProvider._finish`. Keep the normalized request contract and exclude content from trace metadata. |

## State and evidence

Use [Implementation status](IMPLEMENTATION_STATUS.md) for current claims, [Roadmap](ROADMAP.md) for milestone criteria, and [Development checklist](DEVELOPMENT_CHECKLIST.md) for gate dispositions. [Progress](PROGRESS.md), [Test report](TEST_REPORT.md), and the [A1 audit](A1_ARCHITECTURAL_AUDIT_2026-12-02.md) provide dated evidence.
