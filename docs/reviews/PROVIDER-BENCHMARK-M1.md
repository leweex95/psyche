# Provider Benchmark consolidation — M1 audit

## Executive conclusion

The Monitoring Provider Benchmark and n8n Provider Reliability Benchmark v2 share the same implementation with different interfaces. The managed entry adds launch controls around the canonical export. The portfolio objective remains configurable multi-provider and multi-model benchmarking, including ChatGPT and Gemini through TextGenHub. The current hard-output-limit restriction blocks browser qualification and must be resolved through an acceptable bounded execution strategy. The objective remains unmet until qualification succeeds. This is a source-based design finding. No live provider or owner-host qualification was performed.

## Baseline and evidence

| Repository | Default | Inspected revision |
|---|---|---|
| Psyche | main | [ff3962533ca39427a17d43e28c50011c85352c7c](https://github.com/leweex95/psyche/commit/ff3962533ca39427a17d43e28c50011c85352c7c) |
| Monitoring | master | [6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45](https://github.com/leweex95/psyche-monitoring/commit/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45) |
| TextGenHub | master | [5892ed6524c40cadff16f0da7d1e6fda2607a40d](https://github.com/leweex95/textgenhub/commit/5892ed6524c40cadff16f0da7d1e6fda2607a40d) |

Relevant work at inspection included [Psyche release gate](https://github.com/leweex95/psyche/issues/75), [usage](https://github.com/leweex95/psyche/issues/11), [privacy](https://github.com/leweex95/psyche/issues/8), [Monitoring release gate](https://github.com/leweex95/psyche-monitoring/issues/31) and [TextGenHub debug handling](https://github.com/leweex95/textgenhub/issues/1). No overlapping controlling issue or open PR was found in the inspection. Recheck before publishing governance changes.

The checked-in [workflow inventory][exports] includes provider, safety, retrieval and model evaluation workflows. The [catalog][catalog] also lists the separate provider-daily health check. Catalog presence does not establish installation on any host.

Existing CI includes [Psyche integrated Windows](https://github.com/leweex95/psyche/actions/runs/50676579955), [Psyche checks](https://github.com/leweex95/psyche/actions/runs/50676579949), [Monitoring verification](https://github.com/leweex95/psyche-monitoring/actions/runs/50678667242) and [TextGenHub tests](https://github.com/leweex95/textgenhub/actions/runs/50680311772). The last was in progress at inspection. The [fixture workflow][fixture] describes real n8n execution with synthetic responses. The [integrated workflow][integrated] describes the Windows test configuration. CI and source inspection do not establish live provider qualification. See the [Monitoring CI definition][monitorci] and [TextGenHub tests definition][hubci] for coverage.

Preserve existing privacy, financial and pre-beta restrictions. The [shared admission code][admission] and [restricted-beta policy][restricted] are authoritative. No paid calls, deployment, host access or implementation beyond M1 were performed.

## Redundancy analysis

- **Provider Benchmark** is the Monitoring configuration and history entry.
- **Provider Reliability Benchmark v2** is the underlying n8n workflow used by that entry. Both use the same runner and report contract.
- **provider-daily** is a distinct recurring provider health check. Retain it and its schedule, with navigation labeled “Provider health (daily)” and a separate “Provider Benchmark” entry for configurable experiments. Confirm deployed workflow identity before changing navigation or schedules.

| Boundary | Monitoring Provider Benchmark | n8n Provider Reliability Benchmark v2 |
|---|---|---|
| Entry and configuration | [Catalog][catalog] and [DirectConsole][console] select a provider workflow. [Direct client][direct] sends the plan to the local operator. | [Canonical export][export] provides manual entry and experiment configuration. |
| Launch | [Managed workflow builder][wrapper] maps provider to the same export and adds launch controls. [Direct operator][operator] validates and launches the managed workflow. | The export invokes the [benchmark runner][runner] for preparation, individual probes and finalization. |
| Cases and adapters | [Local plan builder][plan] bounds the selected profile, probes and repetitions. The managed flow uses the shared runner. | The same runner uses [Psyche provider adapters][cloud] for generation, streaming and structured probes. |
| Identity and persistence | [Direct operator][operator] correlates workflow, execution and report identities and projects history. | The runner maintains run manifests, per-probe records and final reports under the existing result contract. |
| Results and consumers | [Report reader][reader], [reliability chart][chart] and DirectConsole display normalized results and history. | The export returns the terminal report; the runner supplies status, grouping, latency, usage and comparison fields. |
| Verification and dependencies | [Report tests][reporttest] and [integrated smoke][smoke]; requires the operator, n8n and Psyche. | [Workflow tests][wftest] and [transport tests][jstest]; requires n8n command execution and Psyche dependencies. |

The decisive source evidence is the provider mapping to the same export in [monitoring_workflows.py][wrapper], its use by make_workflow, and the export's calls to [provider_benchmark.py][runner]. The runner defines prepare, run_probe and finalize. The managed wrapper changes launch policy and configuration, while the probe engine and report contract remain shared. This is verified implementation evidence. Host-installed workflow identity and current live behavior remain unverified. The daily check and model evaluation suites have distinct purposes.

## Architecture

Current state

```mermaid
flowchart LR
  UI[Monitoring] --> Operator[Local operator]
  Operator --> Managed[Managed n8n wrapper]
  Manual[Manual n8n export] --> Core[Shared workflow]
  Managed --> Core
  Core --> Runner[Psyche runner]
  Runner --> Adapters[Existing adapters]
  Runner --> Results[Canonical results]
  Results --> Operator
```

Target state

```mermaid
flowchart LR
  UI[Monitoring configuration and history] --> Operator[Existing operator]
  Operator --> Flow[One managed n8n workflow]
  Flow --> Validate[Validate and expand plan]
  Validate --> Route[Bounded iteration and routing]
  Route --> Select[Provider and model route]
  Select --> Probe[Psyche bounded probe execution]
  Probe --> Adapters[Existing provider adapters]
  Adapters --> Hub[TextGenHub for qualified browser providers]
  Probe --> Route
  Route --> Final[Psyche finalization]
  Final --> Results[Canonical results]
  Results --> Operator
```

Psyche owns the versioned plan, capability checks, execution guarantees, financial controls and canonical reports. Use the existing plan validator as the authority for configuration and capabilities, extending it only where necessary. n8n owns visible validation, bounded iteration, provider and model routing, conditional execution, normalized outcomes and error handling. Monitoring remains the primary operator entry and historical view. TextGenHub owns browser interaction and recovery through its existing interface. The configured provider and model must be validated and the served identity recorded where observable. No new service, persistence layer or dashboard is proposed.

## Component disposition and migration

| Component | Disposition | Consumers and migration |
|---|---|---|
| [Benchmark runner][runner] | EXTEND | Preserve run identities, claims and reports; add missing capability metadata only as needed. |
| [Workflow export][export] | EXTEND | Make bounded routing and outcomes visible; version the export and preserve terminal contract. |
| [Managed builder][wrapper] | EXTEND | Continue wrapping the canonical export; migrate installed workflows after inventory. |
| [Launch controls][operator] | RETAIN | Preserve authorized launch, identity correlation and history. |
| [Admission][admission] and [budget][budget] | RETAIN | Preserve existing limits and accounting. |
| [Provider adapters][cloud] and TextGenHub | RETAIN | Keep existing integration boundaries and unsupported capability behavior. |
| [DirectConsole][console] and [reader][reader] | EXTEND | Expose supported choices and evidence through existing API and historical reader. |
| [Reliability chart][chart] | RETAIN | Preserve historical grouping and unknown values. |
| [Legacy local launch][plan] | MIGRATE | Inventory consumers before moving provider launch to the managed operator. |
| Superseded provider-only launch | RETIRE | Only after migration, historical read and rollback rehearsal. Keep shared local functions. |
| provider-daily and model evaluation workflows | RETAIN | Distinct workloads; preserve contracts and schedules. Clarify health-check naming and navigation separately from the benchmark. |

Inventory installed versions and consumers before changing workflows. Preserve prior exports, identifiers and reports. Revert to the prior approved version if migration fails. Reconcile uncertain executions before any new dispatch.

## TextGenHub interface assessment

The [Python wrapper][hubprovider] and [CLI][hubcli] expose ask operations. Source includes ChatGPT, Gemini, Grok, Perplexity and DeepSeek web providers, plus API DeepSeek and local Ollama. Model selection differs by provider. [ChatGPT model selection][modelselection] and the [Psyche adapter][hubadapter] show a configured model label; arbitrary model selection is not established across providers.

[ChatGPT conversation][chatconversation] and [Gemini conversation][gemconversation] expose conversation lifecycle and recovery operations. The [browser manager][browser] manages browser resources. Timeouts on a caller do not prove termination of a browser operation. Consult [recovery documentation][recovery] before retrying uncertain submissions.

The [runner][runner] marks TextGenHub live probes unsupported where hard output limits cannot be enforced. Buffered output and prompted JSON do not establish native streaming or schema guarantees. No inbound HTTP service was identified in the inspected source. Reuse the existing Python invocation boundary; a new local HTTP service has no demonstrated need. The target includes ChatGPT and Gemini through TextGenHub with configurable models where supported. Investigate enforceable bounds, isolation, cancellation and recovery in C22. Record capability limits and reject unsupported configurations before dispatch. No live execution was verified.

## n8n baseline

The [export][export] has 12 executable nodes, comprising 1 manual trigger, 7 Code, 3 Execute Command and 1 IF. Three sticky notes are excluded. The [managed wrapper][wrapper] adds a webhook, two Code nodes and one Execute Command node, with optional scheduling. The export validates configuration, expands the probe matrix, checks outcomes, finalizes and classifies. Python handles provider selection, transport, durable claims, metrics and comparisons. There is no explicit batch loop or provider routing branch. Command execution operates per probe; missing or uncertain records are handled at finalization.

The default fixture matrix is two profiles by three probes by three repetitions. The [integrated workflow][integrated] and [launcher][launcher] establish the tested dependency path, including n8n, Python, Node and Windows tooling. The [workflow tests][wftest] and [fixture workflow][fixture] support contract and synthetic execution coverage. Redesign acceptance requires visible provider routing, bounded iteration, conditional execution, normalized outcomes and error handling in n8n. Show supported, unsupported, failed and uncertain paths, with exactly one outcome per planned index and no automatic replay. Retain specialized transport, safety and computation in Python. Inspect the exported graph and exercise each branch in real n8n fixtures. A command-only wrapper fails acceptance.

## Refined roadmap

All implementation packages require separate authorization.

| Package | Scope, dependencies and reuse | Acceptance and rollback |
|---|---|---|
| M2.1 / C21 | Psyche plan validation and capability metadata. Confirm consumers and financial policies first. | Offline contract and mocked adapter tests reject unsupported or unbounded profiles and preserve v1 reads. Revert additive contract changes if needed. |
| M2.2 / C22 | Psyche and TextGenHub bounded browser execution strategy after C21. Investigate ChatGPT and Gemini model selection, enforceable limits, isolation, cancellation and recovery using existing interfaces. Select a strategy only with evidence of its guarantees and limitations. | Implement and test the approved bounded strategy with explicit capability checks, admission and budget controls, durable identity and uncertain-state handling. Prove supported limits and model identity for each provider with separately authorized qualification. Caller timeouts alone cannot establish hard output limits. If no acceptable strategy exists, mark C22 blocked and the original portfolio objective unmet. Disable the capability and reconcile outstanding work on rollback. |
| M2.3 / C23 | Psyche canonical export and managed wrapper after C21 and the C22 capability decision. | Real n8n fixtures and graph review verify visible provider routing, bounded iteration, conditional execution, normalized outcomes and error handling. Exercise success, unsupported, transport failure and interrupted claims with one outcome per index and no automatic replay. Restore prior export and disable new schedules. |
| M3.1 / C31 | Monitoring operator and paired Psyche revision after C23. | Browser and integrated Windows checks verify launch, exact correlation, historical v1 reads, configurable provider and model choices, distinct daily navigation and fail-closed stale or uncertain states. Restore prior paired versions. |
| M3.2 / C32 | Host qualification after C31 and explicit owner authorization. Browser qualification depends on C22. | Rehearse inventory, migration and rollback. Separately authorize bounded live evidence for the configured provider and model combinations, including ChatGPT and Gemini through TextGenHub. Record served identity and usage provenance. Stop schedules and reconcile claims on rollback. |
| M4.1 / C41 | Psyche and Monitoring portfolio documentation after C22, C23 and C32. | Reproducible demo with pinned versions, synthetic evidence, comparison and limitations plus qualified multi-provider and multi-model evidence. If browser qualification is infeasible, report the original objective unmet and withhold portfolio readiness. Revert presentation changes. |

Integrate compatible backend contracts first, then the bounded browser capability and workflow, then paired frontend pins and integrated acceptance. Pin any accepted TextGenHub change before dependent integration. Release requires separate authorization.

## Acceptance and evidence

| Criterion | Status | Evidence |
|---|---|---|
| C11 baseline | PASS | Pinned revisions and [workflow inventory][exports]; source inspection. |
| C12 relationship | PASS | [Managed builder][wrapper], [export][export] and [runner][runner]; source inspection. |
| C13 design and migration | PASS | Architecture and disposition matrix above; proposed design reviewed against linked sources. |
| C14 baseline and roadmap | PASS | [Export][export], [workflow tests][wftest] and measurable packages above. |
| C15 controlling issue | BLOCKED | Sanitized draft prepared locally; issue publication requires authorization. |
| C21 contract | NOT TESTED | Future package. |
| C22 bounded browser execution | BLOCKED | Existing hard output limit restriction; strategy and separately authorized qualification required. |
| C23 redesigned n8n | NOT TESTED | Existing fixture CI does not verify visible routing, iteration, conditions, normalized outcomes or error branches. |
| C31 operator | NOT TESTED | Future paired integration. |
| C32 host and live | BLOCKED | Host access, separate live authorization and C22 qualification required. |
| C41 portfolio | NOT TESTED | Requires C22, C23 and C32 evidence; unmet browser scope prevents portfolio readiness. |

## Risks and blockers

Host inventory and historical results are unverified. Legacy consumers must be identified before retirement. Existing CI pins may differ from the inspected Monitoring head. TextGenHub hard output bounds and cancellation guarantees require further qualification. If acceptable browser bounds cannot be established, the original multi-provider and multi-model objective remains unmet. Preserve unknown usage and cost values and reject incompatible comparisons. No provider calls, deployment or merge were authorized.

The controlling issue draft is prepared separately for publication approval. M1 source and design deliverables are reviewable here. The original D8 issue publication remains open, so the full original M1 gate is incomplete. C15 remains blocked until issue creation or an alternative tracking mechanism is explicitly authorized. Next development work, only after separate authorization, is M2.1 / C21.

[exports]: https://github.com/leweex95/psyche/tree/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/workflows
[catalog]: https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/workflowCatalog.ts
[console]: https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/DirectConsole.tsx
[direct]: https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/direct.ts
[wrapper]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/connectors/monitoring_workflows.py
[operator]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/connectors/monitoring_direct.py
[plan]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/connectors/monitoring_local.py
[export]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/workflows/provider_reliability.json
[runner]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/connectors/provider_benchmark.py
[cloud]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/src/psyche/llm/cloud.py
[reader]: https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/report.ts
[chart]: https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/ProviderReliabilityChart.tsx
[reporttest]: https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/tests/report.test.ts
[smoke]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/tests/integration/n8n_direct_smoke.py
[wftest]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/tests/integration/test_n8n_workflow.py
[jstest]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/tests/integration/test_n8n_workflow.js
[fixture]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/.github/workflows/monitoring-fixture.yml
[integrated]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/.github/workflows/monitoring-integrated.yml
[monitorci]: https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/.github/workflows/ci.yml
[hubci]: https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/.github/workflows/tests.yml
[admission]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/src/psyche/llm/shared_admission.py
[restricted]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/src/psyche/restricted_beta.py
[budget]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/connectors/monitoring_budget.py
[hubprovider]: https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/core/provider.py
[hubcli]: https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/cli.py
[modelselection]: https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/webui/chatgpt/lib/model-selection.js
[hubadapter]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/src/psyche/llm/textgenhub.py
[chatconversation]: https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/webui/chatgpt/conversation.py
[gemconversation]: https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/webui/gemini/conversation.py
[browser]: https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/core/browser-manager.cjs
[recovery]: https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/docs/persistent-recovery.md
[launcher]: https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/start.ps1
