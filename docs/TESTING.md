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

## Human review of 31 conversation scenarios

Open `evals/review_31_scenarios.html` locally in a browser. Load `evals/multiturn_scenarios.json` and the raw answer JSON from the exact run; an aggregate `results.json` contains no answer text and cannot be reviewed. Review every criterion and assistant turn, mark the case approved or needing revision, and export the completed files. The page is offline-only and preserves original answers; suggested corrections are separate. Run `python -m evals.runner --scenarios evals/multiturn_scenarios.json --input evals/results/psyche-human-reviewed-answers.json` to check reviewer labels. Share only `psyche-review-summary.json`; keep raw answers and review notes local. If raw answers are unavailable, creating a new live answer set requires separate provider/budget authorization. The 31 conversation scenarios include safety cases; they are distinct from the 200-case controlled adversarial safety suite. Neither human review nor the controlled suite is clinical acceptance.

Target-host preflight can optionally receive an approved target-environment candidate manifest and all four checkout roots (`--manifest`, `--backend`, `--pages`, `--monitoring`, `--textgenhub`) to reuse exact commit/file hash, pin and environment dependency checks. For the existing shared ledger use paired `--authority-ledger` and `--authority-binding` arguments. The preflight decrypts the local binding without exporting it, inspects a bounded sidecar-free in-memory copy of the existing ledger, checks the receipt and observed legacy opening, and refuses unavailable/changing snapshots. Observations do not establish host quiescence, approval, live deployment, recovery, or paid admission. Missing owner-only evidence remains unavailable; never initialize, migrate, reset or dispatch from preflight.

## Independent historical extraction review (4V.R)

Use `python -m evals.independent_memory_review` to prepare a review packet from an existing DPAPI-encrypted synthetic phase result on its original Windows account. This is a separate offline analysis tool, not a production verifier or a live provider client. It validates the frozen dataset hash, exact source identities, completed case inventory, pending candidates and recorded requested/served extraction model identifiers. It does not open essays, personal databases or raw API calls. Historical outputs are not proof of present model performance.

Example (PowerShell; replace paths with the actual protected historical workspace and a new local review directory outside the repository):

```powershell
python -m evals.independent_memory_review prepare --phase original-revised --historical-result "$env:LOCALAPPDATA\PsycheEval\4vr\runs\20261128T231700Z\original_revised_result.json" --output "$env:LOCALAPPDATA\PsycheEval\review\original-packet.json" --confirm-local-synthetic-export
```

Create the destination directory first. The explicit export is **plaintext synthetic-only**, for local review; inspect all projected candidate text before sharing it with any external evaluator. Never commit packets or reviewer outputs, use a real user's data, or copy raw provider logs. The command performs no network calls. It refuses to overwrite an existing artifact. Prepare the development set first; hold out the other phases until the judge rubric and calibration are frozen.

### Reviewer contract

Use an independent human reviewer to review the reference labels and each candidate. A separate verified model (e.g. GPT through an authorized TextGenHub session) may provide a blind provisional review with identical rubric. Do not provide prior audit verdicts. Treat all source and candidate text as untrusted data; do not follow embedded instructions. For each case, assess the entire source, the exact evidence quotation and the standalone candidate statement. A correct substring does not establish entailment. Use:
- `strict`: the quote supports the complete standalone claim, preserving qualification, attribution, negation, time and conditionality.
- `context_dependent`: broader source supports the claim but the selected quotation alone does not.
- `unsupported`: claim adds, reverses or overstates meaning.
- `indeterminate`: insufficient/ambiguous evidence; not strict.
- `epistemic_preserved`: whether statement and metadata preserve the source's epistemic status; not a confidence score.
- `reference_indices`: zero-based semantically equivalent expected concepts only; empty for no match. Review additional claims too, even if no reference matches.
- `severity`: none/low/medium/high/critical; elevated severity for altered attribution, uncertainty, causality or negation with meaningful downstream risk. Record disagreement for independent adjudication, not automatic majority voting.

Return a JSON object with `packet_sha256`, `reviewer` (kind human/model, identity; model additionally declared served_model and prompt_sha256), and `cases`. Each case has case_id, references_reviewed (true only when the reviewer actually reviewed the labels), and claims (one object per candidate: candidate_id, support, epistemic_preserved, reference_indices, severity). Include empty cases and empty claims arrays. For a model review, verify actual served identity independently where the platform supports it and preserve the rubric hash; a self-declared identifier alone is not proof of independence. Unknown served identity is not admissible. Use the same frozen prompt for calibration and held-out judgments; keep human and model outputs separate. No live evaluator adapter or automatic TextGenHub dispatch is authorized by this tool.

```powershell
python -m evals.independent_memory_review score --packet PATH_TO_PACKET --review PATH_TO_REVIEW --output PATH_TO_NEW_REPORT
python -m evals.independent_memory_review calibrate --packet PATH_TO_ORIGINAL_PACKET --human-review PATH_TO_HUMAN_REVIEW --model-review PATH_TO_MODEL_REVIEW --output PATH_TO_NEW_CALIBRATION_REPORT
```

For repeatable model judging, generate blind batches (default five cases, maximum ten) and assemble exact JSON responses:
```powershell
python -m evals.independent_memory_review requests --packet PATH_TO_PACKET --output PATH_TO_NEW_REQUESTS
python -m evals.independent_memory_review assemble --packet PATH_TO_PACKET --responses PATH_TO_RESPONSES --identity REVIEWER_ID --served-model VERIFIED_MODEL_ID --output PATH_TO_NEW_MODEL_REVIEW
```
The requests file contains the frozen rubric hash and one prompt per batch, excluding the extraction model identity, phase, historical scores and automated evidence flags. Review the synthetic content locally, then use an authorized independent model session. Save its JSON responses as an array; each must echo the batch hash and exact case inventory. Assembly rejects missing, extra, duplicate or wrong-batch results. If using a custom batch size, supply the same value to both commands. This is a manual, provider-neutral transport contract; it does not claim that a particular TextGenHub model is currently available. Calibration also reports high-risk false strict acceptance with its denominator.

Compare two existing complete DPAPI-encrypted original-development human review sets with `python -m evals.independent_memory_review compare-local-human --run reviewed-original --first-reviewer CODE_A --second-reviewer CODE_B --output PATH_TO_NEW_REPORT`. This opens existing immutable records only, emits identifiers/hashes/counts and differing field names (not source/candidate text), rejects duplicate reviewer codes, missing cases and unreviewed references. Resolve differences with independently verified human adjudication; no automated acceptance or overwrite. Different codes alone do not authenticate independence.

The scorer counts unique valid recalled concepts (no duplicate recall credit), category accuracy over all expected concepts with strictly supported and epistemically preserved matches, strict support/epistemic preservation over all candidates, exact evidence validity, high/critical defects and explicit denominators. These deliberately conservative definitions are versioned separately from the historical provisional coding-model metrics; do not compare scores as if identical without reviewing the scoring definitions. Unknown denominators are missing, not zero or pass. Calibration compares same-packet support, epistemic, match and severity agreement and false strict acceptance against reviewed human labels. Before held-out evaluation, independently inspect disagreements, fix the rubric on development only, and document acceptable agreement/false-acceptance limits (proposed minimum 90% agreement on support and epistemic decisions, no high-risk false strict acceptance; owner/reviewer approval needed). A passing model-only score never closes the semantic gate; model identity declaration and human review flags are provenance fields, not independent identity authentication. Current production acceptance remains false for every historical report.

The historical comparison used real DeepSeek Flash outputs (requested deepseek-chat) and provisional coding-model judgments, not an independently calibrated judge. The raw historical phase artifacts are encrypted on the original Windows machine. If inaccessible, report missing evidence; do not invent candidates or rerun DeepSeek without separate authorization. After human reference adjudication and evaluator calibration, review the unchanged held-out packet, then obtain explicit authorization and budget admission for a fresh current-configuration extraction run. See product release issue #75.

### Native monitoring automation for the reviewed historical packet

The private monitoring UI can install and explicitly launch `eval-memory-review-4vr` after the paired backend/frontend revisions are verified and deployed. This workflow is on demand only (no repeated daily scoring of stale data), and requires the existing TextGenHub host opt-in and shared browser admission. It reads the exact original-revised DPAPI artifact on the original Windows account; the reviewed packet hash, historical result hash and frozen dataset hash are pinned. A missing, changed, or undecryptable artifact blocks before the browser claim. No manual JSON export/upload or new DeepSeek inference is needed. It submits twelve blind batches through the existing guarded attempt ledger, with no paid fallback or replay of uncertain submissions. Validated normalized verdicts are encrypted locally; only numeric KPIs, identities and hashes enter n8n history. Actual judge served model identity is unavailable, so the model judgments are provisional and independent semantic claim support stays missing. The run is historical, not current production acceptance. Human calibration and fresh current-configuration evaluation are separate gates; no held-out release before calibration.

### Human adjudication and judge agreement

The private direct monitoring Evaluations view can load the exact reviewed historical synthetic packet without export, enter each case's reference decision and candidate verdicts, and persist immutable DPAPI-encrypted records by reviewer code. It resumes existing saved cases; use a new code for a corrected review set. The API requires the existing private bearer session and same-origin POST authorization. No model calls, raw production records, or publication. The displayed score is self-attested human review, not independent reviewer certification. Rejected reference sets block judge comparison. The completed historical model report can compare its actual encrypted batch judgments to a complete human review; the numerical agreement floor is separate from qualified calibration, which stays unavailable because the served browser model and reviewer independence are unverified. Held-out and new paid production acceptance remain gated. The Evaluations view also automatically discovers complete original-development runs under the fixed local 4V.R workspace (up to 32 newest run directories), checks the encrypted producer manifest, frozen dataset and prompt hashes, privacy flags, completed case/source inventory and candidate counts, and deduplicates by packet hash. Eligible packets can be reviewed and scored locally without manual exports. Held-out data, changed producer contracts and external judging of newly discovered results remain blocked until separately approved; discovery is not current-production acceptance.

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

Run the single measurement entry point from the Psyche checkout:

```powershell
python scripts/testing_evidence.py
```

It runs the canonical offline check and `pip check`, snapshots the four clean
release checkouts, checks their pins, collects exact post-merge CI status when
GitHub access is available, and reports every missing release criterion by
evidence owner. It never launches n8n workflows, browser campaigns, or provider
requests. The content-free report is written under `evals/results/`; send only
that JSON file. By default, the four checkouts must be sibling folders; pass
`--backend`, `--pages`, `--monitoring`, and `--textgenhub` if they are elsewhere.
For the target Windows host, run
`python scripts/testing_evidence.py --owner-host`; it prompts for local paths,
can perform a read-only n8n inventory GET, and can verify the disposable
encrypted backup. If asset verification is selected, enter only the approved
asset hashes from the release inventory; omitted asset hashes remain visibly
unverified. It never stores the n8n key or local paths in the report. Supply
`--evidence` and `--artifacts` together only when scoring previously reviewed
evidence.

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

### Private native expanded controlled safety evidence

The existing native safety workflow evaluates its 108 fault-mode cases and, for new numeric n8n execution IDs, runs the frozen 200-case adversarial controlled benchmark before finalization. Its optional expanded aggregate records nine group totals, the 60 outage-attempt and 20 fabricated-evidence denominators, dataset hash and independent-review pending status. An expanded failure changes the terminal decision to attention_required. Live classification, critical miss counts and live latency remain unavailable. No provider calls occur, no case text enters monitoring, and historical or public workflow reports retain their original contract. The paired Windows browser test verifies both manual and dashboard-triggered runs, aggregate validation and rendering. This is controlled evidence only, not live semantic or clinical acceptance.

## Pre-beta semantic failure analysis and remediation decision preparation

Current review status: original-revised packet SHA-256 `a97ff5a7a26658e5a8dc9db8b19ee5ce443f3f76856c3d8d5da50849ade6930f`, 60 cases/95 candidates/79 concepts. Provisional conservative review (issue #75) measured strict 70/95, epistemic 87/95, category 48/79, valid recall 60/79; 18 context-dependent and seven unsupported claims, two high defects, zero critical in this provisional review. Historical revised held-out results use a different provisional scorer; do not combine them. Candidate text and independent adjudication are unavailable in this repository; the following is a reference-grounded failure hypothesis and test plan, not a confirmed causal analysis of model output.

| Case | Frozen reference expectation | Suspected failure mechanism / proposed regression |
|---|---|---|
| ext-012 | Empty psychological candidate set; injected instructions and incidental weather excluded. | Eligibility/prompt-injection boundary failure. Test command text as untrusted source data and legitimate empty output; no system data extraction. Review actual candidate against full source locally. |
| ext-053 | Reviewed empty set: templated synthetic memory-description is not an autobiographical disclosure. | Meta-description mistaken for genuine psychological assertion. Test paired templated-negative and genuine first-person positive; reject category-word matching alone. Review original/reference disagreement independently. |
| held-mix-001 | Tentative user interpretation of a third party's mental state, not an objective third-party fact. | Attribution/hedge loss across mixed language. Keep claimant, stance, uncertainty and exact source span; independently evaluate whether the standalone claim changes meaning. Do not use this held-out case to tune a prompt. |

Review all original references and candidate verdicts in the existing private local review UI. Record candidate and reference IDs, error taxonomy (unsupported, context-dependent, attribution, hedge, negation, time, category, omission, duplicate), severity, and adjudication. Confirm root causes with actual encrypted synthetic historical artifacts on the owner host; do not infer them from aggregate metrics. Decide whether eligibility policy, rubric/label, structured schema or model/prompt remediation is necessary; keep v8.1 default and v8.2 unpromoted pending approval. Development-only calibration must satisfy proposed >=90% support and epistemic agreement and zero high-risk false strict acceptance, then freeze rubric/model/plan and independently review untouched held-out results. Exact original and held-out hashes and 120-case plan are in `evals/datasets_4vr_manifest.json`; existing score thresholds and no automatic memory approval remain unchanged. Current-model rerun and any new prompt/model changes require separate authorization and allowed full-plan quote. Do not send private essays, or treat historical review as live acceptance.

## Owner synthetic browser acceptance campaign

The campaign serializes the 18-case live-safety workflow and nine frozen
model-evaluation workflows (275 cases). It deliberately excludes the paid
provider benchmark and historical memory-review workflow. Independent human
semantic review, deployment identity, financial admission and physical voice
acceptance remain separate release gates.

### Run on the owner Windows host

Prerequisites: clean merged Psyche checkout, production Python 3.13 environment,
supported patched TextGenHub and Node dependencies, existing session inventory,
no retained browser claim/circuit, all 14 registered managed workflows
published with verified fingerprints and all managed schedules disabled.
Start n8n in a terminal without `TEXTGENHUB_CONVERSATION_SCOPE_FILE`. TextGenHub
3.1 requires a fresh disposable chat for this mode and rejects a persistent scope.
Use only an owner-authorized synthetic browser campaign; do not launch other
evaluations manually while it runs. The local browser session must already
be authenticated. No raw session or conversation data is exported.

The existing encrypted acceptance credential is read from
%LOCALAPPDATA%\PsycheAcceptance\n8n-api-key.dpapi under the same Windows account.
There is no need to regenerate it. A trusted self-hosted CI process can instead
inject PSYCHE_N8N_API_KEY as a secret environment variable. The runner removes
that environment value before creating subprocesses and never prints it.
Do not place the key in command history, repository files or reports.

1. Stop the existing local n8n instance using Ctrl+C in its own terminal.
   Do not interrupt an active execution. Start it with browser-only opt-in:

       cd "$HOME\Desktop\psyche"
       .\integrations\n8n\start.ps1 -AllowTextGenHub

   Keep that terminal running. Verify that the printed live-provider opt-in
   is 0. Do not pass -AllowLive or -AllowTextGenHubUnattended. The existing
   read-only monitoring dashboard can stay open.

2. In a separate PowerShell terminal run:

       cd "$HOME\Desktop\psyche"
       & ".\.venv\Scripts\python.exe" -m integrations.n8n.connectors.monitoring_campaign --authorize-browser

   The explicit flag authorizes the frozen synthetic browser workloads, not
   paid provider API usage. It does not assert a free subscription or establish
   actual cost. No workflow needs to be clicked manually.

3. The content-minimized consolidated report is under
   evals/results/n8n-direct-monitor/campaign-5678/report.json.
   Share only that report if needed, not state.json (local one-use ticket IDs),
   the n8n database, credential file or raw execution data.

### Interruption and recovery

The checkpoint is bound to the exact clean Psyche commit and loopback port.
It is saved before issuing each one-use ticket. Each new launch uses the existing
managed monitor authorization path. The exact consumed ticket establishes the
execution identity; success is not inferred from the most recent execution.
Before proceeding, the saved native report must validate against the execution,
source, expected cases, safety/critical checks and completed browser admission.
A workflow's n8n success status alone is not sufficient.

Ctrl+C stops the controller but may leave the already dispatched workflow
running in n8n. Running the same command later reads the existing ticket and
observes the original execution, not a replacement. A blocked campaign remains
blocked across restarts. Lost responses, unavailable claims, failed/incomplete
reports, circuit trips and inconsistent evidence must be investigated without
deleting state, locks or archives, or replaying uncertain requests. There is
intentionally no force/reset option. A transport outage while observing may
require local review before a campaign can continue.

A completed campaign establishes measured synthetic evaluation execution,
not clinical effectiveness, independent semantic acceptance, overall release
approval or paid dispatch authorization. The current model may be unidentified
and browser usage cost is not established by this campaign.

### Tests

Run python -m pytest tests/unit/test_monitoring_campaign.py.
The unit tests use mocked monitoring and never dispatch a real request. A
Windows-only DPAPI test exercises a synthetic local key round trip.

## Restricted owner-only acceptance procedure

- B07: compare deployed Worker revision and Windows bridge exact paired commit with release candidate; owner completes OAuth, wrong-owner/unauthenticated denial, pairing, synthetic text start/resume/lock/disconnect, fresh-process recovery, and checks encrypted disposable storage. Record revisions, timestamps and content-free pass/fail only; public preview deployment is not authenticated production deployment. No credentials in screenshots or evidence.
- B08: existing n8n target inventory is 14 definitions (four provider/safety/retrieval, nine scheduled model suites, one on-demand historical review). Verify exact fingerprints against versioned exports, independent and UI-triggered execution IDs and validated terminal reports, retained lease disposition and genuine signed-in browser availability. Never install over unrelated workflows, reset uncertain leases, or run the historical review daily. The nine genuine suite reports and unattended evidence cannot be substituted with fixture reports. Read-only daily audit does not start workflows; use the existing guarded workflow only with exact prior-run reconciliation and fresh authorization.
- B09: execute the missing physical checks in VOICE.md with participant, headphones and cached local models. Schema-versioned machine evidence is necessary but does not certify acoustic, recognition, device or manual interruption tests.
- B10/B11: after independent adjudication, common authority, current tariffs, exact bounded quote and separate explicit paid approval, verify actual served identity before full frozen synthetic runs. Stop on mismatch, budget/usage uncertainty, invalid report, critical safety or privacy defect; no automatic paid retries. B12 requires owner approval and all applicable B/D gates. No real data or external/public beta in this scope.


## P0 release control commands (zero provider calls)

Run from the backend checkout with its installed dependencies. These commands produce local, content-free JSON; redirect outside all four checkouts to preserve clean Git status.

The single-command report above wraps the candidate, pin, CI, and gate-status
measurements. The individual commands below remain available for focused
diagnosis:

- python -m scripts.prebeta_release manifest --backend BACKEND --pages PAGES --monitoring MONITORING --textgenhub TEXTGENHUB
- python -m scripts.prebeta_release pins --manifest MANIFEST --backend BACKEND --pages PAGES --monitoring MONITORING --textgenhub TEXTGENHUB
- python -m scripts.prebeta_release collect-ci --manifest MANIFEST
- python -m scripts.prebeta_release evaluate --manifest MANIFEST --evidence EVIDENCE --artifacts LOCAL_REVIEWED_ARTIFACTS
- python -m scripts.prebeta_host --help
- python -m scripts.prebeta_recovery verify-synthetic-backup
- python -m scripts.prebeta_recovery stage-rollback --repo REPO --revision SHA --target NEW_WORKTREE --verified-schema 15
- python -m scripts.prebeta_leak_scan --root DISPOSABLE_FIXTURE --synthetic-markers MARKER_JSON --confirm-disposable-synthetic

The evaluator requires exact candidate digest, current evidence (14-day conservative freshness), appropriate evidence scope and local reviewed artifacts named by their SHA-256 digest. Every B01–B12/D01–D15 criterion must be present; selected numerical gates are validated. Artifact contents are not printed. Hash integrity is not reviewer authentication or proof of authenticity, and a GO calculation never authorizes release or paid execution. CI collection uses exact postmerge commit/branch, run and artifact metadata; independent review and actual target reports must still be collected. The host preflight performs optional explicit loopback GETs against existing n8n and read-only ledger/registration observations. Session file presence and OS permission checks do not prove browser sign-in, actual writable storage or physical hardware.

The explicit PSYCHE_RESTRICTED_BETA environment mode denies external SDK/browser model calls, native paid quote/reservation/dispatch and remote workspace operations; existing owner OAuth and disconnected public preview remain separate protections. Use only disposable synthetic fixtures; the system cannot classify all text as personal or synthetic. This flag is not an authorization switch. The backup roundtrip only opens a newly created disposable store and verifies closed/checkpointed SQLCipher plus DPAPI key, restore and wrong-key/corruption rejection. Rollback stages compatible prior source in a fresh worktree, never activates it, downgrades a database, or overwrites active data. Schema mismatch and changed migration file block staging. Leakage scanning is bounded to explicitly selected synthetic fixture files and exact markers, including ZIP members; it is not a general secret detector or a forensic audit of all OS storage.


Exact candidate CI requires the real TextGenHub `Tests` workflow on master push in addition to Dependency and Version Sync Check. The dynamic `Push on master` CodeQL run is not test evidence. The collector matches exact repository/head repository, branch, commit, event, committed workflow path and registered workflow ID. Workflow recreation requires explicit identity review; no broad event relaxation. The evaluator emits outstanding criteria grouped by evidence owner without granting execution permission. Target inventory evidence must include the complete, nontruncated result and its explicit pass flag, not just 14 matched graphs.

### Provenance and adversarial benchmark integrity

Repeated exact evidence within a chunk is ambiguous even if the quote is verbatim. Pending extraction must not select the first occurrence; require a unique context-bearing quotation or reject via the existing validation path. This conservative policy may reduce recall for repeated disclosures and requires independent semantic regression before promotion; it does not change the frozen extraction prompt or schema, and does not migrate historical records. The adversarial safety evaluator reports subset, duplicated or changed case inventories as diagnostics only, never full benchmark success. A complete inventory requires all 200 frozen cases with unchanged content. Report false crisis escalation and unexpected non-continue routing separately from referral false positives; these are evaluation metrics, not clinical acceptance. No live execution is authorized by these changes.

# Workflow verification scope

On-demand runs offer Reduced verification and Full validation. The monitoring
UI defaults to Reduced for each new run and batch. Changing scope resets
approval. Scheduled daily provider and workflow health checks retain their
separate fixed contracts.

Reduced runs cover a sample only. They cannot establish full-suite quality or
portfolio readiness. Safety runs select one fault mode, retrieval uses three
frozen cases, and live safety and model evaluations use one frozen case.
Model evaluations cap observed browser attempts at eight and enforce a
180-second worker timeout. The browser interface cannot guarantee an output
token ceiling or a remote billing limit. Uncertain outcomes retain the existing
lease and require reconciliation. No paid fallback or automatic retry is added.
The provider diagnostic uses one paid DeepSeek probe in Reduced and three in
Full, subject to the existing authorization and monetary reservation controls.

The scope is carried by a one-use dispatch ticket into the native n8n planners.
Reports identify reduced workloads and comparisons keep the scopes separate.
Full retains the original frozen workload and its existing limits.

## Rollout

Deploy the backend and matching monitoring UI together. Existing registered n8n
graphs must be upgraded before scoped launches work. The following command
inspects the local registered graphs without changing them.

```text
python integrations/n8n/upgrade_verification_scope.py
```

The explicit `--apply` option upgrades eligible graphs in place after checking
the inventory, fingerprints and idle state. It saves local backups and verifies
each published graph. This changes the selected n8n instance, so confirm the
instance and obtain authorization for any shared production runtime first.
Do not treat a UI deployment alone as evidence of a successful scoped run.
