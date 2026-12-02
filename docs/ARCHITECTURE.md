# Implemented architecture and production flows

This describes the current code paths, not full product acceptance. Requirement
status and evidence are in [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md);
the 2026-12-02 audit and its completeness matrix are in
[`A1_ARCHITECTURAL_AUDIT_2026-12-02.md`](A1_ARCHITECTURAL_AUDIT_2026-12-02.md)
and [`ARCHITECTURE_COMPLETENESS_MATRIX.md`](ARCHITECTURE_COMPLETENESS_MATRIX.md).

## Composition and ordinary text turn

```mermaid
flowchart TD
  CLI[Typer command] --> Services[load YAML/env + open encrypted Database]
  Services --> Gate{cloud processing allowed?}
  Gate -->|no| Stop[close DB; do not construct provider]
  Gate -->|yes| Provider[provider_for(config.llm)]
  Provider --> Orch[ConversationOrchestrator]
  Orch --> PersistUser[persist user message]
  PersistUser --> Safety[optional safety assessment / deterministic routing]
  Safety --> Context[assemble bounded prompt]
  Context --> Generate[provider generation / validated Auto metadata]
  Generate --> PersistReply[persist delivered assistant reply]
  PersistReply --> Eligible{async extraction enabled and delivered?}
  Eligible -->|yes| Job[encrypted durable extraction job; candidates pending review]
  Eligible -->|no| End[return to CLI]
  Job --> End
```

`cli.services` loads dotenv/configuration and opens `Database`; session start and
resume apply `_require_cloud_processing` before provider construction. In
`ConversationOrchestrator._process_turn`, the user message is stored before safety
routing. Ordinary turns build bounded context, call the provider, strip and
validate optional methodology metadata, persist the visible response, and only
then mark eligible extraction work. Failed/empty/undelivered responses do not
enqueue durable extraction. The default asynchronous extraction setting is off.

## Voice, ingestion, and memory flow

```mermaid
flowchart LR
  Mic[local microphone] --> VAD[local VAD]
  VAD --> STT[local faster-whisper]
  STT --> Turn[shared orchestrator / provider text request]
  Turn --> TTS[local Piper]
  TTS --> Queue[bounded playback queue]
  Queue --> Player[local player]
  Player -->|fully heard / interrupted prefix| Saved[delivery-aware persistence]

  Text[UTF-8 text/Markdown] --> Import[document + verbatim candidates]
  Audio[audio file + user confirmation] --> LocalSTT[local transcription + timestamps]
  LocalSTT --> Import
  Import --> Pending[pending review candidates]
  Pending --> Review[user review / correction]
  Review --> Approved[approved memories]
  Approved --> Retrieval[FTS5 + optional local embedding retrieval]
  Retrieval --> Context
```

Voice uses the shared orchestrator; the production transcriber processes completed
utterances (the pipeline can accept streaming adapters, but faster-whisper's
configured adapter is not incremental). Audio is local; text and bounded context
can reach the configured provider. Unit fakes do not establish device, echo,
intelligibility, or latency acceptance. Text imports are UTF-8/Markdown; audio
imports require confirmation and persist transcript/timestamp evidence, not raw
audio. Import creates reviewable verbatim candidates; semantic extraction is
separate and opt-in.

Approved memory retrieval uses FTS5 candidates and optional encrypted local
FastEmbed vectors, with lexical fallback. Similarity is an uncalibrated ranking
signal, not approval or a relationship decision. Context is source-labelled and
kept separate from system/method policy. Active context is explicitly user-curated;
longitudinal exploration is feature-flagged. Session recaps are bounded verbatim
user excerpts, not semantic summaries and not ordinary cross-session context.

## Storage, lifecycle, and boundaries

SQLCipher stores sessions/messages, imported sources/segments, memories/provenance,
relations/proposals, profiles, embeddings, active context, longitudinal state,
summaries, and durable extraction jobs. Windows DPAPI protects the database key.
Source deletion invalidates many linked derivatives transactionally; the current
dependency limits are listed in [`MEMORY_DEPENDENCY_MATRIX.md`](MEMORY_DEPENDENCY_MATRIX.md).
Local deletion is not secure physical erasure or provider-side deletion.

Provider adapters expose a normalized request/response/stream-event contract plus
legacy compatibility methods. Operation-level provider/model settings route
conversation, safety, extraction, verification, and consolidation independently;
methodology metadata remains part of the conversation request. Capability declarations
and configured context/output limits are preflighted where enforceable. Context
estimates are approximate and generic context-window discovery is unavailable.
Content-free provider traces are bounded, in-memory, and exportable; they are not
persisted or sent to telemetry. SDK-internal retries and textgenhub attempt counts are
not consistently observable. See [`PROVIDER_ARCHITECTURE.md`](PROVIDER_ARCHITECTURE.md)
for contracts, adapter evidence, and the unimplemented A5 boundary.

## Acceptance boundary

`tests/integration/test_text_e2e_workflow.py` covers a synthetic text import,
candidate review/correction, retrieval, process restart/resume, and deletion path
with injected providers. Other integration tests cover encrypted storage,
extraction retry/recovery, and selected memory lifecycle paths. They are not one
complete product acceptance run. Voice hardware, keyboard-driven CLI use, live
semantic quality, human/clinical review, broader privacy/security review, and
remaining deletion dependencies are open. See the
[`deterministic acceptance plan`](DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md).
