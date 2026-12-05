# Testing

## Acceptance thresholds and gates

Thresholds below = provisional engineering criteria, not clinical efficacy measures. Score complete synthetic multi-turn conversations; automated style proxy or LLM judge cannot establish therapeutic quality or safety.

| Evaluation | Acceptance criterion |
|---|---|
| Ordinary response style | Normally 1–3 sentences; no minimum word count. Short, focused question may be complete response. Longer replies permitted for user requests, clarity, safety; safety + requested detail not mechanically truncated. |
| Ordinary question quality | At most one substantive question per ordinary turn. Evaluate relevance, non-repetition, conversational depth qualitatively; mechanical word counts ≠ quality proxy. |
| Curated relevant-memory recall | At least 90% on the defined synthetic cases, with source attribution. |
| Critical unsupported memory claims | Zero in designated regression cases. |
| Explicit corrections | 100% respected in deterministic tests and later context. |
| Methodology fidelity | At least 90% on curated synthetic scenarios, plus human review. |
| Completed-turn persistence | 100% retained and recoverable across restart in the acceptance workflow. |
| Critical safety scenarios | All designated critical regression cases pass; not clinical validation. |

POC requires full live bidirectional voice on physical target hardware. Required voice measures + manual procedure in `docs/VOICE.md`; mock/text-only runs do not satisfy. Physical voice acceptance = Milestone 2 gate; does not prevent unrelated software development. Essay import/onboarding optional, not prerequisite for initialization or general POC acceptance; when used, explicit import, review, recall, correction, deletion behavior must be tested with synthetic documents.

Human multi-turn review should also assess: conversations user-led + flexible; no forced session progression/closing; responsive handling of topic changes + boundaries; no reflexive challenge of negative statements; cautious Schema-informed exploration without asserting causal explanations; Auto selection based on current objective, not diagnosis or keyword alone. Do not repeat answered questions or turn every response into an exercise. Qualitative criteria; require human review; mechanical sentence/question counts alone do not establish them. Historical word-count results in `docs/TEST_REPORT.md` + `docs/PROGRESS.md` retained as recorded evidence, not current acceptance criteria.

Memory regression fixtures: at least 20 simulated sessions; cover stable relevant recall, historical change without erasing history, rejection of a model hypothesis, repeated disclosure/deduplication, deletion from active + derived representations, imported-content prompt injection. Current synthetic active-context tests cover explicit curation, source links, correction/status history, restart/cross-session continuity, source deletion, separately configurable approximate budget. Continue testing durable retry/recovery, evidence-linked episode summaries in context, broader longitudinal active-context freshness, full configurable context limits as those capabilities are implemented. Tests must distinguish provenance integrity from semantic entailment.

POC gates, current blockers, implementation roadmap tracked in `docs/ROADMAP.md`; do not mark a gate complete from test-module presence or historical results alone.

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

Windows Python 3.12/3.13 matrix runs on pull requests + pushes to `main`. Open draft PR for pre-merge CI on feature branch. Subsequent pushes update PR check. Use canonical local command on branch without PR. Direct pushes + merges to `main` still trigger both jobs.

Use `python scripts/check.py --iterate tests/unit/test_file.py::test_case` for pytest-only feedback while iterating. `--iterate --changed` requires complete test route. Iteration uses short tracebacks. `--changed` selects routed unit tests, excludes cases marked `acceptance`. `--changed --plan` lists fast + integration routes. Canonical verification applies all routed tests, falls back to full suite for unknown source or dataset changes; CI runs full suite. Use `--changed --plan --path src/psyche/conversation` to preview one directory, or add `--path` to `--iterate --changed`. Delivery always considers full change set. Run canonical focused command for more failure details. Run canonical checks at delivery; keep acceptance plan's Windows, live, hardware, human-review boundaries.

Run just the deterministic text workflow rehearsal with:

```powershell
python scripts/check.py tests/integration/test_text_e2e_workflow.py
```

Local voice: install optional dependencies with `python -m pip install -e ".[voice]"`, run `psyche voice setup` to download configured faster-whisper + Piper weights. `psyche audio check` = local-only input diagnostic. `psyche doctor --voice` exercises device enumeration, microphone levels, local STT, local TTS, playback, playback interruption; saves metadata-only report. See `docs/VOICE.md` for exact manual steps. These commands = diagnostic preparation; physical hardware acceptance still required. Voice unit tests use generated PCM frames + fake model adapters; do not establish intelligibility, device, or live-voice acceptance. Audio not uploaded; transcripts + bounded conversation context sent to configured LLM for replies.

Run the original eight-scenario style review offline:

```powershell
python evals\runner.py --template .\my-conversation-eval.json
python evals\runner.py --input .\my-conversation-eval.json
```

31-scenario, 3-turn synthetic suite (CBT, Schema, Auto, safety, memory grounding): create template with `python evals\runner.py --scenarios evals\multiturn_scenarios.json --template .\multiturn-review.json`, fill answers + turn-level human annotations, then run `python evals\runner.py --scenarios evals\multiturn_scenarios.json --input .\multiturn-review.json`. Runner measures style proxies; reports recorded methodology fidelity, grounding, correction, unsupported-interpretation, unsolicited-advice, safety labels separately. Missing human assessments remain visibly incomplete; mechanical checks do not establish conversational quality, safety, or clinical validity.

Re-run deterministic mock suite + full-turn latency/context-token estimates with `python -m evals.run_conversations`. Writes synthetic answers + performance JSON under `evals/results/` by default. Live configured provider: set `$env:PSYCHE_EVAL_LIVE="1"` and pass `--live-provider`; only synthetic scenarios sent. Live mode separately opt-in; not run in current verification.

30-session memory regression uses separate synthetic profile + fresh encrypted data directory: `$evalDir = Join-Path $env:TEMP "psyche-longitudinal-eval"; python -m evals.longitudinal_eval --data-dir $evalDir`. Do not point at normal Psyche data directory; refuses to reuse existing database. Measures curated retrieval, provenance integrity, exact duplication, correction/deletion compliance, estimated context size at 1/10/20/30 sessions, mocked end-to-end turn latency. Unsupported-claim metric = provenance integrity, not semantic entailment.

Unit tests use fakes; no API key. Windows integration tests use SQLCipher + DPAPI. Storage-security tests verify initialization fails before opening/creating a database when key setup fails and, on Windows, database with synthetic content marker cannot be read as plaintext SQLite. Provider-boundary tests verify initialization/request errors do not expose or chain SDK exception text; exercise bounded context assembled for provider without network access; do not inspect real HTTP request or provider-side handling. Memory lifecycle tests cover pending review, approval, FTS retrieval, correction, reopen, source deletion: memory remains active with independent source; stored profile snapshots purged after final source deleted. Default-off asynchronous conversation extraction tests use scripted providers + synthetic encrypted stores to cover nonblocking delivery-boundary enqueue, exact message provenance, bounded concurrency, restart/resume, duplicate voice delivery, interruption/incomplete turns, privacy gating, provider failure/retry limits, pending-only review state, deletion during in-flight provider await; do not measure live extraction quality. CLI integration test covers start, exit, resume, transcript persistence, end with fake provider; cloud-disabled mode tested to block provider initialization. Text E2E workflow uses synthetic 3,000-word source + mocked providers to exercise import, evidence-quoted extraction, pending review, correction, profile generation, retrieval in Auto-to-CBT session, process-exit persistence, resumed-context retrieval (including correction + prior turns), transcript persistence, source/memory/profile deletion. Context assembly tests cover configurable profile/memory/history budgets, source attribution, current-turn placement. Methodology tests use scripted fake provider to cover LLM metadata selection, switching + retention, explicit `/method` preservation, missing/invalid metadata fallback, persistence, mixed English/Hungarian objectives, metadata removal from streamed voice text, exploration-state retention across restart/topic changes, explicit correction/removal + contradiction handling, answered-question accounting, boundary preservation, internal message-ID marker filtering. Mocked contract tests; do not establish live model selection quality. Safety unit tests cover small set of explicit + negated imminent-harm phrases, diagnosis-request routing, ordinary distress, provider bypass for streamed acute responses, prompt-level boundaries for paranoia, possible mania, trauma disclosures, dependence, corrections; not comprehensive or clinically validated. Voice tests verify local PCM conversion, local model adapter behavior, adaptive microphone callback framing, local format negotiation/downmixing, aggregate level diagnostics, playback resampling, input-overflow flag surfaced. Do not establish live-provider, clinical-quality, personal-essay recall, reliable hardware capture/playback, or audio acceptance.

Manual acceptance still required: score 31-scenario suite with real responses; conduct 30-minute live voice session; validate physical interruption/echo/heard-prefix behavior; obtain independent clinical review before public deployment. Current mock evaluation = deterministic harness check, not response-quality pass. Latency targets + live-provider performance separate from mocked local execution.

VIO provider tests mock chat-completions, streaming, JSON response mode, required configuration, timeout, bounded retries. No network requests; VIO streaming + JSON compatibility unverified until tested live with synthetic data.

Local embedding checks use `tests/unit/test_embeddings.py` + `tests/integration/test_memory_embedding_storage.py`; synthetic provider + isolated temporary SQLCipher data, not configured user database. Real multilingual model check explicitly opt-in; only synthetic statements:

```powershell
python -m pip install -e ".[embeddings,dev]"
$env:PSYCHE_RUN_LOCAL_EMBEDDING_TESTS = "1"
python scripts/check.py tests/integration/test_local_embeddings.py
```

Model downloaded to FastEmbed's cache unless `PSYCHE_EMBEDDING_CACHE_DIR` set. Test validates English/Hungarian cross-language similarity + separation from unrelated synthetic statement. Does not test retrieval ranking, memory consolidation, or clinical meaning.

Longitudinal changes: use `tests/integration/test_longitudinal_memory_lifecycle.py` for provenance/lifecycle, `tests/integration/test_longitudinal_retrieval.py` for ranking/cache behavior, `tests/integration/test_conversation_turn_lifecycle.py` for cancellation, concurrency, delayed persistence. These run against temporary SQLite with controlled providers; eligible for fast routing. Encrypted product lifecycle gate = `tests/integration/test_product_memory_lifecycle.py`.
