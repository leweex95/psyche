# Architecture decisions

- SQLCipher protects the whole local database; Windows DPAPI protects its random database key. Fail closed when SQLCipher/DPAPI is unavailable. Backups are not portable across Windows accounts without a separate migration mechanism.
- The currently available Python 3.13.9 was used; no Python 3.12 installation was performed. `sqlcipher3-wheels` replaces unavailable `sqlcipher3-binary` for Windows CPython 3.13.
- Text/Markdown import creates conservative verbatim candidates; optional provider extraction is separately invoked, source-quote checked, and review-only. This preserves provenance and prevents unreviewed model output becoming active memory.
- Methodology policies are prompt-level guidance and do not diagnose or claim therapeutic efficacy.
- Voice audio I/O is local-only: faster-whisper transcribes VAD-completed utterances and Piper synthesizes replies. Model weights may be downloaded during explicit setup, but user audio is not uploaded. Local Whisper is utterance-batched (no partial captions); live device, transcription-quality, latency, and long-run acceptance remain unperformed.
- DeepSeek is the POC text LLM. Bounded transcripts/context (recent messages, current profile, and ranked relevant approved memories) are sent to DeepSeek for responses and explicit extraction; provider retention is outside local control. Disabling cloud processing blocks conversation and extraction, while local audio processing/import remains available.
- STT and TTS remain local-only. Full physical live voice is mandatory for POC acceptance; its hardware gate blocks voice acceptance, not independent software work.
- Essay-based onboarding is optional and user initiated. Psyche initialization and first use must not depend on importing an essay; the existing import interfaces remain available by choice.
- Evolve the repository's implemented interfaces and abstractions. Old illustrative file trees, pseudocode, or signatures are not implementation mandates and must not supersede working contracts without a documented decision.
- Optional encrypted embedding persistence does not change lexical FTS retrieval. Hybrid retrieval, semantic consolidation, and an external vector database are not authorized by default; do not infer permission from stored vectors or similarity utilities. Any reconsideration requires an explicit product decision and targeted evidence.
- Keep implemented, planned, and verified capabilities distinct. A code path or mock test alone does not establish live-provider, physical-device, security, or clinical acceptance.
