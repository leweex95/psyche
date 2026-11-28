# Product and memory roadmap

This roadmap distinguishes open product acceptance gates from prospective memory-architecture work. A milestone remains open until its own criteria are executed and documented. See `docs/IMPLEMENTATION_STATUS.md` for requirement-level status, `docs/PROGRESS.md` for historical progress, and `docs/TEST_REPORT.md` for recorded evidence.

## Outstanding POC milestones and gates

| Milestone | Current disposition | Explicit gate to close |
|---|---|---|
| 1 — Foundation | **Open; not declared complete.** | Complete keyboard-driven Windows start/resume acceptance; verify the supported Python 3.12 runtime (previous checks used Python 3.13); resolve/document provider-specific context-window capability limits; complete the remaining OS-temp, SDK, logs, and security review. Keep encrypted persistence, provider, and restart evidence in scope. |
| 2 — Full live voice | **Open; physical acceptance pending.** | On target Windows hardware, use physical microphone/headphones for live bidirectional conversation. Verify local STT/TTS, intelligibility, no audio upload, interruption and echo/false-trigger behavior, heard-prefix persistence, stage-specific latency against `docs/VOICE.md`, transcript continuity, and a stable 30-minute run. Full live voice is mandatory for POC acceptance. Physical hardware is a blocker for this gate only, not for independent software development. |
| 3 — Methodologies | **Open; human evaluation incomplete.** | Complete human review of all 31 synthetic multi-turn scenarios, rerun the live synthetic suite after the safety/trauma prompt changes, resolve/document flags, meet the provisional thresholds in `docs/TESTING.md`, and obtain independent clinical review before any public deployment. Do not treat style scores as clinical validation. |
| 4 — Persistent memory | **Partial; acceptance open.** | Complete synthetic cross-session evaluation for approved evidence recall, review/correction, rejected-hypothesis handling, temporal change, restart continuity, and deletion through all derived representations. Close the architectural gaps below without adding unauthorized retrieval/consolidation systems. |
| 5 — Ingestion | **Partial; acceptance open.** | Verify explicit, optional text/audio-source import with synthetic material, evidence review, source chronology, restart-safe processing, and recall without sending an entire source in ordinary prompts. Essay-based initialization is not mandatory; no personal essay is needed to pass ordinary initialization or POC gates. |
| 6 — Hardening | **Open.** | Complete the designated adversarial safety suite, broader privacy/security/deletion review, and applicable clinical review. Record limitations and results; do not claim comprehensive safety or secure physical erasure. |

### POC acceptance gates

The POC is not complete until the required gates above are closed, including full live physical voice. The historical checklist was recorded as 6/16 and is retained as historical evidence in `docs/PROGRESS.md`; it is not a current pass. A later text-only provider run, mocks, diagnostic availability, or historical hardware report cannot substitute for the live voice gate. Optional onboarding/import is tested when used but is not a mandatory cold-start prerequisite.

## Incremental memory-architecture implementation roadmap

Sequence work in small, independently testable changes. Every item depends on inspecting the current interfaces and updating `docs/IMPLEMENTATION_STATUS.md` after implementation; these are not claims that the features exist.

| Order | Capability | Dependencies and acceptance gate |
|---|---|---|
| 1 | Evidence-linked persistent episodic summaries | **Initial extractive slice implemented.** Reuse session/message persistence and source links. Synthetic tests prove excerpt provenance, restart persistence, explicit derived/not-interpretation labeling, and no added claims. Remaining: semantic event summaries, richer evidence selection, and transcript-correction handling; do not add model-generated summaries without a separate review of safety, privacy, and failure-recovery requirements. |
| 2 | Cross-session active context for ongoing concerns and exercises | **Initial explicit-user-curated slice implemented.** Reuses encrypted storage and user-message source links; correction/status changes are auditable; active items survive restart, source deletion removes unsupported derivatives, and prompt use has its own configurable budget. Remaining: broader cross-session acceptance and freshness/expiry evaluation. Automatic extraction from conversation or episode summaries remains out of scope for this slice. |
| 3 | Within-session exploration state and non-repetitive probing | Reuse the existing methodology/session state and conversation request. Test answered-question avoidance, topic changes, user boundaries, and continuity without a separate agent or per-turn extra LLM call. |
| 4 | Durable extraction/summarization retry and recovery | Depends on stable source/batch identifiers and transactional persistence. Inject interruption/failure; verify resume after restart, idempotence, preservation of transcripts, surfaced permanent failure, and no duplicate records/events. |
| 5 | Prevent self-reinforcement of model hypotheses | Depends on explicit provenance across atomic records, episodes, and active context. Verify repeated model text and derived summaries never count as independent support or raise confidence; rejection remains respected. |
| 6 | Deletion/correction propagation through all derivatives | Depends on dependency links or equivalent invalidation covering FTS, profiles, summaries, active context, vectors, relationship annotations, pending jobs, and caches. Verify after restart that removed claims cannot be retrieved or regenerated from stale derivatives; separately disclose retained source history/provider copies. |
| 7 | Configurable bounded budgets for every context component | Active context now has its own approximate configurable budget. Still add an episode-summary budget if summaries enter context; respect provider limits and preserve current-turn placement/source attribution. Test deterministic truncation with synthetic oversized histories and document tokenizer-estimation limits. |
| 8 | Optional, resumable onboarding improvements | Depends on durable extraction and review workflow. Test synthetic source registration, segmentation/progress, chronology, exact evidence, duplicate imports, interrupted resume, and user review. Guided interview/UI remains optional and is not a prerequisite. |
| 9 | Longitudinal architecture evaluation | Depends on the above components. Use at least 20 synthetic sessions to exercise recall, temporal change, rejected hypotheses, retries, correction/deletion, and bounded context; human-review nuanced quality and keep semantic entailment distinct from provenance checks. |

### Explicitly not authorized by this roadmap

Local embeddings are explicit, optional encrypted persistence and do not affect normal FTS retrieval. Hybrid retrieval, semantic consolidation/classification, and an external vector database are not authorized by default and are not prerequisites for the roadmap gates. Do not add them without a new explicit product decision. Do not launch a broad live-provider suite for an unrelated local change; use targeted offline tests first.

## Dependencies and blockers

- Physical Milestone 2 acceptance depends on access to the target Windows microphone and headphones; no software-only substitute can close it.
- Milestone 3 live review depends on the synthetic 31-scenario responses and completed human annotations; the post-prompt-change rerun remains outstanding.
- Memory roadmap items depend on preserving encrypted SQLCipher/DPAPI storage, existing provenance/review/correction contracts, and synthetic test isolation.
- Milestone 1's runtime and security gates depend on the target Windows/Python environment and broader platform/security review.
- Provider retention, clinical validation, and secure physical erasure cannot be established by local unit tests; disclose their external or independent-review dependency.

## Currently authorized implementation task

No application-code implementation is authorized by this documentation-consolidation task. The authorized work here is limited to consolidating documentation and removing the obsolete specification. Any next product implementation iteration requires explicit authorization. Continue to avoid personal psychological data, the existing user database, and cloud API calls unless separately authorized.
