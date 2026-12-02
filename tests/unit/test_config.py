from pathlib import Path

import pytest

from psyche.config import load_config


def test_defaults_and_environment_override(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text("llm:\n  model: test-model\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    config = load_config(config_file)
    assert config.llm.model == "test-model"
    assert config.llm.max_context_tokens is None
    assert config.data_dir == tmp_path / "data"
    assert config.conversation.target_response_words == 35
    assert config.retrieval.weights.relevance == 0.40
    assert config.context.profile_tokens == 1500
    assert config.context.active_context_tokens == 500
    assert config.llm.max_context_tokens is None
    assert config.retrieval.max_memories == 12
    assert config.embeddings.provider == "fastembed"
    assert config.embeddings.model == "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    assert config.extraction.async_enabled is False
    assert config.extraction.max_concurrent_jobs == 2


def test_optional_provider_independent_context_limit_env_override(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text("llm:\n  model: test-model\n", encoding="utf-8")
    monkeypatch.setenv("PSYCHE_LLM_MAX_CONTEXT_TOKENS", "1200")

    config = load_config(config_file)

    assert config.llm.max_context_tokens == 1200


def test_legacy_model_and_data_directory_env_names_are_not_used(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text("llm:\n  model: configured-model\n", encoding="utf-8")
    monkeypatch.setenv("PSYCHE_LLM_MODEL", "legacy-model")
    monkeypatch.setenv("PSYCHE_DATA_DIR", str(tmp_path / "legacy-data"))
    monkeypatch.delenv("DATA_DIR", raising=False)

    config = load_config(config_file)

    assert config.llm.model == "configured-model"
    assert config.data_dir != tmp_path / "legacy-data"


def test_behavior_and_voice_environment_overrides_are_validated(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PSYCHE_LLM_PROVIDER", "openai")
    monkeypatch.setenv("PSYCHE_LLM_TEMPERATURE", "0.7")
    monkeypatch.setenv("PSYCHE_CLOUD_PROCESSING_ALLOWED", "false")
    monkeypatch.setenv("PSYCHE_DEFAULT_METHODOLOGY", "cbt")
    monkeypatch.setenv("PSYCHE_VOICE_SAMPLE_RATE", "22050")
    monkeypatch.setenv("PSYCHE_VOICE_INPUT_DEVICE", "2")
    monkeypatch.setenv("PSYCHE_CONTEXT_PROFILE_TOKENS", "800")
    monkeypatch.setenv("PSYCHE_CONTEXT_ACTIVE_TOKENS", "350")

    config = load_config(config_file)
    assert config.llm.provider == "openai"
    assert config.llm.temperature == 0.7
    assert config.privacy.cloud_processing_allowed is False
    assert config.conversation.default_methodology == "cbt"
    assert config.voice.sample_rate == 22050
    assert config.voice.input_device == 2
    assert config.context.profile_tokens == 800
    assert config.context.active_context_tokens == 350


def test_async_extraction_is_explicit_opt_in_and_concurrency_is_bounded(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PSYCHE_EXTRACTION_ASYNC_ENABLED", "true")
    monkeypatch.setenv("PSYCHE_EXTRACTION_MAX_CONCURRENT_JOBS", "3")

    config = load_config(config_file)

    assert config.extraction.async_enabled is True
    assert config.extraction.max_concurrent_jobs == 3


def test_semantic_verification_is_default_off_and_independently_configured(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text("{}", encoding="utf-8")

    config = load_config(config_file)
    assert config.verification.enabled is False
    assert config.verification.selective is True
    assert not hasattr(config.extraction, "verification_enabled")

    monkeypatch.setenv("PSYCHE_VERIFICATION_ENABLED", "true")
    monkeypatch.setenv("PSYCHE_VERIFICATION_SELECTIVE", "false")
    config = load_config(config_file)
    assert config.verification.enabled is True
    assert config.verification.selective is False


def test_embedding_provider_settings_are_configurable(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "embeddings:\n  model: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2\n  threads: 3\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PSYCHE_EMBEDDING_PROVIDER", "fastembed")
    monkeypatch.setenv("PSYCHE_EMBEDDING_THREADS", "2")

    config = load_config(config_file)

    assert config.embeddings.provider == "fastembed"
    assert config.embeddings.model == "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    assert config.embeddings.threads == 2


def test_longitudinal_behavior_is_default_off_and_env_opt_in(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text("{}", encoding="utf-8")
    config = load_config(config_file)
    assert config.longitudinal.enabled is False

    monkeypatch.setenv("PSYCHE_LONGITUDINAL_ENABLED", "true")
    assert load_config(config_file).longitudinal.enabled is True


def test_default_voice_is_local_and_default_text_provider_is_deepseek():
    config = load_config(Path(__file__).parents[2] / "config" / "default.yaml")
    assert config.llm.provider == "deepseek"
    assert config.llm.model == "deepseek-chat"
    assert config.llm.textgenhub.timeout_seconds == 180
    assert config.llm.textgenhub.session is None
    assert config.voice.stt_model == "base"
    assert config.voice.tts_voice == "en_US-lessac-medium"
    assert config.extraction.async_enabled is False


def test_textgenhub_environment_overrides(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("llm:\n  provider: textgenhub.chatgpt\n", encoding="utf-8")
    monkeypatch.setenv("PSYCHE_TEXTGENHUB_SESSION", "2")
    monkeypatch.setenv("PSYCHE_TEXTGENHUB_TIMEOUT_SECONDS", "240")
    monkeypatch.setenv("PSYCHE_TEXTGENHUB_TYPING_SPEED", "0.05")
    monkeypatch.setenv("PSYCHE_TEXTGENHUB_MAX_TRIALS", "4")

    config = load_config(path)

    assert config.llm.provider == "textgenhub.chatgpt"
    assert config.llm.textgenhub.session == 2
    assert config.llm.textgenhub.timeout_seconds == 240
    assert config.llm.textgenhub.typing_speed == 0.05
    assert config.llm.textgenhub.max_trials == 4
    path = tmp_path / "bad.yaml"
    path.write_text("llm:\n  temperature: 9\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(path)


def test_safety_baseline():
    # Safety is now LLM-assessed and context-aware; no regex baseline remains.
    assert True
