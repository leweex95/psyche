# Voice status

Psyche's audio path is local-only. Microphone capture and WebRTC VAD run on-device; completed utterances are transcribed by faster-whisper on CPU; replies are synthesized by Piper and played locally. No captured or imported audio is sent to DeepSeek or another provider, and raw PCM is not retained in the database. The recognized transcript is stored with the session and, for a reply, sent as text with bounded conversation context to the configured LLM (DeepSeek by default).

**Full live, bidirectional voice is mandatory for POC acceptance.** Text mode, synthetic voice tests, local model smoke tests, and a successful diagnostic command are not substitutes for a physical live-voice acceptance run. The physical gate blocks Milestone 2 acceptance only; it does not block independent software development or verification in other milestones. Speech recognition (STT) and speech synthesis (TTS) must remain local; cloud speech services are not an acceptable fallback.

Install the Python 3.13-compatible dependencies with `pip install -e ".[voice]"`. Run `psyche voice setup` to download and initialize the configured faster-whisper model and Piper voice. The model weights are downloaded from their model hosts to `%USERPROFILE%\.psyche\models` by default; those downloads are model assets, not user audio. First-run setup may need internet access and disk space. Model files are outside the encrypted database and are not removed by `psyche delete-local-data`.

The STT implementation processes a completed VAD utterance as a batch. It does not currently produce partial captions, and should not be described as streaming recognition. PortAudio selects the microphone callback block size; Psyche buffers those callback blocks into fixed-size VAD frames. Piper synthesizes each sentence locally before playback; the LLM itself streams text. Speech capture/VAD remain active during response generation and playback. A new VAD speech onset while Psyche is thinking or speaking cancels pending generation/synthesis and playback, then queues the new utterance. This path has deterministic simulated coverage, but has not been accepted on physical hardware. Echo cancellation is not implemented, so speaker leakage can cause false interruptions; headphones are strongly recommended. A device input-overflow is reported as a capture failure rather than silently treating dropped audio as a complete utterance; the CLI offers retry, text handoff, or session end.

`psyche audio check` lists local input devices and reports aggregate per-channel and downmixed signal levels without retaining audio. `psyche session start --mode voice` starts the experimental live path. Local transcription accuracy/speed, intelligible playback on the selected headset, interruption behavior, latency, overflow-free repeated turns, and the 30-minute run still require hands-on acceptance. The previous OpenAI Realtime/TTS path was removed; OpenAI credentials are not needed for speech.

## Voice acceptance targets

These are engineering acceptance targets, not claims about current performance. Record stage-specific measurements on target hardware; do not substitute text-provider latency or model-only timing for end-of-user-turn to first audible response audio.

| Measure | Acceptance target | Qualification |
|---|---:|---|
| Speech-end detection after silence | < 700 ms | Measure from the actual end of speech. |
| Interruption to playback stop | < 250 ms | Verify during physical playback with the intended headset. |
| End of user turn to first audible assistant audio | Median < 2.5 s | Measure across a representative live session, separately recording stages. |
| Continuous live session | At least 30 minutes | No pipeline failure or missing completed turns; record errors and recovery. |
| Transcript continuity | No missing completed turns | Verify persisted transcript and that interrupted assistant text reflects only audio actually heard. |

## Physical voice acceptance (pending)

Do not use `psyche session start --mode voice` for this no-cloud acceptance: that
production CLI constructs the configured LLM provider. The opt-in harness below
uses the production microphone/VAD/Whisper/orchestrator/Piper/playback pipeline,
an in-process fixed-response provider with no network client, and a temporary
SQLCipher database. It refuses to download models and requires cached English
and Hungarian Piper voices; the fixed mixed-language reply switches voices by
sentence.

List device indexes without opening an audio stream:

```powershell
.\.venv\Scripts\python.exe -c "import sounddevice as sd; [print(i, d['name'], 'in=', d['max_input_channels'], 'out=', d['max_output_channels']) for i, d in enumerate(sd.query_devices())]"
```

Run the physical session from PowerShell with a participant, headphones, cached
models under `%USERPROFILE%\.psyche\models`, and selected Windows devices.
Replace the Hungarian voice placeholder with a cached Piper model basename. The
harness runs 30 minutes by default and reopens its temporary encrypted store
halfway through; it does not read the normal Psyche database or configuration.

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

Speak these synthetic phrases in order, then repeat throughout the run:

- English: “A red kite is above the small park. The number is seven.”
- Hungarian: “A piros sárkány a kis park fölött van. A szám hét.”
- Mixed: “The red kite is a kis park fölött; the number is hét.”

Check each displayed transcript against the words spoken. The controlled spoken
reply rotates through English, Hungarian, and mixed language. Interrupt once
while response text is being generated and once during playback by saying “Stop,
I have a new thought”; after playback stops, immediately say “The next number is
four” and verify that it is captured as the next turn. Confirm listening resumes
and the stored
assistant text after interruption is only a strict prefix of the controlled reply
(the harness checks prefix persistence; the participant confirms what was actually
audible). Let ordinary playback finish and check for false VAD triggers. Use
headphones first. For echo behavior, make a brief, low-volume speaker check only
if safe; stop on feedback or repeated false interruption.

The JSON summary reports medians for VAD-completed-speech-end→transcript,
transcript→first response text, first response text→first audio handed to the
player, and VAD-completed-speech-end→playback completion, plus counts and restart
checks. “Audio handed to player” is not a measurement of the first audible sample;
use an external stopwatch for acoustic speech-end→first audible audio and record
it separately. VAD's 550 ms silence closure is not true acoustic end-of-speech
detection; verify that the observed delay remains below the 700 ms target.

For failure/cancellation checks, run the same command with `--minutes 2`, unplug
the selected microphone after a completed turn, and record whether a clear device
failure is surfaced; replug it and rerun. Press Ctrl+C during a separate run and
verify the process exits, releases the device, and leaves no audio files. A
successful planned timeout includes an encrypted database reopen/new voice session
halfway through within the same process; this does not verify process-level resume.
Press Ctrl+C, confirm device release, then rerun the same command to verify a fresh
process/session can start. Existing-session resume across processes remains
unverified: the harness deletes its temporary store at exit, and the production
resume CLI constructs the configured provider, so do not use it for this no-cloud
test. No raw audio is written by the harness; the local controlled provider
receives text only and performs no network calls. Temporary transcript data and
its key are removed at process exit, but this is not secure physical erasure.

Pass criteria: 30 minutes with no missing completed turns or unhandled capture
overflow; correct English/Hungarian/mixed recognition confirmed by the participant;
intelligible local Piper playback in all three language turns; at least one
generation and one playback interruption with next-turn capture; persisted
assistant prefix contains no unplayed suffix; no echo-driven false triggers in
normal headphone use; <250 ms physical interruption-to-playback-stop; <2.5 s median
acoustic user-turn-end to first audible response; no microphone/device leak after
cancellation or shutdown; successful encrypted-store restart; and zero raw audio
files/provider network calls. Record failures and measured stage values in
`docs/TEST_REPORT.md`; do not infer a pass from the harness run alone.

This repository run did not have a human participant or perform physical device
acceptance. The hardware gate and 30-minute stability gate remain open until the
manual results are recorded. The configured production CLI still has one Piper
voice setting; language selection in the harness is scripted only and is not an
automatic production voice-selection feature.
