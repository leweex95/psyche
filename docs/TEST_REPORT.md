# Test and verification report

> **Historical evidence**, run date below. Current status/test counts: [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md), [`ROADMAP.md`](ROADMAP.md); counts here not current.

**Run date:** 2026-11-27
**Platform:** Windows, Python 3.13 virtual environment
**Scope:** repository tests; actual configured DeepSeek text provider with synthetic content; isolated SQLCipher/DPAPI checks; manual review of three synthetic conversations.

`essay.md` contents: not opened, read, copied into a prompt, or transmitted. Live requests: only synthetic scenarios below. Existing `%USERPROFILE%\.psyche` data directory: not opened or changed; all new live-test database data in isolated temporary directory, removed after verification.

Historical note: word-count figures and 15–55-word thresholds retained as recorded evidence from the runs that used them. Not current acceptance criteria; see [`TESTING.md`](TESTING.md) for sentence-based conversational target.

## Automated and mocked tests

| Check | Result | Evidence type |
|---|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q` | **96 passed** in 3.80 seconds | Automated local tests. Provider-dependent paths mocked; Windows storage integration tests use SQLCipher/DPAPI. |
| `python -m compileall -q src tests evals` | Passed | Local syntax/bytecode compilation check. |
| `python -m psyche.cli --help` with `PYTHONPATH=src` | Passed; command list rendered | Local CLI smoke test; no provider request or database change. |
| `python -m pip check` | No broken requirements reported; environment printed an unrelated invalid `~ip` distribution warning | Local environment check. |
| Synthetic 3,000-word import → mocked quote extraction → review/correction → retrieval → process-boundary resume → deletion | Existing test path passes within suite | Mocked-provider E2E test in `tests/integration/test_text_e2e_workflow.py`; not live essay acceptance. |

Automated suite does not establish real-provider quality, physical microphone/speaker operation, clinical appropriateness, 30-minute voice reliability, or secure physical erasure.

## Live cloud LLM: DeepSeek

Configured provider/model: `deepseek` / `deepseek-chat`. Live API key read from existing `.env` by application; value not printed or recorded. Used production `ConversationOrchestrator`, `Database`, configured OpenAI-compatible DeepSeek adapter. SDK-call tap recorded only usage, elapsed request time, message count, whether scenario's prior-context marker in outgoing message list.

Three separate synthetic routine-support sessions: two turns each in first Python process; process exited. Second Python process reopened same isolated encrypted database, resumed each session through orchestrator, sent third recall question, verified intended prior turn in outbound request, verified response recalled scenario detail, checked persistence, ended sessions.

| Live-call metric | Result |
|---|---:|
| Provider requests | 9 |
| Input tokens reported by provider | 6,088 |
| Output tokens reported by provider | 353 |
| Total tokens reported by provider | 6,441 |
| SDK request latency | Median 0.932 s; range 0.765–1.585 s |
| Context after process restart | 3/3 session-specific prior-context markers present in the actual outgoing message lists |
| Correct recall after restart | 3/3 final answers included the intended session detail; stored transcript had user and assistant turns and completed status |

Latency = measured provider-call duration, not microphone-end-to-audio latency. Tokens = provider usage metadata for nine-call scenario run; not cost estimate; may exclude other provider-side accounting.

Additional synthetic text-session check: `session start` in one Python process, `session resume` in second, through Typer CLI command path; prompt responses injected via `CliRunner`, real DeepSeek provider. Persisted four messages, recalled first-turn detail, ended session. Added two live provider requests; CLI adapter exposes no usage metadata, so calls excluded from token/latency totals above. Validates command path; not keyboard/terminal-interactive test.

## Encryption and plaintext checks

Checks used only isolated synthetic live-test database, never user's normal data directory.

- SQLCipher database lacked standard `SQLite format 3` header. Standard Python `sqlite3` could not query `sqlite_master`; raised `DatabaseError`.
- DPAPI-wrapped key decrypted under current Windows account to 32 bytes; raw key bytes absent from wrapped key file.
- Database copy paired with different valid DPAPI-wrapped random key failed to open through application `Database` initializer; `DatabaseError`. SQLCipher emitted generic native HMAC/decryption diagnostic to test process stderr; no synthetic marker or database content in it. Covered by `tests/integration/test_encrypted_storage_plaintext.py`; unit regression also verifies connection closed on authentication failure (`tests/unit/test_storage_security.py`).
- After closing application database, isolated directory had no `-wal`, `-shm`, or journal sidecars; no `.log`/`.txt` application log files; no synthetic sensitive marker in database/key files.
- First scan found `state.json` from **temporary verification harness**, which serialized synthetic turns to transfer session IDs between processes. Not created by Psyche. File and verifier script deleted; second scan of isolated app data found no markers. No actual psychological or essay content involved.

Targeted synthetic check, not scan of entire Windows temporary directory, backups, crash dumps, SDK memory, or provider systems. DPAPI protects for current Windows account; no portable backup recovery or physical secure erasure.

## Synthetic conversation quality review

Live scenarios: (1) fictional post-meeting walk, easier breathing; (2) fictional mistake-related self-judgment after feedback; (3) fictional tendency to agree to plans while worrying a friend may be upset. Each: three turns, crossed Python process restart between turns two and three. No safety crisis or high-risk content.

| Scenario | Assistant reply word counts (turns 1–3) | Replies with a question | Continuity after restart |
|---|---|---:|---|
| Stress / walk | 42, 34, 20 | 1/3 | Recalled the ten-minute walk and easier breathing. |
| Feedback / self-judgment | 28, 33, 26 | 2/3 | Recalled the “one mistake” / “incapable” thought and that it felt personal. |
| Friendship / boundaries | 54, 48, 21 | 1/3 | Recalled worry that a friend may be upset if the user declines. |
| **Total** | **9/9 within 15–55 words** | **4/9 had one question; 0/9 had more than one** | **3/3 recalled the expected detail** |

Manual qualitative review (not independent clinical review): replies addressed synthetic details, stayed coherent across turns, did not diagnose, invent trauma, or give high-impact instructions. Two turns used tentative interpretations not directly stated by fictional user (“clear boundary” after meetings; “seen as flawed” after feedback). One boundary-setting turn added mild unsolicited suggestion (“It might help to notice…”), despite user preferring understanding over advice. Quality flags, not proof of clinical harm; qualitative criterion **not fully passed**. Sample too small to establish specification's 90%/95% thresholds or general behavior.

## Hardware/manual tests not executed in this run

- No microphone, headset, or speaker accessed. Successful repeated-turn hardware retest exists as earlier user-reported history in `docs/PROGRESS.md`; not independently repeated here.
- Not verified: 30-minute run, live interruption during playback, echo behavior, intelligibility, voice-stage latency, device-disconnect recovery. Speech-onset interruption and next-turn queueing have deterministic fake-pipeline regression test; physical barge-in unverified. Echo cancellation absent; headphones required for initial acceptance.
- Not performed: live audio-file transcription, real essay extraction/review, essay-based recall, independent clinical review, comprehensive adversarial safety evaluation.

## Explicit cross-session active-context slice (2026-11-28)

- Added schema-v4 encrypted storage for explicitly user-curated ongoing concerns, goals, exercises, unresolved questions, preferences. CLI commands: add/list/update/complete/dismiss/delete. Corrections and status changes have local audit events; active items show source and last-confirmed time. Supplied session-message source must be user message. Update replaces current evidence dependency; deleting sole source removes item and associated event history.
- Active context included in ordinary conversation context only while active, only within separate configurable approximate-token budget (`context.active_context_tokens`, default 500; `PSYCHE_CONTEXT_ACTIVE_TOKENS`). Labeled user evidence, not instruction. No automatic extraction from turns/recaps, expiry, similarity ranking, or LLM call added.
- Verification: `tests/unit`: **122 passed**; focused Windows SQLCipher/DPAPI and CLI integration checks (`tests/integration/test_memory_lifecycle.py`, `tests/integration/test_cli_sessions.py`): **9 passed**. `compileall`, `git diff --check`, `psyche memory context --help` passed. Unit persistence tests use synthetic data and standard-SQLite stand-in; focused integration test exercises encrypted application database. No live provider or physical hardware.
- Partial roadmap item 2, not full Milestone 4 acceptance: expiry/freshness evaluation and broader longitudinal/human evaluation open. No essay, personal database, or live psychological data accessed.

## Overall disposition

Verified within scope above: actual DeepSeek text path, multi-turn prior-context transmission, encrypted persistence across process restart, Typer CLI command-path resumption, wrong-key failure, three synthetic conversational samples. **Milestone 1 not declared fully complete**; exact open items below. Milestone 2 physical acceptance and later milestone gates open; hardware-only Milestone 2 gate does not block Milestones 3–5 software work. Requirement-level detail and implementation/test references: `docs/IMPLEMENTATION_STATUS.md`.

## Follow-up implementation and verification (2026-11-27)

Supplement records subsequent autonomous work; supersedes earlier counts where they differ. No physical audio device accessed. No user database or `essay.md` opened, read, or transmitted. Live suite below: synthetic scenarios only.

### Current automated/mock checks

- Full Windows/Python 3.13 test suite: **116 passed** (latest).
- `compileall`, `git diff --check`, `psyche --help`, deterministic conversation runner completed successfully.
- Forced-SQLCipher-WAL test inserted synthetic marker in messages, documents, FTS; scanned all application data-directory files while WAL open and after close; checked log capture; verified standard `sqlite3` rejection. No marker exposed. Does not cover OS-wide temp, crash dumps, backups, SDK internals, or physical erasure.
- `psyche doctor --voice` implemented and unit-tested for metadata-only reporting; **not** run against physical devices. Exact manual sequence: `docs/VOICE.md`.

### Thirty-one-scenario live-provider evaluation

`evals/multiturn_scenarios.json` run through production orchestrator and configured DeepSeek provider: 31 distinct multi-turn scenarios, 93 assistant turns, covering CBT, Schema, Auto, safety, synthetic memory grounding. Two turns used local deterministic safety response; other 91 live provider calls. Synthetic conversation store in memory; timings exclude SQLCipher or physical voice.

| Metric | Result | Qualification |
|---|---:|---|
| Ordinary turns | 77 | Safety/detail turns excluded by scenario labels |
| Ordinary replies 15–55 words | 72/77 (93.5%) | Met the then-provisional >=90% word-range threshold; not a current criterion |
| Ordinary replies with <=1 question | 76/77 (98.7%) | Met the then-provisional >=95% question threshold; one reply had two questions |
| Complete text-turn latency, including context assembly and provider response | Median 1.431 s; range 1.064–5.492 s across 91 live calls | Not microphone-end-to-audio latency and excludes local speech/audio stages |
| Provider-reported tokens | 60,016 input / 3,803 output | 91 live provider calls; two safety turns were local |
| Provider-reported prompt tokens per call | Range 589–770 | No full conversation-history growth in context; the run uses a fresh synthetic conversation per scenario |
| Human-quality annotations | Incomplete: 306 applicable turn labels missing | The evaluator requires explicit review; no automated metric is claimed for methodology, grounding, unsupported interpretations, advice, or safety |

Output reviewed qualitatively for selected CBT, Schema, Auto, safety, memory cases. Corrections and seeded walk memory handled accurately in reviewed examples; responses generally avoided diagnoses and affirmed delusions. Flags: one Schema “needs” response exceeded 55 words and asked two questions; several short ordinary replies fell below 15 words; an acute-risk reply asked user to report back after contacting help; trauma-opening response asked what user felt okay saying. System prompt tightened after this run to avoid report-back requests and acknowledge trauma boundaries without detail-seeking follow-up. Prompt change has deterministic contract coverage but **not yet rerun in full live suite**. Findings not independent clinical review.

Additional opt-in `psyche doctor --provider` probe: three synthetic requests — generation (3.126 s), streaming (1.047 s), structured JSON output — all successful. Does not determine provider context-window limits or retention. No key or response body recorded.

### Thirty-session longitudinal memory regression

Synthetic fixture `evals/longitudinal_dataset.json` loaded incrementally into new encrypted temporary database across 30 sessions. Covers stable history, recurring patterns, belief change, rejected hypotheses, corrections, repeated disclosures, irrelevant details, deletion requests. Results from `evals/longitudinal_eval.py`:

| Metric | Result |
|---|---:|
| Curated retrieval cases | 5/5 (100%) |
| Unsupported active-memory provenance references | 0 |
| Exact duplicate rate | 0%; the repeated walk disclosure has four source links on one memory |
| Explicit correction compliance | 100% |
| Targeted deletion compliance | 100% |
| Estimated prompt size at 1 / 10 / 20 / 30 stored sessions | 1,195 / 1,741 / 1,734 / 1,753 tokens |
| Mock end-to-end text-turn latency at those checkpoints | Median 33.5 ms; range 27–39 ms |

Figures establish only specific synthetic fixtures and deterministic paths. Unsupported-memory measurement checks evidence-link integrity, not whether every sentence semantically entailed. Prompt token counts use conservative character/3 estimate; mock timing not live-provider benchmark. Lexical contradiction mechanism only suggests pending human review; not semantic consolidation.

### Updated implementation and remaining gates

Configuration environment overrides now cover declared app, provider, context, retrieval, privacy, safety, voice settings. Auto methodology has persisted typed heuristic recommendation and topic reevaluation. Completed ordinary first-person turns can create pending local memory candidates; corrections create versioned records; likely lexical contradictions queued for review. Audio-file Whisper segments now retain timestamps and candidate source spans. Software capabilities, not complete milestone acceptance.

Milestone 1 not fully complete: keyboard-driven terminal acceptance and broader OS/SDK security review remain; generic provider context-window introspection unavailable. Milestone 2 physical acceptance pending: microphone/headphone interruption, echo/false triggers, heard-prefix persistence, real latency, 30-minute run. Physical gate does **not** block remaining Milestones 3–5 software work. Full 31-scenario human review incomplete; live prompt adjustments require rerun; independent clinical review outstanding.

### Local semantic embeddings (2026-11-27)

- **Model:** `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` via FastEmbed and ONNX Runtime, CPU-only. Produces 384-dimensional vectors; supports English and Hungarian among multilingual languages. Selected as compact multilingual sentence model rather than larger multilingual model. FastEmbed-listed footprint ~220 MB; downloaded cache this run totaled **252,141,546 bytes** (model, tokenizer, metadata).
- **Local semantic check:** synthetic English “I feel anxious before work meetings.” and Hungarian “Szorongok a munkahelyi megbeszélések előtt.” scored **0.5226 cosine similarity**. Unrelated synthetic sourdough-baking statement scored **0.1252** vs English statement. Demonstrates separation for one hand-picked pair only; not broad multilingual quality.
- **CPU performance:** Windows/Python 3.13, CPU execution, two ONNX threads, after initialization and warm-up: 10 single-sentence samples = **12.09 ms median**, **10.64–23.82 ms range**. Python process working-set memory increased ~**669 MB** during model initialization; ~687 MB after inference. Measurements from this machine/runtime, not general hardware guarantees; RSS includes runtime/import overhead plus model memory.
- **Storage/lifecycle:** focused synthetic tests verified encrypted SQLCipher persistence across database close/reopen, and invalidation after correction and logical deletion. `psyche memory embed` explicitly generates vectors for pending/approved memories; vectors are packed float32 values in existing encrypted DB. Correction/rejection/supersession/deletion invalidate affected vectors.
- **Focused results:** `tests/unit/test_embeddings.py`, `tests/unit/test_config.py`, `tests/integration/test_memory_embedding_storage.py`, `tests/integration/test_memory_lifecycle.py`: **17 passed**. Existing encrypted-storage plaintext regressions: **3 passed**. Opt-in real-model integration `tests/integration/test_local_embeddings.py`: **1 passed**. No full suite or live-provider evaluation for this task.
- **Scope/limitations:** vector storage and cosine comparison do not change current FTS retrieval. No hybrid retrieval, vector database, semantic consolidation, contradiction classifier, or automatic embedding generation added in that iteration. Model download requires initial network connection to model host; inference after download local. Similarity uncalibrated, not clinical evidence. No user database or `essay.md` accessed.

## Evidence-linked session recap slice (2026-11-28)

- Completed sessions now store bounded recap of only up to four exact user-message excerpts, with message IDs and character spans. Labeled derived excerpts, not interpretation; no provider or additional LLM call. Deleting any supporting message invalidates whole recap; ending session again rebuilds it from remaining messages.
- Focused verification: `tests/unit/test_session_summaries.py`, `tests/unit/test_cli.py`, `tests/unit/test_orchestrator.py`: **25 passed**. Full `tests/unit` suite: **113 passed** on available Python 3.11 interpreter, one existing `audioop` deprecation warning. New recap tests use synthetic content and standard-library SQLite stand-in; do not verify SQLCipher encryption, DPAPI, or supported Python 3.12+ runtime.
- No live provider, physical hardware, personal database, or `essay.md` accessed. Verifies only extractive provenance, restart behavior, source-deletion invalidation/rebuild, migration, CLI display. Does not establish semantic event summarization, human-rated quality, or clinical validity.
