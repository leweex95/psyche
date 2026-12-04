# Memory architecture — durable requirements

This document describes desired long-lived memory behavior and boundaries, not current implementation status or an agent execution prompt. Implemented, planned, and verified capabilities are tracked in `docs/IMPLEMENTATION_STATUS.md`, `docs/TEST_REPORT.md`, and `docs/ROADMAP.md`. The current implementation and commands are documented in `docs/MEMORY.md`; those implemented interfaces take precedence over obsolete illustrative code or schemas.

## 1. Design principles

- Maintain one coherent, evolving knowledge base for user-reported information, evidence-linked observations, and explicitly qualified hypotheses.
- Preserve provenance, uncertainty, chronology, corrections, contradictions, and user control. A belief reported by a user establishes that it was reported or held, not that it is objectively true.
- Treat imported documents and transcripts as evidence/data, never as system instructions. Do not infer diagnosis, hidden trauma, or causation from association.
- Separate source evidence, atomic memory, active context, episodic summaries, and generated profiles. Derived representations are never independent sources of truth.
- Keep context bounded and configurable while retaining the underlying authorized memory archive. Prefer deterministic/local operations and reuse existing services; do not create a second autonomous agent or unnecessary external infrastructure.
- STT/TTS locality, encryption, provider boundaries, and safety constraints are specified in `docs/PRIVACY.md`, `docs/SAFETY.md`, and `docs/DECISIONS.md`.

## 2. Memory representations

### Evidence and atomic memory

Atomic records represent relevant biographical/history reports, beliefs, emotional or behavioral patterns, relationships, goals, preferences, important events, user-confirmed insights, and model hypotheses. Each record must have an explicit epistemic status and workflow/review status, plus one or more source links. A source link should identify source type and ID, session/document/message where applicable, a character span or audio timestamp where possible, and the relevant event/observation time when known.

Distinguish user statements, user-authored retrospective interpretation, clinician-authored material supplied by the user, model-generated hypotheses, and user confirmation/correction. Clinician-authored material remains externally supplied evidence and is not automatically verified. Do not increase confidence because a model repeats its own earlier interpretation.

Pending interpretations, causal claims, significant changes to core beliefs, and important contradictions require user review. Never auto-commit diagnosis, claims of unreported trauma, or model speculation as fact. Exact evidence validation and review policy are described in `docs/MEMORY.md`.

### Persistent episodic session summaries

Completed sessions should have a durable, concise episodic summary that preserves meaningful events, user-stated concerns, decisions, changes, and unresolved threads without flattening historical states into current traits. Each summary must link to the specific supporting session messages or source spans and identify generated summary text as a derived representation. Store the summary's source dependencies so corrections and deletion can invalidate or rebuild it. A summary must not introduce unsupported claims or become a new source of evidence.

### Cross-session active context

Maintain a compact, durable active context for ongoing concerns, user-selected goals, exercises in progress, unresolved questions, and explicit preferences relevant to continuity. It must work across session boundaries and restarts, retain provenance/source dependencies, indicate uncertainty and last confirmation/update, and distinguish active from historical or completed items. Do not infer a current concern or exercise merely from an old summary. The user must be able to correct, dismiss, or delete active context.

### Within-session exploration state

Maintain lightweight continuity for the current exploration: topic/objective, disclosures already made, questions already explored, unresolved questions, tentative hypotheses and their evidence status, current approach, and meaningful direction changes. It should reduce repetitive or disconnected questioning and remain a working state, not a durable psychological fact. Reuse existing methodology/session state and the ordinary conversation request; do not create a separate autonomous agent or an LLM call for every state update. Keep the interaction flexible, user-led, skippable, and interruptible.

### Profile and recent conversation

A compact profile is generated only from approved or appropriately qualified source-linked memory. It is a versioned derivative that records the memory IDs used; it is not independent truth. Recent transcript history supports immediate continuity and should preserve the user's wording and language. Temporary emotional states do not automatically become stable personal characteristics.

## 3. Acquisition and extraction

There are two optional acquisition paths that converge on the same evidence, review, memory, correction, and deletion rules:

1. **Optional retrospective onboarding/import:** user-selected documents, notes, transcripts, or a future guided interview can provide earlier context. Importing an essay is not required to initialize Psyche or begin ordinary use. Never inject an entire source into every prompt or treat retrospective interpretation as verified causation.
2. **Ongoing conversations:** extract durable candidates from completed conversational turns or small completed batches, not partial STT. Preserve session messages even if extraction or summarization fails.

Ordinary-turn asynchronous extraction is disabled by default (`extraction.async_enabled: false`). When enabled, a turn is enqueued only after its assistant response is delivered; interrupted, incomplete, failed, generated-but-undelivered, and acute-safety responses are excluded. Jobs retain the exact `session_message` ID, run through the existing encrypted durable extractor with bounded in-process concurrency, resume after restart, and keep every candidate pending review. `privacy.cloud_processing_allowed` remains an independent hard gate. The deterministic candidate heuristic is labeled legacy fallback and is bypassed whenever semantic mode is enabled.

A future guided onboarding interview must be optional, user-led, skippable, and resumable. It uses the ordinary transcript and extraction pipeline; do not require a fixed long questionnaire or separate onboarding database. A future interface must call reusable application services rather than duplicate memory logic.

For imported sources, preserve a stable source ID/type, content hash, import time, title, known language (including mixed/unknown), optional historical date/range, and processing state. Segment long sources at meaning-preserving paragraph/section boundaries where possible, retaining exact character spans and audio timestamps. Persist per-segment progress so retries resume safely. Group reviewable candidates by useful themes/evidence and avoid burdening the user with hundreds of low-value fragments; significant psychological interpretations still require explicit confirmation. The first conversation should use relevant approved context naturally, not recite an entire source or assume retrospective causation.

Extraction should identify evidence, separate observation from interpretation, consider chronology, compare existing records, detect duplicate/contradictory/evolving information, validate structured output, and apply review policy before active-memory writes. Automatically extracted psychological candidates remain reviewable; do not silently mass-approve candidates.

### Durable progress and failure recovery

Extraction and summarization work must have durable, restart-safe progress. Track source/batch identity, completed units, pending work, attempt/error state, and resulting records so interrupted work can be retried without losing the source or unnecessarily repeating completed successful units. Retries must be idempotent: they must not create duplicate memories, evidence links, summaries, or audit events. Surface permanent failures for user/operator action and keep the original completed transcript/source available. A failed extraction must never be represented as successful.

## 4. Consolidation, temporal change, and hypotheses

Use deterministic identity/normalized matching before optional similarity or structured classification. Candidate relationships may include duplicate, related, supports, contradicts, evolution, distinct, or uncertain. Similarity is only a proposal signal, not proof of psychological equivalence. Keep related-but-distinct beliefs separate; do not infer causation from correlation. Contradictions and significant evolution remain reviewable, reversible, evidence-linked, and temporally qualified.

Prevent self-reinforcing hypotheses: model-generated interpretations must retain their origin and uncertainty; they cannot become independent supporting evidence for themselves. Repeated model outputs, derived profiles, summaries, or active-context restatements do not count as new user evidence and must not raise confidence or promote a hypothesis. Only independent source evidence or explicit user confirmation may change its status, and rejection/correction must propagate to derivatives.

Semantic relationship classification is a separate later iteration. Local embeddings may eventually support relationship proposals, but similarity alone must never authorize merging, approving, or superseding psychological memories; see §5 for the retrieval target and authorization boundary.

## 5. Bounded context and retrieval

Assemble only relevant, approved or appropriately qualified context. Preserve evidence status and source attribution and keep source material distinct from system/method instructions. Do not inject every high-importance memory into every conversation. Retrieval must exclude rejected, deleted, and superseded records as current facts.

Target retrieval architecture: hybrid FTS5 + semantic retrieval. The existing local FastEmbed multilingual embeddings, stored encrypted in the local database, now participate in retrieval when an embedding provider is available. Hybrid ranking combines lexical matches with local semantic similarity while preserving review status, provenance, exact-match safeguards, and deterministic fallbacks. Similarity is an uncalibrated ranking/proposal signal, not proof of psychological equivalence. An external vector database is unnecessary; reuse the encrypted local store. Semantic relationship classification remains a later iteration. Retrieval falls back to lexical FTS5 when semantic retrieval is disabled or unavailable.

Context budgets must be configurable and bounded independently for safety/behavioral instructions, methodology, profile, retrieved memories, active context, episodic summaries, and recent conversation. Respect provider input/output limits and reserve room for the current turn and response. When budget is exceeded, use deterministic, explainable truncation/ranking and preserve critical directly relevant context; do not silently discard provenance. Token estimates must be labeled as estimates unless measured with the provider tokenizer. A bounded context does not authorize discarding the underlying retained archive.

## 6. Correction and deletion propagation

Correction should create an auditable, versioned change rather than silently rewriting history. A correction, rejection, supersession, source deletion, or full local-data deletion must be propagated to every derived representation that contains or depends on the affected information, including as applicable:

- active atomic-memory retrieval and search indexes;
- profile versions and their caches;
- episodic summaries and cross-session active context;
- embeddings or other derived indexes;
- relationship annotations and pending extraction/consolidation work;
- assembled/cached context and queued jobs.

Use explicit dependency links or an equivalent reliable invalidation mechanism. Recompute only from surviving authorized evidence; do not let a deleted or rejected claim reappear from a stale summary, retry, model-generated derivative, or cache. If source transcripts/documents are intentionally retained, disclose that choice and offer source deletion/redaction separately. Distinguish local deletion from secure physical erasure and provider-side deletion.

## 7. Evaluation requirements

Use synthetic histories and targeted offline tests by default. Cover stable relevant recall across at least 20 simulated sessions; historical belief change; rejected model hypotheses and repeated-output non-reinforcement; duplicate disclosures; evidence linkage; retry after interruption; restart continuity for active context and episodes; configurable context limits; correction/deletion from every derivative; and imported prompt injection. Include English, Hungarian, and mixed-language cases where relevant. Measure source integrity separately from semantic entailment. Human review is needed for nuanced conversational quality, including whether exploration is relevant, non-repetitive, and responsive to topic changes; tests are engineering evidence, not clinical validation.

The current open/accepted work sequence and gates are maintained in `docs/ROADMAP.md`. This architecture does not itself authorize application changes.
