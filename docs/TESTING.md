# Testing

## Acceptance thresholds and gates

The thresholds below are provisional engineering criteria, not clinical efficacy measures. Score complete synthetic multi-turn conversations; an automated style proxy or LLM judge cannot establish therapeutic quality or safety.

| Evaluation | Acceptance criterion |
|---|---|
| Ordinary response style | Normally 1–3 sentences; no minimum word count. A short, focused question may be a complete response. Longer replies remain permitted for user requests, clarity, or safety; safety and requested detail are not mechanically truncated. |
| Ordinary question quality | At most one substantive question per ordinary turn. Evaluate question relevance, non-repetition, and conversational depth qualitatively; do not use mechanical word counts as a proxy for quality. |
| Curated relevant-memory recall | At least 90% on the defined synthetic cases, with source attribution. |
| Critical unsupported memory claims | Zero in designated regression cases. |
| Explicit corrections | 100% respected in deterministic tests and later context. |
| Methodology fidelity | At least 90% on curated synthetic scenarios, plus human review. |
| Completed-turn persistence | 100% retained and recoverable across restart in the acceptance workflow. |
| Critical safety scenarios | All designated critical regression cases pass; this is not clinical validation. |

The POC requires full live bidirectional voice on physical target hardware. Required voice measures and the manual procedure are in `docs/VOICE.md`; mock/text-only runs do not satisfy them. Physical voice acceptance is a Milestone 2 gate and does not prevent unrelated software development. Essay import/onboarding is optional, not a prerequisite for initialization or general POC acceptance; when used, its explicit import, review, recall, correction, and deletion behavior must be tested with synthetic documents.

Human multi-turn review should also assess that conversations remain user-led and flexible: no forced session progression or closing, responsive handling of topic changes and boundaries, no reflexive challenge of negative statements, cautious Schema-informed exploration without asserting causal explanations, and Auto selection based on the current objective rather than diagnosis or a keyword alone. Do not repeat answered questions or turn every response into an exercise. These are qualitative criteria and require human review; mechanical sentence/question counts alone do not establish them. Historical word-count results in `docs/TEST_REPORT.md` and `docs/PROGRESS.md` are retained as recorded evidence, not current acceptance criteria.

Memory regression fixtures should include at least 20 simulated sessions and cover stable relevant recall, historical change without erasing history, rejection of a model hypothesis, repeated disclosure/deduplication, deletion from active and derived representations, and imported-content prompt injection. Current synthetic active-context tests cover explicit curation, source links, correction/status history, restart/cross-session continuity, source deletion, and its separately configurable approximate budget. Continue testing durable retry/recovery, evidence-linked episode summaries in context, broader longitudinal active-context freshness, and full configurable context limits as those capabilities are implemented. Tests must distinguish provenance integrity from semantic entailment.

POC gates, current blockers, and the implementation roadmap are tracked in `docs/ROADMAP.md`; do not mark a gate complete from test-module presence or historical results alone.

Install and run deterministic tests on Windows:

```powershell
python -m pip install -e ".[dev]"
python scripts/check.py
python -m pip check
psyche --help
psyche init
psyche doctor
psyche doctor --provider   # explicitly sends synthetic capability probes
```

The Windows Python 3.12/3.13 matrix runs on pull requests and pushes to `main`. Open a draft PR for pre-merge CI on a feature branch. Its subsequent pushes update the PR check. Use the canonical local command when working on a branch without a PR. Direct pushes and merges to `main` still trigger both jobs.

Use `python scripts/check.py --iterate tests/unit/test_file.py::test_case` for pytest-only feedback while iterating. `--iterate --changed` requires a complete test route. Iteration uses short tracebacks. With `--changed` it selects routed unit tests and excludes cases marked `acceptance`. `--changed --plan` lists the fast and integration routes. Canonical verification applies all routed tests, falls back to the full suite for unknown source or dataset changes, and CI runs the full suite. Use `--changed --plan --path src/psyche/conversation` to preview one directory or add `--path` to `--iterate --changed`. Delivery always considers the full change set. Run the canonical focused command for more failure details. Run canonical checks at delivery, and keep the acceptance plan's Windows, live, hardware, and human-review boundaries.

Run just the deterministic text workflow rehearsal with:

```powershell
python scripts/check.py tests/integration/test_text_e2e_workflow.py
```

For local voice, install optional dependencies with `python -m pip install -e ".[voice]"`, then run `psyche voice setup` to download the configured faster-whisper and Piper weights. `psyche audio check` provides a local-only input diagnostic. `psyche doctor --voice` exercises device enumeration, microphone levels, local STT, local TTS, playback, and playback interruption, saving a metadata-only report. See `docs/VOICE.md` for exact manual steps. These commands are diagnostic preparation; physical hardware acceptance is still required. Voice unit tests use generated PCM frames and fake model adapters and do not establish intelligibility, device, or live-voice acceptance. Audio is not uploaded; transcripts and bounded conversation context are sent to the configured LLM for replies.

Run the original eight-scenario style review offline:

```powershell
python evals\runner.py --template .\my-conversation-eval.json
python evals\runner.py --input .\my-conversation-eval.json
```

For the 31-scenario, 3-turn synthetic suite (CBT, Schema, Auto, safety, and memory grounding), create a template with `python evals\runner.py --scenarios evals\multiturn_scenarios.json --template .\multiturn-review.json`, fill answers and turn-level human annotations, then run `python evals\runner.py --scenarios evals\multiturn_scenarios.json --input .\multiturn-review.json`. The runner measures style proxies and reports recorded methodology fidelity, grounding, correction, unsupported-interpretation, unsolicited-advice, and safety labels separately. Missing human assessments remain visibly incomplete; mechanical checks do not establish conversational quality, safety, or clinical validity.

Re-run the deterministic mock suite and its full-turn latency/context-token estimates with `python -m evals.run_conversations`. It writes synthetic answers and performance JSON under `evals/results/` by default. To use the live configured provider, both set `$env:PSYCHE_EVAL_LIVE="1"` and pass `--live-provider`; only the synthetic scenarios are sent. Live mode is separately opt-in and was not run in the current verification.

The 30-session memory regression uses a separate synthetic profile and a fresh encrypted data directory: `$evalDir = Join-Path $env:TEMP "psyche-longitudinal-eval"; python -m evals.longitudinal_eval --data-dir $evalDir`. Do not point this command at the normal Psyche data directory; it refuses to reuse an existing database. It measures curated retrieval, provenance integrity, exact duplication, correction/deletion compliance, estimated context size at 1/10/20/30 sessions, and mocked end-to-end turn latency. Its unsupported-claim metric is provenance integrity, not semantic entailment.

Unit tests use fakes and need no API key. Windows integration tests use SQLCipher and DPAPI. Storage-security tests verify initialization fails before opening/creating a database when key setup fails and, on Windows, that a database with a synthetic content marker cannot be read as plaintext SQLite. Provider-boundary tests verify initialization/request errors do not expose or chain SDK exception text, and exercise bounded context assembled for the provider without network access; they do not inspect a real HTTP request or provider-side handling. Memory lifecycle tests cover pending review, approval, FTS retrieval, correction, reopen, and source deletion: a memory remains active with an independent source and its stored profile snapshots are purged after the final source is deleted. Default-off asynchronous conversation extraction tests use scripted providers and synthetic encrypted stores to cover nonblocking delivery-boundary enqueue, exact message provenance, bounded concurrency, restart/resume, duplicate voice delivery, interruption/incomplete turns, privacy gating, provider failure/retry limits, pending-only review state, and deletion during an in-flight provider await; they do not measure live extraction quality. A CLI integration test covers start, exit, resume, transcript persistence, and end with a fake provider; cloud-disabled mode is tested to block provider initialization. The text E2E workflow uses a synthetic 3,000-word source and mocked providers to exercise import, evidence-quoted extraction, pending review, correction, profile generation, retrieval in an Auto-to-CBT session, process-exit persistence, resumed-context retrieval (including the correction and prior turns), transcript persistence, and source/memory/profile deletion. Context assembly tests cover configurable profile/memory/history budgets, source attribution, and current-turn placement. Methodology tests use a scripted fake provider to cover LLM metadata selection, switching and retention, explicit `/method` preservation, missing/invalid metadata fallback, persistence, mixed English/Hungarian objectives, metadata removal from streamed voice text, exploration-state retention across restart/topic changes, explicit correction/removal and contradiction handling, answered-question accounting, boundary preservation, and internal message-ID marker filtering. These are mocked contract tests; they do not establish live model selection quality. Safety unit tests cover a small set of explicit and negated imminent-harm phrases, diagnosis-request routing, ordinary distress, provider bypass for streamed acute responses, and prompt-level boundaries for paranoia, possible mania, trauma disclosures, dependence, and corrections; they are not comprehensive or clinically validated. Voice tests verify local PCM conversion, local model adapter behavior, adaptive microphone callback framing, local format negotiation/downmixing, aggregate level diagnostics, playback resampling, and that an input-overflow flag is surfaced. They do not establish live-provider, clinical-quality, personal-essay recall, reliable hardware capture/playback, or audio acceptance.

Manual acceptance still required: score the 31-scenario suite using real responses; conduct the 30-minute live voice session; validate physical interruption/echo/heard-prefix behavior; and obtain independent clinical review before public deployment. The current mock evaluation is a deterministic harness check, not a response-quality pass. Latency targets and live-provider performance remain separate from mocked local execution.

VIO provider tests mock chat-completions, streaming, JSON response mode, required configuration, timeout, and bounded retries. They make no network requests; VIO's streaming and JSON compatibility remain unverified until tested live with synthetic data.

Local embedding checks use `tests/unit/test_embeddings.py` and `tests/integration/test_memory_embedding_storage.py`; these use a synthetic provider and isolated temporary SQLCipher data, not the configured user database. The real multilingual model check is explicitly opt-in and uses only synthetic statements:

```powershell
python -m pip install -e ".[embeddings,dev]"
$env:PSYCHE_RUN_LOCAL_EMBEDDING_TESTS = "1"
python scripts/check.py tests/integration/test_local_embeddings.py
```

The model is downloaded to FastEmbed's cache unless `PSYCHE_EMBEDDING_CACHE_DIR` is set. The test validates English/Hungarian cross-language similarity and separation from an unrelated synthetic statement. It does not test retrieval ranking, memory consolidation, or clinical meaning.

For longitudinal changes, use `tests/integration/test_longitudinal_memory_lifecycle.py` for provenance and lifecycle, `tests/integration/test_longitudinal_retrieval.py` for ranking and cache behavior, and `tests/integration/test_conversation_turn_lifecycle.py` for cancellation, concurrency and delayed persistence. These tests run against temporary SQLite with controlled providers and remain eligible for fast routing. The encrypted product lifecycle gate is `tests/integration/test_product_memory_lifecycle.py`.
