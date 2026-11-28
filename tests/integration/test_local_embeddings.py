import os
from pathlib import Path

import pytest

from psyche.memory.embeddings import FastEmbedLocalProvider, cosine_similarity


@pytest.mark.skipif(
    os.environ.get("PSYCHE_RUN_LOCAL_EMBEDDING_TESTS") != "1",
    reason="Downloads/runs the local multilingual model only when explicitly enabled",
)
def test_real_multilingual_model_matches_synthetic_english_and_hungarian_paraphrases(tmp_path):
    cache = Path(os.environ.get("PSYCHE_EMBEDDING_CACHE_DIR", tmp_path / "model-cache"))
    provider = FastEmbedLocalProvider(cache_dir=cache, threads=2)
    english = provider.embed("I feel anxious before work meetings.")
    hungarian = provider.embed("Szorongok a munkahelyi megbeszélések előtt.")
    unrelated = provider.embed("I enjoy baking sourdough bread on weekends.")

    cross_language = cosine_similarity(english, hungarian)
    unrelated_score = cosine_similarity(english, unrelated)
    assert len(english) == 384
    assert cross_language > 0.45
    assert cross_language > unrelated_score + 0.15
