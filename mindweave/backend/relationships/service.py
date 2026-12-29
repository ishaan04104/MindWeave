"""Schema graph, approved keys, relationship discovery and join planning services.

All functions are workspace-scoped: callers pass the workspace id already
authorised by ``mindweave.security.access``. Candidate discovery reads Parquet
columns locally, stores only safe evidence (example values are masked for
sensitive/needs-review columns) and never changes ingestion status.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pyarrow.parquet as pq
from sqlalchemy import Select, select
from sqlalchemy.orm import Session, joinedload, selectinload

from mindweave.backend.models import (
    Dataset,
    DatasetStatus,
    DatasetTable,
    DatasetVersion,
    TableKey,
    TableRelationship,
)
from mindweave.backend.schemas.relationships import (
    DiscoverResult,
    GraphColumnPublic,
    GraphNodePublic,
    JoinPathPublic,
    JoinPathsPublic,
    JoinPathStepPublic,
    RelationshipPublic,
    SchemaGraphPublic,
    TableKeyPublic,
)
from mindweave.ingestion.graph_render import (
    RenderColumn,
    RenderEdge,
    RenderNode,
)
from mindweave.ingestion.graph_render import (
    render_schema_svg as _render_svg,
)
from mindweave.ingestion.relationships import (
    CandidateProposal,
    Cardinality,
    DiscoveryColumn,
    DiscoveryTable,
    JoinPath,
    JoinType,
    PathEdge,
    PathPlan,
    RelationshipStatus,
    ReviewDecision,
    build_join_evidence,
    columns_fingerprint,
    discover_candidates,
    find_approved_paths,
    key_violation,
)
from mindweave.ingestion.storage import resolve_storage_path
from mindweave.ingestion.types import ColumnType, Sensitivity

logger = logging.getLogger(__name__)

_ACTIVE_STATUSES = (DatasetStatus.READY, DatasetStatus.NEEDS_REVIEW)


class SchemaNotFoundError(Exception):
    """A table, key or relationship does not exist in this workspace's active schema."""


class SchemaConflictError(Exception):
    """The requested schema decision conflicts with the stored data or state."""


class SchemaValidationError(Exception):
    """The request is syntactically valid but names columns that do not exist."""


# ---------------------------------------------------------------------------
# Queries and serialisation
# ---------------------------------------------------------------------------


def load_active_tables(db: Session, workspace_id: UUID) -> list[DatasetTable]:
    """Tables belonging to each dataset's currently active (ready/needs-review) version."""
    stmt = (
        select(DatasetTable)
        .join(DatasetVersion, DatasetTable.version_id == DatasetVersion.id)
        .join(Dataset, DatasetVersion.dataset_id == Dataset.id)
        .where(
            Dataset.workspace_id == workspace_id,
            DatasetVersion.version == Dataset.version,
            DatasetVersion.status.in_(_ACTIVE_STATUSES),
        )
        .options(
            joinedload(DatasetTable.version).joinedload(DatasetVersion.dataset),
            selectinload(DatasetTable.columns),
        )
        .order_by(Dataset.name, DatasetTable.ordinal, DatasetTable.id)
    )
    return list(db.scalars(stmt))


def _get_active_table(db: Session, workspace_id: UUID, table_id: UUID) -> DatasetTable:
    for table in load_active_tables(db, workspace_id):
        if table.id == table_id:
            return table
    raise SchemaNotFoundError("Table not found")


def _relationship_stmt(workspace_id: UUID, *criteria: Any) -> Select[TableRelationship]:
    return (
        select(TableRelationship)
        .where(TableRelationship.workspace_id == workspace_id, *criteria)
        .options(
            joinedload(TableRelationship.from_table)
            .joinedload(DatasetTable.version)
            .joinedload(DatasetVersion.dataset),
            joinedload(TableRelationship.to_table)
            .joinedload(DatasetTable.version)
            .joinedload(DatasetVersion.dataset),
        )
        .order_by(TableRelationship.created_at, TableRelationship.id)
    )


def _active_relationships(
    db: Session, workspace_id: UUID, active_table_ids: set[UUID] | None = None
) -> list[TableRelationship]:
    if active_table_ids is None:
        active_table_ids = {table.id for table in load_active_tables(db, workspace_id)}
    rows = db.scalars(_relationship_stmt(workspace_id)).all()
    return [
        row
        for row in rows
        if row.from_table_id in active_table_ids and row.to_table_id in active_table_ids
    ]


def _column_label(dataset_name: str, table_name: str, columns: Sequence[str]) -> str:
    if len(columns) == 1:
        return f"{dataset_name}.{table_name}.{columns[0]}"
    return f"{dataset_name}.{table_name}.({', '.join(columns)})"


def _relationship_labels(row: TableRelationship) -> tuple[str, str]:
    from_version = row.from_table.version
    to_version = row.to_table.version
    return (
        _column_label(from_version.dataset.name, row.from_table.name, list(row.from_columns)),
        _column_label(to_version.dataset.name, row.to_table.name, list(row.to_columns)),
    )


def _key_public(key: TableKey) -> TableKeyPublic:
    return TableKeyPublic(
        id=key.id,
        workspace_id=key.workspace_id,
        table_id=key.table_id,
        columns=list(key.columns),
        approved_by_id=key.approved_by_id,
        approved_at=key.approved_at,
        created_at=key.created_at,
    )


def _relationship_public(row: TableRelationship) -> RelationshipPublic:
    from_table = row.from_table
    to_table = row.to_table
    from_version = from_table.version
    to_version = to_table.version
    from_dataset = from_version.dataset
    to_dataset = to_version.dataset
    from_label, to_label = _relationship_labels(row)
    return RelationshipPublic(
        id=row.id,
        workspace_id=row.workspace_id,
        status=row.status,
        cardinality=row.cardinality,
        join_type=row.join_type,
        from_table_id=row.from_table_id,
        from_dataset_id=from_dataset.id,
        from_dataset_name=from_dataset.name,
        from_table_name=from_table.name,
        from_version=from_version.version,
        from_columns=list(row.from_columns),
        from_label=from_label,
        to_table_id=row.to_table_id,
        to_dataset_id=to_dataset.id,
        to_dataset_name=to_dataset.name,
        to_table_name=to_table.name,
        to_version=to_version.version,
        to_columns=list(row.to_columns),
        to_label=to_label,
        ambiguous=row.ambiguous,
        ambiguity_reason=row.ambiguity_reason,
        score=row.score,
        evidence=dict(row.evidence),
        decided_by_id=row.decided_by_id,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def build_schema_graph(db: Session, workspace_id: UUID) -> SchemaGraphPublic:
    tables = load_active_tables(db, workspace_id)
    active_ids = {table.id for table in tables}
    keys = list(
        db.scalars(
            select(TableKey)
            .where(TableKey.workspace_id == workspace_id)
            .order_by(TableKey.approved_at, TableKey.id)
        )
    )
    keys_by_table: dict[UUID, list[TableKey]] = defaultdict(list)
    for key in keys:
        if key.table_id in active_ids:
            keys_by_table[key.table_id].append(key)

    relationships = [
        _relationship_public(row) for row in _active_relationships(db, workspace_id, active_ids)
    ]
    relationships.sort(
        key=lambda rel: (rel.from_label, rel.to_label, rel.status.value, str(rel.id))
    )

    nodes: list[GraphNodePublic] = []
    for table in tables:
        version = table.version
        dataset = version.dataset
        table_keys = keys_by_table.get(table.id, [])
        approved_single = {key.columns[0] for key in table_keys if len(key.columns) == 1}
        columns = [
            GraphColumnPublic(
                id=column.id,
                name=column.name,
                ordinal=column.ordinal,
                inferred_type=column.inferred_type,
                nullable=column.nullable,
                role=column.role,
                is_candidate_key=column.is_candidate_key,
                is_approved_key=any(column.name in key.columns for key in table_keys),
                sensitivity=column.sensitivity,
                sensitivity_reason=column.sensitivity_reason,
            )
            for column in table.columns
        ]
        candidate_keys = [
            [column.name]
            for column in table.columns
            if column.is_candidate_key and column.name not in approved_single
        ]
        nodes.append(
            GraphNodePublic(
                table_id=table.id,
                dataset_id=dataset.id,
                dataset_name=dataset.name,
                version=version.version,
                version_id=version.id,
                table_name=table.name,
                label=f"{dataset.name}.{table.name}",
                kind=table.kind,
                row_count=table.row_count,
                column_count=table.column_count,
                columns=columns,
                candidate_keys=candidate_keys,
                approved_keys=[_key_public(key) for key in table_keys],
            )
        )

    return SchemaGraphPublic(
        workspace_id=workspace_id,
        node_count=len(nodes),
        edge_count=len(relationships),
        proposed_count=sum(1 for rel in relationships if rel.status is RelationshipStatus.PROPOSED),
        approved_count=sum(1 for rel in relationships if rel.status is RelationshipStatus.APPROVED),
        rejected_count=sum(1 for rel in relationships if rel.status is RelationshipStatus.REJECTED),
        ambiguous_count=sum(
            1
            for rel in relationships
            if rel.ambiguous and rel.status is not RelationshipStatus.REJECTED
        ),
        nodes=nodes,
        relationships=relationships,
    )


def list_relationships(
    db: Session, workspace_id: UUID, *, status: RelationshipStatus | None = None
) -> list[RelationshipPublic]:
    rows = _active_relationships(db, workspace_id)
    rels = [_relationship_public(row) for row in rows]
    rels.sort(key=lambda rel: (rel.from_label, rel.to_label, rel.status.value, str(rel.id)))
    if status is not None:
        rels = [rel for rel in rels if rel.status is status]
    return rels


def list_keys(db: Session, workspace_id: UUID) -> list[TableKey]:
    active_ids = {table.id for table in load_active_tables(db, workspace_id)}
    rows = db.scalars(
        select(TableKey)
        .where(TableKey.workspace_id == workspace_id)
        .order_by(TableKey.approved_at, TableKey.id)
    )
    return [key for key in rows if key.table_id in active_ids]


# ---------------------------------------------------------------------------
# Relationship discovery
# ---------------------------------------------------------------------------


def _discovery_table(table: DatasetTable) -> DiscoveryTable:
    version = table.version
    dataset = version.dataset
    return DiscoveryTable(
        table_id=str(table.id),
        dataset_id=str(dataset.id),
        dataset_name=dataset.name,
        version=version.version,
        name=table.name,
        row_count=table.row_count,
        kind=table.kind,
        columns=tuple(
            DiscoveryColumn(
                name=column.name,
                inferred_type=column.inferred_type,
                null_count=column.null_count,
                distinct_count=column.distinct_count,
                sensitivity=column.sensitivity,
                is_candidate_key=column.is_candidate_key,
            )
            for column in table.columns
        ),
    )


def _load_parquet_column(storage_root: Path, parquet_rel: str, column_name: str) -> list[Any]:
    path = resolve_storage_path(storage_root, parquet_rel)
    arrow_table = pq.read_table(path, columns=[column_name])
    return list(arrow_table.column(0).to_pylist())


def _refresh_ambiguity(db: Session, workspace_id: UUID, active_table_ids: set[UUID]) -> None:
    rows = _active_relationships(db, workspace_id, active_table_ids)
    groups: dict[tuple[UUID, tuple[str, ...]], list[TableRelationship]] = defaultdict(list)
    for row in rows:
        if row.status is RelationshipStatus.REJECTED:
            continue
        groups[(row.from_table_id, tuple(row.from_columns))].append(row)
    for row in rows:
        if row.status is RelationshipStatus.REJECTED:
            row.ambiguous = False
            row.ambiguity_reason = None
            continue
        group = groups[(row.from_table_id, tuple(row.from_columns))]
        if len(group) > 1:
            from_label, _ = _relationship_labels(row)
            targets = sorted(_relationship_labels(other)[1] for other in group)
            row.ambiguous = True
            row.ambiguity_reason = (
                f"{from_label} matches {len(group)} candidate targets: {', '.join(targets)}"
            )
        else:
            row.ambiguous = False
            row.ambiguity_reason = None
    db.flush()


def _new_relationship(workspace_id: UUID, proposal: CandidateProposal) -> TableRelationship:
    return TableRelationship(
        workspace_id=workspace_id,
        from_table_id=UUID(proposal.from_table_id),
        to_table_id=UUID(proposal.to_table_id),
        from_columns=list(proposal.from_columns),
        to_columns=list(proposal.to_columns),
        fingerprint=proposal.fingerprint,
        cardinality=proposal.cardinality,
        join_type=proposal.join_type,
        status=RelationshipStatus.PROPOSED,
        ambiguous=proposal.ambiguous,
        ambiguity_reason=proposal.ambiguity_reason,
        score=proposal.score,
        evidence=proposal.evidence,
    )


def discover_relationships(db: Session, workspace_id: UUID, storage_root: Path) -> DiscoverResult:
    """Score join candidates among active tables and persist new proposals."""
    tables = load_active_tables(db, workspace_id)
    active_ids = {table.id for table in tables}
    snapshots = [_discovery_table(table) for table in tables]
    parquet_by_table = {str(table.id): table.parquet_path for table in tables}
    cache: dict[tuple[str, str], list[Any]] = {}

    def load_values(table: DiscoveryTable, column: DiscoveryColumn) -> Sequence[Any]:
        cache_key = (table.table_id, column.name)
        if cache_key not in cache:
            cache[cache_key] = _load_parquet_column(
                storage_root, parquet_by_table[table.table_id], column.name
            )
        return cache[cache_key]

    proposals = discover_candidates(snapshots, load_values)
    existing_rows = db.execute(
        select(
            TableRelationship.from_table_id,
            TableRelationship.to_table_id,
            TableRelationship.fingerprint,
        ).where(TableRelationship.workspace_id == workspace_id)
    ).all()
    existing: set[tuple[UUID, UUID, str]] = {(row[0], row[1], row[2]) for row in existing_rows}
    created = 0
    for proposal in proposals:
        fingerprint = proposal.fingerprint
        pair = (UUID(proposal.from_table_id), UUID(proposal.to_table_id), fingerprint)
        if pair in existing:
            continue
        db.add(_new_relationship(workspace_id, proposal))
        existing.add(pair)
        created += 1
    db.flush()
    _refresh_ambiguity(db, workspace_id, active_ids)
    db.commit()
    rows = _active_relationships(db, workspace_id, active_ids)
    return DiscoverResult(
        created=created,
        total=len(rows),
        ambiguous=sum(1 for row in rows if row.ambiguous),
    )


def discover_relationships_safe(db: Session, *, workspace_id: UUID, storage_root: Path) -> None:
    """Run discovery after an upload without ever failing the upload itself."""
    try:
        discover_relationships(db, workspace_id, storage_root)
    except Exception:
        db.rollback()
        logger.exception("Relationship discovery failed for workspace %s", workspace_id)


# ---------------------------------------------------------------------------
# Approved keys
# ---------------------------------------------------------------------------


def approve_key(
    db: Session,
    *,
    workspace_id: UUID,
    table_id: UUID,
    columns: Sequence[str],
    approved_by_id: UUID,
    storage_root: Path,
) -> TableKey:
    """Approve an ordered key tuple after verifying uniqueness and non-nullness on data."""
    table = _get_active_table(db, workspace_id, table_id)
    columns = list(columns)
    by_name = {column.name: column for column in table.columns}
    unknown = [name for name in columns if name not in by_name]
    if unknown:
        raise SchemaValidationError(f"Unknown column(s): {', '.join(unknown)}")
    if any(by_name[name].inferred_type == ColumnType.EMPTY for name in columns):
        raise SchemaConflictError("Key columns contain no values")
    fingerprint = columns_fingerprint(columns)
    existing = db.scalar(
        select(TableKey).where(TableKey.table_id == table.id, TableKey.fingerprint == fingerprint)
    )
    if existing is not None:
        raise SchemaConflictError("These columns are already an approved key for this table")

    values: dict[str, Sequence[Any]] = {
        name: _load_parquet_column(storage_root, table.parquet_path, name) for name in columns
    }
    problem = key_violation(values)
    if problem is not None:
        raise SchemaConflictError(problem)

    key = TableKey(
        workspace_id=workspace_id,
        table_id=table.id,
        columns=columns,
        fingerprint=fingerprint,
        approved_by_id=approved_by_id,
        approved_at=datetime.now(UTC),
    )
    db.add(key)
    db.commit()
    db.refresh(key)
    return key


def revoke_key(db: Session, workspace_id: UUID, key_id: UUID) -> None:
    key = db.scalar(
        select(TableKey).where(TableKey.id == key_id, TableKey.workspace_id == workspace_id)
    )
    if key is None:
        raise SchemaNotFoundError("Key not found")
    db.delete(key)
    db.commit()


# ---------------------------------------------------------------------------
# Relationship review
# ---------------------------------------------------------------------------


def _revalidate_relationship(
    row: TableRelationship, storage_root: Path
) -> tuple[dict[str, Any], Cardinality]:
    if len(row.from_columns) != 1 or len(row.to_columns) != 1:
        raise SchemaConflictError("Only single-column join proposals can be approved in this phase")
    from_table = row.from_table
    to_table = row.to_table
    from_name = row.from_columns[0]
    to_name = row.to_columns[0]
    from_column = {column.name: column for column in from_table.columns}.get(from_name)
    to_column = {column.name: column for column in to_table.columns}.get(to_name)
    if from_column is None or to_column is None:
        raise SchemaConflictError("Relationship columns no longer exist in the active schema")

    previous = dict(row.evidence or {})
    evidence = build_join_evidence(
        source_values=_load_parquet_column(storage_root, from_table.parquet_path, from_name),
        target_values=_load_parquet_column(storage_root, to_table.parquet_path, to_name),
        source_type=from_column.inferred_type,
        target_type=to_column.inferred_type,
        name_match=str(previous.get("name_match", "exact_column_name")),
        name_score=float(previous.get("name_score", 1.0)),
        mask_values=(
            from_column.sensitivity != Sensitivity.NONE or to_column.sensitivity != Sensitivity.NONE
        ),
    )
    if not evidence["target_unique"]:
        raise SchemaConflictError(
            "Target columns are not unique; an unbounded many-to-many join cannot be approved"
        )
    if int(evidence["matched_source_distinct"]) <= 0:
        raise SchemaConflictError("No source keys match the target columns")
    cardinality = (
        Cardinality.ONE_TO_ONE
        if evidence["source_duplicate_count"] == 0
        else Cardinality.MANY_TO_ONE
    )
    return evidence, cardinality


def review_relationship(
    db: Session,
    *,
    workspace_id: UUID,
    relationship_id: UUID,
    decision: ReviewDecision,
    join_type: JoinType | None,
    note: str | None,
    decided_by_id: UUID,
    storage_root: Path,
) -> RelationshipPublic:
    """Approve (revalidating from data) or reject a proposed join."""
    row = db.scalar(_relationship_stmt(workspace_id).where(TableRelationship.id == relationship_id))
    if row is None:
        raise SchemaNotFoundError("Relationship not found")
    active_ids = {table.id for table in load_active_tables(db, workspace_id)}
    if row.from_table_id not in active_ids or row.to_table_id not in active_ids:
        raise SchemaConflictError(
            "This relationship refers to a superseded schema version; rediscover relationships"
        )
    now = datetime.now(UTC)
    if decision is ReviewDecision.REJECT:
        row.status = RelationshipStatus.REJECTED
    else:
        evidence, cardinality = _revalidate_relationship(row, storage_root)
        row.evidence = evidence
        row.score = float(evidence["score"])
        row.cardinality = cardinality
        if join_type is not None:
            row.join_type = join_type
        row.status = RelationshipStatus.APPROVED
    row.decided_by_id = decided_by_id
    row.decided_at = now
    row.decision_note = note
    db.flush()
    _refresh_ambiguity(db, workspace_id, active_ids)
    db.commit()
    loaded = db.scalar(
        _relationship_stmt(workspace_id).where(TableRelationship.id == relationship_id)
    )
    if loaded is None:  # pragma: no cover - just committed
        raise RuntimeError("Failed to reload relationship")
    return _relationship_public(loaded)


# ---------------------------------------------------------------------------
# Approved-path planning and rendering
# ---------------------------------------------------------------------------


def _path_edge(row: TableRelationship) -> PathEdge:
    return PathEdge(
        relationship_id=str(row.id),
        from_table_id=str(row.from_table_id),
        to_table_id=str(row.to_table_id),
        from_columns=tuple(row.from_columns),
        to_columns=tuple(row.to_columns),
        cardinality=row.cardinality,
        join_type=row.join_type,
    )


def _path_public(path: JoinPath) -> JoinPathPublic:
    return JoinPathPublic(
        steps=[
            JoinPathStepPublic(
                relationship_id=UUID(step.relationship_id),
                source_table_id=UUID(step.source_table_id),
                target_table_id=UUID(step.target_table_id),
                source_columns=list(step.source_columns),
                target_columns=list(step.target_columns),
                traverse=step.traverse,
                cardinality=step.cardinality,
                declared_cardinality=step.declared_cardinality,
                join_type=step.join_type,
            )
            for step in path.steps
        ]
    )


def plan_join_paths(
    db: Session, workspace_id: UUID, source_table_id: UUID, target_table_id: UUID
) -> JoinPathsPublic:
    """Plan a join path over approved relationships only."""
    active_ids = {table.id for table in load_active_tables(db, workspace_id)}
    if source_table_id not in active_ids or target_table_id not in active_ids:
        raise SchemaNotFoundError("Source or target table not found")
    edges = [
        _path_edge(row)
        for row in _active_relationships(db, workspace_id, active_ids)
        if row.status is RelationshipStatus.APPROVED
    ]
    plan: PathPlan = find_approved_paths(edges, str(source_table_id), str(target_table_id))
    return JoinPathsPublic(
        status=plan.status,
        source_table_id=source_table_id,
        target_table_id=target_table_id,
        reason=plan.reason,
        paths=[_path_public(path) for path in plan.paths],
    )


def render_schema_svg(db: Session, workspace_id: UUID) -> str:
    """Render the active schema graph as a standalone SVG document."""
    graph = build_schema_graph(db, workspace_id)
    nodes = [
        RenderNode(
            id=str(node.table_id),
            title=node.label,
            subtitle=f"v{node.version} · {node.row_count} rows · {node.dataset_name}",
            columns=tuple(
                RenderColumn(
                    name=column.name,
                    inferred_type=column.inferred_type.value,
                    is_candidate_key=column.is_candidate_key,
                    is_approved_key=column.is_approved_key,
                    sensitivity=column.sensitivity.value,
                )
                for column in node.columns
            ),
        )
        for node in graph.nodes
    ]
    edges = [
        RenderEdge(
            id=str(rel.id),
            source_id=str(rel.from_table_id),
            target_id=str(rel.to_table_id),
            source_column=", ".join(rel.from_columns),
            target_column=", ".join(rel.to_columns),
            cardinality=rel.cardinality.value,
            join_type=rel.join_type.value,
            status=rel.status.value,
            ambiguous=rel.ambiguous,
        )
        for rel in graph.relationships
    ]
    return _render_svg(nodes, edges)
