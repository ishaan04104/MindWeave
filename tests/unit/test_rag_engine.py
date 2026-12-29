"""Unit tests for chunking, embeddings, hybrid RRF confidence filtering, and baseline ML."""

from __future__ import annotations

import httpx
import numpy as np
import pandas as pd
import pytest

from mindweave.ml.baseline import BaselineMLError, train_baseline
from mindweave.retrieval import embeddings
from mindweave.retrieval.chunking import ChunkingConfig, ChunkingStrategy, chunk_text
from mindweave.retrieval.embeddings import (
    EmbeddingProvider,
    cosine_scores,
    embed_local_tfidf,
    embed_texts,
    pack_vector,
    unpack_vector,
)
from mindweave.retrieval.search import RetrievalChunk, RetrievalStrategy, search_chunks


def test_chunking_strategies_preserve_exact_offsets() -> None:
    sample = (
        "# Refund Policy\nCustomers receive a full refund within 30 days.\n\n"
        "# Security Policy\nAll API tokens must be rotated quarterly.\n\n"
        "---\nFinal note about audit retention for 7 years."
    )
    for strategy in ChunkingStrategy:
        cfg = ChunkingConfig(
            strategy=strategy,
            chunk_size=120,
            chunk_overlap=20,
            delimiter="---",
        )
        segments = chunk_text(sample, cfg)
        assert segments
        for seg in segments:
            assert sample[seg.start : seg.end] == seg.text

    section_segs = chunk_text(sample, ChunkingConfig(strategy=ChunkingStrategy.SECTION))
    assert any(seg.heading == "# Refund Policy" for seg in section_segs)
    assert any(seg.heading == "# Security Policy" for seg in section_segs)

    delim_segs = chunk_text(
        sample,
        ChunkingConfig(
            strategy=ChunkingStrategy.DELIMITER,
            delimiter="---",
            chunk_size=150,
            chunk_overlap=0,
        ),
    )
    assert len(delim_segs) == 2

    page_segs = chunk_text(sample, ChunkingConfig(strategy=ChunkingStrategy.PAGE))
    assert len(page_segs) == 1


def test_local_embeddings_roundtrip_and_cosine() -> None:
    texts = [
        "refund policy for returned orders",
        "authentication password rotation rules",
        "returning damaged goods and refunds",
    ]
    vecs = embed_local_tfidf(texts, corpus_texts=texts)
    assert len(vecs) == 3
    blob = pack_vector(vecs[0])
    restored = unpack_vector(blob, int(vecs[0].size))
    assert np.allclose(vecs[0], restored, atol=1e-5)

    matrix = np.vstack(vecs).astype(np.float32)
    sims = cosine_scores(vecs[0], matrix)
    assert sims[0] == pytest.approx(1.0, abs=1e-4)
    assert sims[2] > sims[1]


def test_ollama_and_google_embedding_http_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    def ollama_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/embed"
        return httpx.Response(200, json={"embeddings": [[3.0, 4.0], [0.0, 1.0]]})

    real_client = httpx.Client
    monkeypatch.setattr(
        embeddings.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(ollama_handler)),
    )
    vecs = embed_texts(
        EmbeddingProvider.OLLAMA,
        "nomic-embed-text",
        ["hello", "world"],
        base_url="http://localhost:11434",
    )
    assert np.allclose(vecs[0], np.array([0.6, 0.8], dtype=np.float32), atol=1e-5)

    def google_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "gkey"
        assert "batchEmbedContents" in request.url.path
        return httpx.Response(200, json={"embeddings": [{"values": [1.0, 0.0]}]})

    monkeypatch.setattr(
        embeddings.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(google_handler)),
    )
    gvecs = embed_texts(
        EmbeddingProvider.GOOGLE,
        "gemini-embedding-001",
        ["hello"],
        api_key="gkey",
    )
    assert gvecs[0].shape == (2,)
    assert float(gvecs[0][0]) == pytest.approx(1.0, abs=1e-5)


def test_hybrid_rrf_respects_weights_and_confidence_threshold() -> None:
    chunks = [
        RetrievalChunk(
            "lex", "E402 connection timeout error", "t", "d", "p", 1, 0, "text", 0, 29, {}
        ),
        RetrievalChunk(
            "sem", "network drop troubleshooting guide", "t", "d", "p", 1, 1, "text", 0, 34, {}
        ),
    ]
    dense_scores = {"lex": 0.2, "sem": 0.95}
    sem_heavy = search_chunks(
        "E402",
        chunks,
        strategy=RetrievalStrategy.HYBRID,
        top_k=2,
        rrf_k=10,
        semantic_weight=10.0,
        lexical_weight=0.2,
        dense_scores=dense_scores,
    )
    assert sem_heavy[0].chunk.chunk_id == "sem"
    assert sem_heavy[0].semantic_rank == 1

    filtered = search_chunks(
        "E402",
        chunks,
        strategy=RetrievalStrategy.SEMANTIC,
        top_k=2,
        min_confidence=0.8,
        dense_scores=dense_scores,
    )
    assert [item.chunk.chunk_id for item in filtered] == ["sem"]


def test_baseline_ml_regression_classification_and_leakage_check() -> None:
    reg_df = pd.DataFrame({"x": list(range(1, 21)), "y": [2 * i + 1 for i in range(1, 21)]})
    res = train_baseline(reg_df, target="y", features=["x"])
    assert res.task == "regression"
    assert res.metrics["r2"] > 0.99

    clf_df = pd.DataFrame(
        {"x": [float(i) for i in range(-10, 10)], "y": [0 if i < 0 else 1 for i in range(-10, 10)]}
    )
    clf = train_baseline(clf_df, target="y", features=["x"])
    assert clf.task == "classification"
    assert "accuracy" in clf.metrics

    with pytest.raises(BaselineMLError, match="leakage"):
        train_baseline(reg_df, target="y", features=["y"])
