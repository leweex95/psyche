# Provider Benchmark — M1 audit

## Decisions

Provider Benchmark in Monitoring is the configuration and history entry. Provider Reliability Benchmark v2 is its underlying n8n workflow. The managed entry wraps the canonical export, and both use the same runner and report contract. `provider-daily` is a separate recurring health check. Retain its schedule and distinguish **Provider health (daily)** from **Provider Benchmark** in navigation. Confirm installed identities before changing navigation or schedules.

The portfolio objective remains configurable multi-provider and multi-model benchmarking, including ChatGPT and Gemini through TextGenHub. Existing hard-output-limit restrictions block browser qualification. Preserve safety and financial controls. If an acceptable bounded strategy cannot be qualified, the original objective remains unmet.

## Source evidence

The [Monitoring workflow mapping](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/integrations/n8n/connectors/monitoring_workflows.py) selects the provider export. The [canonical export](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/integrations/n8n/workflows/provider_reliability.json) invokes the [shared runner](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/integrations/n8n/connectors/provider_benchmark.py). The [Monitoring catalog](https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/workflowCatalog.ts) lists the separate daily check. These findings describe the pinned source revisions. Installed host identity remains unverified.

## Baseline and integration trace

| Repository | Default branch | Inspected commit |
|---|---|---|
| Psyche | main | [838c616](https://github.com/leweex95/psyche/commit/838c61644c1434f073407f984ad267119c00fe28) |
| Monitoring | master | [6e9abc1](https://github.com/leweex95/psyche-monitoring/commit/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45) |
| TextGenHub | master | [3f0b359](https://github.com/leweex95/textgenhub/commit/3f0b35931094dbf32a47101010e2c458023a3e49) |

The existing [Psyche release gate](https://github.com/leweex95/psyche/issues/75) and [Monitoring release gate](https://github.com/leweex95/psyche-monitoring/issues/31) remain independent. A search for an open controlling Provider Benchmark issue found none. Recheck before publication.

| Boundary | Monitoring entry | n8n workflow |
|---|---|---|
| UI and configuration | [Catalog](https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/workflowCatalog.ts), [DirectConsole](https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/DirectConsole.tsx) and [direct client](https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/direct.ts) select and launch the provider workflow. | Manual trigger and configuration node supply the plan. |
| API and execution | The direct client uses the operator's state, launch, history and execution interfaces. [Operator](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/integrations/n8n/connectors/monitoring_direct.py) correlates workflow and execution identities. | [Managed builder](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/integrations/n8n/connectors/monitoring_workflows.py) wraps the same export. [Plan builder](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/integrations/n8n/connectors/monitoring_local.py) bounds the plan. |
| Cases and adapters | The managed path uses the shared plan and runner. | The runner defines generation, streaming and structured probes, and invokes [existing provider adapters](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/src/psyche/llm/cloud.py). |
| Results and history | [Report reader](https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/report.ts) and [reliability chart](https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/ProviderReliabilityChart.tsx) consume normalized results. | Runner preparation, probe records and finalization preserve run and profile identities and report history. |
| Verification | [Report tests](https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/tests/report.test.ts) cover result consumption. | [Workflow tests](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/tests/integration/test_n8n_workflow.py) and [fixture CI](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/.github/workflows/monitoring-fixture.yml) cover the synthetic path. |

## Architecture

Current source structure

```mermaid
flowchart LR
  UI[Monitoring] --> Operator[Existing operator]
  Operator --> Managed[Managed entry]
  Managed --> Export[Canonical n8n export]
  Manual[Manual entry] --> Export
  Export --> Runner[Shared runner]
  Runner --> Adapters[Existing adapters]
  Runner --> Results[Canonical results]
  Results --> UI
```

Target structure

```mermaid
flowchart LR
  UI[Monitoring configuration and history] --> Operator[Existing operator]
  Operator --> Flow[Canonical n8n workflow]
  Flow --> Route[Bounded routing and iteration]
  Route --> Probe[Qualified probe execution]
  Probe --> Adapters[Existing adapters]
  Probe --> Route
  Route --> Results[Validated results and decisions]
  Results --> UI
```

Psyche owns contracts, capabilities, execution safeguards and results. n8n owns visible orchestration. TextGenHub owns browser interaction and recovery. Monitoring owns configuration and inspection. Reuse existing interfaces and preserve historical readers.

## n8n baseline

The [export](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/integrations/n8n/workflows/provider_reliability.json) contains 12 executable nodes, comprising one manual trigger, seven Code, three Execute Command and one IF node. Three sticky notes are excluded. The export validates and expands the plan, delegates probe execution and finalizes results. It has no explicit per-probe loop or provider routing branch. Existing execution depends on the Psyche runner and n8n command capability.

Acceptance for the redesign requires visible provider routing, bounded iteration, conditional execution, normalized outcomes and error handling. Exercise success, unsupported, failure and uncertain paths with one outcome per planned index and no automatic replay. Retain specialized transport and safeguards in the backend.

## Component disposition

| Component | Decision | Scope |
|---|---|---|
| Benchmark runner and report | Extend | Preserve identities and historical reads. Add supported evaluation contracts. |
| Canonical n8n export | Extend | Show routing, bounded iteration, conditions, outcomes and errors. |
| Monitoring managed entry | Extend | Reuse the canonical export and existing launch controls. |
| Monitoring configuration and history | Extend | Expose qualified choices and interpretable decisions. |
| Provider adapters and safeguards | Retain | Enforce existing admission, budget and safety controls. |
| Legacy provider launch | Migrate | Inventory consumers and rehearse rollback before retirement. |
| Superseded provider-only entry | Retire conditionally | Retire only after migration and historical-read verification. |
| Daily health check and other evaluations | Retain | Keep distinct schedules, purposes and navigation. |

## TextGenHub interface assessment

The [Python interface](https://github.com/leweex95/textgenhub/blob/3f0b35931094dbf32a47101010e2c458023a3e49/src/textgenhub/core/provider.py) and [CLI](https://github.com/leweex95/textgenhub/blob/3f0b35931094dbf32a47101010e2c458023a3e49/src/textgenhub/cli.py) expose provider operations. [ChatGPT](https://github.com/leweex95/textgenhub/blob/3f0b35931094dbf32a47101010e2c458023a3e49/src/textgenhub/webui/chatgpt/conversation.py) and [Gemini](https://github.com/leweex95/textgenhub/blob/3f0b35931094dbf32a47101010e2c458023a3e49/src/textgenhub/webui/gemini/conversation.py) have separate conversation interfaces. Model selection and identity need provider-specific qualification. Buffered responses and caller timeouts do not establish hard output bounds or termination. Reject unsupported configurations before dispatch. Record unknown usage and identity explicitly.

The [Python interface](https://github.com/leweex95/textgenhub/blob/3f0b35931094dbf32a47101010e2c458023a3e49/src/textgenhub/core/provider.py) and [CLI](https://github.com/leweex95/textgenhub/blob/3f0b35931094dbf32a47101010e2c458023a3e49/src/textgenhub/cli.py) expose synchronous invocation. ChatGPT supports an exact model-picker label. The Gemini CLI exposes session selection and a timeout. The source also exposes other browser and local providers. Model selection differs by provider. No inbound HTTP service is required by the inspected integration.

Conversation reuse and recovery are provider-specific. The existing [Psyche adapter](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/src/psyche/llm/textgenhub.py) and [runner](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/integrations/n8n/connectors/provider_benchmark.py) remain the integration boundary. A caller timeout cannot prove browser termination. Qualification must establish isolation, bounded execution, identity and recovery. No live behavior was verified.

## Refined roadmap

All later packages require separate authorization. Reuse the existing runner, managed entry and adapters. No new service is justified by the inspected interfaces.

| Package | Dependencies and scope | Verification and rollback |
|---|---|---|
| C21 — Contract | Psyche extends plan validation and capability metadata. | Test bounded plans, unsupported choices and historical reads with offline contracts and mocked adapters. Revert additive contract changes if needed. |
| C22 — Browser strategy | Psyche and TextGenHub investigate enforceable bounds, isolation, cancellation and recovery after C21. | Implement only a qualified strategy. Verify identity and supported bounds under separately authorized qualification. Disable the capability and reconcile uncertain work on rollback. If infeasible, mark blocked and the original objective unmet. |
| C23 — Native orchestration | Psyche extends the canonical export and managed wrapper after C21 and the C22 capability decision. | Real n8n fixtures and canvas review show routing, bounded iteration, conditions, normalized outcomes and error handling. Exercise success, unsupported, failure and uncertain paths without replay. Restore the prior export on rollback. |
| C31 — Monitoring | Monitoring extends the existing operator entry after C23. | Verify paired revisions, configuration, historical reads, identity correlation and separate daily navigation. Restore the prior paired versions on rollback. |
| C32 — Host qualification | Psyche and Monitoring require C31, host inventory and explicit authorization. Browser qualification depends on C22. | Rehearse migration and rollback before any separately authorized live evidence. Record observed identity and usage provenance. Stop schedules and reconcile uncertain executions on rollback. |
| C41 — Portfolio | Psyche and Monitoring assemble the demonstration after C23 and C31. | Pin versions and reproduce identical tasks, metrics, regressions and a selection decision without credentials. Report browser qualification gaps and withhold full readiness if C22 or C32 remains blocked. Revert presentation changes on rollback. |

Integrate compatible contracts first, followed by the qualified browser strategy, the canonical workflow and paired Monitoring changes. Pin revisions before host acceptance. Release requires separate authorization.

## Design decisions for qualification

The [current paid admission contract](https://github.com/leweex95/psyche/blob/838c61644c1434f073407f984ad267119c00fe28/src/psyche/llm/shared_admission.py) admits a specific DeepSeek Flash configuration. Multi-model execution needs separately qualified provider and model tariffs, bounded input and output accounting, cumulative reservation across the full plan, and a single claim per probe. Preserve existing limits and reject unqualified profiles before dispatch. Include all decision-relevant plan fields in the reservation identity. Require tests for exhausted budgets, stale tariffs and repeated claims.

Use a versioned task set with stable task IDs and expected results. Compare profiles on identical tasks and repetitions. Record requested and observed model identity separately. Report quality, returned and planned counts, latency distributions and cost provenance. Compare against a compatible baseline only when coverage is sufficient. Unknown usage or price prevents a cost-based recommendation. Explain exclusions and the resulting selection.

The proposed n8n path validates the plan, expands bounded work, routes by provider capability, conditionally dispatches each probe and normalizes its outcome. An explicit error branch records failure or uncertainty. Aggregate only after every planned index has a terminal or uncertain outcome. Preserve the existing runner for authorized transport and durable claims. Verify routing and failure paths in real n8n fixtures and inspect the canvas.

For browser qualification, investigate provider-supported limits and independent execution isolation first. A local timeout or process termination cannot prove a remote generation stopped or bound its charge. Require evidence for each provider's model selection, output bound, cancellation and recovery. Reconcile uncertain submissions before retrying. If the interface cannot satisfy the existing guarantees, retain the rejection and record the portfolio objective as unmet.

## Risks and open decisions

Installed workflow identity and legacy consumers remain unverified. Inventory them before retirement. Browser cancellation and output bounds require separate evidence. Preserve unknown usage and cost values, and reject incompatible comparisons. No live execution or host qualification was performed in M1.

## M1 acceptance

| Criterion | Status | Evidence |
|---|---|---|
| C11 baseline | PASS | Pinned source references and catalog above. |
| C12 shared implementation | PASS | Mapping, export and runner above. |
| C13 dispositions | PASS | Component decisions and migration conditions above. |
| C14 roadmap and acceptance | PASS | Packages and measurable criteria above. |
| C15 controlling issue | BLOCKED | Issue creation requires owner authorization or explicit approval of an alternative tracking mechanism. |

The source audit is reviewable. C15 remains blocked. No live qualification, deployment or later milestone is authorized by this audit.
