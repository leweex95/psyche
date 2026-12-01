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
- [ ] Complete epistemic and longitudinal write-path audit (disclosures, attribution, uncertainty, rejected hypotheses, assistant suggestions).
- [x] Dependency-specific deletion and stale-cache safeguards.

## P1
- [ ] Retrieval and context-assembly integrity tests for inactive discovery and budgets.
- [ ] Transaction, failure-recovery, text/voice parity audit.
- [ ] Migration tests and internal API cleanup.
- [x] Performance benchmarks at 100/1,000/10,000 items (`evals/benchmark_longitudinal.py`; results `evals/results/longitudinal_benchmark.json`).
- [ ] 30-50 adversarial scenarios and ~100-session soak expansion.
- [x] ~100-session soak smoke test.

## P2
- [ ] Prepare R3.1 and R4.1 live evaluation harnesses.
- [ ] Broader conversation regressions.

## Verification
- Offline gate required before completion: `python scripts/check.py`.
- Live-provider and clinical gates remain unclaimed.
PY