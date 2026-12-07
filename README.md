# Psyche

Local-first CLI psychological-support companion. Not clinician, diagnostic tool, or substitute for professional care. Supports encrypted text sessions, UTF-8 text/Markdown imports, user-confirmed audio transcription, reviewable memory candidates, methodology prompts, experimental voice sessions, memory management. Live voice + full end-to-end acceptance not yet verified.

## Launch the private browser workspace (Windows)

Double-click `start-psyche.cmd` in the repository after installing Python 3.12 or 3.13. It reuses or creates `.venv`, installs required local voice dependencies when needed, and opens the private browser workspace. Enter the temporary token from the local terminal. Existing `.env`, provider settings and encrypted storage are preserved; the launcher never fetches new repository code. To retry dependencies, use `start-psyche.cmd --repair`. If already installed, `psyche web` starts the same workspace.

Settings & privacy shows local readiness, allows provider/model selection, offers explicit synthetic provider checks and local speech model preparation. Credentials are configured locally as below. The browser supports text, voice, essay onboarding and bounded relationship inference, memory review, graph browsing and history. Automatic delivered-turn extraction and essay relationship generation require separate consent; neither approves memories automatically. The public GitHub Pages preview is synthetic and cannot access this workspace. Physical voice, live provider, privacy and clinical acceptance remain separate gates.

## Private website connection (paired, restricted POC)

The frontend repository documents GitHub OAuth and Workers Free deployment. The existing `start-private-psyche.cmd` uses DPAPI-protected bridge settings and reconnects automatically. The synthetic connection remains the default. To explicitly enable remote data access, stop the bridge and run `start-private-psyche.cmd --enable-workspace`; confirm the local privacy warning. Copy the displayed separate pairing key into the authenticated private website, not Cloudflare or GitHub. It remains in browser memory only. Save it in your own password manager if needed; `--show-pairing` displays it again without stopping an already running bridge, `--enable-workspace` rotates it, and `--disable-workspace` disables remote access on restart. The previous bridge token is reused. Pairing and provider credentials are stored with Windows DPAPI. The cloud relay sees ciphertext and metadata, not request content, but its deployed JavaScript must be trusted.

The remote UI supports provider selection, operation overrides, fixed synthetic validation, explicit fallback, text conversations, essay import/extraction, memory and relationship review, graph browsing and history. Provider overrides are separate from local YAML/.env; existing environment credentials are reused unless overridden. VIO endpoint/agent remain locally configured; TextGenHub is synthetic-probe-only. Each cloud processing action requires consent to current destinations, and local cloud and safety settings must permit it. Provider validation is cached locally for up to seven days and invalidated by configuration/credential changes. No remote microphone access or arbitrary local HTTP/file operations. Previously accepted jobs may finish after lock/logout; uncertain operations must be inspected before retrying. Independent security, retention and clinical acceptance remain outstanding; use synthetic material for validation.

After one-time setup, `enable-private-psyche-autostart.cmd` registers a limited, current-user Windows logon task using the installed Python environment (no credentials in task arguments). Stop the existing bridge before running the helper; it registers and requests startup immediately. Use `enable-private-psyche-autostart.cmd -Disable` to remove it. The PC must be powered on, connected and signed in; this is not cloud compute. The task does not update code automatically.

## Install (Windows 10/11, Python 3.13; tested with 3.13.9)

```powershell

py -3.13 -m venv .venv

.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip

pip install -e ".[dev]"

# Optional local microphone, VAD, transcription, and speech dependencies:

pip install -e ".[voice]"

Copy-Item .env.example .env

```

Choose provider + general backend model in local config with `psyche config set --provider NAME` + `psyche config set --model MODEL`; stored in ignored `local config override`; shown by `psyche config show`. Set `DEEPSEEK_API_KEY` only when using DeepSeek. VIO: configure `VIO_BASE_URL`, `VIO_API_KEY`, `VIO_AGENT` in `.env`; VIO requires all three + uses `VIO_AGENT` as API model/agent ID. No VIO URL/agent ID invented/supplied by default; VIO does not require DeepSeek or textgenhub credential. `DATA_DIR` optionally changes local data directory (default `%USERPROFILE%\.psyche`). VIO streaming + JSON response-mode compatibility not live-verified. `textgenhub.chatgpt` selectable with `psyche config set --provider textgenhub.chatgpt`; install textgenhub separately (https://github.com/leweex95/textgenhub; Node.js + Puppeteer required) + initialize logged-in ChatGPT browser session. Tune `llm.textgenhub` (`session`, `timeout_seconds`, `typing_speed`, `max_trials`) or `PSYCHE_TEXTGENHUB_*`. Sends full flattened prompt to ChatGPT web UI; no streaming/JSON response mode/token-temperature control; may print Node CLI logs. Before using VIO or textgenhub with personal/psychological data, confirm permitted use + retention; use synthetic data for smoke tests. Psyche sends transcripts + bounded text context to configured provider for responses; does not send microphone audio. Transcription (faster-whisper) + speech synthesis (Piper) run locally. Run `psyche voice setup` to download selected speech-model weights; model files to `%USERPROFILE%\.psyche\models`; captured audio not uploaded. Database encryption key protected using Windows DPAPI for current Windows account. Losing Windows account/profile or moving database to another computer can make it unrecoverable. Do not copy key file or database as plaintext backup; SQLCipher database files remain encrypted. `.[voice]` extra installs microphone capture, local VAD, faster-whisper, Piper for experimental voice session.

Provider/model choices saved with `psyche config set` take precedence over provider environment overrides. `PSYCHE_LLM_MODEL` no longer read; VIO separate agent identifier `VIO_AGENT`.

## Use

```powershell

psyche init

psyche doctor

psyche voice setup

psyche doctor --voice

psyche doctor --provider  # explicit synthetic live-provider capability checks

psyche session start --mode text --method auto

psyche session start --mode voice

psyche sessions list

psyche session resume SESSION_ID

psyche sessions show SESSION_ID

psyche config show

psyche import .\notes\personal_essay.md

psyche import-audio .\notes\voice-note.m4a

psyche memory extract --document-id DOCUMENT_ID

psyche memory extract --session-id SESSION_ID

psyche memory review

psyche memory show

psyche memory search "work"

psyche memory embed  # optional local semantic vectors; install .[embeddings]

psyche export .\psyche-export.json

```

Physical voice acceptance steps + diagnostic-report privacy documented in [`docs/VOICE.md`](docs/VOICE.md). `psyche doctor --provider` is an explicit opt-in synthetic probe for generation, streaming, structured output and served-model identity. It exits unsuccessfully if the provider does not report a served model matching the requested model. Configured timeout/retry/context limits are reported, but the generic probe cannot discover the provider's actual context window or retention policy.

The checked-in defaults are the restricted text profile: safety enabled, Auto methodology (CBT and Schema are available per session), cloud text processing allowed, asynchronous extraction/verification/longitudinal features disabled, and graph expansion off. Only approved memories are eligible for retrieval. Review effective settings with `psyche config show`; do not enable automatic extraction or experimental features for a restricted beta.

For a restricted text session, configure the provider and model, set its credential in the environment (not in command history or tracked files), then run:

```powershell
psyche init
psyche doctor
psyche doctor --provider  # synthetic live probes; served model must match
psyche session start --mode text --method auto
```

Resume after restart with `psyche sessions list` and `psyche session resume SESSION_ID`. Use `--method cbt` or `--method schema` for those methodology prompts. Do not begin personal testing until the live served model is accepted and provider processing/retention terms are confirmed. Keep a private defect note outside `DATA_DIR` with the Psyche commit, Windows/Python versions, command, and sanitized expected/actual behavior; submit only a redacted report through the approved repository issue channel. Never attach transcripts, database/export files, `.env`, credentials or content-bearing logs.

In session: `/help`, `/method` to switch, `/memory`, `/end`. Session interrupted by closing terminal remains stored + resumable. Methodology prompts = guardrails, not evidence of clinical efficacy. Import creates conservative verbatim sentence candidates pending until approved. `psyche memory extract` explicitly sends selected document or session's user messages to configured LLM provider + creates additional source-quoted candidates for review; extracted candidates never auto-approved. `psyche memory forget ID --delete-source` also deletes linked source messages/documents. Provider may retain/process submitted data under own policies. DeepSeek processing/retention conditions are not independently confirmed here; until verified, use synthetic-only data. Telemetry not added.

## Privacy and safety limitations

Voice audio capture, VAD, utterance transcription (faster-whisper), speech synthesis (Piper) run locally. `psyche import-audio` also transcribes locally after confirmation; raw audio not copied into Psyche database or sent to provider. First-time model setup downloads model weights only. Recognized transcript, bounded recent context, current profile, relevant approved memories, prompts sent to configured provider to generate reply; provider retention outside app control. DeepSeek/VIO permitted use + retention must be confirmed before sending personal data. Assistant text synthesized locally. Local Whisper currently transcribes after VAD utterance ends (no partial captions); speech capture/VAD remain active during response generation + playback, allowing new speech to cancel active work. On interruption, only complete sentences confirmed played saved as interrupted/incomplete; echo cancellation absent. Set `privacy.cloud_processing_allowed: false` to block conversations + memory extraction; local audio import remains available. API credentials read from environment variables; excluded from displayed configuration. Safety classification context-aware but not reliable crisis detector; not clinically validated; provider-outage fallback includes conditional emergency guidance but cannot classify the turn; in immediate danger, contact local emergency services or trusted person. Do not rely on tool for diagnosis or emergency treatment. `psyche export` writes unencrypted JSON. `psyche memory forget ID --delete-source` removes linked imported documents/session messages; deleting memory without option leaves source history intact. `psyche delete-local-data --confirm` removes local data files; cannot promise physical erasure or deletion of provider-side copies.

## Tests

```powershell

pip install -e ".[dev]"

python scripts/check.py

```

Automated suite requires neither API credential nor live provider. SQLCipher initialization + DPAPI encryption require Windows; should additionally verify on target machine.

For current implementation/evidence, see [`docs/IMPLEMENTATION_STATUS.md`](docs/IMPLEMENTATION_STATUS.md) and [`docs/ROADMAP.md`](docs/ROADMAP.md). Acceptance procedures: [`docs/TESTING.md`](docs/TESTING.md). Memory requirements + implementation: [`docs/MEMORY.md`](docs/MEMORY.md).
