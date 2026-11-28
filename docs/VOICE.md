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

Run these commands in PowerShell from the project environment, with headphones connected and the intended Windows microphone selected:

```powershell
.\.venv\Scripts\Activate.ps1
psyche voice setup
psyche doctor --voice
```

`psyche doctor --voice` lists input/output devices, captures four seconds of microphone levels, records a separate six-second local STT sample, synthesizes a fixed non-personal phrase with Piper, plays it, and waits for a fresh Enter key during playback to test stop behavior. Answer the final audible-playback confirmation honestly. STT text and PCM are discarded and are never included in the JSON report; only device labels, level statistics, stage latencies, and pass/fail results are retained under `%USERPROFILE%\.psyche\reports\` (or the configured data directory). Model-load latency is reported separately from STT/TTS inference.

Manual sequence:

1. Close applications that may exclusively hold the microphone; confirm the intended input/output devices in Windows Sound settings.
2. At the microphone prompt, speak a short synthetic phrase (no personal or psychological content) during the four-second level capture.
3. Speak another short phrase during the six-second STT recording. The recognized text is deliberately withheld from the screen and report; `recognized speech` confirms only that the recognizer returned text.
4. Listen for the fixed Piper diagnostic phrase. While it is speaking, press Enter once. Confirm it stops promptly; the report records interruption-to-stop time. Confirm whether playback was audible.
5. Resolve any failed device/model check, then run the full session:

```powershell
psyche audio check --seconds 5
psyche session start --mode voice --method auto
```

Use headphones. Speak a multi-turn synthetic conversation; interrupt Psyche mid-sentence, then finish the new utterance. Confirm the new turn is transcribed/responded to, no unspoken assistant text is shown as heard, and ordinary playback does not create false speech triggers. Let a reply finish once to check that the microphone continues listening. End with Ctrl+C. The CLI prints and saves metadata-only stage medians (transcription, response generation, TTS first-chunk synthesis, first audio ready, playback, interruption-to-stop, and full turn).

6. Repeat a complete conversation continuously for at least 30 minutes. Note any missed turns, overflow/device errors, false interruptions, recovery steps, and observed interruption/turn-to-audio timings. Keep the generated report path and add those manual observations to `docs/TEST_REPORT.md`.

No physical microphone/headphone acceptance was performed in the current development run. The doctor command is diagnostic preparation, not evidence that Milestone 2 has passed; latency targets and the 30-minute stability gate remain explicitly open. Record verified outcomes in `docs/TEST_REPORT.md` and update the milestone status in `docs/IMPLEMENTATION_STATUS.md` and `docs/PROGRESS.md` only after execution.
