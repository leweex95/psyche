import sys
import types

import pytest

from psyche.memory.embeddings import (
    EmbeddingProviderError,
    FastEmbedLocalProvider,
    cosine_similarity,
    embedding_provider_for,
    normalize,
)


def test_normalize_and_cosine_similarity_are_dimension_safe():
    vector = normalize([3, 4])
    assert vector == pytest.approx([0.6, 0.8])
    assert cosine_similarity(vector, [0.6, 0.8]) == pytest.approx(1.0)
    assert cosine_similarity([1, 0], [0, 1]) == pytest.approx(0.0)
    with pytest.raises(ValueError):
        cosine_similarity([1], [1, 0])
    with pytest.raises(ValueError):
        normalize([0, 0])
    with pytest.raises(ValueError):
        cosine_similarity([float("nan")], [1.0])


def test_fastembed_uses_local_model_and_adds_e5_query_prefix_when_configured(monkeypatch, tmp_path):
    captured = {}

    class FakeTextEmbedding:
        def __init__(self, **kwargs):
            captured["options"] = kwargs

        def query_embed(self, inputs):
            captured.setdefault("query_input", inputs)
            return iter([[3.0, 4.0]])

        def embed(self, inputs):
            captured["input"] = inputs
            return iter([[3.0, 4.0]])

    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=FakeTextEmbedding))
    provider = FastEmbedLocalProvider(cache_dir=tmp_path, threads=2)
    assert provider.embed("synthetic statement") == pytest.approx([0.6, 0.8])
    assert provider.model_id == "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    assert provider.provider_id == "fastembed"
    assert captured["input"] == ["synthetic statement"]
    assert captured["options"]["cache_dir"] == str(tmp_path)
    assert captured["options"]["threads"] == 2
    assert captured["options"]["cuda"] is False
    e5_provider = FastEmbedLocalProvider(model_name="intfloat/multilingual-e5-small")
    e5_provider.embed("synthetic statement")
    assert captured["query_input"] == ["query: synthetic statement"]


def test_fastembed_fails_with_install_guidance_if_optional_dependency_is_absent(monkeypatch):
    monkeypatch.setitem(sys.modules, "fastembed", None)
    with pytest.raises(EmbeddingProviderError, match=r"psyche-support\[embeddings\]"):
        FastEmbedLocalProvider()


def test_factory_rejects_nonlocal_provider_configuration():
    with pytest.raises(EmbeddingProviderError, match="only local 'fastembed'"):
        embedding_provider_for(types.SimpleNamespace(provider="cloud"))
