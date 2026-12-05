# Agent map

Follow [agent rules](../AGENTS.md). This page routes to tools and canonical design/evidence docs; it is not a second source-file or module inventory.

```text
python -m scripts.agent_context <topic>
python -m scripts.agent_review --path PATH
python scripts/symbols.py --find SYMBOL --callers
python scripts/check.py --changed --base main --plan --json
```

For a known symbol, read its source range with `scripts/symbols.py PATH SYMBOL --show` or use direct source search. Use `scripts/agent_context` to identify task context. For architecture, dependency, and impact questions, follow the bounded-query guidance in [Graphify workflow](GRAPHIFY.md); source code remains authoritative.

`scripts/check.py --iterate` repeats focused pytest feedback. The canonical gate runs static checks and tests; incomplete test routing selects the full offline suite.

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
