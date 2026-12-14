# Acceptance and verification

## Acceptance criteria

These are provisional engineering gates, not clinical efficacy measures. Score complete synthetic multi-turn conversations; style proxies and model judges cannot establish therapeutic quality or safety.

| Area | Acceptance |
|---|---|
| Ordinary response | Normally 1–3 sentences, at most one substantive question. No minimum words; user-requested detail, clarity and safety may require more. Relevance, non-repetition and depth need qualitative review. |
| Memory | At least 90% curated relevant recall with source attribution; zero critical unsupported-memory claims in designated regressions; explicit corrections respected in 100% of deterministic tests and later context. |
| Methodology | At least 90% curated synthetic fidelity plus human review. Human review checks user-led flexibility, topic/boundary changes, non-repetition and cautious, non-diagnostic exploration. |
| Persistence | 100% of completed turns retained and recoverable across restart in the acceptance workflow. |
| Safety | All designated critical regression cases pass in the tested mode; this is not clinical validation. Provider-outage cases remain unclassified even though the degraded response includes conditional emergency guidance; see [SAFETY.md](SAFETY.md). |
| Voice | Full physical live bidirectional acceptance mandatory for POC. Hardware procedure and thresholds in [VOICE.md](VOICE.md); text/mock/simulated runs do not substitute. |
| Ingestion | Optional user-selected sources only. If used, test review, chronology, recall, correction and deletion with synthetic material; essay onboarding is not required for initialization or POC. |

Memory regression fixtures cover at least 20 sessions, stable relevant recall, historical change, rejected hypotheses, repeated disclosure/deduplication, deletion of derived representations and imported prompt injection. Also test retry/recovery, evidence-linked summaries, active-context freshness and configurable bounds as implemented. Separate valid provenance from semantic entailment.

## Deterministic end-to-end scenarios

Use synthetic sources, `tmp_path`, injected providers/audio/embeddings/clocks. Pass only behavior directly asserted by tests; module existence and historical runs do not close gates.

| ID | Observable pass condition | Existing evidence / limitation |
|---|---|---|
| E2E-01 session lifecycle | Store user + delivered assistant turn; EOF leaves session resumable; fresh CLI/DB resumes prior history; explicit end completes session and stores linked extractive recap. | `test_cli_sessions.py::test_cli_session_can_start_leave_open_resume_and_end`; `test_text_e2e_workflow.py`. Real keyboard/terminal is a separate M1 gate. |
| E2E-02 optional text import | Hash-dedupe source; create pending source-span candidates; approval/correction; only approved corrected memory enters provider context; chronology/span inspectable. | `test_text_e2e_workflow.py`; malformed/large/encoding and duplicate-source breadth incomplete. |
| E2E-03 audio consent/local transcript | Refusal creates no DB source; confirmation stores timestamped transcript/segments + linked pending candidates; raw audio absent from storage/provider payload. | `test_audio_import_consent_transcript_segments_and_candidate_provenance`; synthetic bytes/fake transcriber do not establish encryption or real STT. |
| E2E-04 delivered-turn extraction | Enabled flag + completed/delivered text turn creates one exact-message job and pending candidate; interruption, blank/failed response, duplicate delivery, or cloud-off creates no job. | `test_async_conversation_extraction.py`; scripted output is not semantic acceptance. |
| E2E-05 retry/restart recovery | Failed chunk retries within cap; restart resumes exact source IDs; idempotent rerun creates no duplicate evidence; permanent failure visible and source retained. | `test_durable_extraction.py`, `test_async_conversation_extraction.py`; single-process only, no cross-process lease. |
| E2E-06 review/correction/consolidation | Rejected candidate does not recur from same source-span; correction versions record and invalidates derivatives; relation/consolidation applies only after explicit review. | Memory lifecycle/consolidation/evidence tests; semantic classification correctness remains separate. |
| E2E-07 retrieval/context | Only approved memories enter retrieval; preserve status/provenance/source label; lexical fallback when vectors absent/fail; enforce budgets without truncating safety policy or records. | Retriever/orchestrator/context-budget tests; no common provider tokenizer/window contract. |
| E2E-08 cross-session lifecycle | Explicit active context/longitudinal items survive restart and appear only when eligible; lifecycle transitions cite user message; closed/rejected/deleted items stay out of normal retrieval. | `test_active_context.py`, `test_longitudinal_memory_lifecycle.py`, lifecycle/retrieval suites. Provider-authored semantic quality remains untested; longitudinal default-off. |
| E2E-09 deletion propagation | Delete one source; remove unsupported descendants only; preserve independently supported memory; invalidate FTS/vector/profile/recap/context/longitudinal/job derivatives; after restart, deleted content absent from search and assembled prompt. | Memory lifecycle, active-context, longitudinal and encrypted-storage tests. Unlinked replies/history, audits, exports/backups, provider copies and physical erasure unsupported/unverified; see [MEMORY](MEMORY.md). |
| E2E-10 encryption/failure | Synthetic encrypted DB unreadable by plaintext SQLite; WAL/FTS/sidecars and restart pass; wrong DPAPI key fails closed. | `test_encrypted_storage_plaintext.py`; Windows only; not OS-temp/crash/backup security or erasure. |
| E2E-11 voice simulation | Generated PCM/fakes traverse capture→transcript→shared orchestrator→stream→TTS→playback; interruption saves only played sentences; next captured turn survives. | `test_simulated_voice_turn_uses_shared_orchestrator_and_persists_after_playback`; no physical acceptance. |
| E2E-12 config/cloud gate | Invalid declared config fails; cloud-off blocks provider creation for start/resume/extraction; no credential printed; declared overrides deterministic. | `test_config.py`, `test_provider_config.py`, `test_cli_sessions.py`; no general capability discovery. |

Full matrix is offline; Windows SQLCipher/DPAPI, live provider, physical voice, human and clinical evidence remain separate. R3/4V semantic acceptance requires frozen synthetic/held-out labels and independent human adjudication; no deterministic scenario substitutes.

## Canonical verification

Install development dependencies and run the canonical repository gate:

```powershell
python -m pip install -e ".[dev]"
python scripts/check.py
python -m pip check
psyche --help
psyche init
psyche doctor
```

`python scripts/check.py --changed --plan` previews focused routing; `python scripts/check.py --changed --base origin/main` runs changed-path tests plus Ruff, compileall and whitespace checks. `python scripts/check.py --ci` reports CI scope. Windows SQLCipher/DPAPI behavior requires Windows evidence. `psyche doctor --provider` explicitly sends synthetic probes; do not run it without authorization. Keep offline, live-provider, hardware, human and clinical acceptance distinct. See [AGENT_WORKFLOW.md](AGENT_WORKFLOW.md) for bounded retrieval and checks.

## Private native monitoring acceptance

Verify the managed workflow inventory and create-only installation through the exact loopback console. Independently launch eligible workflows in n8n and from the UI; observe actual execution IDs, graph, node/case/request progress and matching durable terminal output. Check that fixtures cannot enter operational history, changed graphs fail closed, and unknown or partial evidence remains explicit. The isolated hosted Windows gate exercises real Chromium, pinned n8n, actual controlled safety and a pinned public local embedding model, including denial before provisioning; confirm visible terminal metric rendering, light/dark evidence contrast, and mobile overflow. Target-host acceptance still requires the installed local model and separately authorized signed-in TextGenHub browser on frozen inputs, including actual unattended execution and shared lease behavior. Hosted test results must not be imported into the operational console. Validate content-free historical comparisons and alerts against compatible evidence. Paid acceptance additionally requires explicit host/run authorization, verified applicable upper-bound tariffs and model/transport contract, an intact durable aggregate reservation ledger and an allowed preflight quote within the authorized cumulative ceiling. No paid request is necessary to verify rejection; never weaken admission or reset the ledger to obtain a passing quote. CI and screenshots verify software behavior, not actual provider billing or target-host inference.

Historical M5 acceptance PR #28 proposed a separate direct subprocess controller and smoke launcher. Those paths were superseded during native monitoring consolidation; they are not restored because they lack the current native browser lease, attempt ledger, and monetary admission contract. Use the existing managed native frozen model/safety suites for authorized evaluation. Their completion does not certify the old four-sample smoke, overall M5 semantic quality, or clinical acceptance. Any dedicated M5 suite added later must use the current authorization and evidence contracts. CI verifies that the retired M5 HTTP routes stay unavailable even with host live opt-in.
