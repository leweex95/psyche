# Architecture discovery and evidence

This page is the navigation point for architecture work, not a maintained
inventory of modules, call paths, or dependencies. For code relationships and
impact analysis, use the bounded, local-only workflow in
[Graphify documentation](GRAPHIFY.md), then read relevant source. Do not treat
generated graph results as implementation authority.

## Claim precedence

- **Implementation facts:** source code is authoritative; a generated graph is
  only a navigation aid and may be stale.
- **Verified behavior:** tests, CI, and evaluation evidence establish only the
  behavior and scope they actually cover. A test's existence is not acceptance.
- **Design intent, invariants, and acceptance criteria:** the canonical design
  documents below define intent; disagreement with implementation is a gap to
  report, not a reason to silently change either claim.

## Implemented dependency boundaries

Conversation components receive structural storage contracts from the database facade. `ContextAssembler` returns provider messages, budget omissions, and retrieved longitudinal evidence. Exploration lifecycle owns turn source references, while the orchestrator owns serialization and cleanup. Durable extraction uses `ExtractionStore`; storage owns its `BEGIN IMMEDIATE` transaction, depth tracking, and commit or rollback around source validation and candidate, audit, and chunk writes. See [`DECISIONS.md`](DECISIONS.md) for the recorded rationale and cancellation invariant.

The contracts narrow consumer dependencies while the database remains a composed mixin facade. Internal storage mixin coupling remains. The optional embedding provider cache also remains attached to the database facade without an explicit lifecycle owner.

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
