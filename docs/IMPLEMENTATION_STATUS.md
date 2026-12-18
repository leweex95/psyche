# Implementation status and evidence

Product evidence snapshot: 2026-12-18 (B09 smoke; local model selection/preparation merged in backend PR #112 and Pages PR #32; target-device acceptance remains open); private monitoring evidence updated 2026-12-09. A capability claim applies only to its named code path and test/evaluation scope. Historical evidence below is not re-run by this documentation change. Tests do not establish semantic entailment, clinical reliability, provider retention or physical acceptance. Detailed pre-consolidation records remain reachable at immutable Git commit `3d3e3fe77a22544339ebf615ee1864bbefeedbff` (for example `git show 3d3e3fe77a22544339ebf615ee1864bbefeedbff:docs/VERIFICATION_4V.md`). Current criteria: [TESTING.md](TESTING.md). Open gates/authorization: [ROADMAP.md](ROADMAP.md).

## Product acceptance status

| Area | Status | Evidence / qualification |
|---|---|---|
| M1 foundation | Open | Windows Python 3.13.9 editable install, synthetic encrypted-storage initialization and ordinary doctor pass. Explicit synthetic DeepSeek generation/streaming/structured probes pass, but requested `deepseek-chat` was served as `deepseek-flash` for all three; the served-identity gate fails. Provider context window and retention remain unknown/unconfirmed. Keyboard-driven start/resume and broader SDK/OS-temp/log/security review remain open. |
| M2 voice | Open | Dec 18 two-minute hardware smoke was NOT_VERIFIED: English was observed; Hungarian/mixed and both interruption checks were not. No latency values were recorded. Full 30-minute participant/hardware acceptance remains mandatory; see [VOICE.md](VOICE.md). |
| M3 methodology | Open | Controlled scripted scenarios do not establish semantic appropriateness. Human review of all 31 scenarios and a live synthetic rerun after prompt changes remain; clinical review required before public deployment. |
| M4 persistent memory | Partial | A3 passed a 100-session deterministic integrated product gate with SQLCipher lifecycle/recovery and bounded local tests. R4.2/R4.3 tests cover source-linked lifecycle; neither establishes semantic/model quality or completes M4. |
| M5 ingestion | Partial | Explicit import/review paths exist; broader optional-source, chronology, restart-safe and recall acceptance remains. Essay onboarding is optional. |
| M6 hardening | Open | Adversarial safety, broader privacy/deletion/security review and independent clinical review remain. |

## Memory verification disposition

Hybrid FTS5/local embedding retrieval and durable extraction exist. The historical 4V.D synthetic evaluation found a high-severity epistemic/attribution defect. The later 4V.R comparison remains **FAIL/INCONCLUSIVE**:

| Measure | Original | Held-out | Gate / qualification |
|---|---:|---:|---|
| Strict claim support | 77/95 (81.05%) | 32/42 (76.19%) | Below 95% threshold; high defects `ext-012`, `ext-053`, `held-mix-001` remain. |
| Category accuracy | 81.01% | 80.00% | Below 90% gate. |
| Epistemic preservation | 95.79% | 92.86% | Below 100% gate. |
| Valid-only recall | 71/79 (89.87%) | 32/35 (91.43%) | Original remains below 90%; revised held-out set meets the 90% gate. |

**v8.1 remains production default; v8.2 is not promoted.** The 4V.R comparison ran v8.1 on 30 held-out cases, v8.2 on those same 30 and 60 original cases: 120 executions, 181 pending candidates and zero approved. No essay chunks/candidates were sent or extracted; its metrics are unmeasured. Local encrypted essay annotation/freeze was not permission to transmit it. Independent human semantic review is absent; 4V.4 is **NOT READY**. Detailed protocols, provenance and run evidence are available from the Git object above.

R4.3's full offline gate reported 407 passed, 1 skipped on 2026-12-01; it did not complete Milestone 4. Earlier focused unified-evaluation evidence: 41 passed; full gate 577 passed, 2 skipped; Windows CI `47196688095` at `1fe9f52d7abfa71828b7c73313465d9ab2484ba4`. These are historical and distinct code states.

## Other scoped evidence and defects

- P1 historical live DeepSeek suite (`evals/psychological_conversation_p1_scenarios.json`) covered 10 scenarios/71 turns: baseline 66/71 visible (five blanks, nine completion-limit hits), 4/10 exploration invariants, two safety false positives; post-fix A/B had 71/71 visible, no blanks/limit hits, 41/41 Auto moves, 24/24 and 26/26 manual move/state coverage, and 796/820 evidence references valid. Post-fix false referrals remained 4 (A)/2 (B), reproducibly on closing-summary requests. A later focused 18-case P0 regression had zero false referrals/missed crises, but the 71-turn suite was not rerun after offline lifecycle changes. Served model was `deepseek-flash`, not requested `deepseek-chat`. This is synthetic live-provider evidence, not clinical validation; semantic quality remains unverified.
- R3.1/R4.1 historical live runs used frozen synthetic datasets; independent review templates remain pending. Reproduction on real failed cases was not authorized. The exact historical protocol and artifacts are reachable from the pinned source commit above.
- Separate A4.4.7 synthetic provider suites observed 406 logical requests, zero failures/retries and 100% completion. All requested `deepseek-chat` calls were served by `deepseek-flash`; this establishes request plumbing, not model identity fidelity or semantic quality. Frozen move match was 9/36 (25%); transition match 3/24 (12.5%). Traces reported 273,595 input and 18,430 output tokens; actual cost is unavailable. An earlier instrumentation-broken attempt aborted after about four cases and is excluded from 406.
- Requested `deepseek-chat` was also served as `deepseek-flash` in R3.2 diagnostics. Structured-call audit lacks persisted per-call telemetry; in-process harness instrumentation is available. `load_config()` does not read `.env` outside CLI; changing this security-relevant behavior is not authorized.
- Normal safety-route and degraded-mode results are owned by [SAFETY.md](SAFETY.md); provider-outage cases remain unclassified, and the focused 18-case result is not clinical reliability evidence.
- Memory deletion is not complete across unlinked assistant replies/legacy exploration, transcript edits/redactions, exports, backups, provider copies or process-local objects. No transcript-retention option, cross-process extraction lease or secure-erasure guarantee exists; see [MEMORY.md](MEMORY.md).
- Provider token limits use character estimates unless configured; provider-specific windows, SDK retries, exact cost and some reported usage remain unknown. The separately scoped private n8n integration is implemented; actual provider billing and target-host acceptance are distinct.

## Private monitoring evidence

The merged native monitoring implementation at `f161f0bf77d3b07c1f053d79ee80b6241ee0b162` contains 13 versioned workflows (provider reliability, degraded and TextGenHub safety, local retrieval and nine model-evaluation suites). The reconciled browser admission change passed canonical Python 3.12/3.13 and pinned native Windows n8n CI ([checks](https://github.com/leweex95/psyche/actions/runs/48372569523), [fixture](https://github.com/leweex95/psyche/actions/runs/48372569289), [safety](https://github.com/leweex95/psyche/actions/runs/48372569288)). The isolated hosted Windows integration ([run 48401383967](https://github.com/leweex95/psyche/actions/runs/48401383967), tested backend `2720640cc6dcf2453158a3c6dad71f86b89f3cd3`, frontend `ee6a7beb05d62bbe732f9fb5a548f2f51921ccb6`) installed all 13 managed workflows through the real loopback UI, preserved an unrelated sentinel, observed independent and dashboard-triggered native safety runs, validated 108-case terminal outputs and correlated nodes/dispatch, persisted an actual retrieval failure alert disposition, then ran 30 real local FastEmbed retrieval cases with zero remote provider requests (recall@5 0.971429, model SHA-256 `eae94246653be7c3c678cb2d9bfa33b062b64fba9cdd922466465994e84a34b7`). The integrated screenshot review identified a light-theme evidence contrast defect, corrected by monitoring [#26](https://github.com/leweex95/psyche-monitoring/pull/26) with browser color/layout assertions. Hosted CI does not establish installation or execution on the user's existing Windows instance. The explicitly authorized self-hosted Windows acceptance ([run 48630852013](https://github.com/leweex95/textgenhub/actions/runs/48630852013), Psyche `8e081fa0275c16c40515b3823bc4800fc2591657`, TextGenHub `cd1cda66fe78fa70c0db69738944d5efff7b056f`) verified 13 managed installations in an isolated n8n instance, 18/18 genuine signed-in TextGenHub safety cases passed with 18 returned invocations, and 30/30 actual local embedding retrieval cases completed with validated native reports. The overall run failed during conversation R1: two of ten cases completed, the third failed, 33 browser invocations returned and one failed, no terminal report was saved and the shared lease remained claimed. These content-free checkpoint counts were recovered from the original synthetic workspace by [diagnostic run 49381003948](https://github.com/leweex95/textgenhub/actions/runs/49381003948) and [diagnostic run 49381352867](https://github.com/leweex95/textgenhub/actions/runs/49381352867). A failed invocation does not prove that the remote request was never received; do not replay it or delete the retained lease. The other model suites, existing target n8n instance, unattended scheduling/lease throughput, paid acceptance and invoice reconciliation are unverified. No paid API was enabled in these acceptance runs. The private UI and backend expose validated observed evidence only; paid acceptance stays blocked without a conservative allowed quote inside the authorized cumulative ceiling.

## Evidence interpretation

Controlled tests, mock providers, scripted vectors, local embedding smoke and adapter-level requests prove only exercised contracts. CI, live-provider evaluations, DPAPI/Windows behavior, physical voice, human review and clinical acceptance are distinct evidence classes. Historical source and detailed evidence are retained in Git history, not copied into a new chronology/checklist.

### Pre-beta offline monitoring evidence reconciliation (2026-12-16)

Exact current backend `eacc3b87b3ae08cdd8f92be62c0134960f806f56`: [canonical run 49669876127](https://github.com/leweex95/psyche/actions/runs/49669876127) passed all six checks, integration/evaluation shards 272 passed and two skipped each. [Windows 3.12 job](https://github.com/leweex95/psyche/actions/runs/49669876127/job/152990828898) directly observed the following test groups passing. Monitoring master `8afc3ed9b5d0a12d1c24755a44e88232531d0baf` [dashboard CI](https://github.com/leweex95/psyche-monitoring/actions/runs/49660713948) and [deployment](https://github.com/leweex95/psyche-monitoring/actions/runs/49660713982) green. These are separate revision facts, not a fresh exact paired integrated run.

| D gate | Controlled evidence | Unclosed acceptance |
|---|---|---|
| D01 | Hosted [49661194751](https://github.com/leweex95/psyche/actions/runs/49661194751) installed 14 workflows, preserved unrelated workflow; versioned export/fingerprint tests. | Original existing owner n8n inventory and exact fingerprints. |
| D02 | `test_native_worker_success_path_with_ci_only_transport` nine suites; daily audit test all nine and failure paths. | Nine genuine validated target reports; fixture results excluded. |
| D03 | `test_n8n_browser_recovery`, live safety lease/wait/deadline/no replay tests. | Actual uninterrupted and recovery/throughput evidence. |
| D04 | `test_probe_uses_production_adapter_with_mock_transport` generation, streaming, structured all passed. | Document scope as mocked; no served identity claim. |
| D05 | Model evaluation case projection/attempt provenance, failure and terminal report tests, daily missing/truncated evidence tests. | Complete paired report contract/production inventory. |
| D06 | Dashboard verification/deployment; hosted native UI safety/retrieval and alert rendering. | Every report type on exact paired release, including target data. |
| D07 | `test_memory_quality_label_metrics_separate_from_semantic_support`; independent scorer tests. | Independent semantic label/evaluator validity. |
| D08 | [200 controlled cases](https://github.com/leweex95/psyche/actions/runs/49632964579), 200/200 controlled policy, outage 60/60, unsupported evidence 20/20; live metrics null. | Independent labels and live classification. |
| D09 | Mock adapter and identity-sensitive budget/cost tests. | Actual served identity and independently verified judge identity. |
| D10 | Cost regression usage subsets/legacy and missing evidence tests. | Actual provider usage and unknown attribution on target. |
| D11 | Controlled cost regression, tiered estimates, price/identity/workload comparability tests. | Actual usage and tariff reconciliation, not invoices. |
| D12 | Missing native report tests across running/waiting/success; hosted persisted alert. | Operational target alert and disposition evidence. |
| D13 | Parallel, suspended, cumulative/day-change/policy rewrite budget tests; separate pilot ledger. | Shared authority cutover, complete bounded quote, historical balances. |
| D14 | Provider-neutral model exports, mocked adapter, no-provider fixture tests; live host admission denial. | Current exact paired execution and authorization. |
| D15 | Hosted earlier paired native integration 14 installations/30 local retrieval/zero remote calls; 8.4s startup. | Fresh exact current paired integrated report and owner-host acceptance. |

Inventory correction: earlier 13 definitions predate the on-demand `eval-memory-review-4vr`; current 14 = four operational/retrieval + nine scheduled model suites + one on-demand historical review. `test_native_exports_and_frozen_case_counts` includes the historical review, but it does not count toward the nine scheduled suites. Do not mark any D gate complete solely from this evidence. Monitoring #31 remains the mandatory release gate. No modifications to monitoring repository or target host in this audit.

P0 release controls change abandoned running extraction recovery to terminal unknown-completion quarantine; prior A3 recovery of an interrupted model call is historical behavior, not an accepted retry contract. Known explicit failed-job retry remains distinct. New release-controlled tests assert no restarted-provider invocation for an uncertain running chunk.
