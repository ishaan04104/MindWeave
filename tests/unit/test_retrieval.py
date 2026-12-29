"""Pure retrieval baselines, advisor and benchmark tests."""

from __future__ import annotations

from mindweave.retrieval.advisor import advise
from mindweave.retrieval.benchmark import BenchmarkCase, run_benchmark
from mindweave.retrieval.search import (
    RetrievalChunk,
    RetrievalStrategy,
    all_strategies,
    search_chunks,
)


def chunks() -> list[RetrievalChunk]:
    return [
        RetrievalChunk(
            chunk_id="a",
            text="Error E402 is caused by a connection timeout.",
            table_id="t",
            dataset_name="manual",
            table_name="pages",
            version=1,
            row_number=0,
            column_name="text",
            chunk_start=0,
            chunk_end=44,
            locator={"page": 1},
        ),
        RetrievalChunk(
            chunk_id="b",
            text="Restart the service after changing the configuration.",
            table_id="t",
            dataset_name="manual",
            table_name="pages",
            version=1,
            row_number=1,
            column_name="text",
            chunk_start=0,
            chunk_end=53,
            locator={"page": 2},
        ),
        RetrievalChunk(
            chunk_id="c",
            text="Connection timeout troubleshooting and retry policy.",
            table_id="t",
            dataset_name="manual",
            table_name="pages",
            version=1,
            row_number=2,
            column_name="text",
            chunk_start=0,
            chunk_end=52,
            locator={"page": 3},
        ),
    ]


def test_advisor_keeps_numerical_questions_on_analytics_path() -> None:
    advice = advise("What is the average salary by department?")
    assert advice.intent == "analytics"
    assert advice.recommended_strategy is None

    exact = advise("Where is error E402 documented?")
    assert exact.recommended_strategy is RetrievalStrategy.EXACT_FIELD


def test_all_six_strategies_are_deterministic_and_rank_relevant_chunk() -> None:
    collection = chunks()
    assert len(all_strategies()) == 6
    for strategy in all_strategies():
        first = search_chunks("E402 connection timeout", collection, strategy=strategy, top_k=2)
        second = search_chunks("E402 connection timeout", collection, strategy=strategy, top_k=2)
        assert [item.chunk.chunk_id for item in first] == [item.chunk.chunk_id for item in second]
        assert first[0].chunk.chunk_id == "a"


def test_benchmark_reports_recall_precision_mrr_and_ndcg() -> None:
    report = run_benchmark(
        chunks(),
        [
            BenchmarkCase("E402", frozenset({"a"})),
            BenchmarkCase("retry timeout", frozenset({"a", "c"})),
        ],
        top_k=2,
    )
    assert report["case_count"] == 2
    assert set(report["strategies"]) == {strategy.value for strategy in all_strategies()}
    assert report["strategies"]["exact_field"]["mrr"] > 0
