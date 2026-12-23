# Workflow FinOps

The local FinOps view groups retained, validated provider evidence by workflow and model. It shows input, cache hit, cache miss, output and reasoning tokens with observation coverage. Cache counts are subsets of input and reasoning is a subset of output. Category prices and costs are estimates from the run's versioned tariff snapshot. Flat input pricing is shown separately. Actual billed amounts remain unavailable without provider billing evidence.

Provider reliability reports use the existing local `evals/results/n8n-pricing.json` catalog. The catalog contains the effective timestamp and explicit provider/model rates. Cache-tiered estimates require both reported cache counts. Legacy reports may have token counts without category prices. Unobserved usage is displayed as unavailable.

The existing Synthetic Memory Experiments workflow is recognized read-only by its checked-in fingerprint. The monitor needs the same `PSYCHE_N8N_MEMORY_STATE` setting and read access to its local development reports. Only matching execution metadata and validated accounting projections enter the monitor. Existing authorization, cancellation and runner controls remain in effect. Other workflows without provider accounting remain unavailable. No public data export is added. The monitoring PR must be deployed alongside the backend to display the new fields.
