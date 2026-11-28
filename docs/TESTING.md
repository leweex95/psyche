# Testing

Install and run deterministic tests on Windows:

```powershell
python -m pip install -e ".[dev]"
python -m pytest -q
python -m pip check
psyche --help
psyche init
psyche doctor
psyche doctor --provider   # explicitly sends synthetic capability probes
```

Run just the deterministic text workflow rehearsal with:

```powershell
python -m pytest tests/integration/test_text_e2e_workflow.py -q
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

Unit tests use fakes and need no API key. Windows integration tests use SQLCipher and DPAPI. Storage-security tests verify initialization fails before opening/creating a database when key setup fails and, on Windows, that a database with a synthetic content marker cannot be read as plaintext SQLite. Provider-boundary tests verify initialization/request errors do not expose or chain SDK exception text, and exercise bounded context assembled for the provider without network access; they do not inspect a real HTTP request or provider-side handling. Memory lifecycle tests cover pending review, approval, FTS retrieval, correction, reopen, and source deletion: a memory remains active with an independent source and its stored profile snapshots are purged after the final source is deleted. A CLI integration test covers start, exit, resume, transcript persistence, and end with a fake provider; cloud-disabled mode is tested to block provider initialization. The text E2E workflow uses a synthetic 3,000-word source and mocked providers to exercise import, evidence-quoted extraction, pending review, correction, profile generation, retrieval in an Auto-to-CBT session, process-exit persistence, resumed-context retrieval (including the correction and prior turns), transcript persistence, and source/memory/profile deletion. Context assembly tests cover configurable profile/memory/history budgets, source attribution, and current-turn placement. Safety unit tests cover a small set of explicit and negated imminent-harm phrases, diagnosis-request routing, ordinary distress, provider bypass for streamed acute responses, and prompt-level boundaries for paranoia, possible mania, trauma disclosures, dependence, and corrections; they are not comprehensive or clinically validated. Voice tests verify local PCM conversion, local model adapter behavior, adaptive microphone callback framing, local format negotiation/downmixing, aggregate level diagnostics, playback resampling, and that an input-overflow flag is surfaced. They do not establish live-provider, clinical-quality, personal-essay recall, reliable hardware capture/playback, or audio acceptance.

Manual acceptance still required: score the 31-scenario suite using real responses; conduct the 30-minute live voice session; validate physical interruption/echo/heard-prefix behavior; and obtain independent clinical review before public deployment. The current mock evaluation is a deterministic harness check, not a response-quality pass. Latency targets and live-provider performance remain separate from mocked local execution.

VIO provider tests mock chat-completions, streaming, JSON response mode, required configuration, timeout, and bounded retries. They make no network requests; VIO's streaming and JSON compatibility remain unverified until tested live with synthetic data.

Local embedding checks use `tests/unit/test_embeddings.py` and `tests/integration/test_memory_embedding_storage.py`; these use a synthetic provider and isolated temporary SQLCipher data, not the configured user database. The real multilingual model check is explicitly opt-in and uses only synthetic statements:

```powershell
python -m pip install -e ".[embeddings,dev]"
$env:PSYCHE_RUN_LOCAL_EMBEDDING_TESTS = "1"
python -m pytest tests/integration/test_local_embeddings.py -q
```

The model is downloaded to FastEmbed's cache unless `PSYCHE_EMBEDDING_CACHE_DIR` is set. The test validates English/Hungarian cross-language similarity and separation from an unrelated synthetic statement. It does not test retrieval ranking, memory consolidation, or clinical meaning.
