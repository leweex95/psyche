# Architecture discovery and evidence

Architecture navigation: bounded, local-only [Graphify workflow](GRAPHIFY.md), then relevant source. Source governs implementation facts; graph may lag.

## Claim precedence

- **Implementation facts:** source authoritative; generated graph = navigation aid only, may be stale.
- **Verified behavior:** tests, CI, evaluation evidence establish only behavior/scope actually covered. Test existence ≠ acceptance.
- **Design intent, invariants, acceptance criteria:** canonical design documents below define intent; disagreement with implementation = gap to report, not reason to silently change either claim.

## Implemented dependency boundaries

Conversation components use database facade structural contracts. `ContextAssembler` returns provider messages, budget omissions, retrieved longitudinal evidence. Exploration lifecycle owns turn source references; orchestrator owns serialization/cleanup. Durable extraction uses `ExtractionStore`; storage owns `BEGIN IMMEDIATE`, depth tracking, commit/rollback for source validation, candidate/audit writes, chunk completion. Rationale/cancellation invariant: [`DECISIONS.md`](DECISIONS.md).

Database remains composed mixin facade; internal mixin coupling remains. Optional embedding-provider cache remains attached to facade without explicit lifecycle owner.

## Canonical design documents

- [Privacy and provider consent](PRIVACY.md)
- [Safety policy](SAFETY.md)
- [Provider contract, limits, and A5 boundary](PROVIDER_ARCHITECTURE.md)
- [Memory provenance and deletion dependencies](MEMORY_DEPENDENCY_MATRIX.md)
- [Architecture decisions and rationale](DECISIONS.md)
- [Voice design and acceptance](VOICE.md)

## Status and evidence

- [Implementation status](IMPLEMENTATION_STATUS.md) and [roadmap](ROADMAP.md)
- [Capability and acceptance-evidence snapshot](ARCHITECTURE_COMPLETENESS_MATRIX.md)
- [Deterministic end-to-end acceptance plan](DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md)
- [Test report](TEST_REPORT.md) historical; use current CI and linked evidence
  for current verification.
- [A1 architectural audit](A1_ARCHITECTURAL_AUDIT_2026-12-02.md) and related
  evaluation records preserve their dated findings and limitations.
