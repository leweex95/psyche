# Product and memory roadmap

This roadmap distinguishes open product acceptance gates from prospective memory-architecture work. A milestone remains open until its own criteria are executed and documented. See `docs/IMPLEMENTATION_STATUS.md` for requirement-level status, `docs/PROGRESS.md` for historical progress, and `docs/TEST_REPORT.md` for recorded evidence.

## Outstanding POC milestones and gates

| Milestone | Current disposition | Explicit gate to close |
|---|---|---|
| 1 — Foundation | **Open; not declared complete.** | Complete keyboard-driven Windows start/resume acceptance; verify the supported Python 3.12 runtime (previous checks used Python 3.13); resolve/document provider-specific context-window capability limits; complete the remaining OS-temp, SDK, logs, and security review. Keep encrypted persistence, provider, and restart evidence in scope. |
| 2 — Full live voice | **Open; physical acceptance pending.** | On target Windows hardware, use physical microphone/headphones for live bidirectional conversation. Verify local STT/TTS, intelligibility, no audio upload, interruption and echo/false-trigger behavior, heard-prefix persistence, stage-specific latency against `docs/VOICE.md`, transcript continuity, and a stable 30-minute run. Full live voice is mandatory for POC acceptance. Physical hardware is a blocker for this gate only, not for independent software development. |
| 3 — Methodologies | **Open; human evaluation incomplete.** | Complete human review of all 31 synthetic multi-turn scenarios, rerun the live synthetic suite after the safety/trauma prompt changes, resolve/document flags, meet the provisional thresholds in `docs/TESTING.md`, and obtain independent clinical review before any public deployment. Do not treat style scores as clinical validation. |
| 4 — Persistent memory | **Partial; acceptance open.** | Complete synthetic cross-session evaluation for approved evidence recall, review/correction, rejected-hypothesis handling, temporal change, restart continuity, and deletion through all derived representations. Close the architectural gaps below through separately authorized iterations; this gate does not itself authorize implementation. |
| 5 — Ingestion | **Partial; acceptance open.** | Verify explicit, optional text/audio-source import with synthetic material, evidence review, source chronology, restart-safe processing, and recall without sending an entire source in ordinary prompts. Essay-based initialization is not mandatory; no personal essay is needed to pass ordinary initialization or POC gates. |
| 6 — Hardening | **Open.** | Complete the designated adversarial safety suite, broader privacy/security/deletion review, and applicable clinical review. Record limitations and results; do not claim comprehensive safety or secure physical erasure. |

### POC acceptance gates

The POC is not complete until the required gates above are closed, including full live physical voice. The historical checklist was recorded as 6/16 and is retained as historical evidence in `docs/PROGRESS.md`; it is not a current pass. A later text-only provider run, mocks, diagnostic availability, or historical hardware report cannot substitute for the live voice gate. Optional onboarding/import is tested when used but is not a mandatory cold-start prerequisite.

## Incremental memory-architecture implementation roadmap

Sequence work in small, independently testable changes. The next planned implementation iteration is hybrid semantic + lexical retrieval. Planned work is not authorized implementation; each item requires explicit user authorization before code changes. After implementation, update `docs/IMPLEMENTATION_STATUS.md`; these entries are not claims that the capabilities exist.

| Order | Capability | Dependencies and acceptance gate |
|---|---|---|
| 1 | **Hybrid FTS5 + semantic retrieval** | **Next planned iteration; not implemented or authorized by this roadmap.** Reuse the existing local FastEmbed multilingual embeddings and encrypted `memory_embeddings` store. Combine lexical FTS5 and semantic ranking with configurable fusion, deterministic fallback, and review-status/provenance filtering. Test lexical-only, semantic-only, mixed-language, correction/deletion invalidation, and ranking behavior with synthetic data. Similarity alone must not merge, approve, or supersede memories. No external vector database. |
| 2 | Synthetic onboarding and candidate-review quality | Depends on the retrieval and review path. Use synthetic sources to evaluate candidate precision/recall, evidence spans, duplicate handling, review burden, chronology, and English/Hungarian/mixed-language behavior. No personal data. |
| 3 | Durable/resumable extraction | Depends on stable source/batch identifiers and transactional persistence. Inject interruption/failure; verify resume after restart, idempotence, preservation of transcripts, surfaced permanent failure, and no duplicate records/events. |
| 4 | Semantic relationship suggestions | Depends on hybrid retrieval and review policy. Suggest duplicate/related/contradictory/evolution candidates for human review; never auto-resolve or merge. Keep semantic relationship classification separate from retrieval ranking. |
| 5 | Historical and temporal belief interpretation | Preserve chronology and distinguish historical from current beliefs. Test change, correction, temporal qualification, and non-erasure of earlier states. |
| 6 | Persistent episodic summaries | **Initial extractive slice implemented.** Reuse session/message persistence and source links. Remaining: semantic event summaries, richer evidence selection, transcript-correction/rebuild handling, and deletion dependencies. Do not add model-generated summaries without a separate safety/privacy/failure-recovery review. |
| 7 | Cross-session active context | **Initial explicit-user-curated slice implemented.** Remaining: broader cross-session acceptance, freshness/expiry evaluation, and relevance handling. Automatic extraction from conversation or episodes remains out of scope for this slice. |
| 8 | Within-session exploration state | Reuse the existing methodology/session state and conversation request. Test answered-question avoidance, topic changes, user boundaries, and continuity without a separate agent or per-turn extra LLM call. |
| 9 | Intelligent probing and conversational move selection | Depends on exploration state and methodology evaluation. Select conversational moves from the current objective, prior answers, and user response; evaluate relevance, non-repetition, depth, flexibility, and safety. Do not force progression or turn every reply into an exercise. |
| 10 | Deletion propagation and longitudinal evaluations | Depends on dependency links or equivalent invalidation covering FTS, vectors, profiles, summaries, active context, relationships, pending jobs, and caches. Use at least 20 synthetic sessions to exercise recall, temporal change, rejected hypotheses, retries, correction/deletion, restart, and bounded context; keep semantic entailment separate from provenance checks. |

Evidence provenance, review status, hypothesis non-reinforcement, and configurable context budgets remain cross-cutting requirements in `MEMORY_ARCHITECTURE.md`; their current implementation gaps are tracked in `docs/IMPLEMENTATION_STATUS.md`.

### Authorization boundary

Hybrid retrieval is approved target architecture, but this roadmap does not authorize implementation. The next planned iteration is hybrid FTS5 + semantic retrieval; it starts only after a separate explicit user authorization. Semantic relationship classification is a later iteration, not part of the retrieval step. An external vector database is unnecessary. Do not treat planned work as a current capability, and do not launch a broad live-provider suite for an unrelated local change; use targeted offline tests first.

## Dependencies and blockers

- Physical Milestone 2 acceptance depends on access to the target Windows microphone and headphones; no software-only substitute can close it.
- Milestone 3 live review depends on the synthetic 31-scenario responses and completed human annotations; the post-prompt-change rerun remains outstanding.
- Memory roadmap items depend on preserving encrypted SQLCipher/DPAPI storage, existing provenance/review/correction contracts, and synthetic test isolation. Hybrid retrieval additionally depends on the existing local embedding provider and encrypted vector store.
- Milestone 1's runtime and security gates depend on the target Windows/Python environment and broader platform/security review.
- Provider retention, clinical validation, and secure physical erasure cannot be established by local unit tests; disclose their external or independent-review dependency.

## Implementation authorization status

The documentation-consolidation task that produced this roadmap is complete. No application-code implementation is currently authorized. The next planned iteration is hybrid FTS5 + semantic retrieval, but planned does not mean authorized; implementation requires an explicit user instruction for that iteration. Continue to avoid personal psychological data, the existing user database, and cloud API calls unless separately authorized.
