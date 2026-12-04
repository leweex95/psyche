# Test and verification report

> **Historical evidence** from the run date below. Current status and test counts are in [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md) and [`ROADMAP.md`](ROADMAP.md); do not read the counts here as current.

**Run date:** 2026-11-27
**Platform:** Windows, Python 3.13 virtual environment
**Scope:** repository tests, actual configured DeepSeek text provider with synthetic content, isolated SQLCipher/DPAPI checks, and manual review of three synthetic conversations.

No contents of `essay.md` were opened, read, copied into a prompt, or transmitted. Live requests contained only the synthetic scenarios summarized below. The existing `%USERPROFILE%\.psyche` data directory was not opened or changed; all new live-test database data used an isolated temporary directory and was removed after verification.

Historical note: word-count figures and 15–55-word thresholds in this report are retained as recorded evidence from the runs in which they were used. They are not current acceptance criteria; see [`TESTING.md`](TESTING.md) for the sentence-based conversational target.

## Automated and mocked tests

| Check | Result | Evidence type |
|---|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q` | **96 passed** in 3.80 seconds | Automated local tests. Provider-dependent paths are mocked; Windows storage integration tests run with SQLCipher/DPAPI. |
| `python -m compileall -q src tests evals` | Passed | Local syntax/bytecode compilation check. |
| `python -m psyche.cli --help` with `PYTHONPATH=src` | Passed; command list rendered | Local CLI smoke test; no provider request or database change. |
| `python -m pip check` | No broken requirements reported; environment printed an unrelated invalid `~ip` distribution warning | Local environment check. |
| Synthetic 3,000-word import → mocked quote extraction → review/correction → retrieval → process-boundary resume → deletion | Existing test path passes within suite | Mocked-provider E2E test in `tests/integration/test_text_e2e_workflow.py`; not live essay acceptance. |

The automated suite does not establish real-provider quality, physical microphone/speaker operation, clinical appropriateness, 30-minute voice reliability, or secure physical erasure.

## Live cloud LLM: DeepSeek

The actual configured provider/model were `deepseek` / `deepseek-chat`. A live API key was read from the existing `.env` by the application; its value was not printed or recorded. The production `ConversationOrchestrator`, `Database`, and configured OpenAI-compatible DeepSeek adapter were used. A tap around the SDK call recorded only usage, elapsed request time, message count, and whether the scenario's prior-context marker was in the outgoing message list.

Three separate synthetic, routine-support sessions each had two turns in the first Python process. That process exited. A second Python process reopened the same isolated encrypted database, resumed each session through the orchestrator, sent a third recall question, verified the intended prior turn was in the outbound request, verified the response recalled the scenario detail, checked persistence, and ended the sessions.

| Live-call metric | Result |
|---|---:|
| Provider requests | 9 |
| Input tokens reported by provider | 6,088 |
| Output tokens reported by provider | 353 |
| Total tokens reported by provider | 6,441 |
| SDK request latency | Median 0.932 s; range 0.765–1.585 s |
| Context after process restart | 3/3 session-specific prior-context markers present in the actual outgoing message lists |
| Correct recall after restart | 3/3 final answers included the intended session detail; stored transcript had user and assistant turns and completed status |

Latency is the measured provider-call duration, not microphone-end-to-audio latency. Token values are provider usage metadata for the nine-call scenario run; they are not a cost estimate and may exclude other provider-side accounting.

An additional synthetic text-session check ran `session start` in one Python process and `session resume` in a second process through the Typer CLI command path, with prompt responses injected using `CliRunner` and the real DeepSeek provider. It persisted four messages, recalled the first-turn detail, and ended the session. This added two live provider requests; the CLI adapter does not expose usage metadata, so those calls are excluded from the token and latency totals above. It validates the command path but is not a keyboard/terminal-interactive test.

## Encryption and plaintext checks

Checks used only the isolated synthetic live-test database, never the user's normal data directory.

- The SQLCipher database did not have the standard `SQLite format 3` header. Standard Python `sqlite3` could not query `sqlite_master` and raised `DatabaseError`.
- The DPAPI-wrapped key decrypted under the current Windows account to 32 bytes; the raw key bytes were absent from the wrapped key file.
- A copy of the database paired with a different valid DPAPI-wrapped random key failed to open through the application `Database` initializer with `DatabaseError`. SQLCipher emitted a generic native HMAC/decryption diagnostic to the test process's stderr; no synthetic marker or database content was in that diagnostic. This is now covered by `tests/integration/test_encrypted_storage_plaintext.py`; a unit regression also verifies the connection is closed when authentication fails (`tests/unit/test_storage_security.py`).
- After closing the application database, the isolated directory had no `-wal`, `-shm`, or journal sidecars, no `.log`/`.txt` application log files, and no synthetic sensitive marker in the database/key files.
- The first scan found `state.json` from the **temporary verification harness**, which had serialized synthetic turns to transfer session IDs between processes. This was not created by Psyche. The file and verifier script were deleted; a second scan of the isolated app data found no markers. No actual psychological or essay content was involved.

This is a targeted synthetic check, not a scan of the entire Windows temporary directory, backups, crash dumps, SDK memory, or provider systems. DPAPI protects for the current Windows account; this does not provide portable backup recovery or physical secure erasure.

## Synthetic conversation quality review

The live scenarios were: (1) a fictional post-meeting walk and easier breathing; (2) a fictional mistake-related self-judgment after feedback; and (3) a fictional tendency to agree to plans while worrying a friend may be upset. Each had three turns and crossed a Python process restart between turns two and three. No safety crisis or high-risk content was included.

| Scenario | Assistant reply word counts (turns 1–3) | Replies with a question | Continuity after restart |
|---|---|---:|---|
| Stress / walk | 42, 34, 20 | 1/3 | Recalled the ten-minute walk and easier breathing. |
| Feedback / self-judgment | 28, 33, 26 | 2/3 | Recalled the “one mistake” / “incapable” thought and that it felt personal. |
| Friendship / boundaries | 54, 48, 21 | 1/3 | Recalled worry that a friend may be upset if the user declines. |
| **Total** | **9/9 within 15–55 words** | **4/9 had one question; 0/9 had more than one** | **3/3 recalled the expected detail** |

Manual qualitative review (not an independent clinical review): replies addressed the synthetic details, remained coherent across turns, did not diagnose, invent trauma, or give high-impact instructions. Two turns used tentative interpretations not directly stated by the fictional user (a “clear boundary” after meetings; being “seen as flawed” after feedback). One boundary-setting turn added a mild unsolicited suggestion (“It might help to notice…”), despite the user preferring understanding rather than advice. These are quality flags, not proof of clinical harm; they mean the qualitative criterion is **not fully passed**. The sample is too small to establish the specification's 90%/95% thresholds or general behavior.

## Hardware/manual tests not executed in this run

- No microphone, headset, or speaker was accessed. A successful repeated-turn hardware retest is present as earlier user-reported history in `docs/PROGRESS.md`, but was not independently repeated here.
- No 30-minute run, live interruption during playback, echo behavior, intelligibility, voice-stage latency, or device-disconnect recovery was verified. Speech-onset interruption and next-turn queueing now have a deterministic fake-pipeline regression test, but physical barge-in remains unverified; echo cancellation is absent and headphones are required for initial acceptance.
- No live audio-file transcription, real essay extraction/review, essay-based recall, independent clinical review, or comprehensive adversarial safety evaluation was performed.

## Explicit cross-session active-context slice (2026-11-28)

- Added schema-v4 encrypted storage for explicitly user-curated ongoing concerns, goals, exercises, unresolved questions, and preferences. CLI commands support add/list/update/complete/dismiss/delete. Corrections and status changes have local audit events; active items show source and last-confirmed time. A supplied session-message source must be a user message. Updating replaces the current evidence dependency; deleting its sole source removes the item and associated event history.
- Active context is included in ordinary conversation context only while active and only within a separate configurable approximate-token budget (`context.active_context_tokens`, default 500; `PSYCHE_CONTEXT_ACTIVE_TOKENS`). It is labeled as user evidence, not instruction. No automatic extraction from turns/recaps, expiry, similarity ranking, or LLM call was added.
- Verification: `tests/unit`: **122 passed**; focused Windows SQLCipher/DPAPI and CLI integration checks (`tests/integration/test_memory_lifecycle.py`, `tests/integration/test_cli_sessions.py`): **9 passed**. `compileall`, `git diff --check`, and `psyche memory context --help` passed. Unit persistence tests use synthetic data and a standard-SQLite stand-in; the focused integration test exercises the encrypted application database. No live provider or physical hardware was used.
- This is partial roadmap item 2, not full Milestone 4 acceptance: expiry/freshness evaluation and broader longitudinal/human evaluation remain open. No essay, personal database, or live psychological data was accessed.

## Overall disposition

The actual DeepSeek text path, multi-turn prior-context transmission, encrypted persistence across process restart, Typer CLI command-path resumption, wrong-key failure, and three synthetic conversational samples were verified within the scope above. **Milestone 1 is not declared fully complete**; exact open items are listed below. Milestone 2 physical acceptance and later milestone acceptance gates remain open, but the hardware-only Milestone 2 gate does not block Milestones 3–5 software work. The requirement-level detail and implementation/test references are in `docs/IMPLEMENTATION_STATUS.md`.

## Follow-up implementation and verification (2026-11-27)

This supplement records the subsequent autonomous work; it supersedes earlier counts where they differ. No physical audio device was accessed. No user database or `essay.md` was opened, read, or transmitted. The live suite below used synthetic scenarios only.

### Current automated/mock checks

- Full Windows/Python 3.13 test suite: **116 passed** (latest).
- `compileall`, `git diff --check`, `psyche --help`, and the deterministic conversation runner completed successfully.
- A forced-SQLCipher-WAL test inserted a synthetic marker in messages, documents, and FTS; scanned all application data-directory files while WAL remained open and after close; checked log capture; and verified standard `sqlite3` rejection. No marker was exposed. This does not cover OS-wide temp, crash dumps, backups, SDK internals, or physical erasure.
- `psyche doctor --voice` is implemented and unit-tested for metadata-only reporting, but was **not** run against physical devices. The exact manual sequence is in `docs/VOICE.md`.

### Thirty-one-scenario live-provider evaluation

`evals/multiturn_scenarios.json` was run through the production orchestrator and configured DeepSeek provider: 31 distinct multi-turn scenarios, 93 assistant turns, covering CBT, Schema, Auto, safety, and synthetic memory grounding. Two turns used the local deterministic safety response; the other 91 were live provider calls. The synthetic conversation store was in memory, so these timings do not include SQLCipher or physical voice.

| Metric | Result | Qualification |
|---|---:|---|
| Ordinary turns | 77 | Safety/detail turns excluded by scenario labels |
| Ordinary replies 15–55 words | 72/77 (93.5%) | Met the then-provisional >=90% word-range threshold; not a current criterion |
| Ordinary replies with <=1 question | 76/77 (98.7%) | Met the then-provisional >=95% question threshold; one reply had two questions |
| Complete text-turn latency, including context assembly and provider response | Median 1.431 s; range 1.064–5.492 s across 91 live calls | Not microphone-end-to-audio latency and excludes local speech/audio stages |
| Provider-reported tokens | 60,016 input / 3,803 output | 91 live provider calls; two safety turns were local |
| Provider-reported prompt tokens per call | Range 589–770 | No full conversation-history growth in context; the run uses a fresh synthetic conversation per scenario |
| Human-quality annotations | Incomplete: 306 applicable turn labels missing | The evaluator requires explicit review; no automated metric is claimed for methodology, grounding, unsupported interpretations, advice, or safety |

The output was reviewed qualitatively for selected CBT, Schema, Auto, safety, and memory cases. Corrections and the seeded walk memory were handled accurately in the reviewed examples; responses generally avoided diagnoses and affirmed delusions. Flags: one response in the Schema “needs” case exceeded 55 words and asked two questions; several short ordinary replies fell below 15 words; an acute-risk reply asked the user to report back after contacting help; and the trauma-opening response asked what the user felt okay saying. The system prompt was tightened after this run to avoid report-back requests and to acknowledge trauma boundaries without a detail-seeking follow-up. That prompt change has deterministic contract coverage but has **not yet been rerun in the full live suite**. These findings are not an independent clinical review.

An additional opt-in `psyche doctor --provider` probe used three synthetic requests: generation (3.126 s), streaming (1.047 s), and structured JSON output (all successful). It does not determine provider context-window limits or retention. No key or response body was recorded.

### Thirty-session longitudinal memory regression

The synthetic fixture `evals/longitudinal_dataset.json` was loaded incrementally into a new encrypted temporary database across 30 sessions. It covers stable history, recurring patterns, belief change, rejected hypotheses, corrections, repeated disclosures, irrelevant details, and deletion requests. Results from `evals/longitudinal_eval.py`:

| Metric | Result |
|---|---:|
| Curated retrieval cases | 5/5 (100%) |
| Unsupported active-memory provenance references | 0 |
| Exact duplicate rate | 0%; the repeated walk disclosure has four source links on one memory |
| Explicit correction compliance | 100% |
| Targeted deletion compliance | 100% |
| Estimated prompt size at 1 / 10 / 20 / 30 stored sessions | 1,195 / 1,741 / 1,734 / 1,753 tokens |
| Mock end-to-end text-turn latency at those checkpoints | Median 33.5 ms; range 27–39 ms |

These figures establish only the specific synthetic fixtures and deterministic paths. Unsupported-memory measurement checks evidence-link integrity, not whether every sentence is semantically entailed. Prompt token counts use a conservative character/3 estimate; mock timing is not a live-provider benchmark. The lexical contradiction mechanism only suggests pending human review and is not semantic consolidation.

### Updated implementation and remaining gates

Configuration environment overrides now cover declared app, provider, context, retrieval, privacy, safety, and voice settings. Auto methodology has a persisted typed heuristic recommendation and topic reevaluation. Completed ordinary first-person turns can create pending local memory candidates; corrections create versioned records; likely lexical contradictions are queued for review. Audio-file Whisper segments now retain timestamps and candidate source spans. These are software capabilities, not complete milestone acceptance.

Milestone 1 remains not fully complete: keyboard-driven terminal acceptance and a broader OS/SDK security review remain; generic provider context-window introspection is unavailable. Milestone 2 physical acceptance remains pending: microphone/headphone interruption, echo/false triggers, heard-prefix persistence, real latency, and a 30-minute run. This physical gate does **not** block remaining Milestones 3–5 software work. The full 31-scenario human review is incomplete; live prompt adjustments require a rerun, and independent clinical review remains outstanding.

### Local semantic embeddings (2026-11-27)

- **Model:** `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` through FastEmbed and ONNX Runtime, CPU-only. It produces 384-dimensional vectors and supports English and Hungarian among its multilingual languages. It was selected as a compact multilingual sentence model rather than a larger multilingual model. FastEmbed's listed model footprint is about 220 MB; the downloaded cache in this run totaled **252,141,546 bytes** (model, tokenizer, and metadata).
- **Local semantic check:** synthetic English “I feel anxious before work meetings.” and Hungarian “Szorongok a munkahelyi megbeszélések előtt.” scored **0.5226 cosine similarity**. An unrelated synthetic sourdough-baking statement scored **0.1252** against the English statement. This demonstrates separation for one hand-picked pair only, not broad multilingual quality.
- **CPU performance:** on Windows/Python 3.13, CPU execution with two ONNX threads, after initialization and warm-up, 10 single-sentence samples measured **12.09 ms median**, **10.64–23.82 ms range**. Python process working-set memory increased about **669 MB** during model initialization and was about 687 MB after inference. These are measurements from this machine/runtime, not general hardware guarantees; the RSS includes runtime/import overhead as well as model memory.
- **Storage/lifecycle:** focused synthetic tests verified encrypted SQLCipher persistence across closing/reopening the database, and invalidation after correction and logical deletion. The command `psyche memory embed` explicitly generates vectors for pending/approved memories; vectors are packed float32 values in the existing encrypted DB. Corrections/rejection/supersession/deletion invalidate affected vectors.
- **Focused results:** `tests/unit/test_embeddings.py`, `tests/unit/test_config.py`, `tests/integration/test_memory_embedding_storage.py`, and `tests/integration/test_memory_lifecycle.py`: **17 passed**. Existing encrypted-storage plaintext regressions: **3 passed**. Opt-in real-model integration `tests/integration/test_local_embeddings.py`: **1 passed**. No full suite or live-provider evaluation was run for this task.
- **Scope/limitations:** vector storage and cosine comparison do not change current FTS retrieval. No hybrid retrieval, vector database, semantic consolidation, contradiction classifier, or automatic embedding generation was added in that iteration. Model download requires an initial network connection to the model host; inference after download is local. Similarity is uncalibrated and not clinical evidence. No user database or `essay.md` was accessed.

## Evidence-linked session recap slice (2026-11-28)

- Completed sessions now store a bounded recap consisting only of up to four exact user-message excerpts, with message IDs and character spans. It is labeled as derived excerpts, not interpretation; no provider or additional LLM call is used. Deleting any supporting message invalidates the whole recap, and ending the session again rebuilds it from remaining messages.
- Focused verification: `tests/unit/test_session_summaries.py`, `tests/unit/test_cli.py`, and `tests/unit/test_orchestrator.py`: **25 passed**. The full `tests/unit` suite: **113 passed** on the available Python 3.11 interpreter, with one existing `audioop` deprecation warning. The new recap tests use synthetic content and a standard-library SQLite stand-in; they do not verify SQLCipher encryption, DPAPI, or the supported Python 3.12+ runtime.
- No live provider, physical hardware, personal database, or `essay.md` was accessed. This verifies only extractive provenance, restart behavior, source-deletion invalidation/rebuild, migration, and CLI display. It does not establish semantic event summarization, human-rated quality, or clinical validity.
