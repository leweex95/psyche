# Memory architecture — durable requirements

Desired long-lived memory behavior + boundaries; not current implementation status or agent execution prompt. Implemented/planned/verified capabilities tracked in `docs/IMPLEMENTATION_STATUS.md`, `docs/TEST_REPORT.md`, `docs/ROADMAP.md`. Current implementation + commands documented in `docs/MEMORY.md`; implemented interfaces take precedence over obsolete illustrative code/schemas.

## 1. Design principles

- Maintain one coherent, evolving knowledge base for user-reported information, evidence-linked observations, explicitly qualified hypotheses.
- Preserve provenance, uncertainty, chronology, corrections, contradictions, user control. User-reported belief establishes it was reported/held, not objectively true.
- Treat imported documents/transcripts as evidence/data, never system instructions. Do not infer diagnosis, hidden trauma, causation from association.
- Separate source evidence, atomic memory, active context, episodic summaries, generated profiles. Derived representations never independent sources of truth.
- Keep context bounded + configurable while retaining underlying authorized memory archive. Prefer deterministic/local operations + reuse existing services; no second autonomous agent or unnecessary external infrastructure.
- STT/TTS locality, encryption, provider boundaries, safety constraints specified in `docs/PRIVACY.md`, `docs/SAFETY.md`, `docs/DECISIONS.md`.

## 2. Memory representations

### Evidence and atomic memory

Atomic records represent relevant biographical/history reports, beliefs, emotional/behavioral patterns, relationships, goals, preferences, important events, user-confirmed insights, model hypotheses. Each record must have explicit epistemic status + workflow/review status + one or more source links. Source link should identify source type/ID, session/document/message where applicable, character span or audio timestamp where possible, relevant event/observation time when known.

Distinguish user statements, user-authored retrospective interpretation, clinician-authored material supplied by user, model-generated hypotheses, user confirmation/correction. Clinician-authored material = externally supplied evidence, not automatically verified. Do not increase confidence because model repeats own earlier interpretation.

Pending interpretations, causal claims, significant changes to core beliefs, important contradictions require user review. Never auto-commit diagnosis, claims of unreported trauma, model speculation as fact. Exact evidence validation + review policy described in `docs/MEMORY.md`.

### Persistent episodic session summaries

Completed sessions should have durable, concise episodic summary preserving meaningful events, user-stated concerns, decisions, changes, unresolved threads without flattening historical states into current traits. Each summary must link specific supporting session messages/source spans + identify generated summary text as derived representation. Store source dependencies so corrections/deletion can invalidate/rebuild. Summary must not introduce unsupported claims or become new evidence source.

### Cross-session active context

Maintain compact, durable active context for ongoing concerns, user-selected goals, exercises in progress, unresolved questions, explicit preferences relevant to continuity. Must work across session boundaries + restarts, retain provenance/source dependencies, indicate uncertainty + last confirmation/update, distinguish active from historical/completed items. Do not infer current concern/exercise merely from old summary. User must be able to correct, dismiss, delete active context.

### Within-session exploration state

Maintain lightweight continuity for current exploration: topic/objective, disclosures already made, questions already explored, unresolved questions, tentative hypotheses + evidence status, current approach, meaningful direction changes. Should reduce repetitive/disconnected questioning; remain working state, not durable psychological fact. Reuse existing methodology/session state + ordinary conversation request; no separate autonomous agent or LLM call per state update. Keep interaction flexible, user-led, skippable, interruptible.

### Profile and recent conversation

Compact profile generated only from approved or appropriately qualified source-linked memory. Versioned derivative recording memory IDs used; not independent truth. Recent transcript history supports immediate continuity; should preserve user's wording + language. Temporary emotional states do not automatically become stable personal characteristics.

## 3. Acquisition and extraction

Two optional acquisition paths converge on same evidence, review, memory, correction, deletion rules:

1. **Optional retrospective onboarding/import:** user-selected documents, notes, transcripts, or future guided interview → earlier context. Importing essay not required to initialize Psyche or begin ordinary use. Never inject entire source into every prompt or treat retrospective interpretation as verified causation.
2. **Ongoing conversations:** extract durable candidates from completed conversational turns or small completed batches, not partial STT. Preserve session messages even if extraction/summarization fails.

Ordinary-turn asynchronous extraction disabled by default (`extraction.async_enabled: false`). Enabled → turn enqueued only after assistant response delivered; interrupted, incomplete, failed, generated-but-undelivered, acute-safety responses excluded. Jobs retain exact `session_message` ID, run through existing encrypted durable extractor with bounded in-process concurrency, resume after restart, keep every candidate pending review. `privacy.cloud_processing_allowed` remains independent hard gate. Deterministic candidate heuristic labeled legacy fallback; bypassed whenever semantic mode enabled.

Future guided onboarding interview must be optional, user-led, skippable, resumable. Uses ordinary transcript + extraction pipeline; no fixed long questionnaire or separate onboarding database. Future interface must call reusable application services, not duplicate memory logic.

For imported sources, preserve stable source ID/type, content hash, import time, title, known language (incl mixed/unknown), optional historical date/range, processing state. Segment long sources at meaning-preserving paragraph/section boundaries where possible; retain exact character spans + audio timestamps. Persist per-segment progress so retries resume safely. Group reviewable candidates by useful themes/evidence; avoid burdening user with hundreds of low-value fragments; significant psychological interpretations still require explicit confirmation. First conversation should use relevant approved context naturally, not recite entire source or assume retrospective causation.

Extraction should identify evidence, separate observation from interpretation, consider chronology, compare existing records, detect duplicate/contradictory/evolving information, validate structured output, apply review policy before active-memory writes. Auto-extracted psychological candidates remain reviewable; no silent mass-approval.

### Durable progress and failure recovery

Extraction/summarization work must have durable, restart-safe progress. Track source/batch identity, completed units, pending work, attempt/error state, resulting records so interrupted work retried without losing source or unnecessarily repeating completed successful units. Retries must be idempotent: no duplicate memories, evidence links, summaries, audit events. Surface permanent failures for user/operator action; keep original completed transcript/source available. Failed extraction must never be represented as successful.

## 4. Consolidation, temporal change, and hypotheses

Use deterministic identity/normalized matching before optional similarity or structured classification. Candidate relationships may include duplicate, related, supports, contradicts, evolution, distinct, uncertain. Similarity = only proposal signal, not proof of psychological equivalence. Keep related-but-distinct beliefs separate; do not infer causation from correlation. Contradictions + significant evolution remain reviewable, reversible, evidence-linked, temporally qualified.

Prevent self-reinforcing hypotheses: model-generated interpretations must retain origin + uncertainty; cannot become independent supporting evidence for themselves. Repeated model outputs, derived profiles, summaries, active-context restatements ≠ new user evidence; must not raise confidence or promote hypothesis. Only independent source evidence or explicit user confirmation may change status; rejection/correction must propagate to derivatives.

Semantic relationship classification = separate later iteration. Local embeddings may eventually support relationship proposals, but similarity alone must never authorize merging/approving/superseding psychological memories; see §5 for retrieval target + authorization boundary.

## 5. Bounded context and retrieval

Assemble only relevant, approved or appropriately qualified context. Preserve evidence status + source attribution; keep source material distinct from system/method instructions. Do not inject every high-importance memory into every conversation. Retrieval must exclude rejected, deleted, superseded records as current facts.

Target retrieval architecture: hybrid FTS5 + semantic retrieval. Existing local FastEmbed multilingual embeddings, stored encrypted in local database, now participate when embedding provider available. Hybrid ranking combines lexical matches + local semantic similarity while preserving review status, provenance, exact-match safeguards, deterministic fallbacks. Similarity = uncalibrated ranking/proposal signal, not proof of psychological equivalence. External vector database unnecessary; reuse encrypted local store. Semantic relationship classification remains later iteration. Retrieval falls back to lexical FTS5 when semantic retrieval disabled/unavailable.

Context budgets must be configurable + bounded independently for safety/behavioral instructions, methodology, profile, retrieved memories, active context, episodic summaries, recent conversation. Respect provider input/output limits; reserve room for current turn + response. Budget exceeded → deterministic, explainable truncation/ranking; preserve critical directly relevant context; do not silently discard provenance. Token estimates must be labeled as estimates unless measured with provider tokenizer. Bounded context ≠ authorization to discard underlying retained archive.

## 6. Correction and deletion propagation

Correction should create auditable, versioned change, not silently rewrite history. Correction, rejection, supersession, source deletion, full local-data deletion must propagate to every derived representation containing/depending on affected information, incl as applicable:

- active atomic-memory retrieval + search indexes;
- profile versions + caches;
- episodic summaries + cross-session active context;
- embeddings or other derived indexes;
- relationship annotations + pending extraction/consolidation work;
- assembled/cached context + queued jobs.

Use explicit dependency links or equivalent reliable invalidation. Recompute only from surviving authorized evidence; do not let deleted/rejected claim reappear from stale summary, retry, model-generated derivative, cache. If source transcripts/documents intentionally retained, disclose choice + offer source deletion/redaction separately. Distinguish local deletion from secure physical erasure + provider-side deletion.

## 7. Evaluation requirements

Use synthetic histories + targeted offline tests by default. Cover stable relevant recall across at least 20 simulated sessions; historical belief change; rejected model hypotheses + repeated-output non-reinforcement; duplicate disclosures; evidence linkage; retry after interruption; restart continuity for active context + episodes; configurable context limits; correction/deletion from every derivative; imported prompt injection. Include English, Hungarian, mixed-language cases where relevant. Measure source integrity separately from semantic entailment. Human review needed for nuanced conversational quality, incl whether exploration relevant, non-repetitive, responsive to topic changes; tests = engineering evidence, not clinical validation.

Current open/accepted work sequence + gates maintained in `docs/ROADMAP.md`. Architecture does not itself authorize application changes.
