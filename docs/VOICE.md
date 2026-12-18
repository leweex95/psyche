# Voice contract and acceptance

## Current boundary

Microphone capture, WebRTC VAD, faster-whisper transcription and Piper synthesis/playback are local. Raw PCM is not stored or uploaded. Transcripts are stored in the encrypted session database; bounded transcript/context text goes to the configured text LLM. Whisper processes completed utterances in batches (no partial captions); LLM text streams. Speech capture remains active during generation/playback; new speech cancels generation/synthesis/playback and queues a new utterance. Overflow is a capture failure, not a completed turn. Echo cancellation is absent; use headphones. The paired workspace offers separate English and Hungarian Piper selections; its sentence-level language choice is heuristic and requires language-specific acceptance.

Install `pip install -e ".[voice]"`; `psyche voice setup` downloads configured model/voice assets to `%USERPROFILE%\.psyche\models`. Assets are outside the encrypted database and are not removed by `psyche delete-local-data`. `psyche audio check` lists devices and aggregate levels without retaining audio. The live path is experimentally available; simulated coverage and diagnostics do not establish physical acceptance.

**Full live bidirectional voice on target hardware is mandatory for POC acceptance.** It blocks the voice gate only, not unrelated software work. Cloud STT/TTS is not an acceptable fallback.

## Paired browser voice (experimental)

The authenticated browser may explicitly start a no-provider diagnostic or a validated conversation. A dedicated outbound TLS WebSocket joins the existing Worker after a pairing-authenticated prepare request. The browser and Windows encrypt audio and voice events with direction- and sequence-bound AES-GCM; no raw audio files or relay storage. Browser microphone audio is mono PCM16 at 16 kHz; local Whisper and Piper use cached models only. The existing safety and provider gates apply to conversation mode; the diagnostic has no database or provider calls. Playback acknowledgments conservatively mark complete chunks before persistence; they are browser delivery evidence, not proof of acoustic audibility. Sessions are bounded, never auto-reconnected, and stop on connection loss. Current physical and mobile acceptance remains open. Browser Whisper still transcribes completed utterances rather than partial captions. The paired bridge preloads cached local speech models at startup without accessing the microphone, database or providers. The models are reused across sessions until the speech-model configuration changes; each session receives fresh VAD state. A bounded microphone queue absorbs short scheduling bursts, and the browser receives fixed non-content failure codes.

Before a paired UI voice run, select Whisper, English and Hungarian Piper voices, and the multilingual FastEmbed model in Voice setup, then explicitly prepare them. Downloads and verification run on the Windows host, use its local model cache, and make no provider calls. Voice start remains disabled until preparation succeeds; repeat preparation after changing a selection. Defaults are Whisper base for local latency, Lessac medium (English), Anna medium (Hungarian), and multilingual MiniLM for English/Hungarian text. The Hungarian voice catalog currently has one supported choice. Sentence language routing uses a lightweight heuristic; mixed-language and accent-free Hungarian require acceptance.

## Physical acceptance (open)

The December 18, 2026 two-minute smoke recorded English recognition/playback as observed, Hungarian and mixed-language as not observed, both generation and playback interruption as not observed, and no timing measurements. The result is NOT_VERIFIED; it does not close any hardware gate. The FastEmbed cache-miss messages came from the temporary acceptance cache, so semantic-memory setup was not exercised.

Use a participant, headphones, cached English/Hungarian Piper voices, selected Windows devices, and the synthetic phrases below. `scripts/voice_hardware_acceptance.py` is the single local/no-cloud runner. It checks four-repository pins, runs the 30-minute machine phase, and collects acoustic timings plus manual restart/device observations. It uses local Whisper/Piper, a fixed in-process provider, and a temporary SQLCipher store; it refuses downloads and never opens Psyche's normal database/config. Run from the clean Psyche checkout with three sibling checkouts, or pass `--backend`, `--pages`, `--monitoring`, and `--textgenhub`. Set `HF_HUB_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1`, `TRANSFORMERS_OFFLINE=1`, then run:

```powershell
python scripts/voice_hardware_acceptance.py --minutes 30 --model-root "$env:USERPROFILE\.psyche\models" --stt-model base --english-voice en_US-lessac-medium --hungarian-voice <CACHED_VOICE> --input-device <INPUT_INDEX> --output-device <HEADPHONE_OUTPUT_INDEX>
```

Pass requires all of the following, observed by participant and recorded with stage timings:

- At least 30 minutes, no missing completed turns or unhandled overflow; correct EN/HU/mixed transcripts and intelligible local playback.
- One interruption during generation and one during playback; next-turn capture resumes; persisted assistant text is only the prefix actually heard. No echo-driven false triggers in normal headphone use.
- Speech-end detection <700 ms from actual acoustic end; interruption-to-playback-stop <250 ms; median acoustic user-turn-end to **first audible** assistant audio <2.5 s.
- Successful encrypted-store reopen, no device leak after cancellation/shutdown, zero raw audio files and zero provider network calls.

Do not equate VAD's 550 ms silence closure with acoustic speech end, or “audio handed to player” with first audible output. Record acoustic latency separately; the harness's planned store reopen is within one process, not process-level resume. Separately unplug the microphone after a completed turn and verify clear failure/retry; test Ctrl+C shutdown, device release and fresh-process startup. The harness cleans temporary keys/data at exit but cannot ensure physical erasure. Production CLI constructs the configured provider and is not the no-cloud harness.

The harness reports schema-versioned machine evidence, including actual elapsed time and timer completion per phase, completed turns in both phases, interruption-prefix checks and absence of pipeline errors or isolated raw audio files. After the run it asks for physical acoustic timing samples and the required manual observations. It writes one content-minimized JSON report to `evals/results/voice-acceptance-<UTC>.json`; send only that file. Keep terminal transcripts private. A measured pass remains subject to owner review; this report cannot authenticate the participant or establish clinical acceptance. Short runs are engineering smoke tests, not acceptance; missing or failed prerequisites return `NOT_VERIFIED` in the report.

Software timing counts and median/p95/max are not acoustic measurements; `release_metrics` requires machine prerequisites. For B09's separate physical participant evidence, record `measurement_source: physical_acoustic`, `participant_confirmed: true`, arrays `speech_end_ms`, `interruption_stop_ms`, `first_audible_ms` from actual acoustic measurements, and explicit observed booleans: `english_recognition_playback`, `hungarian_recognition_playback`, `mixed_recognition_playback`, `generation_interruption`, `playback_interruption`, `heard_prefix_persisted`, `next_turn_capture`, `echo_free_headphones`, `encrypted_reopen`, `disconnect_failure_and_recovery`, `device_release`, `fresh_process_restart`. The evaluator checks fields/thresholds, not authenticity. Owner review of participant, device, timing, observations and revision is mandatory. Exclude synthetic measurements and transcript logs.

Physical acceptance is open; mocks, enumeration, local smoke tests and diagnostics cannot pass it.
