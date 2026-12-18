"""Allowlisted on-device model selection and explicit preparation."""

from __future__ import annotations

from .web import ApiError


STT_MODELS = {"base": "Base · recommended", "small": "Small · more accurate, slower"}
ENGLISH_VOICES = {
    "en_US-lessac-medium": "Lessac · medium · recommended",
    "en_US-amy-medium": "Amy · medium",
}
HUNGARIAN_VOICES = {"hu_HU-anna-medium": "Anna · medium · recommended"}
EMBEDDING_MODELS = {
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": "Multilingual MiniLM · recommended",
    "intfloat/multilingual-e5-small": "Multilingual E5 small",
}


def catalog(config):
    selected = {"stt_model": config.voice.stt_model,
                "english_voice": getattr(config.voice, "english_voice", config.voice.tts_voice),
                "hungarian_voice": getattr(config.voice, "hungarian_voice", "hu_HU-anna-medium"),
                "embedding_model": config.embeddings.model}
    selected["stt_model"] = selected["stt_model"] if selected["stt_model"] in STT_MODELS else "base"
    selected["english_voice"] = selected["english_voice"] if selected["english_voice"] in ENGLISH_VOICES else "en_US-lessac-medium"
    selected["hungarian_voice"] = selected["hungarian_voice"] if selected["hungarian_voice"] in HUNGARIAN_VOICES else "hu_HU-anna-medium"
    selected["embedding_model"] = selected["embedding_model"] if selected["embedding_model"] in EMBEDDING_MODELS else next(iter(EMBEDDING_MODELS))
    return {
        "stt_models": [{"id": key, "label": value} for key, value in STT_MODELS.items()],
        "english_voices": [{"id": key, "label": value} for key, value in ENGLISH_VOICES.items()],
        "hungarian_voices": [{"id": key, "label": value} for key, value in HUNGARIAN_VOICES.items()],
        "embedding_models": [{"id": key, "label": value} for key, value in EMBEDDING_MODELS.items()],
        "selected": selected,
    }


def prepare(config, body):
    required = {"stt_model", "english_voice", "hungarian_voice", "embedding_model", "confirm"}
    if set(body) != required or body.get("confirm") is not True:
        raise ApiError(400, "Choose local models and confirm their download.")
    choices = {"stt_model": STT_MODELS, "english_voice": ENGLISH_VOICES,
               "hungarian_voice": HUNGARIAN_VOICES, "embedding_model": EMBEDDING_MODELS}
    if any(not isinstance(body[key], str) or body[key] not in allowed
           for key, allowed in choices.items()):
        raise ApiError(400, "Unsupported local model selection.")
    from .config import save_local_model_settings
    save_local_model_settings(**{key: body[key] for key in choices})
    from .voice.transcription import LocalWhisperTranscriber
    from .voice.synthesis import LocalPiperSynthesizer
    root = config.data_dir / "models"
    LocalWhisperTranscriber(body["stt_model"], root / "faster-whisper").prepare()
    LocalPiperSynthesizer(body["english_voice"], root / "piper").prepare()
    LocalPiperSynthesizer(body["hungarian_voice"], root / "piper").prepare()
    from .memory.embeddings import FastEmbedLocalProvider
    embedding = FastEmbedLocalProvider(model_name=body["embedding_model"],
                                       cache_dir=root / "embeddings")
    embedding.embed("Psyche local model readiness check")
    return {"ready": True, "selected": {key: body[key] for key in choices}}
