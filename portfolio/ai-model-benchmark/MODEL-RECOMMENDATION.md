# Model selection for support triage

## Decision

For the bundled synthetic experiment, select **balanced**. It meets the quality and reliability thresholds and has the lowest estimated cost per pass among eligible profiles. This is a demonstration of the selection method.

| Profile | Quality | Reliability | p95 latency | Estimated cost/pass | Decision |
|---|---:|---:|---:|---:|---|
| fast | 77.8% | 100% | 337 ms | $0.0000741 | Excluded, quality regression |
| balanced | 100% | 100% | 717 ms | $0.0001449 | Recommended |
| chatgpt | 100% | 100% | 1,417 ms | $0.0002920 | Eligible, higher cost |
| gemini | 87.5% | 88.9% | 867 ms | Unknown | Excluded, timeout and quality regression |

With **balanced** removed, **chatgpt** becomes the recommendation. Each profile has nine planned probes across three tasks. Quality excludes timeouts, while reliability includes them in the denominator. The default thresholds are 90% quality and 95% reliability.

## Evidence and limits

See [execution evidence](evidence.json) for the three actual n8n executions and the per-task summaries. The answers, timing, tokens and prices are synthetic. The small sample and exact-match rubric support a demonstration of trade-offs. A production decision requires representative tasks, sufficient samples, verified provider identities, safety evaluation and actual usage and pricing evidence.
