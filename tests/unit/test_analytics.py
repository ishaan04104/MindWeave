"""Pure Phase 04 plan, registry and rounding tests."""

from __future__ import annotations

from decimal import Decimal

import pandas as pd
import pytest
from pydantic import ValidationError

from mindweave.analytics.errors import PlanValidationError
from mindweave.analytics.plan import AnalyticsPlan, GroupByStep, JoinStep, ValueType
from mindweave.analytics.registry import AGGREGATIONS, apply_comparison
from mindweave.analytics.rounding import decimal_to_str, quantize_decimal
from mindweave.backend.analytics.sql import _validate_generated_sql, quote_identifier
from mindweave.ingestion.relationships import Cardinality, JoinType


def page_seven_plan() -> AnalyticsPlan:
    return AnalyticsPlan.model_validate(
        {
            "engine": "pandas",
            "dataset": "demo_v1",
            "source": "employees",
            "steps": [
                {
                    "op": "join",
                    "relationship": "12345678-1234-5678-1234-567812345678",
                    "how": "left",
                    "validate": "many_to_one",
                },
                {
                    "op": "group_by",
                    "keys": ["department_id", "department_name"],
                    "metrics": [
                        {"fn": "mean", "col": "salary", "as": "avg_salary"},
                        {"fn": "sum", "col": "salary", "as": "total_salary"},
                        {"fn": "nunique", "col": "employee_id", "as": "headcount"},
                    ],
                },
                {"op": "filter", "col": "headcount", "cmp": "gte", "value": 2},
                {
                    "op": "sort",
                    "by": ["avg_salary", "department_id"],
                    "ascending": [False, True],
                },
                {"op": "limit", "rows": 2},
            ],
            "chart": {"type": "bar", "x": "department_name", "y": "avg_salary"},
        }
    )


def test_page_seven_plan_is_a_strict_discriminated_union() -> None:
    plan = page_seven_plan()
    assert isinstance(plan.steps[0], JoinStep)
    assert plan.steps[0].validation is Cardinality.MANY_TO_ONE
    assert plan.steps[0].how is JoinType.LEFT
    assert isinstance(plan.steps[1], GroupByStep)
    assert plan.steps[1].metrics[0].as_ == "avg_salary"

    with pytest.raises(ValidationError):
        AnalyticsPlan.model_validate(
            {
                "dataset": "demo_v1",
                "source": "employees",
                "steps": [{"op": "wat", "value": "no arbitrary operations"}],
            }
        )

    with pytest.raises(ValidationError):
        AnalyticsPlan.model_validate(
            {
                "dataset": "demo_v1",
                "source": "employees",
                "steps": [
                    {
                        "op": "sort",
                        "by": ["salary", "employee_id"],
                        "ascending": [False],
                    }
                ],
            }
        )


def test_registry_has_explicit_null_and_decimal_semantics() -> None:
    decimal_series = pd.Series([Decimal("1.50"), None, Decimal("2.50")], dtype=object)
    assert AGGREGATIONS["sum"].func(decimal_series, ValueType.DECIMAL) == Decimal("4.000000")
    assert AGGREGATIONS["mean"].func(decimal_series, ValueType.DECIMAL) == Decimal("2.000000")
    assert (
        AGGREGATIONS["sum"].func(pd.Series([None, None], dtype=object), ValueType.DECIMAL) is None
    )

    values = pd.Series([1, None, 3], dtype="Float64")
    assert apply_comparison(values, "gte", 2).tolist() == [False, False, True]
    assert apply_comparison(values, "not_in", [1]).tolist() == [False, False, True]
    assert apply_comparison(values, "is_null", None).tolist() == [False, True, False]


def test_rounding_is_deterministic_and_half_up() -> None:
    assert quantize_decimal(Decimal("1.2345675")) == Decimal("1.234568")
    assert decimal_to_str(Decimal("70000.000000")) == "70000"
    assert decimal_to_str(Decimal("0.125000")) == "0.125"


def test_sql_policy_quotes_identifiers_and_rejects_writes() -> None:
    assert quote_identifier('employee"name') == '"employee""name"'
    _validate_generated_sql('SELECT * FROM "safe_view" WHERE "x" = ?', 10_000)
    with pytest.raises(PlanValidationError):
        _validate_generated_sql("SELECT 1; DROP TABLE users", 10_000)
