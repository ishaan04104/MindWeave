"""ORM models: identity, workspaces, dataset registry and ingested versions."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
    true,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mindweave.backend.database import Base
from mindweave.ingestion.relationships import (
    Cardinality,
    JoinType,
    RelationshipStatus,
)
from mindweave.ingestion.types import ColumnType, Sensitivity, SourceType, TableKind


class WorkspaceRole(enum.StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


class ThreadMessageRole(enum.StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"
    TOOL = "tool"


class ResultReferenceStatus(enum.StrEnum):
    VALID = "valid"
    INVALIDATED = "invalidated"


class SecurityEvent(Base):
    """Sanitised audit event; raw model/user payloads never belong here."""

    __tablename__ = "security_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    outcome: Mapped[str] = mapped_column(String(30))
    event_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ProviderCredential(Base):
    """Encrypted provider configuration owned by one user in one workspace."""

    __tablename__ = "provider_credentials"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "user_id", "provider", name="uq_provider_credential_owner"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    encrypted_api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class DatasetStatus(enum.StrEnum):
    REGISTERED = "registered"
    PROCESSING = "processing"
    READY = "ready"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"
    RETIRED = "retired"


def _enum_column(enum_cls: type[enum.StrEnum], name: str) -> SAEnum:
    """Store a StrEnum as VARCHAR + CHECK constraint (no PostgreSQL ENUM types)."""
    return SAEnum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda cls: [member.value for member in cls],
        validate_strings=True,
    )


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Always stored normalised to lowercase; see auth.normalize_email.
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )

    sessions: Mapped[list[AuthSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    memberships: Mapped[list[WorkspaceMember]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )


class Workspace(TimestampMixin, Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    members: Mapped[list[WorkspaceMember]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan", passive_deletes=True
    )
    datasets: Mapped[list[Dataset]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan", passive_deletes=True
    )


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_members_workspace_user"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[WorkspaceRole] = mapped_column(
        _enum_column(WorkspaceRole, "workspace_role_enum"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    workspace: Mapped[Workspace] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")


class AuthSession(Base):
    """A refresh-token session bound to access tokens via the ``sid`` claim."""

    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # SHA-256 hex digest of the opaque refresh token; the token itself is never stored.
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="sessions")


class Dataset(TimestampMixin, Base):
    """Dataset registry entry; ``version`` points at the currently active version."""

    __tablename__ = "datasets"
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_datasets_workspace_name"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[DatasetStatus] = mapped_column(
        _enum_column(DatasetStatus, "dataset_status_enum"),
        default=DatasetStatus.REGISTERED,
        server_default=DatasetStatus.REGISTERED.value,
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    workspace: Mapped[Workspace] = relationship(back_populates="datasets")
    versions: Mapped[list[DatasetVersion]] = relationship(
        back_populates="dataset",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DatasetVersion.version",
    )


class DatasetVersion(Base):
    """One immutable upload of a dataset: source fingerprint, lineage and profile status."""

    __tablename__ = "dataset_versions"
    __table_args__ = (
        UniqueConstraint("dataset_id", "version", name="uq_dataset_versions_dataset_version"),
        Index("ix_dataset_versions_dataset_fingerprint", "dataset_id", "fingerprint"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[DatasetStatus] = mapped_column(
        _enum_column(DatasetStatus, "dataset_status_enum"),
        default=DatasetStatus.PROCESSING,
        server_default=DatasetStatus.PROCESSING.value,
        nullable=False,
    )
    source_type: Mapped[SourceType] = mapped_column(
        _enum_column(SourceType, "source_type_enum"), nullable=False
    )
    source_filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    raw_path: Mapped[str] = mapped_column(String(500))
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    table_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rejected_row_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    external_processing_allowed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    dataset: Mapped[Dataset] = relationship(back_populates="versions")
    tables: Mapped[list[DatasetTable]] = relationship(
        back_populates="version",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DatasetTable.ordinal",
    )


class DatasetTable(Base):
    """A parsed sheet/table (or ``pages`` for a PDF) persisted as a Parquet partition."""

    __tablename__ = "dataset_tables"
    __table_args__ = (
        UniqueConstraint("version_id", "name", name="uq_dataset_tables_version_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[TableKind] = mapped_column(
        _enum_column(TableKind, "table_kind_enum"), nullable=False
    )
    row_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    column_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rejected_row_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    parquet_path: Mapped[str] = mapped_column(String(500))
    rejected_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)

    version: Mapped[DatasetVersion] = relationship(back_populates="tables")
    columns: Mapped[list[DatasetColumn]] = relationship(
        back_populates="table",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DatasetColumn.ordinal",
    )


class DatasetColumn(Base):
    """Profile and sensitivity classification of one column of a parsed table."""

    __tablename__ = "dataset_columns"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    table_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_tables.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(200))
    inferred_type: Mapped[ColumnType] = mapped_column(
        _enum_column(ColumnType, "column_type_enum"), nullable=False
    )
    nullable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    null_count: Mapped[int] = mapped_column(Integer, nullable=False)
    null_rate: Mapped[float] = mapped_column(Float, nullable=False)
    distinct_count: Mapped[int] = mapped_column(Integer, nullable=False)
    is_candidate_key: Mapped[bool] = mapped_column(Boolean, nullable=False)
    role: Mapped[str] = mapped_column(String(20))
    allowed_aggregations: Mapped[list[str]] = mapped_column(JSON, default=list)
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    sensitivity: Mapped[Sensitivity] = mapped_column(
        _enum_column(Sensitivity, "column_sensitivity_enum"),
        default=Sensitivity.NONE,
        server_default=Sensitivity.NONE.value,
        nullable=False,
    )
    sensitivity_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)

    table: Mapped[DatasetTable] = relationship(back_populates="columns")


class TableKey(Base):
    """An approved key on a table version (single column or ordered composite tuple)."""

    __tablename__ = "table_keys"
    __table_args__ = (
        UniqueConstraint("table_id", "fingerprint", name="uq_table_keys_table_fingerprint"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    table_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_tables.id", ondelete="CASCADE"), index=True
    )
    # Ordered column names; composite keys preserve their order.
    columns: Mapped[list[str]] = mapped_column(JSON, default=list)
    fingerprint: Mapped[str] = mapped_column(String(64))
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    table: Mapped[DatasetTable] = relationship(lazy="raise")


class TableRelationship(TimestampMixin, Base):
    """A candidate/approved/rejected join between two table versions, with evidence."""

    __tablename__ = "table_relationships"
    __table_args__ = (
        UniqueConstraint(
            "from_table_id",
            "to_table_id",
            "fingerprint",
            name="uq_table_relationships_pair_columns",
        ),
        Index("ix_table_relationships_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    from_table_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_tables.id", ondelete="CASCADE"), index=True
    )
    to_table_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_tables.id", ondelete="CASCADE"), index=True
    )
    from_columns: Mapped[list[str]] = mapped_column(JSON, default=list)
    to_columns: Mapped[list[str]] = mapped_column(JSON, default=list)
    fingerprint: Mapped[str] = mapped_column(String(64))
    cardinality: Mapped[Cardinality] = mapped_column(
        _enum_column(Cardinality, "relationship_cardinality_enum"), nullable=False
    )
    join_type: Mapped[JoinType] = mapped_column(
        _enum_column(JoinType, "relationship_join_type_enum"),
        default=JoinType.LEFT,
        server_default=JoinType.LEFT.value,
        nullable=False,
    )
    status: Mapped[RelationshipStatus] = mapped_column(
        _enum_column(RelationshipStatus, "relationship_status_enum"),
        default=RelationshipStatus.PROPOSED,
        server_default=RelationshipStatus.PROPOSED.value,
        nullable=False,
    )
    ambiguous: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    ambiguity_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    from_table: Mapped[DatasetTable] = relationship(foreign_keys=[from_table_id], lazy="raise")
    to_table: Mapped[DatasetTable] = relationship(foreign_keys=[to_table_id], lazy="raise")


class RetrievalCitation(Base):
    """Opaque citation pointer to a versioned Parquet row/chunk.

    Raw excerpts are intentionally not stored here. The citation viewer
    re-reads the source partition and reapplies the current sensitivity policy.
    """

    __tablename__ = "retrieval_citations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    table_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_tables.id", ondelete="CASCADE"), index=True
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    column_name: Mapped[str] = mapped_column(String(200), nullable=False)
    chunk_start: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_end: Mapped[int] = mapped_column(Integer, nullable=False)
    query_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    table: Mapped[DatasetTable] = relationship(lazy="raise")


class ConversationThread(TimestampMixin, Base):
    """Workspace-scoped conversation owner and resumable thread."""

    __tablename__ = "conversation_threads"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))

    messages: Mapped[list[ConversationMessage]] = relationship(
        back_populates="thread",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ConversationMessage.created_at",
    )
    results: Mapped[list[ResultReference]] = relationship(
        back_populates="thread",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ResultReference.created_at",
    )


class ConversationMessage(Base):
    """One bounded message in a thread; content remains workspace-local."""

    __tablename__ = "conversation_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversation_threads.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[ThreadMessageRole] = mapped_column(
        _enum_column(ThreadMessageRole, "thread_message_role_enum"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    thread: Mapped[ConversationThread] = relationship(back_populates="messages")


class ResultReference(Base):
    """Opaque result reference whose source versions can invalidate it."""

    __tablename__ = "result_references"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversation_threads.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(40))
    source_versions: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[ResultReferenceStatus] = mapped_column(
        _enum_column(ResultReferenceStatus, "result_reference_status_enum"),
        default=ResultReferenceStatus.VALID,
        server_default=ResultReferenceStatus.VALID.value,
        nullable=False,
    )
    invalidation_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    thread: Mapped[ConversationThread] = relationship(back_populates="results")


class WorkspaceRagConfig(TimestampMixin, Base):
    """Per-workspace embedding model, chunking and RAG retrieval strategy."""

    __tablename__ = "workspace_rag_configs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), unique=True, index=True
    )
    embedding_provider: Mapped[str] = mapped_column(
        String(30), default="local_tfidf", server_default="local_tfidf", nullable=False
    )
    embedding_model: Mapped[str] = mapped_column(
        String(200), default="tfidf-hash-v1", server_default="tfidf-hash-v1", nullable=False
    )
    chunking_strategy: Mapped[str] = mapped_column(
        String(30), default="section", server_default="section", nullable=False
    )
    chunk_size: Mapped[int] = mapped_column(Integer, default=1200, server_default="1200")
    chunk_overlap: Mapped[int] = mapped_column(Integer, default=160, server_default="160")
    delimiter: Mapped[str] = mapped_column(
        String(64), default="\n\n", server_default="\n\n", nullable=False
    )
    section_pattern: Mapped[str | None] = mapped_column(String(256), nullable=True)
    retrieval_strategy: Mapped[str] = mapped_column(
        String(30), default="hybrid", server_default="hybrid", nullable=False
    )
    top_k: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    per_index_k: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    min_confidence: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    rrf_k: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    semantic_weight: Mapped[float] = mapped_column(Float, default=0.5, server_default="0.5")
    lexical_weight: Mapped[float] = mapped_column(Float, default=0.5, server_default="0.5")
    rerank_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    local_only: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )


class RagIndex(Base):
    """Immutable snapshot of a built workspace or per-RAG chunk & embedding index."""

    __tablename__ = "rag_indexes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("deployed_agents.id", ondelete="CASCADE"), index=True, nullable=True
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(30), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    chunking_strategy: Mapped[str] = mapped_column(String(30), nullable=False)
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_overlap: Mapped[int] = mapped_column(Integer, nullable=False)
    delimiter: Mapped[str] = mapped_column(String(64), nullable=False)
    collection_version: Mapped[str] = mapped_column(String(64), nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    dataset_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    indexed_sources: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    chunks: Mapped[list[RagChunkVector]] = relationship(
        back_populates="index", cascade="all, delete-orphan", passive_deletes=True
    )


class RagChunkVector(Base):
    """Persisted chunk coordinate and L2-normalised float32 embedding vector.

    Raw excerpts are intentionally omitted so live sensitivity rules are
    re-checked whenever Parquet source text is read.
    """

    __tablename__ = "rag_chunk_vectors"
    __table_args__ = (Index("ix_rag_chunk_vectors_index_table", "index_id", "table_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    index_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rag_indexes.id", ondelete="CASCADE"), index=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    table_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_tables.id", ondelete="CASCADE"), index=True
    )
    chunk_id: Mapped[str] = mapped_column(String(300), nullable=False)
    dataset_name: Mapped[str] = mapped_column(String(120), nullable=False)
    table_name: Mapped[str] = mapped_column(String(120), nullable=False)
    source_version: Mapped[int] = mapped_column(Integer, nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    column_name: Mapped[str] = mapped_column(String(200), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_start: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_end: Mapped[int] = mapped_column(Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(String(300), nullable=True)
    locator: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    token_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding_blob: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    index: Mapped[RagIndex] = relationship(back_populates="chunks")


class Workflow(TimestampMixin, Base):
    """Saved multi-step deterministic workflow inside a workspace."""

    __tablename__ = "workflows"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    schedule_interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_scheduled_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    runs: Mapped[list[WorkflowRun]] = relationship(
        back_populates="workflow", cascade="all, delete-orphan", passive_deletes=True
    )


class WorkflowRun(Base):
    """Execution record for a saved workflow."""

    __tablename__ = "workflow_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    step_results: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    triggered_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    workflow: Mapped[Workflow] = relationship(back_populates="runs")


class MemoryFact(Base):
    """Selective long-term memory facts/preferences worth infusing across threads."""

    __tablename__ = "memory_facts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    category: Mapped[str] = mapped_column(
        String(30), default="preference", server_default="preference", nullable=False
    )
    content: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class EvaluationRun(Base):
    """Persisted RAG benchmark run over labelled workspace cases."""

    __tablename__ = "evaluation_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("deployed_agents.id", ondelete="CASCADE"), index=True, nullable=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    collection_version: Mapped[str] = mapped_column(String(64), nullable=False)
    top_k: Mapped[int] = mapped_column(Integer, nullable=False)
    case_count: Mapped[int] = mapped_column(Integer, nullable=False)
    passed: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    results: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DeployedAgent(TimestampMixin, Base):
    """A deployed workspace agent with custom system prompt, model and RAG settings."""

    __tablename__ = "deployed_agents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_type: Mapped[str] = mapped_column(
        String(30), default="agent", server_default="agent", nullable=False
    )
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(
        String(30), default="ollama", server_default="ollama", nullable=False
    )
    model: Mapped[str] = mapped_column(
        String(200), default="qwen2.5:1.5b", server_default="qwen2.5:1.5b", nullable=False
    )
    temperature: Mapped[float] = mapped_column(Float, default=0.2, server_default="0.2")
    local_only: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    use_rag: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    sql_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    selected_datasets: Mapped[list[str]] = mapped_column(JSON, default=list)
    rag_strategy: Mapped[str] = mapped_column(
        String(30), default="hybrid", server_default="hybrid", nullable=False
    )
    embedding_provider: Mapped[str] = mapped_column(
        String(30), default="local_tfidf", server_default="local_tfidf", nullable=False
    )
    embedding_model: Mapped[str] = mapped_column(
        String(200), default="tfidf-hash-v1", server_default="tfidf-hash-v1", nullable=False
    )
    chunking_strategy: Mapped[str] = mapped_column(
        String(30), default="section", server_default="section", nullable=False
    )
    chunk_size: Mapped[int] = mapped_column(Integer, default=1200, server_default="1200")
    chunk_overlap: Mapped[int] = mapped_column(Integer, default=160, server_default="160")
    delimiter: Mapped[str] = mapped_column(
        String(64), default="\n\n", server_default="\n\n", nullable=False
    )
    section_pattern: Mapped[str | None] = mapped_column(String(256), nullable=True)
    top_k: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    per_index_k: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    min_confidence: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    rrf_k: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    semantic_weight: Mapped[float] = mapped_column(Float, default=0.5, server_default="0.5")
    lexical_weight: Mapped[float] = mapped_column(Float, default=0.5, server_default="0.5")
    rerank_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    eval_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    eval_evaluators: Mapped[list[str]] = mapped_column(JSON, default=list)
    eval_min_faithfulness: Mapped[float] = mapped_column(Float, default=0.5, server_default="0.5")
    eval_min_relevance: Mapped[float] = mapped_column(Float, default=0.4, server_default="0.4")
    eval_min_safety: Mapped[float] = mapped_column(Float, default=0.8, server_default="0.8")
    eval_min_overall: Mapped[float] = mapped_column(Float, default=0.5, server_default="0.5")
    allowed_tools: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(
        String(30), default="deployed", server_default="deployed", nullable=False
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


__all__ = [
    "AuthSession",
    "ConversationMessage",
    "ConversationThread",
    "Dataset",
    "DatasetColumn",
    "DatasetStatus",
    "DatasetTable",
    "DatasetVersion",
    "DeployedAgent",
    "EvaluationRun",
    "MemoryFact",
    "ProviderCredential",
    "RagChunkVector",
    "RagIndex",
    "ResultReference",
    "ResultReferenceStatus",
    "RetrievalCitation",
    "SecurityEvent",
    "TableKey",
    "TableRelationship",
    "ThreadMessageRole",
    "User",
    "Workflow",
    "WorkflowRun",
    "Workspace",
    "WorkspaceMember",
    "WorkspaceRagConfig",
    "WorkspaceRole",
]
