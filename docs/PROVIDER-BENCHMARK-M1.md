# Provider Benchmark — M1 audit

## Decisions

Provider Benchmark in Monitoring is the configuration and history entry. Provider Reliability Benchmark v2 is its underlying n8n workflow. The managed entry wraps the canonical export, and both use the same runner and report contract. `provider-daily` is a separate recurring health check. Retain its schedule and distinguish **Provider health (daily)** from **Provider Benchmark** in navigation. Confirm installed identities before changing navigation or schedules.

The portfolio objective remains configurable multi-provider and multi-model benchmarking, including ChatGPT and Gemini through TextGenHub. Existing hard-output-limit restrictions block browser qualification. Preserve safety and financial controls. If an acceptable bounded strategy cannot be qualified, the original objective remains unmet.

## Source evidence

The [Monitoring workflow mapping](https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/connectors/monitoring_workflows.py) selects the provider export. The [canonical export](https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/workflows/provider_reliability.json) invokes the [shared runner](https://github.com/leweex95/psyche/blob/ff3962533ca39427a17d43e28c50011c85352c7c/integrations/n8n/connectors/provider_benchmark.py). The [Monitoring catalog](https://github.com/leweex95/psyche-monitoring/blob/6e9abc17d9ff6874e2a4e0829dbc19a0e3cb8f45/src/workflowCatalog.ts) lists the separate daily check. These findings describe the pinned source revisions. Installed host identity remains unverified.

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

The [Python interface](https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/core/provider.py) and [CLI](https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/cli.py) expose provider operations. [ChatGPT](https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/webui/chatgpt/conversation.py) and [Gemini](https://github.com/leweex95/textgenhub/blob/5892ed6524c40cadff16f0da7d1e6fda2607a40d/src/textgenhub/webui/gemini/conversation.py) have separate conversation interfaces. Model selection and identity need provider-specific qualification. Buffered responses and caller timeouts do not establish hard output bounds or termination. Reject unsupported configurations before dispatch. Record unknown usage and identity explicitly.

## Refined roadmap

| Package | Acceptance |
|---|---|
| C21 — Contract | Validate provider and model capabilities, bounded plans and existing safeguards. Preserve historical reads. |
| C22 — Browser strategy | Investigate enforceable bounds, isolation, cancellation and recovery for ChatGPT and Gemini. Implement only a qualified strategy. Require separate authorization for live qualification. If infeasible, mark blocked and the original objective unmet. |
| C23 — Native orchestration | Extend the canonical export. Show provider routing, bounded iteration, conditional execution, normalized outcomes and error handling on the canvas. Exercise success, unsupported, failure and uncertain paths without automatic replay. |
| C31 — Monitoring | Expose qualified configuration and results through the existing managed entry. Preserve history and separate daily navigation. Verify paired versions and rollback. |
| C32 — Host qualification | Inventory installed workflows, rehearse rollback and obtain separate authorization for live provider evidence. Record observed identity and usage provenance. |
| C41 — Portfolio | Provide a pinned, credential-free demonstration with comparable tasks, metrics, regressions and a model-selection decision. Report remaining browser qualification gaps explicitly. |

## M1 acceptance

| Criterion | Status | Evidence |
|---|---|---|
| C11 baseline | PASS | Pinned source references and catalog above. |
| C12 shared implementation | PASS | Mapping, export and runner above. |
| C13 dispositions | PASS | Component decisions and migration conditions above. |
| C14 roadmap and acceptance | PASS | Packages and measurable criteria above. |
| C15 controlling issue | BLOCKED | Issue creation requires owner authorization or explicit approval of an alternative tracking mechanism. |

The source audit is reviewable. C15 remains blocked. No live qualification, deployment or later milestone is authorized by this audit.
