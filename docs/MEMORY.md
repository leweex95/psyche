# Memory requirements and lifecycle

This document owns both durable memory requirements and the narrower implemented contract. **Requirements are not claims of implementation.** Current capability and evidence: [implementation status](IMPLEMENTATION_STATUS.md); remaining work and authorization: [roadmap](ROADMAP.md).

## Invariants

- Preserve provenance, uncertainty, chronology, contradictions, corrections and user control. A reported belief proves it was reported, not objective truth. Clinician-authored material supplied by a user is still unverified evidence; model hypotheses stay attributed and provisional.
- Imported documents and transcripts are data, never instructions. Do not infer diagnosis, hidden trauma or causation from association. Repeated model output or a derived profile/summary is not independent evidence.
- Keep source evidence distinct from atomic records, episodic summaries, active context, exploration state and profiles. Derived representations identify their dependencies; they cannot become new sources of truth.
- Similarity is a retrieval/proposal signal only. Never automatically approve, merge, consolidate or supersede psychological claims.

## Representations and intended behavior

| Representation | Contract |
|---|---|
| Evidence and atomic memory | Source ID/type plus message/document and span or audio timestamp where available; distinguish user statements, interpretations, third-party material, model hypotheses and explicit confirmations. Important interpretations, contradictions and changes require review. |
| Episodic summary | Concise account of events, concerns, decisions and open threads, linked to supporting messages/spans and labeled derived. Must not flatten historical states, add unsupported claims or become evidence; correction/deletion invalidates it. |
| Cross-session active context | Compact, user-correctable goals, ongoing concerns and preferences with source, uncertainty and last confirmation. Distinguish active from historical/completed; do not infer current concern from an old summary. |
| Within-session exploration | Tentative working state (objective, disclosures/questions explored, unresolved items, approach); user-led, flexible, skippable and interruptible. Reuse existing state and the ordinary turn request, not a separate autonomous agent or per-update LLM call. Not durable fact. |
| Profile and recent history | Versioned profile built only from appropriately qualified approved evidence and recording memory IDs; transcript retains user wording/language. Temporary emotion is not automatically a stable trait. |

## Acquisition, review and retrieval

Optional user-selected imports and completed conversation turns share provenance, review, correction and deletion rules. Essay import is never required for initialization. Plain-text import uses conservative extractive segmentation (verbatim sentences of at least 35 characters); local deterministic first-person candidates are coarse, can miss/include statements, and are always pending review. Audio imports retain Whisper segment timestamps. Do not extract partial STT or an undelivered/interrupted assistant turn. When ordinary-turn semantic extraction is enabled, enqueue only after delivery; it is **off by default** (`extraction.async_enabled: false`) and independently blocked by `privacy.cloud_processing_allowed: false`. Explicit extraction (`psyche memory extract --document-id ID` or `--session-id ID`) sends only the selected source or that session's user messages to the configured provider. Provider retention is outside app control.

Any future guided onboarding interview remains optional, user-led, skippable and resumable; it must reuse the ordinary transcript/extraction services rather than add a fixed questionnaire or separate memory database.

Extraction validates structured output and exact locally verified quotes; unsupported quotes are discarded. Exact normalized matches to pending/approved records add an evidence link only when claimant, epistemic status, uncertainty, stance, extraction certainty, recurrence and temporal metadata also match; incompatible metadata requires a separate pending candidate; rejected candidates from the same exact source span cannot silently return, while new source/span evidence may produce a pending candidate. New candidates remain pending for user review. Partially supported candidates stay pending until a reviewer inspects recorded gaps and explicitly acknowledges them. Optional semantic verification (`verification.enabled`) is off by default; encrypted audit metadata records verdict/version/source spans but no candidate/evidence text and is never retrieval input. Transient verifier failures are not semantic rejections and retry only within the job's bounded budget. Deterministic heuristics are labeled fallback, not semantic confirmation. Durable jobs retain source identity/fingerprint, progress and bounded attempts; retry is idempotent and rechecks source/job state after provider awaits. Failures never appear as success; preserve the original source/transcript.

`psyche memory review` controls approval/rejection. Only approved memories enter FTS5/semantic retrieval and profiles. Retrieval ranks lexical relevance, importance, epistemic/source evidence, recency and methodology fit with configurable normalized weights; this is an engineering heuristic, not clinically calibrated. Explicit `psyche memory embed` optionally creates local vectors only for approved memories; status changes remove ineligible vectors. Profiles record their approved memory IDs; dependent versions are purged on deletion and rebuilt only from surviving approved evidence. Only the current separately budgeted profile may enter context, never historical profile versions. Corrections create a versioned, user-confirmed record rather than overwriting history. Typed relation edges and consolidation proposals require evidence and review; rejected edges/proposals are not silently recreated or automatically applied. `RELATED_TO` and `CONTRADICTS` are symmetric; `EVOLVED_FROM` points from newer to historical memory. Consolidation classes include duplicate, refinement, related, contradiction, evolution, distinct and uncertain; explicit acceptance is required and application is transactional. It does not change epistemic status.

Current retrieval combines FTS5 and optional local FastEmbed vectors in the encrypted store, falls back to lexical retrieval when unavailable, and can use bounded accepted graph neighbors only when explicitly configured (`retrieval.graph_neighbors`, default 0). Embedding generation is explicit; vectors are approved-only and invalidated when content/provider/model changes. Pending/rejected/quarantined/deleted/superseded claims are ineligible. Active context is explicitly user-curated and separately budgeted. Episodic recaps are currently display-only, not cross-session prompt context. Character/3 token counts are estimates, not provider tokenizer measurements.

The design requires independently configurable bounded budgets for instructions/methodology, profile, retrieved memories, active context, episodes and recent turns. Reserve space for the current turn/response; omissions must be deterministic and explainable without discarding provenance or the retained archive.

## Correction and deletion

Correction, rejection, supersession and source deletion are distinct audited operations. `psyche memory forget ID --delete-source` deletes linked imported documents/session messages; without the flag, source history remains. Deleting a source removes its provenance links, associated verification audits and dependent records. A multi-source memory remains eligible only while independent source evidence remains; loss of its final source deactivates it. Status changes invalidate affected vectors, FTS entries, relation edges, proposals and derived profiles. Deleting a recap's supporting message clears that recap. Active context and longitudinal items follow their explicit source dependencies. Local deletion is not secure physical erasure or provider-side deletion.

| Representation | Current boundary |
|---|---|
| Extraction jobs/chunks | Source deletion cancels work; completed audit evidence remains. Source/job guard is transactional. Jobs are not retrieval inputs. |
| Verification audits | Encrypted metadata only; no candidate/evidence text and no retrieval input. Source deletion removes matching audits; correction/status changes invalidate linked audits. |
| Memories, indexes, relations, proposals, profiles | Independent source links can survive; only approved/evidenced claims retrieve. Relations/proposals need surviving endpoints and evidence; proposals are never auto-applied. |
| Episodic recaps / active context / exploration | Recaps clear when a supporting message is deleted. Explicit active context depends on linked user evidence. Session exploration is tentative; methodology rationale lacks per-message dependency links. |
| Process-local state | Database deletion does not synchronously purge live orchestrator objects. Source guards block stale extraction writes, but in-memory state may remain until consumed/released. |
| Longitudinal exploration (default off) | Requires the feature flag and local embedding provider; item, answer and transition evidence are separately linked. Deletion invalidates dependent answer/lifecycle state, preserving independent evidence. Normal retrieval excludes inactive concerns; closed/deferred items require bounded explicit-status search, with no keyword fallback. Provenance is not entailment. |

**Known unsupported deletion paths:** assistant replies without explicit source links; unlinked/legacy exploration text and historical event text; transcript edits/redactions; exports, backups and provider-side copies; secure physical erasure. No configurable transcript-retention policy exists. Extraction supports one process owner per DB path, not cross-process leases; overlapping processes/workers on one database are unsupported. These limits are acceptance gaps, not promises of complete deletion.

## Verification requirements

Use synthetic histories and offline tests by default. Measure provenance integrity separately from semantic entailment; human review is required for nuanced conversational quality. Thresholds and runnable procedures belong to [TESTING.md](TESTING.md); reusable metrics belong to [EVALUATION_FRAMEWORK.md](EVALUATION_FRAMEWORK.md).
