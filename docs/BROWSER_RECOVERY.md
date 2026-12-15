# Guarded browser recovery

Native workers and finalizers now use an OS-owned cross-process guard, separate
from the durable execution lease. The guard releases on process exit; the
durable lease does not. No stale claim is cleared automatically. After an
interrupted run, update both launchers to this code, verify that old workers
have stopped, and independently inspect the dedicated browser to confirm it
is idle (no outstanding response or browser work). Do not navigate or delete
an unknown conversation merely to make the browser appear idle.

Only after verifying quiescence, use the local recovery command:

`python -m integrations.n8n.connectors.monitoring_browser_recovery --run-id <exact-retained-run-id> --confirm-quiescent-and-abandon`

The command reads exact terminal execution metadata from loopback n8n, refuses
an active guard or existing/unavailable TextGenHub session lock, records a
durable tombstone, and removes only the matching claim. It never submits a
prompt, infers a successful response, modifies history or retries the old
execution. The old run remains inconclusive and cannot reuse its identity.
The n8n API key is requested locally or read from PSYCHE_N8N_API_KEY.
The human attestation is not a remote receipt. If quiescence cannot be verified,
leave the claim retained. Automated remote outcome reconciliation and target
Windows verification remain open; the command is not authority to clear the
original interrupted lease without that evidence.
