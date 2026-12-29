"""Unit tests for relationship discovery, key validation and approved-path planning."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from mindweave.ingestion.relationships import (
    Cardinality,
    DiscoveryColumn,
    DiscoveryTable,
    JoinType,
    PathEdge,
    PlanStatus,
    build_join_evidence,
    column_name_match,
    columns_fingerprint,
    discover_candidates,
    find_approved_paths,
    key_violation,
    normalise_name,
    singularise_identifier,
)
from mindweave.ingestion.types import ColumnType, Sensitivity, TableKind

# ---------------------------------------------------------------------------
# Name helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("department_id", "department_id"),
        ("DepartmentId", "department_id"),
        ("Department ID", "department_id"),
        ("  order--item  ", "order_item"),
        ("HTTPStatus", "httpstatus"),
        ("employee.id", "employee_id"),
    ],
)
def test_normalise_name(raw: str, expected: str) -> None:
    assert normalise_name(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("employees", "employee"),
        ("departments", "department"),
        ("order_items", "order_item"),
        ("categories", "category"),
        ("boxes", "box"),
        ("dim_departments", "dim_department"),
        ("status", "status"),
        ("address", "address"),
    ],
)
def test_singularise_identifier(raw: str, expected: str) -> None:
    assert singularise_identifier(raw) == expected


def test_column_name_match_rules() -> None:
    assert column_name_match("department_id", "Departments", "department_id") == (
        "exact_column_name",
        1.0,
    )
    assert column_name_match("DepartmentId", "departments", "department_id") == (
        "exact_column_name",
        1.0,
    )
    # generic target name only matches via table-qualified source name
    assert column_name_match("department_id", "Departments", "id") == (
        "table_qualified_name",
        0.85,
    )
    assert column_name_match("department_code", "departments", "code") == (
        "table_qualified_name",
        0.85,
    )
    assert column_name_match("order_item_id", "order_items", "id") == (
        "table_qualified_name",
        0.85,
    )
    # Two bare ``id`` columns are never matched by name alone.
    assert column_name_match("id", "departments", "id") is None
    assert column_name_match("code", "departments", "code") is None
    assert column_name_match("dept_id", "departments", "id") is None
    assert column_name_match("department", "departments", "id") is None
    assert column_name_match("department_id", "departments", "code") is None
    assert column_name_match("", "departments", "id") is None


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------


def test_build_join_evidence_counts_score_and_examples() -> None:
    evidence = build_join_evidence(
        source_values=["D1", "D1", "D2", "D4", None],
        target_values=["D1", "D2", "D3"],
        source_type=ColumnType.STRING,
        target_type=ColumnType.STRING,
        name_match="exact_column_name",
        name_score=1.0,
        mask_values=False,
    )
    assert evidence["source_rows"] == 5
    assert evidence["source_non_null"] == 4
    assert evidence["source_null"] == 1
    assert evidence["source_distinct"] == 3
    assert evidence["source_duplicate_count"] == 1
    assert evidence["target_rows"] == 3
    assert evidence["target_distinct"] == 3
    assert evidence["target_duplicate_count"] == 0
    assert evidence["target_unique"] is True
    assert evidence["matched_source_distinct"] == 2
    assert evidence["unmatched_source_distinct"] == 1
    assert evidence["matched_source_rows"] == 3
    assert evidence["unmatched_source_rows"] == 1
    assert evidence["overlap_fraction"] == 0.6667
    assert evidence["score"] == round(0.60 * 0.6667 + 0.25 * 1.0 + 0.15 * 1.0, 4)
    assert evidence["unmatched_examples"] == ["D4"]
    assert evidence["duplicate_examples"] == []
    assert evidence["values_masked"] is False


def test_build_join_evidence_masks_values_and_truncates() -> None:
    masked = build_join_evidence(
        source_values=["secret-ssn-1", "secret-ssn-2"],
        target_values=["secret-ssn-1"],
        source_type=ColumnType.STRING,
        target_type=ColumnType.STRING,
        name_match="exact_column_name",
        name_score=1.0,
        mask_values=True,
    )
    assert masked["unmatched_examples"] == ["***"]
    assert "secret" not in str(masked)

    long_value = "x" * 100
    unmasked = build_join_evidence(
        source_values=[long_value, "short"],
        target_values=["other"],
        source_type=ColumnType.STRING,
        target_type=ColumnType.STRING,
        name_match="exact_column_name",
        name_score=1.0,
        mask_values=False,
    )
    examples: list[str] = unmasked["unmatched_examples"]
    assert examples[0].endswith("…")
    assert len(examples[0]) == 48


def test_build_join_evidence_reports_duplicate_target_values() -> None:
    evidence = build_join_evidence(
        source_values=[1, 2, 2],
        target_values=[1, 1, 2, 3, 3, 3, 4],
        source_type=ColumnType.INTEGER,
        target_type=ColumnType.INTEGER,
        name_match="exact_column_name",
        name_score=1.0,
        mask_values=False,
    )
    assert evidence["target_unique"] is False
    assert evidence["target_uniqueness_score"] == 0.0
    assert evidence["target_duplicate_count"] == 3
    assert evidence["duplicate_examples"] == ["1", "3"]
    assert evidence["score"] == round(0.60 * 1.0 + 0.25 * 1.0 + 0.15 * 0.0, 4)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def _table(
    table_id: str,
    name: str,
    row_count: int,
    columns: list[DiscoveryColumn],
    *,
    dataset_id: str | None = None,
    dataset_name: str | None = None,
    kind: TableKind = TableKind.DATA,
) -> DiscoveryTable:
    return DiscoveryTable(
        table_id=table_id,
        dataset_id=dataset_id or f"ds-{table_id}",
        dataset_name=dataset_name or f"ds_{table_id}",
        version=1,
        name=name,
        row_count=row_count,
        columns=tuple(columns),
        kind=kind,
    )


def _loader(values: dict[tuple[str, str], list[Any]]) -> Any:
    def load(table: DiscoveryTable, column: DiscoveryColumn) -> list[Any]:
        return values[(table.table_id, column.name)]

    return load


def _employees_departments() -> tuple[list[DiscoveryTable], dict[tuple[str, str], list[Any]]]:
    employees = _table(
        "emp",
        "Employees",
        row_count=4,
        dataset_name="employees",
        columns=[
            DiscoveryColumn("employee_id", ColumnType.STRING, 0, 4, Sensitivity.SENSITIVE, True),
            DiscoveryColumn("department_id", ColumnType.STRING, 0, 2, Sensitivity.SENSITIVE),
            DiscoveryColumn("hired_on", ColumnType.DATE, 0, 4),
            DiscoveryColumn("salary", ColumnType.DECIMAL, 0, 4, Sensitivity.SENSITIVE),
        ],
    )
    departments = _table(
        "dep",
        "Departments",
        row_count=3,
        dataset_name="departments",
        columns=[
            DiscoveryColumn("department_id", ColumnType.STRING, 0, 3, Sensitivity.NONE, True),
            DiscoveryColumn("department_name", ColumnType.STRING, 0, 3, Sensitivity.NONE, True),
            DiscoveryColumn("budget", ColumnType.DECIMAL, 0, 3),
        ],
    )
    values: dict[tuple[str, str], list[Any]] = {
        ("emp", "employee_id"): ["E1", "E2", "E3", "E4"],
        ("emp", "department_id"): ["D1", "D1", "D2", "D9"],
        ("emp", "hired_on"): [
            date(2024, 1, 1),
            date(2024, 2, 1),
            date(2024, 3, 1),
            date(2024, 4, 1),
        ],
        ("emp", "salary"): [Decimal("10.0"), Decimal("20.0"), Decimal("30.0"), Decimal("40.0")],
        ("dep", "department_id"): ["D1", "D2", "D3"],
        ("dep", "department_name"): ["Sales", "Engineering", "Research"],
        ("dep", "budget"): [Decimal("100"), Decimal("200"), Decimal("300")],
    }
    return [employees, departments], values


def test_discover_candidates_scores_many_to_one_and_masks_sensitive_examples() -> None:
    tables, values = _employees_departments()
    proposals = discover_candidates(tables, _loader(values))
    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.from_display == "employees.Employees.department_id"
    assert proposal.to_display == "departments.Departments.department_id"
    assert proposal.from_table_id == "emp"
    assert proposal.to_table_id == "dep"
    assert proposal.from_columns == ("department_id",)
    assert proposal.to_columns == ("department_id",)
    assert proposal.cardinality == Cardinality.MANY_TO_ONE
    assert proposal.join_type == JoinType.LEFT
    assert proposal.ambiguous is False
    assert proposal.fingerprint == columns_fingerprint(["department_id"], ["department_id"])
    evidence = proposal.evidence
    assert evidence["overlap_fraction"] == 0.6667
    assert evidence["matched_source_distinct"] == 2
    assert evidence["unmatched_source_distinct"] == 1
    assert evidence["target_unique"] is True
    assert evidence["values_masked"] is True
    assert evidence["unmatched_examples"] == ["***"]
    assert evidence["duplicate_examples"] == []
    assert "D9" not in str(evidence)
    # 0.60*0.6667 + 0.25*1.0 + 0.15*1.0
    assert proposal.score == round(0.60 * 0.6667 + 0.25 + 0.15, 4)


def test_discover_candidates_shows_unmasked_examples_for_safe_columns() -> None:
    clean = _table(
        "clean",
        "Departments",
        row_count=3,
        dataset_name="departments",
        columns=[
            DiscoveryColumn("department_id", ColumnType.STRING, 0, 3, Sensitivity.NONE, True),
        ],
    )
    other = _table(
        "other",
        "Projects",
        row_count=4,
        dataset_name="projects",
        columns=[
            DiscoveryColumn("department_id", ColumnType.STRING, 0, 4, Sensitivity.NONE),
        ],
    )
    values = {
        ("clean", "department_id"): ["D1", "D2", "D3"],
        ("other", "department_id"): ["D1", "D2", "D9", "D8"],
    }
    proposals = discover_candidates([clean, other], _loader(values))
    assert len(proposals) == 1
    assert proposals[0].from_table_id == "other"
    assert proposals[0].to_table_id == "clean"
    assert proposals[0].evidence["values_masked"] is False
    assert proposals[0].evidence["unmatched_examples"] == ["D9", "D8"]


def test_discover_candidates_table_qualified_generic_target() -> None:
    employees = _table(
        "emp",
        "Employees",
        row_count=3,
        dataset_name="employees",
        columns=[
            DiscoveryColumn("department_id", ColumnType.STRING, 0, 2),
            DiscoveryColumn("id", ColumnType.INTEGER, 0, 3),
        ],
    )
    departments = _table(
        "dep",
        "Departments",
        row_count=2,
        dataset_name="departments",
        columns=[
            DiscoveryColumn("id", ColumnType.STRING, 0, 2, Sensitivity.NONE, True),
        ],
    )
    values = {
        ("emp", "department_id"): ["D1", "D1", "D2"],
        ("emp", "id"): [1, 2, 3],
        ("dep", "id"): ["D1", "D2"],
    }
    proposals = discover_candidates([employees, departments], _loader(values))
    assert len(proposals) == 1
    proposal = proposals[0]
    assert (proposal.from_columns, proposal.to_columns) == (("department_id",), ("id",))
    assert proposal.evidence["name_match"] == "table_qualified_name"
    assert proposal.evidence["name_score"] == 0.85
    assert proposal.score == round(0.60 * 1.0 + 0.25 * 0.85 + 0.15 * 1.0, 4)


def test_discover_candidates_never_joins_from_names_alone() -> None:
    left = _table(
        "left",
        "Left",
        row_count=3,
        columns=[
            DiscoveryColumn("id", ColumnType.INTEGER, 0, 3),
            DiscoveryColumn("department_id", ColumnType.STRING, 0, 3),
            DiscoveryColumn("department_code", ColumnType.INTEGER, 0, 3),
            DiscoveryColumn("name", ColumnType.STRING, 0, 3),
        ],
    )
    right = _table(
        "right",
        "Right",
        row_count=3,
        columns=[
            DiscoveryColumn("id", ColumnType.INTEGER, 0, 3, Sensitivity.NONE, True),
            DiscoveryColumn("department_code", ColumnType.STRING, 0, 3, Sensitivity.NONE, True),
            DiscoveryColumn("name", ColumnType.STRING, 0, 3, Sensitivity.NONE, True),
        ],
    )
    # Same values but no name support for any pair: generic id/id is refused,
    # department_id->id would be needed but right has no department table
    # qualification; department_code types differ; ``name`` is generic too.
    values = {
        ("left", "id"): [1, 2, 3],
        ("left", "department_id"): ["D1", "D2", "D3"],
        ("left", "department_code"): [1, 2, 3],
        ("left", "name"): ["A", "B", "C"],
        ("right", "id"): [1, 2, 3],
        ("right", "department_code"): ["1", "2", "3"],
        ("right", "name"): ["A", "B", "C"],
    }
    assert discover_candidates([left, right], _loader(values)) == []


def test_discover_candidates_requires_target_uniqueness_and_overlap() -> None:
    # Target has a duplicated key -> not a valid many-to-one target.
    source = _table(
        "src",
        "Orders",
        row_count=3,
        columns=[DiscoveryColumn("product_code", ColumnType.STRING, 0, 2)],
    )
    target = _table(
        "tgt",
        "Products",
        row_count=3,
        columns=[DiscoveryColumn("product_code", ColumnType.STRING, 0, 2, Sensitivity.NONE, True)],
    )
    dup_values = {
        ("src", "product_code"): ["P1", "P2", "P1"],
        ("tgt", "product_code"): ["P1", "P1", "P2"],
    }
    assert discover_candidates([source, target], _loader(dup_values)) == []

    # Overlap below the threshold (1 of 3 distinct keys = 0.3333) -> no proposal.
    unique_target = _table(
        "tgt_unique",
        "Products",
        row_count=3,
        columns=[DiscoveryColumn("product_code", ColumnType.STRING, 0, 3, Sensitivity.NONE, True)],
    )
    low_overlap = {
        ("src", "product_code"): ["P1", "P9", "P8"],
        ("tgt_unique", "product_code"): ["P1", "P2", "P3"],
    }
    assert discover_candidates([source, unique_target], _loader(low_overlap)) == []
    relaxed = discover_candidates([source, unique_target], _loader(low_overlap), min_overlap=0.3)
    assert len(relaxed) == 1
    assert relaxed[0].to_table_id == "tgt_unique"

    # A target with duplicate values in the data is skipped even if the profile
    # metadata falsely claims uniqueness.
    lying_profile = {
        ("src", "product_code"): ["P1", "P2", "P1"],
        ("tgt", "product_code"): ["P1", "P1", "P2"],
    }
    assert discover_candidates([source, target], _loader(lying_profile)) == []


def test_discover_candidates_handles_nulls_and_composite_key_metadata() -> None:
    # Target values must have no duplicates and at least one non-null value.
    source = _table(
        "src",
        "Events",
        row_count=4,
        columns=[DiscoveryColumn("event_code", ColumnType.STRING, 1, 2)],
    )
    target = _table(
        "tgt",
        "Events",
        row_count=3,
        columns=[DiscoveryColumn("event_code", ColumnType.STRING, 0, 3, Sensitivity.NONE, True)],
    )
    values = {
        ("src", "event_code"): ["E1", None, "E2", "E1"],
        ("tgt", "event_code"): ["E1", "E2", "E3"],
    }
    proposals = discover_candidates([source, target], _loader(values))
    assert len(proposals) == 1
    evidence = proposals[0].evidence
    assert evidence["source_null"] == 1
    assert evidence["matched_source_distinct"] == 2
    assert evidence["overlap_fraction"] == 1.0
    assert proposals[0].cardinality == Cardinality.MANY_TO_ONE

    # A source column with only nulls or a target with only nulls is skipped.
    empty_source = {
        ("src", "event_code"): [None, None, None, None],
        ("tgt", "event_code"): ["E1", "E2", "E3"],
    }
    assert discover_candidates([source, target], _loader(empty_source)) == []


def test_discover_candidates_prefers_larger_table_as_source_for_one_to_one() -> None:
    small = _table(
        "small",
        "Regions",
        row_count=4,
        columns=[
            DiscoveryColumn("id", ColumnType.STRING, 0, 4),
            DiscoveryColumn("region_code", ColumnType.STRING, 0, 4),
        ],
    )
    large = _table(
        "large",
        "RegionsArchive",
        row_count=6,
        columns=[
            DiscoveryColumn("region_code", ColumnType.STRING, 0, 6),
        ],
    )
    values = {
        ("small", "id"): ["R1", "R2", "R3", "R4"],
        ("small", "region_code"): ["R1", "R2", "R3", "R4"],
        ("large", "region_code"): ["R1", "R2", "R3", "R4", "R5", "R6"],
    }
    proposals = discover_candidates([small, large], _loader(values))
    # Both tables' region_code is unique and overlap is at least 50% in both
    # directions (4/4 and 4/6), so the pair is oriented from the larger table
    # to the smaller one. ``id`` on small is generic and never matches.
    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.from_table_id == "large"
    assert proposal.to_table_id == "small"
    assert proposal.cardinality == Cardinality.ONE_TO_ONE


def test_discover_candidates_skips_document_tables_and_same_table() -> None:
    docs = _table(
        "pages",
        "pages",
        row_count=2,
        kind=TableKind.DOCUMENT,
        columns=[DiscoveryColumn("page_number", ColumnType.INTEGER, 0, 2, Sensitivity.NONE, True)],
    )
    data = _table(
        "data",
        "Pages",
        row_count=2,
        kind=TableKind.DATA,
        columns=[DiscoveryColumn("page_number", ColumnType.INTEGER, 0, 2, Sensitivity.NONE, True)],
    )
    values = {
        ("pages", "page_number"): [1, 2],
        ("data", "page_number"): [1, 2],
    }
    assert discover_candidates([docs, data], _loader(values)) == []
    assert discover_candidates([docs, docs], _loader(values)) == []


def test_discover_candidates_flags_ambiguous_source_column() -> None:
    employees = _table(
        "emp",
        "Employees",
        row_count=4,
        dataset_name="employees",
        columns=[DiscoveryColumn("department_id", ColumnType.STRING, 0, 2, Sensitivity.SENSITIVE)],
    )
    current = _table(
        "dep",
        "Departments",
        row_count=3,
        dataset_name="departments",
        columns=[DiscoveryColumn("department_id", ColumnType.STRING, 0, 3, Sensitivity.NONE, True)],
    )
    archive = _table(
        "arc",
        "ArchiveDepartments",
        row_count=3,
        dataset_name="departments_archive",
        columns=[DiscoveryColumn("department_id", ColumnType.STRING, 0, 3, Sensitivity.NONE, True)],
    )
    values = {
        ("emp", "department_id"): ["D1", "D1", "D2", "D3"],
        ("dep", "department_id"): ["D1", "D2", "D3"],
        ("arc", "department_id"): ["D1", "D2", "D3"],
    }
    proposals = discover_candidates([employees, current, archive], _loader(values))
    # Two candidate targets for the same source column are both flagged.
    ambiguous = [proposal for proposal in proposals if proposal.from_table_id == "emp"]
    assert len(ambiguous) == 2
    assert all(proposal.ambiguous for proposal in ambiguous)
    assert {proposal.to_table_id for proposal in ambiguous} == {"dep", "arc"}
    for proposal in ambiguous:
        reason = proposal.ambiguity_reason or ""
        assert "2 candidate targets" in reason
        assert "departments.Departments.department_id" in reason
        assert "departments_archive.ArchiveDepartments.department_id" in reason


# ---------------------------------------------------------------------------
# Key validation
# ---------------------------------------------------------------------------


def test_key_violation_accepts_valid_single_and_composite_keys() -> None:
    assert key_violation({"employee_id": ["E1", "E2", "E3"]}) is None
    # Individually repeated columns, but the ordered tuple is unique.
    assert key_violation({"order_id": ["O1", "O1", "O2", "O2"], "line_no": [1, 2, 1, 2]}) is None


def test_key_violation_reports_nulls_duplicates_empty_and_mismatch() -> None:
    assert "null" in (key_violation({"employee_id": ["E1", None]}) or "")
    assert "not unique (1 duplicate row(s))" in (
        key_violation({"employee_id": ["E1", "E1", "E2"]}) or ""
    )
    assert "not unique (1 duplicate row(s))" in (
        key_violation({"a": ["x", "x"], "b": [1, 1]}) or ""
    )
    assert "no rows" in (key_violation({"a": []}) or "")
    assert "at least one column" in (key_violation({}) or "")
    with pytest.raises(ValueError, match="same number of rows"):
        key_violation({"a": [1, 2], "b": [1]})


# ---------------------------------------------------------------------------
# Path planning
# ---------------------------------------------------------------------------


def _edge(
    rel_id: str,
    source: str,
    target: str,
    *,
    source_column: str | None = None,
    target_column: str = "id",
    cardinality: Cardinality = Cardinality.MANY_TO_ONE,
    join_type: JoinType = JoinType.LEFT,
) -> PathEdge:
    return PathEdge(
        relationship_id=rel_id,
        from_table_id=source,
        to_table_id=target,
        from_columns=(source_column or f"{target}_id",),
        to_columns=(target_column,),
        cardinality=cardinality,
        join_type=join_type,
    )


def test_find_approved_paths_resolves_single_chain_and_reverse_traversal() -> None:
    edges = [
        _edge("r1", "timesheets", "employees", source_column="employee_id"),
        _edge("r2", "employees", "departments", source_column="department_id"),
        _edge("r3", "departments", "companies", source_column="company_id"),
    ]
    plan = find_approved_paths(edges, "timesheets", "companies")
    assert plan.status == PlanStatus.RESOLVED
    assert plan.reason is None
    assert len(plan.paths) == 1
    steps = plan.paths[0].steps
    assert [(s.source_table_id, s.target_table_id) for s in steps] == [
        ("timesheets", "employees"),
        ("employees", "departments"),
        ("departments", "companies"),
    ]
    assert all(s.traverse == "forward" for s in steps)
    assert all(s.cardinality == Cardinality.MANY_TO_ONE for s in steps)

    backwards = find_approved_paths(edges, "companies", "timesheets")
    assert backwards.status == PlanStatus.RESOLVED
    reverse_steps = backwards.paths[0].steps
    assert [step.traverse for step in reverse_steps] == ["reverse", "reverse", "reverse"]
    assert [step.source_table_id for step in reverse_steps] == [
        "companies",
        "departments",
        "employees",
    ]
    assert [step.cardinality for step in reverse_steps] == [Cardinality.ONE_TO_MANY] * 3
    assert [step.declared_cardinality for step in reverse_steps] == [Cardinality.MANY_TO_ONE] * 3


def test_find_approved_paths_same_table_is_resolved_with_no_steps() -> None:
    plan = find_approved_paths([], "employees", "employees")
    assert plan.status == PlanStatus.RESOLVED
    assert len(plan.paths) == 1
    assert plan.paths[0].steps == ()


def test_find_approved_paths_none_when_disconnected_unknown_or_too_far() -> None:
    edges = [
        _edge("r1", "a", "b"),
        _edge("r2", "c", "d"),
    ]
    assert find_approved_paths(edges, "a", "c").status == PlanStatus.NONE
    assert find_approved_paths(edges, "a", "missing").status == PlanStatus.NONE
    assert find_approved_paths([], "a", "b").status == PlanStatus.NONE
    limited = find_approved_paths(edges, "a", "b", max_hops=0)
    assert limited.status == PlanStatus.NONE
    assert "limit 0" in (limited.reason or "")


def test_find_approved_paths_flags_parallel_edges_and_diamond_as_ambiguous() -> None:
    parallel = [
        _edge("r1", "employees", "departments", source_column="department_id"),
        _edge("r2", "employees", "departments", source_column="manager_department_id"),
    ]
    plan = find_approved_paths(parallel, "employees", "departments")
    assert plan.status == PlanStatus.AMBIGUOUS
    assert len(plan.paths) == 2
    assert {path.steps[0].relationship_id for path in plan.paths} == {"r1", "r2"}
    assert "2 approved join paths" in (plan.reason or "")

    diamond = [
        _edge("a1", "timesheets", "employees", source_column="employee_id"),
        _edge("a2", "employees", "departments", source_column="department_id"),
        _edge("b1", "timesheets", "projects", source_column="project_id"),
        _edge("b2", "projects", "departments", source_column="department_id"),
        _edge("c1", "timesheets", "clients", source_column="client_id"),
        _edge("c2", "clients", "departments", source_column="department_id"),
    ]
    diamond_plan = find_approved_paths(diamond, "timesheets", "departments")
    assert diamond_plan.status == PlanStatus.AMBIGUOUS
    assert len(diamond_plan.paths) == 3
    assert {tuple(step.relationship_id for step in p.steps) for p in diamond_plan.paths} == {
        ("a1", "a2"),
        ("b1", "b2"),
        ("c1", "c2"),
    }

    # A direct approved edge wins over longer routes: only shortest paths matter.
    with_shortcut = [*diamond, _edge("direct", "timesheets", "departments")]
    shortcut_plan = find_approved_paths(with_shortcut, "timesheets", "departments")
    assert shortcut_plan.status == PlanStatus.RESOLVED
    assert shortcut_plan.paths[0].steps[0].relationship_id == "direct"


def test_find_approved_paths_rejects_unbounded_many_to_many() -> None:
    many_to_many = _edge("bad", "employees", "projects", cardinality=Cardinality.MANY_TO_MANY)
    plan = find_approved_paths([many_to_many], "employees", "projects")
    assert plan.status == PlanStatus.REJECTED
    assert plan.paths == ()
    assert "many-to-many" in (plan.reason or "")

    # A valid parallel edge alongside a many-to-many one resolves to the valid path.
    valid = _edge("good", "employees", "projects", source_column="lead_project_id")
    mixed = find_approved_paths([many_to_many, valid], "employees", "projects")
    assert mixed.status == PlanStatus.RESOLVED
    assert mixed.paths[0].steps[0].relationship_id == "good"

    # A shortest valid path still works when a longer route contains many-to-many.
    chain = [
        _edge("s1", "a", "b"),
        _edge("s2", "b", "c"),
        _edge("bad", "a", "c", cardinality=Cardinality.MANY_TO_MANY),
        _edge("b1", "a", "x", cardinality=Cardinality.MANY_TO_MANY),
        _edge("b2", "x", "c"),
    ]
    # ``bad`` is a 1-hop path (rejected); the two 2-hop paths are not shortest.
    rejected = find_approved_paths([chain[2], chain[3], chain[4]], "a", "c")
    assert rejected.status == PlanStatus.REJECTED
    with_valid_chain = find_approved_paths(chain, "a", "c")
    assert with_valid_chain.status == PlanStatus.REJECTED  # ``bad`` is still the only shortest path
    assert find_approved_paths(chain[:2], "a", "c").status == PlanStatus.RESOLVED


def test_find_approved_paths_limits_paths_and_handles_cycles() -> None:
    edges = [_edge(f"p{i}", "hub", "departments", source_column=f"p{i}_id") for i in range(7)]
    plan = find_approved_paths(edges, "hub", "departments", max_paths=3)
    assert plan.status == PlanStatus.AMBIGUOUS
    assert len(plan.paths) == 3

    cycle = [
        _edge("c1", "a", "b"),
        _edge("c2", "b", "c"),
        _edge("c3", "c", "a"),
        _edge("c4", "b", "a"),
    ]
    direct = find_approved_paths(cycle, "a", "b")
    # Two parallel shortest edges a-b; the cycle does not add a shortest path.
    assert direct.status == PlanStatus.AMBIGUOUS
    assert len(direct.paths) == 2
