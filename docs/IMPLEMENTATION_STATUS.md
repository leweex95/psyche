# Implementation status and evidence

Product evidence snapshot: 2026-12-05; private monitoring evidence updated 2026-12-09. A capability claim applies only to its named code path and test/evaluation scope. Historical evidence below is not re-run by this documentation change. Tests do not establish semantic entailment, clinical reliability, provider retention or physical acceptance. Detailed pre-consolidation records remain reachable at immutable Git commit `3d3e3fe77a22544339ebf615ee1864bbefeedbff` (for example `git show 3d3e3fe77a22544339ebf615ee1864bbefeedbff:docs/VERIFICATION_4V.md`). Current criteria: [TESTING.md](TESTING.md). Open gates/authorization: [ROADMAP.md](ROADMAP.md).

## Product acceptance status

| Area | Status | Evidence / qualification |
|---|---|---|
| M1 foundation | Open | Windows Python 3.13.9 editable install, synthetic encrypted-storage initialization and ordinary doctor pass. Explicit synthetic DeepSeek generation/streaming/structured probes pass, but requested `deepseek-chat` was served as `deepseek-flash` for all three; the served-identity gate fails. Provider context window and retention remain unknown/unconfirmed. Keyboard-driven start/resume and broader SDK/OS-temp/log/security review remain open. |
| M2 voice | Open | Simulated pipeline coverage exists; no physical participant/hardware run. Full acceptance is mandatory for POC; see [VOICE.md](VOICE.md). |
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

The merged native monitoring implementation at `f161f0bf77d3b07c1f053d79ee80b6241ee0b162` contains 13 versioned workflows (provider reliability, degraded and TextGenHub safety, local retrieval and nine model-evaluation suites). The reconciled browser admission change passed canonical Python 3.12/3.13 and pinned native Windows n8n CI ([checks](https://github.com/leweex95/psyche/actions/runs/48372569523), [fixture](https://github.com/leweex95/psyche/actions/runs/48372569289), [safety](https://github.com/leweex95/psyche/actions/runs/48372569288)). The isolated hosted Windows integration ([run 48401383967](https://github.com/leweex95/psyche/actions/runs/48401383967), tested backend `2720640cc6dcf2453158a3c6dad71f86b89f3cd3`, frontend `ee6a7beb05d62bbe732f9fb5a548f2f51921ccb6`) installed all 13 managed workflows through the real loopback UI, preserved an unrelated sentinel, observed independent and dashboard-triggered native safety runs, validated 108-case terminal outputs and correlated nodes/dispatch, persisted an actual retrieval failure alert disposition, then ran 30 real local FastEmbed retrieval cases with zero remote provider requests (recall@5 0.971429, model SHA-256 `eae94246653be7c3c678cb2d9bfa33b062b64fba9cdd922466465994e84a34b7`). The integrated screenshot review identified a light-theme evidence contrast defect, corrected by monitoring [#26](https://github.com/leweex95/psyche-monitoring/pull/26) with browser color/layout assertions. Hosted CI does not establish installation or execution on the user's existing Windows instance, signed-in browser inference, unattended schedule/lease throughput, actual charges or invoice reconciliation. Those external acceptance gates remain open. The private UI and backend expose validated observed evidence only; paid acceptance stays blocked without a conservative allowed quote inside the authorized cumulative ceiling.

## Evidence interpretation

Controlled tests, mock providers, scripted vectors, local embedding smoke and adapter-level requests prove only exercised contracts. CI, live-provider evaluations, DPAPI/Windows behavior, physical voice, human review and clinical acceptance are distinct evidence classes. Historical source and detailed evidence are retained in Git history, not copied into a new chronology/checklist.
