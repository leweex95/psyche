# Privacy and data handling

## Required controls

- Keep STT/TTS local. Never send live/imported audio or raw audio frames to cloud speech; do not retain raw audio by default. Cloud speech is not a fallback.
- Encrypt the complete local database, sensitive records and indexes with SQLCipher or equivalent authenticated encryption; keep backups encrypted. Protect a strong random key with Windows DPAPI for the current user; fail closed if encryption/key protection is unavailable. Do not expose keys in config, logs, examples or source control. DPAPI-bound data is not portable across accounts/machines without migration.
- Send only bounded text and relevant context for an explicitly enabled text-LLM request. Imported content is not sent merely because it exists. Semantic extraction is a separate user action; ordinary-turn asynchronous extraction is off by default and independently blocked by `privacy.cloud_processing_allowed: false`.
- No telemetry or third-party error reporting by default. Logs, diagnostics and traces exclude content and credentials. Traces are bounded allowlisted metadata; exported operation/provider/model/usage/latency/IDs can still be sensitive.
- Provide user-controlled export and local deletion. State residual copies accurately; do not promise secure erasure. Essay/document onboarding is optional and user-initiated.

- The separate remote website bridge is outbound HTTPS only, stores its shared token with Windows DPAPI and accepts only a synthetic ping. It cannot access the database, provider credentials, local API or audio hardware. Cloudflare sees authentication and liveness metadata; no personal content is sent by this bridge.
- Serve the private browser workspace only on IPv4 loopback; require an ephemeral terminal token, exact Host and same-origin POST checks. Never enable CORS or expose this runtime through a proxy/tunnel. Public Pages may contain synthetic assets only, without private API access. Browser assets and API responses are no-store; the UI holds tokens and messages in volatile memory, not browser storage. Local malware, browser extensions, OS paging or crash dumps remain outside this boundary.

## Actual data flows and limitations

Live capture, VAD, transcription, audio-file transcription and speech synthesis run locally. Transcript, recent messages, current profile and selected approved memories may be sent as text to the configured LLM. Explicit extraction sends selected text; asynchronous completed-turn extraction requires cloud permission and an explicit opt-in (`extraction.async_enabled` in CLI, per-session browser checkbox). Lock clears the browser, not previously consented local jobs. Provider retention/deletion is outside app control.

SQLCipher database key is DPAPI-protected on Windows. First-run speech weights are local software assets outside the database. `psyche export` creates unencrypted JSON that the user must protect. `psyche delete-local-data --confirm` deletes local database files but not model weights or provider copies and does not guarantee SSD/physical erasure. Transcript-retention controls, provider-side deletion and a complete dependency graph for all derived text are not implemented. See [memory lifecycle/deletion limits](MEMORY.md).

`psyche doctor --provider` sends fixed synthetic probes only when explicitly run. Evaluation live mode needs both `--live-provider` and `PSYCHE_EVAL_LIVE=1`, cloud permission and registered synthetic fixtures. Neither path proves provider retention, SDK log behavior or operating-system temp/crash-dump/backups are free of sensitive data.

`psyche doctor --voice` stores only device labels, aggregate levels, stage timings and pass/fail metadata; it discards speech text/raw audio. `ConversationOrchestrator.inspect_last_request_payload()` omits messages by default and is ephemeral. Opt-in content inspection redacts common credential forms only, not personal data; keep inspected text local, unlogged and untransmitted. Generic provider errors do not prove all runtime output or SDK internals content-free.

`privacy.cloud_processing_allowed: false` blocks cloud-dependent conversation start/resume and extraction; local audio transcription/import remains available. No transcript-retention setting or provider-side deletion exists.

Provider-specific caution: `textgenhub.chatgpt` flattens the full prompt into a logged-in browser session, has unverified retention/stability and may emit Node CLI logs. VIO retention and streaming/JSON behavior are unverified. Do not send sensitive real data until external processing and retention terms are confirmed. Generic provider retention remains outside app control.
