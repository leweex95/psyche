# Agent workflow and retrieval

## Start narrowly

Read `AGENTS.md`, then this index. Check `git status --short` before work; inspect only task-owned symbols, hunks and tests. Locate source with `python -m scripts.agent_context <topic>` or `python scripts/symbols.py --find SYMBOL --callers`; use `python scripts/symbols.py PATH SYMBOL --show` for bounded ranges. Source is implementation authority. Domain docs are linked from [architecture](ARCHITECTURE.md); acceptance and evidence owners are [TESTING.md](TESTING.md), [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) and [ROADMAP.md](ROADMAP.md).

For tasks outside the named packets, use `python -m scripts.agent_context --path src/psyche/cli.py` (repeat for up to four exact Python files). It emits current symbol ranges and existing test routes, not source bodies, within an 8 KiB bound. Expand only the specific symbol window needed for the next edit. Do not rerun orientation or retrieve unchanged source after a successful patch unless a named blocker requires it.

Preview changed-test routing with `python scripts/check.py --changed --plan`; run focused pytest through `python scripts/check.py TEST...` or use pytest-only `--iterate --compact` for repeat feedback. Compact iteration runs the same selected tests and preserves their exit code, but shows only the final 4 KiB of output; rerun a specific failing node without `--compact` when details are omitted. Delivery uses the applicable canonical gate and local whitespace checks. Keep offline, Windows/DPAPI, live provider, hardware, human and clinical results separate. Do not run external or physical evaluations without explicit authorization.

Maintained n8n workflows and their Python execution boundary live in `integrations/n8n/`, not development scripts. Use `python -m scripts.agent_context --path integrations/n8n/connectors/provider_benchmark.py` for connector work; use the focused n8n integration test for workflow JSON changes. Installation and execution boundaries belong to [PROVIDER_ARCHITECTURE.md](PROVIDER_ARCHITECTURE.md).

## Graphify

Graphify (`graphify-out/`) is optional local AST navigation, not a source of truth. If its graph exists, query a narrow concept before broad source search; use `path`/`explain` for relationships. Use `graphify-out/wiki/index.md` for broad navigation if present. Avoid the full report unless scoped queries fail. Graph can be stale; verify claims against source. After source changes, refresh locally with `scripts/graphify.ps1 -RefreshOnly` on Windows or `graphify update <repository-root> --force` where the CLI is configured. `docs/archive/` is historical evidence and excluded from routine graph retrieval; use only when a current claim requires it. Never ingest personal essays, transcripts, databases, secrets or user data.

## Context and cost measurement

`scripts.agent_context <task>` maps a task to relevant source/test symbols and one canonical H2 section capped at 4,096 bytes; preview excerpts are limited to 24 lines per definition. `python -m scripts.agent_context --benchmark` measures local retrieval bytes for these packets against the same complete source files. Record checkout SHA/dirty state and every added read, retry, edit and test; the packet probe is not a full-task measurement.

Development-cost claims require sanitized paired trials on the same task, acceptance gate, runner/model settings and cache state. Include failed/retried attempts, elapsed time, acceptance, tool calls and actual provider-reported input/cached/output/reasoning usage or actual charge where available. `scripts.agent_costs` aggregates sanitized trials (use `custom-1`, etc. for arbitrary matched tasks), reporting paired input-plus-output token reduction separately from actual billable cost; do not add cached/reasoning subsets a second time; never export prompts, tool payloads, personal data or source text. Retrieval bytes/context occupancy are not billable tokens; estimated tokens/cost are not actual billing. Report unavailable measures as unavailable. Historical target was at least 50% lower median billable development cost without reducing acceptance; do not claim it without such trials.

## Documentation lifecycle

The 11 active documents are `ARCHITECTURE.md`, `MEMORY.md`, `PROVIDER_ARCHITECTURE.md`, `VOICE.md`, `PRIVACY.md`, `SAFETY.md`, `TESTING.md`, `EVALUATION_FRAMEWORK.md`, `IMPLEMENTATION_STATUS.md`, `ROADMAP.md` and `AGENT_WORKFLOW.md`.

Keep exactly one active owner per durable claim and use the domain files under `docs/`. Update an owner only when a requirement, implementation fact, acceptance result or authorization changes. Do not add milestone-specific plans, checklists, historical narratives, repeated test logs, status matrices or duplicate verification documents. Put run-specific outputs in ignored `evals/results/`; keep only concise current outcome, limitations and evidence pointers in status. Preserve historical evidence through existing artifacts or immutable Git commit references; add an archive only when needed to support a current claim, and keep it excluded from routine retrieval. Before removing material, migrate unique requirements, thresholds, defects, evidence qualifications and restrictions; repair links and docs tests. Root/tool entry points point to this workflow and domain owners, not a second inventory.
