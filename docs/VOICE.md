# Voice status

Psyche's audio path local-only. Microphone capture + WebRTC VAD on-device; completed utterances transcribed by faster-whisper on CPU; replies synthesized by Piper + played locally. No captured/imported audio sent to DeepSeek or another provider; raw PCM not retained in database. Recognized transcript stored with session; for a reply, sent as text with bounded conversation context to configured LLM (DeepSeek default).

**Full live, bidirectional voice mandatory for POC acceptance.** Text mode, synthetic voice tests, local model smoke tests, successful diagnostic command ≠ substitute for physical live-voice acceptance run. Physical gate blocks Milestone 2 acceptance only; does not block independent software development/verification in other milestones. Speech recognition (STT) + speech synthesis (TTS) must remain local; cloud speech services not acceptable fallback.

Install Python 3.13-compatible dependencies with `pip install -e ".[voice]"`. Run `psyche voice setup` to download + initialize configured faster-whisper model + Piper voice. Model weights downloaded from model hosts to `%USERPROFILE%\.psyche\models` by default; downloads = model assets, not user audio. First-run setup may need internet access + disk space. Model files outside encrypted database; not removed by `psyche delete-local-data`.

STT implementation processes completed VAD utterance as batch. Does not currently produce partial captions; should not be described as streaming recognition. PortAudio selects microphone callback block size; Psyche buffers callback blocks into fixed-size VAD frames. Piper synthesizes each sentence locally before playback; LLM itself streams text. Speech capture/VAD remain active during response generation + playback. New VAD speech onset while Psyche thinking/speaking cancels pending generation/synthesis + playback, then queues new utterance. Path has deterministic simulated coverage, not accepted on physical hardware. Echo cancellation not implemented → speaker leakage can cause false interruptions; headphones strongly recommended. Device input-overflow reported as capture failure, not silently treated as complete utterance; CLI offers retry, text handoff, or session end.

`psyche audio check` lists local input devices + reports aggregate per-channel + downmixed signal levels without retaining audio. `psyche session start --mode voice` starts experimental live path. Local transcription accuracy/speed, intelligible playback on selected headset, interruption behavior, latency, overflow-free repeated turns, 30-minute run still require hands-on acceptance. Previous OpenAI Realtime/TTS path removed; OpenAI credentials not needed for speech.

## Voice acceptance targets

Engineering acceptance targets, not claims about current performance. Record stage-specific measurements on target hardware; do not substitute text-provider latency or model-only timing for end-of-user-turn → first audible response audio.

| Measure | Acceptance target | Qualification |
|---|---:|---|
| Speech-end detection after silence | < 700 ms | Measure from actual end of speech. |
| Interruption to playback stop | < 250 ms | Verify during physical playback with intended headset. |
| End of user turn to first audible assistant audio | Median < 2.5 s | Measure across representative live session, separately recording stages. |
| Continuous live session | At least 30 minutes | No pipeline failure or missing completed turns; record errors + recovery. |
| Transcript continuity | No missing completed turns | Verify persisted transcript + that interrupted assistant text reflects only audio actually heard. |

## Physical voice acceptance (pending)

Do not use `psyche session start --mode voice` for this no-cloud acceptance: production CLI constructs configured LLM provider. Opt-in harness below uses production microphone/VAD/Whisper/orchestrator/Piper/playback pipeline, in-process fixed-response provider with no network client, + temporary SQLCipher database. Refuses to download models; requires cached English + Hungarian Piper voices; fixed mixed-language reply switches voices by sentence.

List device indexes without opening an audio stream:

```powershell
.\.venv\Scripts\python.exe -c "import sounddevice as sd; [print(i, d['name'], 'in=', d['max_input_channels'], 'out=', d['max_output_channels']) for i, d in enumerate(sd.query_devices())]"
```

Run physical session from PowerShell with participant, headphones, cached models under `%USERPROFILE%\.psyche\models`, selected Windows devices. Replace Hungarian voice placeholder with cached Piper model basename. Harness runs 30 minutes by default + reopens temporary encrypted store halfway through; does not read normal Psyche database or configuration.

```powershell
$env:HF_HUB_OFFLINE = "1"
$env:HF_HUB_DISABLE_TELEMETRY = "1"
$env:TRANSFORMERS_OFFLINE = "1"
.\.venv\Scripts\python.exe scripts\voice_hardware_acceptance.py `
  --minutes 30 `
  --model-root "$env:USERPROFILE\.psyche\models" `
  --stt-model base `
  --english-voice en_US-lessac-medium `
  --hungarian-voice <CACHED_HUNGARIAN_PIPER_VOICE> `
  --input-device <INPUT_INDEX> `
  --output-device <HEADPHONE_OUTPUT_INDEX>
```

Speak these synthetic phrases in order, then repeat throughout run:

- English: “A red kite is above the small park. The number is seven.”
- Hungarian: “A piros sárkány a kis park fölött van. A szám hét.”
- Mixed: “The red kite is a kis park fölött; the number is hét.”

Check each displayed transcript against words spoken. Controlled spoken reply rotates through English, Hungarian, mixed language. Interrupt once while response text generating + once during playback by saying “Stop, I have a new thought”; after playback stops, immediately say “The next number is four” + verify captured as next turn. Confirm listening resumes + stored assistant text after interruption is only strict prefix of controlled reply (harness checks prefix persistence; participant confirms what was actually audible). Let ordinary playback finish + check for false VAD triggers. Use headphones first. For echo behavior, make brief low-volume speaker check only if safe; stop on feedback or repeated false interruption.

JSON summary reports medians for VAD-completed-speech-end→transcript, transcript→first response text, first response text→first audio handed to player, VAD-completed-speech-end→playback completion, plus counts + restart checks. “Audio handed to player” ≠ measurement of first audible sample; use external stopwatch for acoustic speech-end→first audible audio + record separately. VAD's 550 ms silence closure ≠ true acoustic end-of-speech detection; verify observed delay remains below 700 ms target.

Failure/cancellation checks: run same command with `--minutes 2`, unplug selected microphone after completed turn, record whether clear device failure surfaced; replug + rerun. Press Ctrl+C during separate run + verify process exits, releases device, leaves no audio files. Successful planned timeout includes encrypted database reopen/new voice session halfway through within same process; does not verify process-level resume. Press Ctrl+C, confirm device release, rerun same command to verify fresh process/session can start. Existing-session resume across processes remains unverified: harness deletes temporary store at exit, + production resume CLI constructs configured provider, so do not use it for this no-cloud test. No raw audio written by harness; local controlled provider receives text only + performs no network calls. Temporary transcript data + key removed at process exit, but not secure physical erasure.

Pass criteria: 30 minutes with no missing completed turns or unhandled capture overflow; correct English/Hungarian/mixed recognition confirmed by participant; intelligible local Piper playback in all three language turns; at least one generation + one playback interruption with next-turn capture; persisted assistant prefix contains no unplayed suffix; no echo-driven false triggers in normal headphone use; <250 ms physical interruption-to-playback-stop; <2.5 s median acoustic user-turn-end to first audible response; no microphone/device leak after cancellation/shutdown; successful encrypted-store restart; zero raw audio files/provider network calls. Record failures + measured stage values in `docs/TEST_REPORT.md`; do not infer pass from harness run alone.

This repository run had no human participant + performed no physical device acceptance. Hardware gate + 30-minute stability gate remain open until manual results recorded. Configured production CLI still has one Piper voice setting; language selection in harness scripted only, not automatic production voice-selection feature.
