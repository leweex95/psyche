# Open work, blockers and authorization

This file owns unfinished work and permission boundaries. Status/evidence are summarized in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md); acceptance is in [TESTING.md](TESTING.md). A gate closes only with its stated evidence. Do not create a new milestone document for a task.

## Product gates

| Gate | Open work / closure evidence | Dependency or boundary |
|---|---|---|
| M1 foundation | Complete keyboard-driven Windows start/resume; document provider-specific input-window/capability limits; finish scoped SDK, OS-temp, backup and log/security review. | CI success is not interactive or security acceptance. |
| M2 physical voice | Run [VOICE.md](VOICE.md) procedure on target hardware with participant; verify local recognition/playback, acoustic latency, interruption, heard-prefix persistence, no echo-trigger failures and stable 30-minute session. | Hardware/participant required; blocks voice gate only. |
| M3 methodology | Human-review all 31 synthetic scenarios; rerun live synthetic suite after safety/trauma prompt changes; independent clinical review before public deployment. | Style/proxy scores are not clinical acceptance. |
| M4 memory | Broader synthetic cross-session recall, review/correction, temporal change and deletion across derivatives; address epistemic/support defects. | Preserve encrypted storage and provenance; do not declare 4V/R4 complete. |
| M5 ingestion | Verify explicit optional text/audio import, chronology, review and restart-safe progress with synthetic sources; avoid whole-source prompt injection. | Essay import is optional and not an initialization prerequisite. |
| M6 hardening | Complete designated adversarial safety and broader privacy/security/deletion review. | No claim of comprehensive safety or secure physical erasure. |

## Defects and dependencies

- Memory acceptance remains blocked by failed/inconclusive support and epistemic evidence; see [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md). 4V.4 requires independent human review and a remediation decision.
- Broaden adversarial safety evaluation and obtain human/clinical review as required in [SAFETY.md](SAFETY.md); keep provider-outage unclassified cases visible.
- Close supported deletion and worker-ownership gaps described in [MEMORY.md](MEMORY.md); do not claim complete deletion or cross-process ownership.
- Provider context windows/tokenizer, exact billing/retry data and external retention are not fully verified. Windows target environment, physical devices, human/clinical review and provider policy are external dependencies.

## P0 optimization priorities

1. Infrastructure: synchronize revisions, preserve bounded dispatch and cancellation, and record estimated costs and usage through the existing monitoring contracts.
2. Memory: compare versioned synthetic development experiments, freeze selections before held-out evaluation, and review quality and cost together.
3. Safety: optimize against the existing safety acceptance thresholds and independent review requirements.
4. Methodology: evaluate the curated scenarios and preserve the existing human and clinical gates.
5. Deployment and voice: verify the exact integrated revisions and complete physical voice acceptance.
6. Formal beta qualification: collect all required evidence and obtain a separate release decision.

## Memory campaign evidence

Development selected extraction v8.3 after two later candidates regressed. The exact-label recall proxy ranged from 55.70% to 59.49% across v8.3 runs. Final held-out qualification reached 45.71% exact-label recall across 35 expected claims, below the 90% curated recall gate. [Qualification evidence](../evals/experiments/memory-qualification-51361312054.json) records usage and cost. Independent semantic review remains open. Held-out results must not guide candidate tuning. No default prompt promotion or release is authorized.

- [Development comparisons](../evals/experiments/memory-selection-v1.json) identify the frozen selection and its evidence. [Cost history](../evals/experiments/memory-history.jsonl) records usage-derived estimates. Provider invoices remain unverified.
- Run `python evals/memory_optimization.py --experiment memory-v4` for the forecast. Add `--execute` for an explicitly authorized synthetic development comparison.
- The n8n memory subworkflow accepts `liveAuthorized: true` and an allowlisted experiment version. It requires the existing live host opt-in and a persistent `PSYCHE_N8N_MEMORY_STATE` directory. Place `STOP` there to cancel further dispatches.
- Final qualification uses the frozen selection and `PSYCHE_MEMORY_QUALIFICATION_STATE` for replay prevention. Held-out evidence never feeds candidate selection.

## Authorization

This roadmap grants no release or clinical authorization. Synthetic DeepSeek optimization is separately authorized by the current sprint. Personal data, physical voice and clinical acceptance retain their existing consent and review requirements.

Synthetic extraction prompt comparisons may proceed under the current sprint authorization. Essay transmission, real failed cases, semantic consolidation, graph retrieval and profile generation require separate authorization. Independent review of frozen references and R3.1/R4.1 semantic evidence remains pending.

The private native n8n monitoring integration is implemented separately from the production runtime; A5 general-purpose production HTTP execution remains unauthorized. Hosted Windows now has real UI installation, native controlled safety execution, persistent alert and local embedding evidence; see [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md). Remaining target-host monitoring acceptance requires installation on the existing Windows n8n instance, independently and UI-triggered correlated execution, genuine signed-in TextGenHub inference and unattended schedule/lease behavior, provisioned local model verification on that host, and verified monetary admission before any authorized paid acceptance. A smaller provider-enforced billed input ceiling has not been established, so the conservative full-context reservation remains in force. Unavailable provider usage, actual billing and invoice reconciliation must remain explicit; do not lower or bypass conservative bounds to obtain a paid result. See [PROVIDER_ARCHITECTURE.md](PROVIDER_ARCHITECTURE.md) and [TESTING.md](TESTING.md).

## Pre-beta critical path (issue #75)

P0/P1 implementation is merged; the next deliverables are acceptance evidence, not more speculative infrastructure. Existing controlled tests do not close live or human gates. Audit of canonical open M1–M6 work against the existing testing, memory, voice and monitoring controls:

| Parallel workstream | Existing capability / next evidence | Responsible scope |
|---|---|---|
| Exact release CI (B01/B05) | Candidate manifest, pins, hosted paired checks and dashboard coverage exist. Require actual TextGenHub Tests on master push; dynamic CodeQL is security scanning, not regression tests. Collect exact postmerge results after repinning. | Engineering |
| Host/ledger (B04/B06/B07/D01) | Read-only preflight, ledger audit, inventory and synthetic rollback exist. Observe actual owner paths, existing ledgers and exact deployed revisions; no initialization/reset or deployment from CI. | Owner host |
| Semantic/safety (B02/B03/B11/D07/D08) | Frozen synthetic review UI, calibration, failure hypotheses and 200-case benchmark exist. Independent review, approved remediation and frozen held-out plan remain missing. | Independent reviewer / owner |
| Nine native suites (B08/D02/D03) | Contracts, admission, checkpoint, forecast and no-replay controls exist. Collect nine genuine terminal reports, current compatible timings, UI correlation and unattended recovery on authorized host. | Owner host / separate live approval |
| Voice (B09) | Paired UI model selection and local preparation are merged in [backend PR #112](https://github.com/leweex95/psyche/pull/112) and [Pages PR #32](https://github.com/leweex95/psyche-pages/pull/32); Linux/Windows CI passed. Verify preparation on the target Windows device, then run the 30-minute participant/acoustic procedure. The Dec 18 two-minute smoke was NOT_VERIFIED (no timings, HU/mixed audio or interruption). | Owner and participant |
| Budget/provider (B06/B10/D09/D10/D13) | Preserve shared reservations, bounded plans, single-use claims and suspension. Report cumulative expenditure and complete quotes without a fixed cumulative ceiling. Live evidence and owner release review remain required. | Engineering / separately authorized provider acceptance |
| Remaining M1–M6 / proposed P2–P4 | Reuse existing controls; only demonstrated unmet acceptance criteria justify new code. Exact 24-item proposed P2–P4 inventory not available in canonical roadmap; no item-level completion claimed. | Engineering / external evidence as applicable |

Use the existing TESTING.md procedures and release evaluator; its outstanding-by-evidence-owner queue is planning only, not permission to run live/paid workflows or close gates. Keep issue #75 current. Monitoring changes remain paused.
