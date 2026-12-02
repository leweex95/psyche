# Persistent architecture development checklist

This is the A1 follow-up register as of 2026-12-02. It tracks gaps, not permission
to implement them. Each implementation, provider run, and hardware acceptance
requires its own explicit authorization. Capability status lives in
[`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md); detailed traces are in
[`ARCHITECTURE_COMPLETENESS_MATRIX.md`](ARCHITECTURE_COMPLETENESS_MATRIX.md).

## Acceptance blockers

- [ ] **A1-01 / G1 — Active-context status contract:** authorize a focused fix;
  settle supported lifecycle vocabulary, add forward migration for CHECK values,
  align list/write/CLI behavior, and test every supported status on synthetic
  encrypted storage. Current code accepts values rejected by schema.
- [ ] **A1-02 / G0 — Semantic extraction quality gate:** retain R3.3/4V.R
  certainty, branch, negation, claim-support, category, epistemic and high-defect
  findings as frozen evaluation requirements. Do not optimize until multi-provider
  evaluation infrastructure, independent labels, and new authorization exist.
- [ ] **A1-03 / G2 — Deterministic integrated coverage:** execute/extend
  `DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md`, with explicit skipped/environment status;
  close source deletion/restart and optional audio-ingestion integration gaps.
- [ ] **A1-04 / G3 — Physical voice acceptance:** target Windows microphone/headphone
  run for full turns, local STT/TTS, echo/false triggers, interruption/heard prefix,
  stage latency, device recovery, and stable 30-minute operation. Hardware gate only.
- [ ] **A1-05 / G8 — Foundation acceptance:** keyboard-driven start/resume/end;
  Python 3.12; provider-specific capability/window disclosure; broader runtime,
  SDK, OS-temp, logs, backup and security review.
- [ ] **A1-06 / G2 — Methodology and human review:** complete remaining human labels,
  rerun the authorized synthetic live suite after relevant prompt changes, and
  obtain independent clinical review before public claims/deployment.

## Cross-cutting follow-up

- [ ] **A1-07 / G4 — Deletion dependencies:** plan dependency-specific handling for
  assistant replies without links, unlinked exploration/history, transcript edit or
  redaction/rebuild, exports/backups, and disclose provider-side limits.
- [ ] **A1-08 / G5 — Context/provider limits:** determine per-provider input/output
  capability/window handling and maintain explicit estimate labels; consider a
  redacted payload inspection mode only after privacy/security review.
- [ ] **A1-09 / G6 — Provider evaluation:** design a provider/version/config
  comparison harness with frozen cases, independent labels, no secret/payload
  leakage, failure taxonomy and quality thresholds before any provider or prompt
  optimization.
- [ ] **A1-10 / G7 — Ingestion acceptance:** cover UTF-8 errors, empty/large and
  duplicate inputs, explicit source chronology, audio confirmation/refusal,
  timestamp provenance, restart, and relevant prompt-injection fixtures using
  synthetic material only.
- [ ] **A1-11 / G4 — Retention/privacy:** decide transcript retention/redaction
  requirements and map each retained derivative; distinguish app deletion from
  physical erasure and provider retention.

## Closed evidence (do not overclaim)

- [x] R3.3 commit `31e29f3` pushed; observed GitHub `verify` checks succeeded.
- [x] Code-path and test-boundary audit written; no production changes or live
  calls made as part of A1.
- [x] Existing broad synthetic text E2E path identified and bounded; this does not
  close full product acceptance.
