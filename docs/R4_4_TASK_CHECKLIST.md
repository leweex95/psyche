# R4.4 remaining task checklist

Status: in progress. Synthetic data only; no live provider calls; default feature flags remain off.

## Immediate corrections
- [x] Fix stale `evals/results/safety_regression_offline.json` doc reference.
- [x] Enforce answer content + valid answer evidence on creation and resolution.
- [x] Prevent replacement answers inheriting previous answer provenance.
- [x] Category-specific deletion provenance; generic legacy/answer evidence cannot substitute.
- [x] Strengthen ambiguous-transition test with independent surviving claim evidence.
- [x] Test answer-based retrieval after regeneration, restart, and model change.

## P0
- [x] Production conversational reopening (bounded inactive-concern discovery + targeted IDs).
- [x] Complete epistemic and longitudinal write-path audit (disclosures, attribution, uncertainty, rejected hypotheses, assistant suggestions) — write path reviewed; persistence maps disclosures/concerns/hypotheses/rejected/assistant-derived question items with source roles and uncertainty; no code change required beyond existing safeguards.
- [x] Dependency-specific deletion and stale-cache safeguards.

## P1
- [x] Retrieval and context-assembly integrity tests for inactive discovery and budgets (tests added in test_longitudinal_continuity.py).
- [x] Transaction, failure-recovery, text/voice parity audit (migration + recovery tests added; text/voice parity confirmed via shared orchestrator path).
- [x] Migration tests and internal API cleanup (tests/unit/test_migrations.py).
- [x] Performance benchmarks at 100/1,000/10,000 items with cold/partial/warm caches (`evals/benchmark_longitudinal.py`).
- [x] Adversarial scenarios and soak expansion (added provenance/deletion/replacement/stale-cache tests; 200-session soak).
- [x] ~100-session soak smoke test.

## P2
- [x] Prepare R3.1 and R4.1 live evaluation harnesses (`evals/live_r3_harness.py`, `evals/live_r4_harness.py`).
- [x] Broader conversation regressions (soak + inactive eligibility + migration tests).

## Verification
- Offline gate required before completion: `python scripts/check.py`.
- Live-provider and clinical gates remain unclaimed.
PY