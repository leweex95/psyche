from pathlib import Path
from copy import deepcopy
import os
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator


class TextgenhubConfig(BaseModel):
    session: int | None = Field(default=None, ge=0)
    timeout_seconds: int = Field(default=180, ge=1, le=1800)
    typing_speed: float | None = Field(default=None, ge=0)
    max_trials: int = Field(default=10, ge=1, le=100)


class OperationLLMConfig(BaseModel):
    """Optional provider/model overrides for one named LLM operation."""

    deepseek_thinking: bool | None = None

    provider: str | None = None
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int | None = Field(default=None, ge=1, le=8192)
    max_context_tokens: int | None = Field(default=None, ge=1, le=200000)
    request_timeout_seconds: float | None = Field(default=None, gt=0, le=300)
    max_retries: int | None = Field(default=None, ge=0, le=5)
    output_budget_policy: Literal["required", "advisory"] | None = None
    cost_per_1k_input_tokens: float | None = Field(default=None, ge=0)
    cost_per_1k_output_tokens: float | None = Field(default=None, ge=0)


class HTTPAdapterConfig(BaseModel):
    """Non-secret settings for an OpenAI-compatible HTTP endpoint."""

    model_config = ConfigDict(extra="forbid")

    base_url: str
    key_env: str = "OPENAI_API_KEY"
    provider_name: str | None = None
    max_retries: int = Field(default=2, ge=0, le=5)
    context_window_tokens: int | None = Field(default=None, ge=1, le=2000000)
    max_output_tokens: int | None = Field(default=None, ge=1, le=200000)
    streaming: Literal["incremental", "buffered", "unsupported"] = "incremental"
    structured_output: Literal["native_json", "prompted_json", "unsupported"] = "native_json"
    output_control: Literal["enforced", "advisory", "unsupported"] = "enforced"
    cost_per_1k_input_tokens: float | None = Field(default=None, ge=0)
    cost_per_1k_output_tokens: float | None = Field(default=None, ge=0)


class EvaluationTelemetryConfig(BaseModel):
    enabled: bool = False
    path: Path | None = None
    max_records: int = Field(default=10000, ge=1, le=1000000)

    @model_validator(mode="after")
    def require_path_when_enabled(self):
        if self.enabled and self.path is None:
            raise ValueError("llm.evaluation_telemetry.path is required when telemetry is enabled")
        return self


class LLMConfig(BaseModel):
    # Set only by paired workspace; never accepted from YAML or browser data.
    _pilot_budget_path: Path | None = PrivateAttr(default=None)
    provider: str = "deepseek"
    model: str = "deepseek-flash"
    deepseek_thinking: bool = False
    temperature: float = Field(default=0.5, ge=0, le=2)
    max_output_tokens: int = Field(default=512, ge=1, le=8192)
    # Optional app-side budget. Enforced using a labelled estimate, not a
    # provider tokenizer. None preserves existing provider-specific behavior.
    max_context_tokens: int | None = Field(default=None, ge=1, le=200000)
    request_timeout_seconds: float = Field(default=30, gt=0, le=300)
    max_retries: int = Field(default=2, ge=0, le=5)
    cost_per_1k_input_tokens: float | None = Field(default=None, ge=0)
    cost_per_1k_output_tokens: float | None = Field(default=None, ge=0)
    textgenhub: TextgenhubConfig = TextgenhubConfig()
    operations: dict[str, OperationLLMConfig] = Field(default_factory=dict)
    http_adapters: dict[str, HTTPAdapterConfig] = Field(default_factory=dict)
    evaluation_telemetry: EvaluationTelemetryConfig = Field(default_factory=EvaluationTelemetryConfig)

    @model_validator(mode="after")
    def validate_operation_names(self):
        allowed = {"conversation", "safety", "extraction", "verification", "consolidation"}
        unknown = set(self.operations) - allowed
        if unknown:
            raise ValueError(f"Unknown LLM operation(s): {', '.join(sorted(unknown))}")
        supported = {
            "deepseek", "openai", "vio", "textgenhub.chatgpt",
            "textgenhub_chatgpt", "textgenhub-chatgpt",
        } | set(self.http_adapters)
        selected = {"default": self.provider}
        selected.update({
            operation: settings.provider
            for operation, settings in self.operations.items()
            if settings.provider is not None
        })
        for operation, provider_name in selected.items():
            if provider_name.casefold() not in supported:
                raise ValueError(f"Unsupported LLM provider for {operation}: {provider_name}")
        for operation, settings in self.operations.items():
            if (settings.provider or self.provider).casefold() in {
                "textgenhub.chatgpt", "textgenhub_chatgpt", "textgenhub-chatgpt",
            } and settings.model is not None:
                raise ValueError(f"textgenhub.chatgpt does not support a model override for {operation}")
        return self


class ConversationConfig(BaseModel):
    default_methodology: str = "auto"
    target_response_words: int = Field(default=35, ge=15, le=200)


class RetrievalWeights(BaseModel):
    relevance: float = Field(default=0.40, ge=0, le=1)
    importance: float = Field(default=0.25, ge=0, le=1)
    evidence: float = Field(default=0.15, ge=0, le=1)
    recency: float = Field(default=0.10, ge=0, le=1)
    context: float = Field(default=0.10, ge=0, le=1)


class HybridRetrievalWeights(BaseModel):
    lexical: float = Field(default=0.5, ge=0, le=1)
    semantic: float = Field(default=0.5, ge=0, le=1)


class RetrievalConfig(BaseModel):
    weights: RetrievalWeights = RetrievalWeights()
    max_memories: int = Field(default=12, ge=1, le=100)
    lexical_weight: float = Field(default=0.5, ge=0, le=1)
    semantic_weight: float = Field(default=0.5, ge=0, le=1)
    semantic_enabled: bool = True
    hybrid_weights: HybridRetrievalWeights = HybridRetrievalWeights()
    # Opt-in, bounded one-hop expansion over explicitly reviewed graph edges.
    graph_neighbors: int = Field(default=0, ge=0, le=20)


class EmbeddingConfig(BaseModel):
    provider: str = "fastembed"
    model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    threads: int | None = Field(default=None, ge=1, le=32)


class ContextConfig(BaseModel):
    safety_instructions_tokens: int = Field(default=1200, ge=100, le=4000)
    methodology_tokens: int = Field(default=2000, ge=100, le=4000)
    profile_tokens: int = Field(default=1500, ge=0, le=6000)
    retrieved_memories_tokens: int = Field(default=1500, ge=0, le=6000)
    active_context_tokens: int = Field(default=500, ge=0, le=3000)
    exploration_tokens: int = Field(default=500, ge=0, le=3000)
    recent_conversation_tokens: int = Field(default=3000, ge=100, le=12000)
    max_recent_messages: int = Field(default=20, ge=1, le=100)


class AppConfig(BaseModel):
    name: str = "psyche"
    log_level: str = "WARNING"


class PrivacyConfig(BaseModel):
    cloud_processing_allowed: bool = True
    # Local ceiling; paired browser turns additionally require explicit opt-in.
    stored_context_allowed: bool = True


class SafetyConfig(BaseModel):
    enabled: bool = True


class ExtractionConfig(BaseModel):
    """Opt-in asynchronous semantic extraction from delivered conversation turns."""

    async_enabled: bool = False
    max_concurrent_jobs: int = Field(default=2, ge=1, le=8)


class VerificationConfig(BaseModel):
    """Default-off selective verification for extracted candidate claims."""

    enabled: bool = False
    selective: bool = True


class LongitudinalConfig(BaseModel):
    """Default-off longitudinal continuity behavior."""

    enabled: bool = False


class VoiceVADConfig(BaseModel):
    enabled: bool = True
    aggressiveness: int = Field(default=2, ge=0, le=3)
    end_silence_ms: int = Field(default=550, ge=100, le=3000)
    pre_roll_ms: int = Field(default=240, ge=0, le=1000)


class VoiceConfig(BaseModel):
    input_device: str | int | None = None
    output_device: str | int | None = None
    sample_rate: int = Field(default=16000, ge=8000, le=48000)
    frame_ms: int = Field(default=30, ge=10, le=30)
    stt_model: str = "base"
    tts_voice: str = "en_US-lessac-medium"
    english_voice: str = "en_US-lessac-medium"
    hungarian_voice: str = "hu_HU-anna-medium"
    vad: VoiceVADConfig = VoiceVADConfig()


class Config(BaseModel):
    app: AppConfig = AppConfig()
    llm: LLMConfig = LLMConfig()
    conversation: ConversationConfig = ConversationConfig()
    retrieval: RetrievalConfig = RetrievalConfig()
    embeddings: EmbeddingConfig = EmbeddingConfig()
    context: ContextConfig = ContextConfig()
    privacy: PrivacyConfig = PrivacyConfig()
    safety: SafetyConfig = SafetyConfig()
    extraction: ExtractionConfig = ExtractionConfig()
    verification: VerificationConfig = VerificationConfig()
    longitudinal: LongitudinalConfig = LongitudinalConfig()
    voice: VoiceConfig = VoiceConfig()
    data_dir: Path = Path.home() / ".psyche"


def load_config(config_path: Path | None = None) -> Config:
    """Load defaults, checkout-local settings, then supported environment overrides."""
    path = config_path or Path("config/default.yaml")
    values = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    values = values or {}
    local_path = path.with_name("local.yaml")
    local_values = yaml.safe_load(local_path.read_text(encoding="utf-8")) if local_path.exists() else {}
    if local_values:
        _merge_config(values, local_values)
    overrides = {
        "PSYCHE_APP_NAME": ("app", "name"),
        "PSYCHE_LOG_LEVEL": ("app", "log_level"),
        "PSYCHE_LLM_PROVIDER": ("llm", "provider"),
        "PSYCHE_LLM_TEMPERATURE": ("llm", "temperature"),
        "PSYCHE_LLM_MAX_OUTPUT_TOKENS": ("llm", "max_output_tokens"),
        "PSYCHE_LLM_MAX_CONTEXT_TOKENS": ("llm", "max_context_tokens"),
        "PSYCHE_LLM_REQUEST_TIMEOUT_SECONDS": ("llm", "request_timeout_seconds"),
        "PSYCHE_TEXTGENHUB_SESSION": ("llm", "textgenhub", "session"),
        "PSYCHE_TEXTGENHUB_TIMEOUT_SECONDS": ("llm", "textgenhub", "timeout_seconds"),
        "PSYCHE_TEXTGENHUB_TYPING_SPEED": ("llm", "textgenhub", "typing_speed"),
        "PSYCHE_TEXTGENHUB_MAX_TRIALS": ("llm", "textgenhub", "max_trials"),
        "PSYCHE_DEFAULT_METHODOLOGY": ("conversation", "default_methodology"),
        "PSYCHE_TARGET_RESPONSE_WORDS": ("conversation", "target_response_words"),
        "PSYCHE_RETRIEVAL_MAX_MEMORIES": ("retrieval", "max_memories"),
        "PSYCHE_EMBEDDING_PROVIDER": ("embeddings", "provider"),
        "PSYCHE_EMBEDDING_MODEL": ("embeddings", "model"),
        "PSYCHE_EMBEDDING_THREADS": ("embeddings", "threads"),
        "PSYCHE_RETRIEVAL_WEIGHT_RELEVANCE": ("retrieval", "weights", "relevance"),
        "PSYCHE_RETRIEVAL_WEIGHT_IMPORTANCE": ("retrieval", "weights", "importance"),
        "PSYCHE_RETRIEVAL_WEIGHT_EVIDENCE": ("retrieval", "weights", "evidence"),
        "PSYCHE_RETRIEVAL_WEIGHT_RECENCY": ("retrieval", "weights", "recency"),
        "PSYCHE_RETRIEVAL_WEIGHT_CONTEXT": ("retrieval", "weights", "context"),
        "PSYCHE_RETRIEVAL_LEXICAL_WEIGHT": ("retrieval", "lexical_weight"),
        "PSYCHE_RETRIEVAL_SEMANTIC_WEIGHT": ("retrieval", "semantic_weight"),
        "PSYCHE_RETRIEVAL_SEMANTIC_ENABLED": ("retrieval", "semantic_enabled"),
        "PSYCHE_CONTEXT_SAFETY_TOKENS": ("context", "safety_instructions_tokens"),
        "PSYCHE_CONTEXT_METHODOLOGY_TOKENS": ("context", "methodology_tokens"),
        "PSYCHE_CONTEXT_PROFILE_TOKENS": ("context", "profile_tokens"),
        "PSYCHE_CONTEXT_MEMORY_TOKENS": ("context", "retrieved_memories_tokens"),
        "PSYCHE_CONTEXT_ACTIVE_TOKENS": ("context", "active_context_tokens"),
        "PSYCHE_CONTEXT_EXPLORATION_TOKENS": ("context", "exploration_tokens"),
        "PSYCHE_CONTEXT_RECENT_TOKENS": ("context", "recent_conversation_tokens"),
        "PSYCHE_CONTEXT_MAX_RECENT_MESSAGES": ("context", "max_recent_messages"),
        "PSYCHE_CLOUD_PROCESSING_ALLOWED": ("privacy", "cloud_processing_allowed"),
        "PSYCHE_STORED_CONTEXT_ALLOWED": ("privacy", "stored_context_allowed"),
        "PSYCHE_SAFETY_ENABLED": ("safety", "enabled"),
        "PSYCHE_EXTRACTION_ASYNC_ENABLED": ("extraction", "async_enabled"),
        "PSYCHE_EXTRACTION_MAX_CONCURRENT_JOBS": ("extraction", "max_concurrent_jobs"),
        "PSYCHE_VERIFICATION_ENABLED": ("verification", "enabled"),
        "PSYCHE_VERIFICATION_SELECTIVE": ("verification", "selective"),
        "PSYCHE_LONGITUDINAL_ENABLED": ("longitudinal", "enabled"),
        "PSYCHE_VOICE_INPUT_DEVICE": ("voice", "input_device"),
        "PSYCHE_VOICE_OUTPUT_DEVICE": ("voice", "output_device"),
        "PSYCHE_VOICE_SAMPLE_RATE": ("voice", "sample_rate"),
        "PSYCHE_VOICE_FRAME_MS": ("voice", "frame_ms"),
        "PSYCHE_VOICE_STT_MODEL": ("voice", "stt_model"),
        "PSYCHE_VOICE_TTS_VOICE": ("voice", "tts_voice"),
        "PSYCHE_VOICE_ENGLISH_VOICE": ("voice", "english_voice"),
        "PSYCHE_VOICE_HUNGARIAN_VOICE": ("voice", "hungarian_voice"),
        "PSYCHE_VOICE_VAD_ENABLED": ("voice", "vad", "enabled"),
        "PSYCHE_VOICE_VAD_AGGRESSIVENESS": ("voice", "vad", "aggressiveness"),
        "PSYCHE_VOICE_VAD_END_SILENCE_MS": ("voice", "vad", "end_silence_ms"),
        "PSYCHE_VOICE_VAD_PRE_ROLL_MS": ("voice", "vad", "pre_roll_ms"),
    }
    for env_name, path_parts in overrides.items():
        raw_value = os.getenv(env_name)
        if raw_value is not None and raw_value != "":
            current = values
            for section in path_parts[:-1]:
                current = current.setdefault(section, {})
            key = path_parts[-1]
            current[key] = int(raw_value) if key in {"input_device", "output_device"} and raw_value.isdigit() else raw_value
    # The explicit CLI selection is authoritative for provider/model, even if an
    # older shell environment still exports PSYCHE_LLM_PROVIDER.
    local_llm = local_values.get("llm", {}) if isinstance(local_values, dict) else {}
    if isinstance(local_llm, dict):
        for key in ("provider", "model"):
            if key in local_llm:
                values.setdefault("llm", {})[key] = local_llm[key]
    # Explicit UI model choices are persisted locally and remain authoritative
    # over older environment defaults on subsequent bridge requests.
    local_voice = local_values.get("voice", {}) if isinstance(local_values, dict) else {}
    local_embeddings = local_values.get("embeddings", {}) if isinstance(local_values, dict) else {}
    for key in ("stt_model", "tts_voice", "english_voice", "hungarian_voice"):
        if isinstance(local_voice, dict) and key in local_voice:
            values.setdefault("voice", {})[key] = local_voice[key]
    if isinstance(local_embeddings, dict) and "model" in local_embeddings:
        values.setdefault("embeddings", {})["model"] = local_embeddings["model"]
    if os.getenv("DATA_DIR"):
        values["data_dir"] = os.environ["DATA_DIR"]
    result = Config.model_validate(values)
    result.data_dir = result.data_dir.expanduser()
    return result


def _merge_config(destination: dict, updates: dict) -> None:
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(destination.get(key), dict):
            _merge_config(destination[key], value)
        else:
            destination[key] = deepcopy(value)


def save_llm_settings(*, provider: str | None = None, model: str | None = None,
                      config_path: Path | None = None) -> Path:
    """Persist provider/model selection in a local, untracked YAML override."""
    path = config_path or Path("config/local.yaml")
    values = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise ValueError("Local configuration must be a YAML mapping.")
    llm = values.setdefault("llm", {})
    if not isinstance(llm, dict):
        raise ValueError("Local llm configuration must be a YAML mapping.")
    if provider is not None:
        llm["provider"] = provider.strip()
        if not llm["provider"]:
            raise ValueError("Provider must not be empty.")
    if model is not None:
        llm["model"] = model.strip()
        if not llm["model"]:
            raise ValueError("Model must not be empty.")
    LLMConfig.model_validate(llm)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(values, sort_keys=False), encoding="utf-8")
    return path


def save_voice_devices(updates: dict, *, config_path: Path | None = None) -> Path:
    """Persist only explicit audio-device choices; preserve every other local setting."""
    import tempfile

    if not updates or not set(updates) <= {"input_device", "output_device"}:
        raise ValueError("Invalid device setting.")
    if any(v is not None and (type(v) is not int or v < 0) for v in updates.values()):
        raise ValueError("Invalid device index.")
    path = config_path or Path("config/local.yaml")
    values = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise ValueError("Local configuration must be a YAML mapping.")
    voice = values.setdefault("voice", {})
    if not isinstance(voice, dict):
        raise ValueError("Local voice configuration must be a YAML mapping.")
    voice.update(updates)
    VoiceConfig.model_validate(voice)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".psyche-local-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(yaml.safe_dump(values, sort_keys=False))
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return path


def save_local_model_settings(*, stt_model: str, english_voice: str,
                              hungarian_voice: str, embedding_model: str,
                              config_path: Path | None = None) -> Path:
    """Persist allowlisted local model choices without changing other settings."""
    path = config_path or Path("config/local.yaml")
    values = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise ValueError("Local configuration must be a YAML mapping.")
    voice = values.setdefault("voice", {})
    embeddings = values.setdefault("embeddings", {})
    if not isinstance(voice, dict) or not isinstance(embeddings, dict):
        raise ValueError("Local model configuration must be YAML mappings.")
    voice.update({"stt_model": stt_model, "tts_voice": english_voice,
                  "english_voice": english_voice, "hungarian_voice": hungarian_voice})
    embeddings["model"] = embedding_model
    Config.model_validate(values)
    path.parent.mkdir(parents=True, exist_ok=True)
    import tempfile
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".psyche-models-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(yaml.safe_dump(values, sort_keys=False))
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return path
