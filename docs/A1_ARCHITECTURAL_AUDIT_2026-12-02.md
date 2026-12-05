# A1 architectural completeness audit — 2026-12-02

## Decision summary

- Scope: trace requested product capabilities through production composition,
  runtime paths, persistence boundaries, integrated tests. Documentation-only
  audit; no production code, prompts, defaults, or evaluation labels changed.
- Repo has substantial implemented components and several useful synthetic
  integrated paths, but no single end-to-end gate establishes product acceptance.
  Milestones 1–6 remain open/partial per
  [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md).
- Highest product-risk gap: extraction/semantic interpretation quality not
  established. R3.3 adjudication records high-severity distortions; 4V.R strict
  gates failed. Preserve as future evaluation requirements. Do not optimize
  prompts/semantics until multi-provider evaluation harness and separately
  authorized iteration exist.
- One concrete code-contract defect found: active-context status values in
  `ActiveContextMixin` exceed SQL CHECK constraint. See A1-G1 below. Recorded,
  not fixed, in this audit.
- R3.3 commit `31e29f3` pushed to `feat/milestones-3-5-acceptance`; observed
  GitHub `verify` checks completed successfully. Validates pushed commit's
  configured checks, not this audit or product acceptance.

## Production architecture and test boundary

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for flow diagrams. Principal path:
Typer CLI → YAML/environment configuration and encrypted `Database` → cloud gate
→ selected provider → `ConversationOrchestrator` → persisted user turn → optional
safety routing → bounded context → provider → delivered response → optional
default-off asynchronous extraction. Voice capture/VAD/STT and synthesis/playback
= local adapters around same orchestrator. Import paths create source-linked
pending candidates; review gates approval. FTS5 and optional local embeddings feed
bounded evidence context.

Integrated test evidence synthetic or mocked unless explicitly stated:

| Integrated evidence | What it exercises | What it does not establish |
|---|---|---|
| `tests/integration/test_text_e2e_workflow.py::test_text_e2e_import_review_correct_recall_and_delete` | CLI text import, pending candidates, approval/correction, profile, provider payload/context, method switch, transcript display, fresh CLI resume, source/memory deletion | Live provider semantics, keyboard interaction, voice, clinical quality. Windows DPAPI path required. |
| `tests/integration/test_cli_sessions.py::test_cli_session_can_start_leave_open_resume_and_end` | Start, EOF leaves active session, fresh command resume, end; fake provider and prompt | Physical terminal behavior or real provider. Windows DPAPI path required. |
| `tests/integration/test_async_conversation_extraction.py` | Delivered-turn enqueue, language fixtures, default/privacy gates, restart resume, voice delivery/interruption eligibility, retries, provider failure, deletion during await | Semantic quality; outputs scripted. Windows DPAPI path required. |
| `tests/integration/test_durable_extraction.py` | Durable chunks, validation/retry, transactional commit, idempotence, deletion guards and verification controls | Multi-process leases or live provider recovery. |
| `tests/integration/test_memory_lifecycle.py`, `test_memory_relationships.py`, `test_memory_embedding_storage.py`, `test_longitudinal_eval.py` | Selected provenance, review, correction, retrieval, deletion, restart, relation and synthetic longitudinal behavior | One complete cross-subsystem acceptance; longitudinal provider/vector behavior scripted. |
| `tests/integration/test_encrypted_storage_plaintext.py` | Synthetic marker confidentiality in encrypted DB/WAL/FTS/sidecars, restart, wrong-key failure | OS-wide temp/crash dumps, backups, SDK internals, secure erasure. |
| `tests/unit/test_voice_primitives.py` | Fake PCM/device/provider pipeline primitives, cancellation, queue and state behavior | Real microphone/headphone operation, intelligibility, echo behavior, 30-minute reliability. |

Most encrypted-storage integration paths skipped off Windows (require DPAPI).
Opt-in real local-embedding test not part of this audit; must not run without
explicit authorization. Existing R3.1/R4.1 live artifacts and R3.3 AI-assisted
adjudication = historical evidence, not independent human/clinical review.

## Severity-ranked gaps

Severity reflects user/product risk and acceptance impact, not implementation
estimate. IDs tracked in [`DEVELOPMENT_CHECKLIST.md`](DEVELOPMENT_CHECKLIST.md).

| Rank | Gap | Evidence and consequence |
|---|---|---|
| **Critical** | G0 — Memory extraction/interpretation quality not accepted | `docs/R3_3_SEMANTIC_ADJUDICATION_2026-12-02.md` documents certainty inflation, unresolved-branch collapse, negation inversion patterns. `docs/IMPLEMENTATION_STATUS.md` and `docs/ROADMAP.md` record 4V.R strict support/category/epistemic and zero-high gates failing. Candidates stay pending, but review alone does not establish safe quality. Retain all findings as evaluation requirements; defer semantic optimization pending multi-provider evaluation infrastructure and new explicit authorization. |
| **High** | G1 — Active-context lifecycle/schema contract mismatch | `src/psyche/storage/active_context.py::ACTIVE_CONTEXT_STATUSES` accepts `resolved`, `reopened`, `expired`, `rejected`; initial `active_context.status` CHECK in `src/psyche/storage/migrations.py` permits only `active`, `completed`, `dismissed`. `set_active_context_status` writes accepted values directly. Tests cover `completed`, not other values. Calls with extra values can fail at SQL constraint enforcement; `list_active_context` already treats `reopened` as retrievable. |
| **High** | G2 — Product acceptance is fragmented | Text E2E path broad but mocked and Windows-only. No integrated full text+voice+ingestion+recovery+deletion acceptance; physical voice, terminal interaction, human evaluation remain open. Component tests must not be reported as integrated acceptance. |
| **High** | G3 — Voice is not physically accepted | Production pipeline supports interruptible work and heard-prefix persistence, but configured STT handles completed utterances; no echo cancellation. Physical microphone/headphone, interruption latency, transcript continuity, intelligibility, device recovery, 30-minute run remain pending (`docs/ROADMAP.md`, `docs/VOICE.md`). |
| **High** | G4 — Deletion dependency graph is incomplete | `docs/MEMORY_DEPENDENCY_MATRIX.md` records unsupported/unlinked assistant text, exploration/history, transcript redaction/rebuild, exports/backups, provider copies. Source deletion coverage meaningful, not comprehensive. |
| **Medium** | G5 — Context/provider capability limits are approximate | `ConversationOrchestrator._conversation_messages` budgets with character-derived token estimates; no generic provider window/capability discovery or payload inspection mode. Oversized/provider-specific behavior remains acceptance risk. |
| **Medium** | G6 — Provider portability is not comparative validation | `LLMProvider` defines generation/stream/structured contracts, but tests primarily mock. DeepSeek live evidence historical, not provider-comparison harness; OpenAI, VIO, textgenhub not equivalently verified. `textgenhub.chatgpt` lacks role-aware API, true streaming, JSON mode, token controls. |
| **Medium** | G7 — Ingestion coverage is narrower than target | Text/Markdown and confirmed local audio-file paths exist, but malformed/large/encoding coverage and actual audio recognition/timestamps are not one integrated acceptance. Import remains optional; no essay required. |
| **Medium** | G8 — Configuration and lifecycle acceptance is incomplete | Declared YAML/env fields validated, but startup capability validation not generic. CLI start/resume fake-provider tested; keyboard-driven terminal acceptance, Python 3.12, broader runtime/security review, recovery edges remain open. |

## Prioritized path (planning, not authorization)

1. **Resolve G1 in a separately authorized, focused storage change**: decide
   intended active-context lifecycle vocabulary, migrate CHECK constraint
   forward-only, align write/read/CLI contracts, test every accepted status
   against synthetic encrypted DB. Do not silently remove public status values.
2. **Close deterministic test gaps without live calls**: execute plan in
   [`DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md`](DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md),
   especially cross-component lifecycle, failure/restart, deletion paths.
3. **Run already-open product acceptance gates**: keyboard-driven M1, Python 3.12
   and security review; then physical voice gate; complete M3 human review and
   post-change live suite only under its existing authorization boundary.
4. **Build multi-provider evaluation infrastructure before semantic optimization**:
   frozen synthetic/held-out data, provider/version/config capture, same-case
   comparison, independent labels, failure/quality gates. No prompt tuning,
   new provider calls, or v8.2 promotion authorized by this audit.
5. **Address deletion and privacy residuals**: dependency-specific transcript
   correction/rebuild, retention controls, provider-payload inspection, broader
   platform/SDK/backups review. Keep local deletion distinct from secure
   erasure/provider deletion claims.

Existing roadmap entries remain authoritative for milestone criteria; this order
prioritizes architecture risk, does not replace required user authorization for
each implementation or live evaluation iteration.

## Source of truth and limitations

- Capability-by-capability trace: [`ARCHITECTURE_COMPLETENESS_MATRIX.md`](ARCHITECTURE_COMPLETENESS_MATRIX.md).
- Requirements/status: [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md).
- Memory goals: [`../MEMORY_ARCHITECTURE.md`](../MEMORY_ARCHITECTURE.md).
- Deletion limits: [`MEMORY_DEPENDENCY_MATRIX.md`](MEMORY_DEPENDENCY_MATRIX.md).
- Persistent next actions: [`DEVELOPMENT_CHECKLIST.md`](DEVELOPMENT_CHECKLIST.md).
- This audit = code/document inspection plus reference to recorded test/evaluation
  evidence. Does not claim full suite, live providers, physical audio, clinical
  review, or any personal-data workflow was run for this audit.
