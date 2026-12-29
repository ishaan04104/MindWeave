"""Deterministic retrieval advisor.

Numerical questions stay on the analytics path. The advisor only recommends a
retrieval baseline; it never grants access, sends data to a model or embeds
content.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from mindweave.retrieval.search import RetrievalStrategy

_NUMBER_RE = re.compile(
    r"\b(?:how many|count|sum|average|mean|total|rate|percent|revenue|salary)\b"
)
_IDENTIFIER_RE = re.compile(r"\b[A-Z]{1,8}[-_]\d{2,}\b|\b[A-Z]\d{2,}\b")


@dataclass(frozen=True, slots=True)
class RetrievalAdvice:
    intent: str
    recommended_strategy: RetrievalStrategy | None
    reason: str
    alternatives: tuple[RetrievalStrategy, ...]
    index_fields: tuple[str, ...]


def advise(question: str) -> RetrievalAdvice:
    """Recommend a tested baseline from the query shape."""
    stripped = question.strip()
    if _NUMBER_RE.search(stripped.casefold()):
        return RetrievalAdvice(
            intent="analytics",
            recommended_strategy=None,
            reason="Numerical questions require typed tables and the analytics path.",
            alternatives=(),
            index_fields=("identifiers", "dates"),
        )
    if _IDENTIFIER_RE.search(stripped):
        return RetrievalAdvice(
            intent="exact_lookup",
            recommended_strategy=RetrievalStrategy.EXACT_FIELD,
            reason="An identifier or error code is present; preserve exact punctuation first.",
            alternatives=(RetrievalStrategy.BM25, RetrievalStrategy.HYBRID),
            index_fields=("identifiers", "dates", "codes"),
        )
    lowered = stripped.casefold()
    if lowered.startswith(("why ", "how do ", "explain ", "what causes ")):
        return RetrievalAdvice(
            intent="semantic_explanation",
            recommended_strategy=RetrievalStrategy.SEMANTIC,
            reason="Explanatory phrasing benefits from spelling-tolerant local similarity.",
            alternatives=(RetrievalStrategy.BM25, RetrievalStrategy.HYBRID),
            index_fields=("redacted_description", "resolution"),
        )
    return RetrievalAdvice(
        intent="document_lookup",
        recommended_strategy=RetrievalStrategy.HYBRID,
        reason="Hybrid lexical and character similarity is the safe default for document lookup.",
        alternatives=(RetrievalStrategy.BM25, RetrievalStrategy.TFIDF, RetrievalStrategy.RERANK),
        index_fields=("redacted_text", "headings", "identifiers"),
    )
