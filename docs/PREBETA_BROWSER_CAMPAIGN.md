# Owner synthetic browser acceptance campaign

The campaign serializes the 18-case live-safety workflow and nine frozen
model-evaluation workflows (275 cases). It deliberately excludes the paid
provider benchmark and historical memory-review workflow. Independent human
semantic review, deployment identity, financial admission and physical voice
acceptance remain separate release gates.

## Run on the owner Windows host

Prerequisites: clean merged Psyche checkout, production Python 3.13 environment,
supported patched TextGenHub and Node dependencies, existing session inventory,
no retained browser claim/circuit, all 14 registered managed workflows
published with verified fingerprints and all managed schedules disabled.
Use only an owner-authorized synthetic browser campaign; do not launch other
evaluations manually while it runs. The local browser session must already
be authenticated. No raw session or conversation data is exported.

The existing encrypted acceptance credential is read from
%LOCALAPPDATA%\PsycheAcceptance\n8n-api-key.dpapi under the same Windows account.
There is no need to regenerate it. A trusted self-hosted CI process can instead
inject PSYCHE_N8N_API_KEY as a secret environment variable. The runner removes
that environment value before creating subprocesses and never prints it.
Do not place the key in command history, repository files or reports.

1. Stop the existing local n8n instance using Ctrl+C in its own terminal.
   Do not interrupt an active execution. Start it with browser-only opt-in:

       cd "$HOME\Desktop\psyche"
       .\integrations\n8n\start.ps1 -AllowTextGenHub

   Keep that terminal running. Verify that the printed live-provider opt-in
   is 0. Do not pass -AllowLive or -AllowTextGenHubUnattended. The existing
   read-only monitoring dashboard can stay open.

2. In a separate PowerShell terminal run:

       cd "$HOME\Desktop\psyche"
       & ".\.venv\Scripts\python.exe" -m integrations.n8n.connectors.monitoring_campaign --authorize-browser

   The explicit flag authorizes the frozen synthetic browser workloads, not
   paid provider API usage. It does not assert a free subscription or establish
   actual cost. No workflow needs to be clicked manually.

3. The content-minimized consolidated report is under
   evals/results/n8n-direct-monitor/campaign-5678/report.json.
   Share only that report if needed, not state.json (local one-use ticket IDs),
   the n8n database, credential file or raw execution data.

## Interruption and recovery

The checkpoint is bound to the exact clean Psyche commit and loopback port.
It is saved before issuing each one-use ticket. Each new launch uses the existing
managed monitor authorization path. The exact consumed ticket establishes the
execution identity; success is not inferred from the most recent execution.
Before proceeding, the saved native report must validate against the execution,
source, expected cases, safety/critical checks and completed browser admission.
A workflow's n8n success status alone is not sufficient.

Ctrl+C stops the controller but may leave the already dispatched workflow
running in n8n. Running the same command later reads the existing ticket and
observes the original execution, not a replacement. A blocked campaign remains
blocked across restarts. Lost responses, unavailable claims, failed/incomplete
reports, circuit trips and inconsistent evidence must be investigated without
deleting state, locks or archives, or replaying uncertain requests. There is
intentionally no force/reset option. A transport outage while observing may
require local review before a campaign can continue.

A completed campaign establishes measured synthetic evaluation execution,
not clinical effectiveness, independent semantic acceptance, overall release
approval or paid dispatch authorization. The current model may be unidentified
and browser usage cost is not established by this campaign.

## Tests

Run python -m pytest tests/unit/test_monitoring_campaign.py.
The unit tests use mocked monitoring and never dispatch a real request. A
Windows-only DPAPI test exercises a synthetic local key round trip.
