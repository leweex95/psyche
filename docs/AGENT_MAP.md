# Agent map

Follow [agent rules](../AGENTS.md). Use this map for tools and canonical design/evidence sources.

```text
python -m scripts.agent_context <topic>
python -m scripts.agent_review --path PATH
python scripts/symbols.py --find SYMBOL --callers
python scripts/check.py --changed --base main --plan --json
```

Known symbol: `scripts/symbols.py PATH SYMBOL --show` or direct search. Task context: `python -m scripts.agent_context <topic>`. Architecture, dependencies, impact: bounded [Graphify workflow](GRAPHIFY.md); source authoritative.

`scripts/check.py --iterate`: focused pytest feedback. Canonical gate: static checks and tests; incomplete routing selects full offline suite.

## Design and invariants

- [Architecture discovery and claim precedence](ARCHITECTURE.md)
- [Privacy and provider boundary](PRIVACY.md)
- [Safety policy](SAFETY.md)
- [Provider contract and limits](PROVIDER_ARCHITECTURE.md)
- [Memory provenance and deletion limits](MEMORY_DEPENDENCY_MATRIX.md)
- [Recorded design decisions](DECISIONS.md)

For storage capability boundaries, use `python scripts/symbols.py --find ExtractionStore --area product` and follow changed-path routing in `scripts/check.py`.

## Acceptance and evidence

- [Requirement status](IMPLEMENTATION_STATUS.md); [future actions and blockers](ROADMAP.md)
- [Acceptance criteria and evidence](DEVELOPMENT_CHECKLIST.md); [historical chronology](PROGRESS.md)
- [Capability/evidence snapshot](ARCHITECTURE_COMPLETENESS_MATRIX.md)
- [Deterministic acceptance plan](DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md)
- [Evaluation harness inventory](EVALUATION_FRAMEWORK.md#inventory-and-traceability)
- [Historical test report](TEST_REPORT.md) and [A1 audit](A1_ARCHITECTURAL_AUDIT_2026-12-02.md)
- [Voice acceptance](VOICE.md); [memory deletion matrix](MEMORY_DEPENDENCY_MATRIX.md)
