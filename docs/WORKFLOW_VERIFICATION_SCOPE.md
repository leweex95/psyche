# Workflow verification scope

On-demand runs offer Reduced verification and Full validation. The monitoring
UI defaults to Reduced for each new run and batch. Changing scope resets
approval. Scheduled daily provider and workflow health checks retain their
separate fixed contracts.

Reduced runs cover a sample only. They cannot establish full-suite quality or
portfolio readiness. Safety runs select one fault mode, retrieval uses three
frozen cases, and live safety and model evaluations use one frozen case.
Model evaluations cap observed browser attempts at eight and enforce a
180-second worker timeout. The browser interface cannot guarantee an output
token ceiling or a remote billing limit. Uncertain outcomes retain the existing
lease and require reconciliation. No paid fallback or automatic retry is added.
The provider diagnostic uses one paid DeepSeek probe in Reduced and three in
Full, subject to the existing authorization and monetary reservation controls.

The scope is carried by a one-use dispatch ticket into the native n8n planners.
Reports identify reduced workloads and comparisons keep the scopes separate.
Full retains the original frozen workload and its existing limits.

## Rollout

Deploy the backend and matching monitoring UI together. Existing registered n8n
graphs must be upgraded before scoped launches work. The following command
inspects the local registered graphs without changing them.

```text
python integrations/n8n/upgrade_verification_scope.py
```

The explicit `--apply` option upgrades eligible graphs in place after checking
the inventory, fingerprints and idle state. It saves local backups and verifies
each published graph. This changes the selected n8n instance, so confirm the
instance and obtain authorization for any shared production runtime first.
Do not treat a UI deployment alone as evidence of a successful scoped run.
