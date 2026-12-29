"""Deterministic lexical, dense-semantic, and hybrid RRF retrieval engine.

Supports:
- ``exact_field``: exact substring and identifier token matching
- ``bm25``: Okapi BM25 lexical scoring with configurable k1/b
- ``tfidf``: IDF-weighted word & character n-gram cosine similarity
- ``semantic``: cosine similarity over real neural or local TF-IDF dense vectors
- ``hybrid``: weighted Reciprocal Rank Fusion (RRF) combining BM25 + semantic
- ``rerank``: hybrid RRF followed by exact-phrase & coverage reranking

Every result includes both the raw score and a normalised ``confidence`` in
``[0.0, 1.0]`` plus lexical/semantic rank diagnostics for explainable RAG.
"""

from __future__ import annotations

import enum
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

_TOKEN_RE = re.compile(r"[a-z0-9_]+(?:-[a-z0-9_]+)*", re.IGNORECASE)
_NGRAM_SIZE = 3
_DEFAULT_RRF_CONSTANT = 60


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
    heading: str | None = None


@dataclass(frozen=True, slots=True)
class RankedChunk:
    chunk: RetrievalChunk
    score: float
    confidence: float = 0.0
    lexical_score: float | None = None
    semantic_score: float | None = None
    lexical_rank: int | None = None
    semantic_rank: int | None = None


def tokenize(text: str) -> list[str]:
    """Tokenise identifiers without discarding punctuation inside error codes."""
    return [token.casefold() for token in _TOKEN_RE.findall(text)]


def _char_ngrams(text: str) -> Counter[str]:
    compact = f"  {text.casefold()}  "
    return Counter(compact[index : index + _NGRAM_SIZE] for index in range(len(compact) - 2))


def _cosine_sparse(left: Counter[str], right: Counter[str]) -> float:
    if not left or not right:
        return 0.0
    dot = sum(value * right.get(key, 0.0) for key, value in left.items())
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    return dot / (left_norm * right_norm) if left_norm and right_norm else 0.0


def _clamp01(value: float) -> float:
    if math.isnan(value):
        return 0.0
    return max(0.0, min(1.0, value))


def _saturate(score: float, midpoint: float) -> float:
    if score <= 0.0:
        return 0.0
    return _clamp01(score / (score + midpoint))


def _bm25(
    query: str,
    items: list[RetrievalChunk],
    top_k: int,
    *,
    k1: float = 1.2,
    b: float = 0.75,
) -> list[RankedChunk]:
    query_tokens = tokenize(query)
    if not items or not query_tokens:
        return []
    lookup = {chunk.chunk_id: chunk for chunk in items}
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
            denominator = frequency + k1 * (1 - b + b * len(values) / max(average_length, 1.0))
            score += idf * (frequency * (k1 + 1.0)) / denominator
        if score > 0.0:
            scores[chunk.chunk_id] = score
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]
    return [
        RankedChunk(
            chunk=lookup[chunk_id],
            score=score,
            confidence=round(_saturate(score, midpoint=2.5), 6),
            lexical_score=round(score, 6),
            lexical_rank=rank,
        )
        for rank, (chunk_id, score) in enumerate(ranked, start=1)
    ]


def _tfidf(query: str, items: list[RetrievalChunk], top_k: int) -> list[RankedChunk]:
    if not items:
        return []
    lookup = {chunk.chunk_id: chunk for chunk in items}
    query_ngrams = _char_ngrams(query)
    doc_vectors = {chunk.chunk_id: _char_ngrams(chunk.text) for chunk in items}
    n_docs = len(items)
    df: Counter[str] = Counter()
    for vec in doc_vectors.values():
        for key in vec:
            df[key] += 1

    def _weight(vec: Counter[str]) -> Counter[str]:
        return Counter(
            {
                key: (1.0 + math.log(count)) * (math.log((n_docs + 1.0) / (df[key] + 1.0)) + 1.0)
                for key, count in vec.items()
            }
        )

    q_weighted = _weight(query_ngrams)
    scores: dict[str, float] = {}
    for chunk_id, vec in doc_vectors.items():
        score = _cosine_sparse(q_weighted, _weight(vec))
        if score > 0.0:
            scores[chunk_id] = score
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]
    return [
        RankedChunk(
            chunk=lookup[chunk_id],
            score=score,
            confidence=round(_clamp01(score), 6),
            semantic_score=round(score, 6),
            semantic_rank=rank,
        )
        for rank, (chunk_id, score) in enumerate(ranked, start=1)
    ]


def _dense_semantic(
    items: list[RetrievalChunk],
    dense_scores: Mapping[str, float],
    top_k: int,
) -> list[RankedChunk]:
    if not items:
        return []
    lookup = {chunk.chunk_id: chunk for chunk in items}
    filtered = [
        (chunk_id, float(score))
        for chunk_id, score in dense_scores.items()
        if chunk_id in lookup and float(score) > 0.0
    ]
    ranked = sorted(filtered, key=lambda item: (-item[1], item[0]))[:top_k]
    return [
        RankedChunk(
            chunk=lookup[chunk_id],
            score=score,
            confidence=round(_clamp01(score), 6),
            semantic_score=round(score, 6),
            semantic_rank=rank,
        )
        for rank, (chunk_id, score) in enumerate(ranked, start=1)
    ]


def _exact_field(query: str, items: list[RetrievalChunk], top_k: int) -> list[RankedChunk]:
    query_text = query.casefold().strip()
    query_tokens = set(tokenize(query))
    lookup = {chunk.chunk_id: chunk for chunk in items}
    scores: dict[str, float] = {}
    max_possible = (4.0 if query_text else 0.0) + max(len(query_tokens), 1) * 2.0
    for chunk in items:
        text = chunk.text.casefold()
        tokens = set(tokenize(text))
        overlap = len(query_tokens & tokens)
        score = (4.0 if query_text and query_text in text else 0.0) + overlap * 2.0
        if score > 0.0:
            scores[chunk.chunk_id] = score
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]
    return [
        RankedChunk(
            chunk=lookup[chunk_id],
            score=score,
            confidence=round(_clamp01(score / max_possible), 6),
            lexical_score=round(score, 6),
            lexical_rank=rank,
        )
        for rank, (chunk_id, score) in enumerate(ranked, start=1)
    ]


def _rrf_fuse(
    lexical: list[RankedChunk],
    semantic: list[RankedChunk],
    *,
    lookup: dict[str, RetrievalChunk],
    top_k: int,
    rrf_k: int = _DEFAULT_RRF_CONSTANT,
    lexical_weight: float = 0.5,
    semantic_weight: float = 0.5,
) -> list[RankedChunk]:
    k = max(1, rrf_k)
    w_lex = max(0.0, lexical_weight)
    w_sem = max(0.0, semantic_weight)
    total_weight = w_lex + w_sem
    if total_weight == 0.0:
        w_lex = w_sem = 0.5
        total_weight = 1.0
    norm_lex = w_lex / total_weight
    norm_sem = w_sem / total_weight

    rrf_scores: defaultdict[str, float] = defaultdict(float)
    lex_map: dict[str, RankedChunk] = {}
    sem_map: dict[str, RankedChunk] = {}

    for rank, item in enumerate(lexical, start=1):
        cid = item.chunk.chunk_id
        rrf_scores[cid] += norm_lex * (1.0 / (k + rank))
        lex_map[cid] = item

    for rank, item in enumerate(semantic, start=1):
        cid = item.chunk.chunk_id
        rrf_scores[cid] += norm_sem * (1.0 / (k + rank))
        sem_map[cid] = item

    max_rrf = 1.0 / (k + 1.0)
    ranked = sorted(rrf_scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]
    results: list[RankedChunk] = []
    for chunk_id, score in ranked:
        if score <= 0.0:
            continue
        lex_item = lex_map.get(chunk_id)
        sem_item = sem_map.get(chunk_id)
        results.append(
            RankedChunk(
                chunk=lookup[chunk_id],
                score=score,
                confidence=round(_clamp01(score / max_rrf), 6),
                lexical_score=lex_item.lexical_score if lex_item else None,
                semantic_score=sem_item.semantic_score if sem_item else None,
                lexical_rank=lex_item.lexical_rank if lex_item else None,
                semantic_rank=sem_item.semantic_rank if sem_item else None,
            )
        )
    return results


def _rerank_candidates(
    query: str,
    candidates: list[RankedChunk],
    *,
    top_k: int,
) -> list[RankedChunk]:
    if not candidates:
        return []
    query_lower = query.casefold().strip()
    query_tokens = set(tokenize(query))
    reranked: list[RankedChunk] = []
    for item in candidates:
        text_lower = item.chunk.text.casefold()
        doc_tokens = set(tokenize(text_lower))
        coverage = len(query_tokens & doc_tokens) / max(len(query_tokens), 1)
        exact_phrase = 1.0 if query_lower and query_lower in text_lower else 0.0
        heading_match = (
            1.0
            if item.chunk.heading and (query_tokens & set(tokenize(item.chunk.heading)))
            else 0.0
        )
        # Blend normalized RRF base with lexical precision signals.
        blended_conf = _clamp01(
            item.confidence * 0.55 + coverage * 0.25 + exact_phrase * 0.15 + heading_match * 0.05
        )
        blended_score = item.score + (
            coverage * 0.006 + exact_phrase * 0.008 + heading_match * 0.003
        )
        reranked.append(
            RankedChunk(
                chunk=item.chunk,
                score=blended_score,
                confidence=round(blended_conf, 6),
                lexical_score=item.lexical_score,
                semantic_score=item.semantic_score,
                lexical_rank=item.lexical_rank,
                semantic_rank=item.semantic_rank,
            )
        )
    reranked.sort(key=lambda item: (-item.score, item.chunk.chunk_id))
    return reranked[:top_k]


def _apply_confidence_filter(
    results: list[RankedChunk], min_confidence: float
) -> list[RankedChunk]:
    if min_confidence <= 0.0:
        return results
    return [item for item in results if item.confidence >= min_confidence]


def search_chunks(
    query: str,
    chunks: Iterable[RetrievalChunk],
    *,
    strategy: RetrievalStrategy,
    top_k: int = 5,
    rrf_k: int = _DEFAULT_RRF_CONSTANT,
    per_index_k: int = 30,
    min_confidence: float = 0.0,
    semantic_weight: float = 0.5,
    lexical_weight: float = 0.5,
    dense_scores: Mapping[str, float] | None = None,
    rerank_enabled: bool = False,
) -> list[RankedChunk]:
    """Run one of six retrieval strategies with optional RRF tuning and confidence filter."""
    items = list(chunks)
    lookup = {chunk.chunk_id: chunk for chunk in items}
    candidate_k = max(top_k, per_index_k)

    if strategy is RetrievalStrategy.EXACT_FIELD:
        results = _exact_field(query, items, top_k)
        return _apply_confidence_filter(results, min_confidence)
    if strategy is RetrievalStrategy.BM25:
        results = _bm25(query, items, top_k)
        return _apply_confidence_filter(results, min_confidence)
    if strategy is RetrievalStrategy.TFIDF:
        results = _tfidf(query, items, top_k)
        return _apply_confidence_filter(results, min_confidence)
    if strategy is RetrievalStrategy.SEMANTIC:
        results = (
            _dense_semantic(items, dense_scores, top_k)
            if dense_scores is not None
            else _tfidf(query, items, top_k)
        )
        return _apply_confidence_filter(results, min_confidence)

    lexical = _bm25(query, items, candidate_k)
    semantic = (
        _dense_semantic(items, dense_scores, candidate_k)
        if dense_scores is not None
        else _tfidf(query, items, candidate_k)
    )
    hybrid = _rrf_fuse(
        lexical,
        semantic,
        lookup=lookup,
        top_k=max(top_k, 20),
        rrf_k=rrf_k,
        lexical_weight=lexical_weight,
        semantic_weight=semantic_weight,
    )
    if strategy is RetrievalStrategy.HYBRID and not rerank_enabled:
        return _apply_confidence_filter(hybrid[:top_k], min_confidence)
    reranked = _rerank_candidates(query, hybrid, top_k=top_k)
    return _apply_confidence_filter(reranked, min_confidence)


def all_strategies() -> tuple[RetrievalStrategy, ...]:
    """Return the frozen six-way benchmark order."""
    return tuple(RetrievalStrategy)
