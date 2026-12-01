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
- [~] Complete epistemic and longitudinal write-path audit (disclosures, attribution, uncertainty, rejected hypotheses, assistant suggestions) — write path reviewed; semantic entailment and live interpretation remain unverified.
- [x] Dependency-specific deletion and stale-cache safeguards.

## P1
- [x] Retrieval and context-assembly integrity tests for inactive discovery and budgets (tests added in test_longitudinal_continuity.py).
- [~] Transaction, failure-recovery, text/voice parity audit (migration + recovery tests added; text/voice parity not fully verified).
- [~] Migration tests and internal API cleanup (tests/unit/test_migrations.py; coverage partial).
- [x] Performance benchmarks at 100/1,000/10,000 items with cold/partial/warm caches (`evals/benchmark_longitudinal.py`).
- [x] Adversarial scenarios and soak expansion (added provenance/deletion/replacement/stale-cache tests; 200-session soak).
- [x] ~100-session soak smoke test.

## P2
- [x] Prepare executable R3.1/R4.1 evaluation harnesses — extraction/verifier modes use production `DurableExtractor`; longitudinal on/off uses production `process_turn`; frozen scripted validation passed. Live quality and acceptance remain unclaimed.
- [x] Broader conversation regressions (soak + inactive eligibility + migration tests).

## Additional corrections (R4.4 final acceptance)
- [x] Intent-sensitive inactive-concern discovery (semantic similarity alone does not authorize reopening).
- [x] Proactive/bounded longitudinal embedding population and cache-coverage measurement.
- [ ] Live evaluation harness acceptance remains unclaimed (human review required).

## Verification
- Offline gate required before completion: `python scripts/check.py`.
- Live-provider and clinical gates remain unclaimed.
PY
