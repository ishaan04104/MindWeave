"""Reproducible six-way retrieval benchmark metrics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from mindweave.retrieval.search import RetrievalChunk, RetrievalStrategy, search_chunks


@dataclass(frozen=True, slots=True)
class BenchmarkCase:
    query: str
    relevant_chunk_ids: frozenset[str]


def _metrics(ranked_ids: list[str], relevant: frozenset[str], top_k: int) -> dict[str, float]:
    hits = [
        index for index, chunk_id in enumerate(ranked_ids[:top_k], start=1) if chunk_id in relevant
    ]
    hit_count = len(hits)
    recall = hit_count / len(relevant) if relevant else 0.0
    precision = hit_count / top_k if top_k else 0.0
    reciprocal_rank = 1 / hits[0] if hits else 0.0
    dcg = sum(1 / math.log2(index + 1) for index in hits)
    ideal_hits = min(len(relevant), top_k)
    idcg = sum(1 / math.log2(index + 1) for index in range(1, ideal_hits + 1))
    return {
        "recall_at_k": recall,
        "precision_at_k": precision,
        "hit_rate": 1.0 if hits else 0.0,
        "mrr": reciprocal_rank,
        "ndcg_at_k": dcg / idcg if idcg else 0.0,
    }


def run_benchmark(
    chunks: list[RetrievalChunk],
    cases: list[BenchmarkCase],
    *,
    top_k: int = 5,
) -> dict[str, Any]:
    """Run all six strategies over frozen relevance labels."""
    if not cases:
        raise ValueError("At least one benchmark case is required")
    if not 1 <= top_k <= 20:
        raise ValueError("top_k must be between 1 and 20")
    reports: dict[str, Any] = {}
    for strategy in RetrievalStrategy:
        values = [
            _metrics(
                [
                    item.chunk.chunk_id
                    for item in search_chunks(case.query, chunks, strategy=strategy, top_k=top_k)
                ],
                case.relevant_chunk_ids,
                top_k,
            )
            for case in cases
        ]
        reports[strategy.value] = {
            metric: sum(value[metric] for value in values) / len(values) for metric in values[0]
        }
    return {"top_k": top_k, "case_count": len(cases), "strategies": reports}
