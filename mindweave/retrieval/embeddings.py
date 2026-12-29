"""Embedding model catalog, local TF-IDF dense hashing, and HTTP adapters.

Supports zero-dependency local embeddings (``local_tfidf``) as well as live
embedding endpoints on Ollama, Google AI Studio (Gemini), Hugging Face
Inference Providers, and any OpenAI-compatible ``/embeddings`` server.
"""

from __future__ import annotations

import enum
import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

import httpx
import numpy as np
from numpy.typing import NDArray

LOCAL_EMBEDDING_DIM = 384
_WORD_RE = re.compile(r"[a-z0-9_]+(?:-[a-z0-9_]+)*", re.IGNORECASE)


class EmbeddingProvider(enum.StrEnum):
    LOCAL_TFIDF = "local_tfidf"
    OLLAMA = "ollama"
    GOOGLE = "google"
    HUGGINGFACE = "huggingface"
    OPENAI_COMPATIBLE = "openai_compatible"


@dataclass(frozen=True, slots=True)
class EmbeddingModelSpec:
    provider: EmbeddingProvider
    default_model: str
    default_url: str
    local: bool
    requires_api_key: bool
    models: tuple[str, ...]
    description: str


EMBEDDING_PROVIDER_SPECS: dict[EmbeddingProvider, EmbeddingModelSpec] = {
    EmbeddingProvider.LOCAL_TFIDF: EmbeddingModelSpec(
        provider=EmbeddingProvider.LOCAL_TFIDF,
        default_model="tfidf-hash-v1",
        default_url="local://in-process",
        local=True,
        requires_api_key=False,
        models=("tfidf-hash-v1",),
        description="Deterministic 384-dim offline word & char n-gram vector baseline.",
    ),
    EmbeddingProvider.OLLAMA: EmbeddingModelSpec(
        provider=EmbeddingProvider.OLLAMA,
        default_model="nomic-embed-text",
        default_url="http://127.0.0.1:11434",
        local=True,
        requires_api_key=False,
        models=(
            "nomic-embed-text",
            "mxbai-embed-large",
            "bge-m3",
            "all-minilm",
            "snowflake-arctic-embed",
            "bge-large",
            "qwen3-embedding",
        ),
        description="Local neural embeddings served by Ollama (/api/embed).",
    ),
    EmbeddingProvider.GOOGLE: EmbeddingModelSpec(
        provider=EmbeddingProvider.GOOGLE,
        default_model="gemini-embedding-001",
        default_url="https://generativelanguage.googleapis.com/v1beta",
        local=False,
        requires_api_key=True,
        models=("gemini-embedding-001", "text-embedding-004"),
        description="Google AI Studio embeddings using your saved Google API key.",
    ),
    EmbeddingProvider.HUGGINGFACE: EmbeddingModelSpec(
        provider=EmbeddingProvider.HUGGINGFACE,
        default_model="BAAI/bge-small-en-v1.5",
        default_url="https://router.huggingface.co/hf-inference/models",
        local=False,
        requires_api_key=True,
        models=(
            "BAAI/bge-small-en-v1.5",
            "BAAI/bge-base-en-v1.5",
            "BAAI/bge-large-en-v1.5",
            "BAAI/bge-m3",
            "sentence-transformers/all-MiniLM-L6-v2",
            "sentence-transformers/all-mpnet-base-v2",
            "intfloat/multilingual-e5-large",
        ),
        description="Hugging Face feature-extraction embeddings using your HF token.",
    ),
    EmbeddingProvider.OPENAI_COMPATIBLE: EmbeddingModelSpec(
        provider=EmbeddingProvider.OPENAI_COMPATIBLE,
        default_model="text-embedding-3-small",
        default_url="https://api.openai.com/v1",
        local=False,
        requires_api_key=True,
        models=(
            "text-embedding-3-small",
            "text-embedding-3-large",
            "text-embedding-ada-002",
        ),
        description="Any OpenAI-compatible POST /embeddings endpoint.",
    ),
}


class EmbeddingError(RuntimeError):
    """An embedding provider failed to compute vectors."""


def normalize_vector(vec: NDArray[np.float32]) -> NDArray[np.float32]:
    norm = float(np.linalg.norm(vec))
    if norm > 0.0 and math.isfinite(norm):
        return (vec / norm).astype(np.float32)
    return vec.astype(np.float32)


def pack_vector(vec: NDArray[np.float32] | list[float]) -> bytes:
    arr = normalize_vector(np.asarray(vec, dtype=np.float32))
    return arr.astype("<f4", copy=False).tobytes()


def unpack_vector(blob: bytes, dim: int) -> NDArray[np.float32]:
    arr = np.frombuffer(blob, dtype="<f4")
    if dim and arr.size != dim:
        raise EmbeddingError(f"Stored vector dimension mismatch: expected {dim}, got {arr.size}")
    return arr.astype(np.float32, copy=False)


def cosine_scores(
    query_vector: NDArray[np.float32],
    document_matrix: NDArray[np.float32],
) -> NDArray[np.float32]:
    """Compute cosine similarities for L2-normalised vectors (clipped to [0, 1] optionally)."""
    if document_matrix.size == 0:
        return np.zeros((0,), dtype=np.float32)
    q = normalize_vector(query_vector)
    norms = np.linalg.norm(document_matrix, axis=1, keepdims=True)
    safe_norms = np.where(norms > 0, norms, 1.0)
    normalized = document_matrix / safe_norms
    scores: NDArray[np.float32] = (normalized @ q).astype(np.float32)
    return scores


def _feature_tokens(text: str) -> Counter[str]:
    lowered = text.casefold()
    words = _WORD_RE.findall(lowered)
    counts: Counter[str] = Counter()
    for word in words:
        counts[f"w:{word}"] += 2.0  # type: ignore[assignment]
    # Word bigrams help short phrases match.
    for i in range(len(words) - 1):
        counts[f"b:{words[i]}_{words[i + 1]}"] += 1.5  # type: ignore[assignment]
    compact = f"  {lowered}  "
    for i in range(max(0, len(compact) - 2)):
        counts[f"c:{compact[i : i + 3]}"] += 0.35  # type: ignore[assignment]
    return counts


def _hash_feature(feature: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    raw = int.from_bytes(digest[:4], "little")
    index = raw % dim
    sign = 1.0 if (digest[4] & 1) == 0 else -1.0
    return index, sign


def embed_local_tfidf(
    texts: list[str],
    *,
    dim: int = LOCAL_EMBEDDING_DIM,
    corpus_texts: list[str] | None = None,
) -> list[NDArray[np.float32]]:
    """Deterministic sub-linear TF-IDF signed random-projection dense embedding."""
    if not texts:
        return []
    df_source = corpus_texts if corpus_texts is not None else texts
    n_docs = max(1, len(df_source))
    doc_freq: Counter[str] = Counter()
    if n_docs > 1:
        for item in df_source:
            for feat in _feature_tokens(item):
                doc_freq[feat] += 1

    vectors: list[NDArray[np.float32]] = []
    for text in texts:
        vec = np.zeros(dim, dtype=np.float32)
        features = _feature_tokens(text)
        for feat, tf in features.items():
            weight = 1.0 + math.log(max(tf, 1e-6))
            if n_docs > 1:
                df = doc_freq.get(feat, 0)
                idf = math.log((n_docs + 1.0) / (df + 1.0)) + 1.0
                weight *= idf
            idx, sign = _hash_feature(feat, dim)
            vec[idx] += np.float32(sign * weight)
        vectors.append(normalize_vector(vec))
    return vectors


def _embed_error(provider: EmbeddingProvider, exc: Exception) -> str:
    if isinstance(exc, httpx.ConnectError):
        if provider is EmbeddingProvider.OLLAMA:
            return (
                "Cannot reach Ollama for embeddings. Start `ollama serve` and ensure the "
                "embedding model is pulled (e.g. `ollama pull nomic-embed-text`)."
            )
        return f"Cannot connect to {provider.value} embedding endpoint."
    if isinstance(exc, httpx.TimeoutException):
        return f"{provider.value} embedding request timed out. Try again."
    if isinstance(exc, httpx.HTTPStatusError):
        return (
            f"{provider.value} embeddings returned HTTP {exc.response.status_code}: "
            f"{exc.response.text[:300]}"
        )
    return f"{provider.value} returned an invalid embedding response."


def embed_texts(
    provider: EmbeddingProvider,
    model: str,
    texts: list[str],
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    batch_size: int = 32,
    corpus_texts: list[str] | None = None,
) -> list[NDArray[np.float32]]:
    """Compute L2-normalised float32 embeddings for ``texts`` via the chosen provider."""
    if not texts:
        return []
    if provider is EmbeddingProvider.LOCAL_TFIDF:
        return embed_local_tfidf(texts, corpus_texts=corpus_texts)

    spec = EMBEDDING_PROVIDER_SPECS[provider]
    url = (base_url or spec.default_url).rstrip("/")
    if spec.requires_api_key and not api_key:
        raise EmbeddingError(
            f"{provider.value} embeddings require an API key configured in Models & APIs"
        )

    timeout = httpx.Timeout(90.0, connect=8.0)
    results: list[NDArray[np.float32]] = []
    with httpx.Client(timeout=timeout) as client:
        for start in range(0, len(texts), max(1, batch_size)):
            batch = texts[start : start + batch_size]
            try:
                if provider is EmbeddingProvider.OLLAMA:
                    response = client.post(
                        f"{url}/api/embed",
                        json={"model": model, "input": batch},
                    )
                    if response.status_code == 404:
                        # Older Ollama fallback: single-text endpoint.
                        for text in batch:
                            single = client.post(
                                f"{url}/api/embeddings",
                                json={"model": model, "prompt": text},
                            )
                            single.raise_for_status()
                            emb = single.json().get("embedding")
                            if not isinstance(emb, list) or not emb:
                                raise EmbeddingError("Ollama returned an empty embedding")
                            results.append(normalize_vector(np.asarray(emb, dtype=np.float32)))
                        continue
                    response.raise_for_status()
                    raw_list = response.json().get("embeddings")
                    if not isinstance(raw_list, list) or len(raw_list) != len(batch):
                        raise EmbeddingError("Ollama /api/embed returned unexpected vector count")
                    for raw in raw_list:
                        results.append(normalize_vector(np.asarray(raw, dtype=np.float32)))

                elif provider is EmbeddingProvider.GOOGLE:
                    clean_model = model.removeprefix("models/")
                    response = client.post(
                        f"{url}/models/{clean_model}:batchEmbedContents",
                        headers={"x-goog-api-key": api_key or ""},
                        json={
                            "requests": [
                                {
                                    "model": f"models/{clean_model}",
                                    "content": {"parts": [{"text": text}]},
                                }
                                for text in batch
                            ]
                        },
                    )
                    response.raise_for_status()
                    raw_embeddings = response.json().get("embeddings")
                    if not isinstance(raw_embeddings, list) or len(raw_embeddings) != len(batch):
                        raise EmbeddingError(
                            "Google batchEmbedContents returned unexpected vector count"
                        )
                    for item in raw_embeddings:
                        values = item.get("values") if isinstance(item, dict) else None
                        if not isinstance(values, list) or not values:
                            raise EmbeddingError("Google returned an empty embedding vector")
                        results.append(normalize_vector(np.asarray(values, dtype=np.float32)))

                elif provider is EmbeddingProvider.HUGGINGFACE:
                    # Support either router HF feature-extraction or OpenAI-compatible URL.
                    if url.endswith("/v1") or url.endswith("/openai/v1"):
                        response = client.post(
                            f"{url}/embeddings",
                            headers={"Authorization": f"Bearer {api_key}"},
                            json={"model": model, "input": batch},
                        )
                        response.raise_for_status()
                        data = response.json().get("data", [])
                        ordered = sorted(data, key=lambda item: item.get("index", 0))
                        for item in ordered:
                            results.append(
                                normalize_vector(np.asarray(item["embedding"], dtype=np.float32))
                            )
                    else:
                        endpoint = f"{url}/{model}/pipeline/feature-extraction"
                        response = client.post(
                            endpoint,
                            headers={"Authorization": f"Bearer {api_key}"},
                            json={"inputs": batch, "options": {"wait_for_model": True}},
                        )
                        response.raise_for_status()
                        payload: Any = response.json()
                        if not isinstance(payload, list) or len(payload) != len(batch):
                            raise EmbeddingError("Hugging Face returned unexpected embedding shape")
                        for row in payload:
                            arr = np.asarray(row, dtype=np.float32)
                            if arr.ndim == 2:
                                arr = arr.mean(axis=0)
                            results.append(normalize_vector(arr))

                else:  # OPENAI_COMPATIBLE
                    response = client.post(
                        f"{url}/embeddings",
                        headers={"Authorization": f"Bearer {api_key}"},
                        json={"model": model, "input": batch},
                    )
                    response.raise_for_status()
                    data = response.json().get("data", [])
                    ordered = sorted(data, key=lambda item: item.get("index", 0))
                    if len(ordered) != len(batch):
                        raise EmbeddingError("Embedding endpoint returned unexpected vector count")
                    for item in ordered:
                        results.append(
                            normalize_vector(np.asarray(item["embedding"], dtype=np.float32))
                        )
            except EmbeddingError:
                raise
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                raise EmbeddingError(_embed_error(provider, exc)) from exc
    return results


def discover_embedding_models(
    provider: EmbeddingProvider,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
) -> list[str]:
    """Return available embedding model IDs for the given provider."""
    spec = EMBEDDING_PROVIDER_SPECS[provider]
    if provider is EmbeddingProvider.LOCAL_TFIDF:
        return list(spec.models)
    if provider is EmbeddingProvider.HUGGINGFACE:
        return list(spec.models)
    url = (base_url or spec.default_url).rstrip("/")
    headers = (
        {"x-goog-api-key": api_key or ""}
        if provider is EmbeddingProvider.GOOGLE
        else {"Authorization": f"Bearer {api_key}"}
        if api_key
        else {}
    )
    found: set[str] = set()
    try:
        with httpx.Client(timeout=20) as client:
            page = ""
            while True:
                path = "api/tags" if provider is EmbeddingProvider.OLLAMA else "models"
                response = client.get(
                    f"{url}/{path}",
                    headers=headers,
                    params={"pageToken": page} if page else {},
                )
                response.raise_for_status()
                data = response.json()
                if provider is EmbeddingProvider.OLLAMA:
                    all_models = [item["name"] for item in data.get("models", [])]
                    embed_hints = ("embed", "minilm", "bge", "e5", "snowflake-arctic-embed")
                    preferred = [m for m in all_models if any(h in m.lower() for h in embed_hints)]
                    found.update(preferred if preferred else all_models)
                elif provider is EmbeddingProvider.GOOGLE:
                    found.update(
                        item["name"].removeprefix("models/")
                        for item in data.get("models", [])
                        if "embedContent" in item.get("supportedGenerationMethods", [])
                    )
                else:
                    found.update(
                        item["id"] for item in data.get("data", []) if "embed" in item["id"].lower()
                    )
                page = data.get("nextPageToken", "") if provider is EmbeddingProvider.GOOGLE else ""
                if not page:
                    break
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise EmbeddingError(_embed_error(provider, exc)) from exc
    return sorted(found) if found else list(spec.models)
