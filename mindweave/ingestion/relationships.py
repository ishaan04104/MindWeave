"""Relationship discovery, join evidence and approved-path planning (Phase 03).

Candidate joins are proposed only when four signals agree: a normalised name
match, compatible column types, target uniqueness and value overlap. A name
alone never creates a join. Everything runs locally over Parquet columns; any
example values shown for sensitive or needs-review columns are masked before
they are stored as evidence.

This module has no FastAPI/SQLAlchemy imports so it can be unit-tested in
isolation.
"""

from __future__ import annotations

import enum
import hashlib
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

import networkx as nx

from mindweave.ingestion.types import ColumnType, Sensitivity, TableKind

MIN_OVERLAP_FRACTION = 0.5
NAME_SCORE_EXACT = 1.0
NAME_SCORE_TABLE_QUALIFIED = 0.85
MAX_EXAMPLE_VALUES = 3
MAX_EXAMPLE_LENGTH = 48
MAX_PLANNING_HOPS = 8
MAX_PLANNING_PATHS = 5

# Only these inferred types are considered for join keys. Booleans, mixed
# columns and empty columns make poor or unsafe keys.
JOINABLE_TYPES = frozenset(
    {
        ColumnType.INTEGER,
        ColumnType.STRING,
        ColumnType.DECIMAL,
        ColumnType.DATE,
        ColumnType.DATETIME,
    }
)

# Generic target column names only match when the source column is qualified
# by the target table (for example ``departments.id`` <- ``department_id``).
# Two unrelated ``id`` columns must never be joined just because they share a
# name.
_GENERIC_COLUMN_NAMES = frozenset({"id", "key", "code", "uuid", "no", "number", "name"})

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NAME_TOKEN = re.compile(r"[A-Za-z0-9]+")


class Cardinality(enum.StrEnum):
    ONE_TO_ONE = "one_to_one"
    MANY_TO_ONE = "many_to_one"
    ONE_TO_MANY = "one_to_many"
    MANY_TO_MANY = "many_to_many"

    def inverse(self) -> Cardinality:
        if self is Cardinality.MANY_TO_ONE:
            return Cardinality.ONE_TO_MANY
        if self is Cardinality.ONE_TO_MANY:
            return Cardinality.MANY_TO_ONE
        return self


class JoinType(enum.StrEnum):
    INNER = "inner"
    LEFT = "left"
    RIGHT = "right"
    FULL = "full"


class RelationshipStatus(enum.StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"


class ReviewDecision(enum.StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class PlanStatus(enum.StrEnum):
    RESOLVED = "resolved"
    AMBIGUOUS = "ambiguous"
    NONE = "none"
    REJECTED = "rejected"


# ---------------------------------------------------------------------------
# Pure name helpers
# ---------------------------------------------------------------------------


def normalise_name(name: str) -> str:
    """Lowercase snake-case form used to compare column and table names."""
    spaced = _CAMEL_BOUNDARY.sub("_", name)
    return "_".join(token.lower() for token in _NAME_TOKEN.findall(spaced))


def _singularise_word(word: str) -> str:
    if len(word) > 3 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    # Words ending in -ss/-us/-is (address, status, analysis) are left alone.
    if len(word) > 1 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def singularise_identifier(normalised: str) -> str:
    """Singularise the last token of a normalised identifier (``order_items`` -> ``order_item``)."""
    parts = normalised.split("_")
    if not parts:
        return normalised
    parts[-1] = _singularise_word(parts[-1])
    return "_".join(parts)


def column_name_match(
    source_column: str, target_table: str, target_column: str
) -> tuple[str, float] | None:
    """Return ``(kind, score)`` when names suggest a join, otherwise ``None``.

    ``exact_column_name`` requires a non-generic shared column name.
    ``table_qualified_name`` matches e.g. ``department_id`` to a generic
    ``departments.id`` target column.
    """
    source = normalise_name(source_column)
    target = normalise_name(target_column)
    if not source or not target:
        return None
    if source == target:
        if target in _GENERIC_COLUMN_NAMES:
            return None
        return ("exact_column_name", NAME_SCORE_EXACT)
    if target in _GENERIC_COLUMN_NAMES:
        table_base = singularise_identifier(normalise_name(target_table))
        if table_base and source == f"{table_base}_{target}":
            return ("table_qualified_name", NAME_SCORE_TABLE_QUALIFIED)
    return None


def columns_fingerprint(*column_groups: Sequence[str]) -> str:
    """Stable hash for ordered column tuples, used for dedupe/uniqueness."""
    payload = "\x1f\x1e".join("\x1f".join(group) for group in column_groups)
    return hashlib.sha256(payload.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Candidate discovery
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DiscoveryColumn:
    """Profile metadata for one column (values are loaded lazily on demand)."""

    name: str
    inferred_type: ColumnType
    null_count: int
    distinct_count: int
    sensitivity: Sensitivity = Sensitivity.NONE
    is_candidate_key: bool = False


@dataclass(frozen=True, slots=True)
class DiscoveryTable:
    """Profile metadata for one table version."""

    table_id: str
    dataset_id: str
    dataset_name: str
    version: int
    name: str
    row_count: int
    columns: tuple[DiscoveryColumn, ...]
    kind: TableKind = TableKind.DATA


ValueLoader = Callable[[DiscoveryTable, DiscoveryColumn], Sequence[Any]]


@dataclass(frozen=True, slots=True)
class CandidateProposal:
    """A scored join proposal produced by local discovery."""

    from_table_id: str
    to_table_id: str
    from_columns: tuple[str, ...]
    to_columns: tuple[str, ...]
    cardinality: Cardinality
    join_type: JoinType
    score: float
    evidence: dict[str, Any]
    ambiguous: bool = False
    ambiguity_reason: str | None = None
    from_display: str = ""
    to_display: str = ""

    @property
    def fingerprint(self) -> str:
        return columns_fingerprint(self.from_columns, self.to_columns)


def _example_value(value: Any, *, masked: bool) -> str:
    if masked:
        return "***"
    text = str(value)
    if len(text) > MAX_EXAMPLE_LENGTH:
        return text[: MAX_EXAMPLE_LENGTH - 1] + "…"
    return text


def build_join_evidence(
    *,
    source_values: Sequence[Any],
    target_values: Sequence[Any],
    source_type: ColumnType,
    target_type: ColumnType,
    name_match: str,
    name_score: float,
    mask_values: bool,
) -> dict[str, Any]:
    """Compute overlap, uniqueness and masked examples for one directed column pair.

    ``overlap_fraction`` is the fraction of distinct non-null source keys found
    in the target column. ``target_unique`` means the target has at least one
    non-null value and no duplicated non-null values.
    """
    source_non_null = [value for value in source_values if value is not None]
    target_non_null = [value for value in target_values if value is not None]
    source_set = set(source_non_null)
    target_set = set(target_non_null)
    source_distinct = len(source_set)
    target_distinct = len(target_set)
    source_duplicate_count = len(source_non_null) - source_distinct
    target_duplicate_count = len(target_non_null) - target_distinct
    target_unique = target_duplicate_count == 0 and target_distinct > 0

    matched_source_distinct = len(source_set & target_set)
    unmatched_source_distinct = source_distinct - matched_source_distinct
    overlap_fraction = (
        round(matched_source_distinct / source_distinct, 4) if source_distinct else 0.0
    )
    matched_source_rows = sum(1 for value in source_non_null if value in target_set)
    unmatched_source_rows = len(source_non_null) - matched_source_rows
    target_uniqueness_score = 1.0 if target_unique else 0.0
    score = round(
        0.60 * overlap_fraction + 0.25 * name_score + 0.15 * target_uniqueness_score,
        4,
    )

    target_counts = Counter(target_non_null)
    duplicate_examples: list[str] = []
    seen_duplicates: set[Any] = set()
    for value in target_non_null:
        if target_counts[value] > 1 and value not in seen_duplicates:
            seen_duplicates.add(value)
            duplicate_examples.append(_example_value(value, masked=mask_values))
            if len(duplicate_examples) >= MAX_EXAMPLE_VALUES:
                break

    unmatched_values = source_set - target_set
    unmatched_examples: list[str] = []
    seen_unmatched: set[Any] = set()
    for value in source_non_null:
        if value in unmatched_values and value not in seen_unmatched:
            seen_unmatched.add(value)
            unmatched_examples.append(_example_value(value, masked=mask_values))
            if len(unmatched_examples) >= MAX_EXAMPLE_VALUES:
                break

    return {
        "source_type": source_type.value,
        "target_type": target_type.value,
        "source_rows": len(source_values),
        "source_non_null": len(source_non_null),
        "source_null": len(source_values) - len(source_non_null),
        "source_distinct": source_distinct,
        "source_duplicate_count": source_duplicate_count,
        "target_rows": len(target_values),
        "target_non_null": len(target_non_null),
        "target_null": len(target_values) - len(target_non_null),
        "target_distinct": target_distinct,
        "target_duplicate_count": target_duplicate_count,
        "target_unique": target_unique,
        "matched_source_distinct": matched_source_distinct,
        "unmatched_source_distinct": unmatched_source_distinct,
        "matched_source_rows": matched_source_rows,
        "unmatched_source_rows": unmatched_source_rows,
        "overlap_fraction": overlap_fraction,
        "name_match": name_match,
        "name_score": name_score,
        "target_uniqueness_score": target_uniqueness_score,
        "score": score,
        "unmatched_examples": unmatched_examples,
        "duplicate_examples": duplicate_examples,
        "values_masked": mask_values,
    }


def _target_is_unique(table: DiscoveryTable, column: DiscoveryColumn) -> bool:
    return (
        table.row_count > 0
        and column.distinct_count > 0
        and column.null_count + column.distinct_count == table.row_count
    )


def _evaluate_candidate(
    source: DiscoveryTable,
    source_column: DiscoveryColumn,
    target: DiscoveryTable,
    target_column: DiscoveryColumn,
    load_values: ValueLoader,
    match: tuple[str, float],
    min_overlap: float,
) -> CandidateProposal | None:
    evidence = build_join_evidence(
        source_values=load_values(source, source_column),
        target_values=load_values(target, target_column),
        source_type=source_column.inferred_type,
        target_type=target_column.inferred_type,
        name_match=match[0],
        name_score=match[1],
        mask_values=(
            source_column.sensitivity != Sensitivity.NONE
            or target_column.sensitivity != Sensitivity.NONE
        ),
    )
    if not evidence["target_unique"] or evidence["overlap_fraction"] < min_overlap:
        return None
    cardinality = (
        Cardinality.ONE_TO_ONE
        if evidence["source_duplicate_count"] == 0
        else Cardinality.MANY_TO_ONE
    )
    return CandidateProposal(
        from_table_id=source.table_id,
        to_table_id=target.table_id,
        from_columns=(source_column.name,),
        to_columns=(target_column.name,),
        cardinality=cardinality,
        join_type=JoinType.LEFT,
        score=float(evidence["score"]),
        evidence=evidence,
        from_display=f"{source.dataset_name}.{source.name}.{source_column.name}",
        to_display=f"{target.dataset_name}.{target.name}.{target_column.name}",
    )


def _directed_candidates(
    source: DiscoveryTable,
    target: DiscoveryTable,
    load_values: ValueLoader,
    min_overlap: float,
) -> list[CandidateProposal]:
    proposals: list[CandidateProposal] = []
    for target_column in target.columns:
        if target_column.inferred_type not in JOINABLE_TYPES:
            continue
        if not _target_is_unique(target, target_column):
            continue
        for source_column in source.columns:
            if source_column.inferred_type != target_column.inferred_type:
                continue
            if source_column.null_count >= source.row_count or source_column.distinct_count <= 0:
                continue
            match = column_name_match(source_column.name, target.name, target_column.name)
            if match is None:
                continue
            proposal = _evaluate_candidate(
                source,
                source_column,
                target,
                target_column,
                load_values,
                match,
                min_overlap,
            )
            if proposal is not None:
                proposals.append(proposal)
    return proposals


def _unordered_pair_key(proposal: CandidateProposal) -> tuple[tuple[str, str], tuple[str, str]]:
    first = (proposal.from_table_id, proposal.from_columns[0])
    second = (proposal.to_table_id, proposal.to_columns[0])
    return (first, second) if first <= second else (second, first)


def _candidates_between(
    first: DiscoveryTable,
    second: DiscoveryTable,
    load_values: ValueLoader,
    min_overlap: float,
) -> list[CandidateProposal]:
    if first.kind != TableKind.DATA or second.kind != TableKind.DATA:
        return []
    tables = {first.table_id: first, second.table_id: second}
    grouped: dict[tuple[tuple[str, str], tuple[str, str]], list[CandidateProposal]] = {}
    for source, target in ((first, second), (second, first)):
        for proposal in _directed_candidates(source, target, load_values, min_overlap):
            grouped.setdefault(_unordered_pair_key(proposal), []).append(proposal)

    result: list[CandidateProposal] = []
    for options in grouped.values():
        if len(options) == 1:
            result.append(options[0])
            continue

        # Both directions are valid (both columns unique). Prefer the direction
        # from the larger table (fact) to the smaller one (dimension); tie-break
        # deterministically by table id so discovery is reproducible.
        def preference(proposal: CandidateProposal) -> tuple[int, int, str, str]:
            source = tables[proposal.from_table_id]
            target = tables[proposal.to_table_id]
            return (-source.row_count, target.row_count, source.table_id, target.table_id)

        result.append(min(options, key=preference))
    return result


def _flag_ambiguity(proposals: list[CandidateProposal]) -> list[CandidateProposal]:
    by_source: dict[tuple[str, str], list[CandidateProposal]] = {}
    for proposal in proposals:
        by_source.setdefault((proposal.from_table_id, proposal.from_columns[0]), []).append(
            proposal
        )
    flagged: list[CandidateProposal] = []
    for proposal in proposals:
        group = by_source[(proposal.from_table_id, proposal.from_columns[0])]
        if len(group) <= 1:
            flagged.append(proposal)
            continue
        targets = sorted(item.to_display for item in group)
        reason = f"{proposal.from_display} matches {len(group)} candidate targets: " + ", ".join(
            targets
        )
        flagged.append(replace(proposal, ambiguous=True, ambiguity_reason=reason))
    return flagged


def discover_candidates(
    tables: Sequence[DiscoveryTable],
    load_values: ValueLoader,
    *,
    min_overlap: float = MIN_OVERLAP_FRACTION,
) -> list[CandidateProposal]:
    """Propose scored, directed joins among the given tables.

    Only ``data`` tables participate (document tables such as PDF pages are
    skipped). A source column with more than one candidate target is flagged
    ambiguous so a data owner can reject the unintended join.
    """
    ordered = sorted(
        (table for table in tables if table.kind == TableKind.DATA),
        key=lambda table: (table.dataset_name.lower(), table.name.lower(), table.table_id),
    )
    proposals: list[CandidateProposal] = []
    for index, first in enumerate(ordered):
        for second in ordered[index + 1 :]:
            proposals.extend(_candidates_between(first, second, load_values, min_overlap))
    return _flag_ambiguity(proposals)


# ---------------------------------------------------------------------------
# Key validation
# ---------------------------------------------------------------------------


def key_violation(column_values: dict[str, Sequence[Any]]) -> str | None:
    """Return why the ordered column tuple is not a valid key, or ``None`` if valid.

    A key must have at least one row, contain no null values and have no
    duplicated tuples.
    """
    if not column_values:
        return "A key needs at least one column"
    lengths = {len(values) for values in column_values.values()}
    if len(lengths) != 1:
        msg = "All key columns must have the same number of rows"
        raise ValueError(msg)
    row_count = lengths.pop()
    if row_count == 0:
        return "A table with no rows cannot have an approved key"
    rows = zip(*column_values.values(), strict=True)
    seen: set[tuple[Any, ...]] = set()
    null_rows = 0
    duplicate_rows = 0
    for row in rows:
        if any(value is None for value in row):
            null_rows += 1
            continue
        if row in seen:
            duplicate_rows += 1
        else:
            seen.add(row)
    if null_rows:
        return f"Key columns contain {null_rows} row(s) with null values"
    if duplicate_rows:
        return f"Key columns are not unique ({duplicate_rows} duplicate row(s))"
    return None


# ---------------------------------------------------------------------------
# Approved-path planning
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PathEdge:
    """An approved relationship usable by the planner."""

    relationship_id: str
    from_table_id: str
    to_table_id: str
    from_columns: tuple[str, ...]
    to_columns: tuple[str, ...]
    cardinality: Cardinality
    join_type: JoinType


@dataclass(frozen=True, slots=True)
class PlanStep:
    """One hop of a planned join path, oriented in traversal direction."""

    relationship_id: str
    source_table_id: str
    target_table_id: str
    source_columns: tuple[str, ...]
    target_columns: tuple[str, ...]
    traverse: Literal["forward", "reverse"]
    cardinality: Cardinality
    declared_cardinality: Cardinality
    join_type: JoinType


@dataclass(frozen=True, slots=True)
class JoinPath:
    steps: tuple[PlanStep, ...]


@dataclass(frozen=True, slots=True)
class PathPlan:
    status: PlanStatus
    source_table_id: str
    target_table_id: str
    paths: tuple[JoinPath, ...] = ()
    reason: str | None = None


GraphKey = tuple[str, str, PathEdge]
_Walk = list[tuple[str, str, PathEdge]]


def _shortest_edge_walks(
    graph: nx.MultiGraph[Any, Any, Any], source: str, target: str, distance: int, limit: int
) -> list[_Walk]:
    """Enumerate up to ``limit`` edge-distinct walks of exactly ``distance`` hops."""
    results: list[_Walk] = []

    def walk(node: str, remaining: int, visited: set[str], acc: _Walk) -> None:
        if len(results) >= limit:
            return
        if remaining == 0:
            if node == target:
                results.append(list(acc))
            return
        for neighbour in graph.neighbors(node):
            if neighbour in visited:
                continue
            for key in graph[node][neighbour]:
                edge = graph[node][neighbour][key]["edge"]
                if not isinstance(edge, PathEdge):  # pragma: no cover - defensive
                    continue
                visited.add(neighbour)
                acc.append((node, neighbour, edge))
                walk(neighbour, remaining - 1, visited, acc)
                acc.pop()
                visited.remove(neighbour)
                if len(results) >= limit:
                    return

    walk(source, distance, {source}, [])
    return results


def _build_path(walk: _Walk) -> JoinPath:
    steps: list[PlanStep] = []
    for left, right, edge in walk:
        if edge.from_table_id == left and edge.to_table_id == right:
            traverse: Literal["forward", "reverse"] = "forward"
            source_columns = edge.from_columns
            target_columns = edge.to_columns
            effective = edge.cardinality
        else:
            traverse = "reverse"
            source_columns = edge.to_columns
            target_columns = edge.from_columns
            effective = edge.cardinality.inverse()
        steps.append(
            PlanStep(
                relationship_id=edge.relationship_id,
                source_table_id=left,
                target_table_id=right,
                source_columns=source_columns,
                target_columns=target_columns,
                traverse=traverse,
                cardinality=effective,
                declared_cardinality=edge.cardinality,
                join_type=edge.join_type,
            )
        )
    return JoinPath(steps=tuple(steps))


def find_approved_paths(
    edges: Sequence[PathEdge],
    source_table_id: str,
    target_table_id: str,
    *,
    max_hops: int = MAX_PLANNING_HOPS,
    max_paths: int = MAX_PLANNING_PATHS,
) -> PathPlan:
    """Find the shortest approved join path(s) between two tables.

    - ``resolved``: exactly one shortest path (or the same table).
    - ``ambiguous``: several shortest paths with the same hop count; the
      caller must ask which meaning is intended.
    - ``none``: no approved path within ``max_hops``.
    - ``rejected``: every shortest path relies on a many-to-many join, which
      is unbounded and never planned automatically.
    """
    if source_table_id == target_table_id:
        return PathPlan(
            status=PlanStatus.RESOLVED,
            source_table_id=source_table_id,
            target_table_id=target_table_id,
            paths=(JoinPath(steps=()),),
        )
    graph: nx.MultiGraph[Any, Any, Any] = nx.MultiGraph()
    for edge in edges:
        if edge.from_table_id == edge.to_table_id:
            continue
        graph.add_edge(
            edge.from_table_id,
            edge.to_table_id,
            key=edge.relationship_id,
            edge=edge,
        )
    if source_table_id not in graph or target_table_id not in graph:
        return PathPlan(
            status=PlanStatus.NONE,
            source_table_id=source_table_id,
            target_table_id=target_table_id,
            reason="No approved join path connects these tables",
        )
    try:
        distance = int(
            nx.shortest_path_length(graph, source=source_table_id, target=target_table_id)
        )
    except nx.NetworkXNoPath:
        return PathPlan(
            status=PlanStatus.NONE,
            source_table_id=source_table_id,
            target_table_id=target_table_id,
            reason="No approved join path connects these tables",
        )
    if distance > max_hops:
        return PathPlan(
            status=PlanStatus.NONE,
            source_table_id=source_table_id,
            target_table_id=target_table_id,
            reason=f"Shortest approved path needs {distance} joins (limit {max_hops})",
        )

    walks = _shortest_edge_walks(graph, source_table_id, target_table_id, distance, max_paths)
    valid: list[_Walk] = []
    rejected_many_to_many = 0
    for walk in walks:
        if any(edge.cardinality == Cardinality.MANY_TO_MANY for _, _, edge in walk):
            rejected_many_to_many += 1
        else:
            valid.append(walk)
    if not valid:
        return PathPlan(
            status=PlanStatus.REJECTED,
            source_table_id=source_table_id,
            target_table_id=target_table_id,
            reason="Unbounded many-to-many joins cannot be used in a planned path",
        )
    paths = tuple(_build_path(walk) for walk in valid)
    if len(paths) > 1:
        reason = (
            f"{len(paths)} approved join paths connect these tables with {distance} "
            "join(s); ask which meaning is intended"
        )
        if rejected_many_to_many:
            reason += f" ({rejected_many_to_many} further path(s) rejected as many-to-many)"
        return PathPlan(
            status=PlanStatus.AMBIGUOUS,
            source_table_id=source_table_id,
            target_table_id=target_table_id,
            paths=paths,
            reason=reason,
        )
    return PathPlan(
        status=PlanStatus.RESOLVED,
        source_table_id=source_table_id,
        target_table_id=target_table_id,
        paths=paths,
    )
