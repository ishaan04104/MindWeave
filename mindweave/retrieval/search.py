"""Small, deterministic local retrieval baselines for Phase 06.

This module intentionally avoids a resident embedding model on the 8 GB
profile. ``semantic`` is a character n-gram cosine baseline, useful for
spelling variants but explicitly not presented as a neural embedding. The six
strategies can therefore be benchmarked without network access or model
downloads.
"""

from __future__ import annotations

import enum
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

_TOKEN_RE = re.compile(r"[a-z0-9_]+(?:-[a-z0-9_]+)*", re.IGNORECASE)
_NGRAM_SIZE = 3
_RRF_CONSTANT = 60


class RetrievalStrategy(enum.StrEnum):
    EXACT_FIELD = "exact_field"
    BM25 = "bm25"
    TFIDF = "tfidf"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"
    RERANK = "rerank"


@dataclass(frozen=True, slots=True)
class RetrievalChunk:
    """Indexable text with a stable source coordinate."""

    chunk_id: str
    text: str
    table_id: str
    dataset_name: str
    table_name: str
    version: int
    row_number: int
    column_name: str
    chunk_start: int
    chunk_end: int
    locator: dict[str, str | int]


@dataclass(frozen=True, slots=True)
class RankedChunk:
    chunk: RetrievalChunk
    score: float


def tokenize(text: str) -> list[str]:
    """Tokenise identifiers without discarding punctuation inside error codes."""
    return [token.casefold() for token in _TOKEN_RE.findall(text)]


def _char_ngrams(text: str) -> Counter[str]:
    compact = f"  {text.casefold()}  "
    return Counter(compact[index : index + _NGRAM_SIZE] for index in range(len(compact) - 2))


def _cosine(left: Counter[str], right: Counter[str]) -> float:
    if not left or not right:
        return 0.0
    dot = sum(value * right.get(key, 0) for key, value in left.items())
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    return dot / (left_norm * right_norm) if left_norm and right_norm else 0.0


def _sort(
    scores: dict[str, float], chunks: dict[str, RetrievalChunk], top_k: int
) -> list[RankedChunk]:
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return [
        RankedChunk(chunk=chunks[chunk_id], score=score)
        for chunk_id, score in ranked[:top_k]
        if score > 0
    ]


def _bm25(query: str, chunks: Iterable[RetrievalChunk], top_k: int) -> list[RankedChunk]:
    items = list(chunks)
    query_tokens = tokenize(query)
    if not items or not query_tokens:
        return []
    tokenised = {chunk.chunk_id: tokenize(chunk.text) for chunk in items}
    document_frequency: Counter[str] = Counter(
        token for values in tokenised.values() for token in set(values)
    )
    average_length = sum(len(values) for values in tokenised.values()) / len(items)
    scores: dict[str, float] = {}
    for chunk in items:
        values = tokenised[chunk.chunk_id]
        frequencies = Counter(values)
        score = 0.0
        for token in query_tokens:
            frequency = frequencies.get(token, 0)
            if not frequency:
                continue
            idf = math.log1p(
                (len(items) - document_frequency[token] + 0.5) / (document_frequency[token] + 0.5)
            )
            denominator = frequency + 1.2 * (1 - 0.75 + 0.75 * len(values) / max(average_length, 1))
            score += idf * (frequency * 2.2) / denominator
        if score:
            scores[chunk.chunk_id] = score
    return _sort(scores, {chunk.chunk_id: chunk for chunk in items}, top_k)


def _tfidf(query: str, chunks: Iterable[RetrievalChunk], top_k: int) -> list[RankedChunk]:
    items = list(chunks)
    if not items:
        return []
    query_vector = _char_ngrams(query)
    vectors = {chunk.chunk_id: _char_ngrams(chunk.text) for chunk in items}
    return _sort(
        {chunk_id: _cosine(query_vector, vector) for chunk_id, vector in vectors.items()},
        {chunk.chunk_id: chunk for chunk in items},
        top_k,
    )


def _exact_field(query: str, chunks: Iterable[RetrievalChunk], top_k: int) -> list[RankedChunk]:
    query_text = query.casefold().strip()
    query_tokens = set(tokenize(query))
    scores: dict[str, float] = {}
    lookup = {chunk.chunk_id: chunk for chunk in chunks}
    for chunk in lookup.values():
        text = chunk.text.casefold()
        tokens = set(tokenize(text))
        score = (4.0 if query_text and query_text in text else 0.0) + len(
            query_tokens & tokens
        ) * 2.0
        if score:
            scores[chunk.chunk_id] = score
    return _sort(scores, lookup, top_k)


def _rrf(
    *rankings: list[RankedChunk], chunks: dict[str, RetrievalChunk], top_k: int
) -> list[RankedChunk]:
    scores: defaultdict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item.chunk.chunk_id] += 1 / (_RRF_CONSTANT + rank)
    return _sort(dict(scores), chunks, top_k)


def search_chunks(
    query: str,
    chunks: Iterable[RetrievalChunk],
    *,
    strategy: RetrievalStrategy,
    top_k: int = 5,
) -> list[RankedChunk]:
    """Run one of six deterministic retrieval baselines."""
    items = list(chunks)
    lookup = {chunk.chunk_id: chunk for chunk in items}
    if strategy is RetrievalStrategy.EXACT_FIELD:
        return _exact_field(query, items, top_k)
    if strategy is RetrievalStrategy.BM25:
        return _bm25(query, items, top_k)
    if strategy is RetrievalStrategy.TFIDF:
        return _tfidf(query, items, top_k)
    if strategy is RetrievalStrategy.SEMANTIC:
        return _tfidf(query, items, top_k)
    bm25 = _bm25(query, items, max(top_k, 30))
    semantic = _tfidf(query, items, max(top_k, 30))
    hybrid = _rrf(bm25, semantic, chunks=lookup, top_k=max(top_k, 30))
    if strategy is RetrievalStrategy.HYBRID:
        return hybrid[:top_k]
    rerank_candidates = {item.chunk.chunk_id: item.chunk for item in hybrid}
    exact = _exact_field(query, rerank_candidates.values(), len(rerank_candidates))
    exact_scores = {item.chunk.chunk_id: item.score for item in exact}
    reranked = {
        item.chunk.chunk_id: item.score + exact_scores.get(item.chunk.chunk_id, 0.0) * 0.05
        for item in hybrid
    }
    return _sort(reranked, rerank_candidates, top_k)


def all_strategies() -> tuple[RetrievalStrategy, ...]:
    """Return the frozen six-way benchmark order."""
    return tuple(RetrievalStrategy)
