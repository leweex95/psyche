# Architecture discovery and evidence

Architecture navigation: bounded, local-only [Graphify workflow](GRAPHIFY.md), then relevant source. Source governs implementation facts; graph may lag.

## Claim precedence

- **Implementation facts:** source code is authoritative; a generated graph is
  only a navigation aid and may be stale.
- **Verified behavior:** tests, CI, and evaluation evidence establish only the
  behavior and scope they actually cover. A test's existence is not acceptance.
- **Design intent, invariants, and acceptance criteria:** the canonical design
  documents below define intent; disagreement with implementation is a gap to
  report, not a reason to silently change either claim.

## Implemented dependency boundaries

Conversation components use database facade structural contracts. `ContextAssembler` returns provider messages, budget omissions, retrieved longitudinal evidence. Exploration lifecycle owns turn source references; orchestrator owns serialization and cleanup. Durable extraction uses `ExtractionStore`; storage owns `BEGIN IMMEDIATE`, depth tracking, commit/rollback for source validation, candidate/audit writes and chunk completion. Rationale and cancellation invariant: [`DECISIONS.md`](DECISIONS.md).

Database remains a composed mixin facade; internal mixin coupling remains. Optional embedding-provider cache remains attached to facade without explicit lifecycle owner.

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
- [Test report](TEST_REPORT.md) is historical; use current CI and linked evidence
  for current verification.
- [A1 architectural audit](A1_ARCHITECTURAL_AUDIT_2026-12-02.md) and related
  evaluation records preserve their dated findings and limitations.
