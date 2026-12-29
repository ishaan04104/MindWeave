# MindWeave

A conversational platform for documents, spreadsheets and databases — *from a question to a verifiable answer*.

This repository implements the **MindWeave Implementation Guide (v1.0)** phase by phase.
Current status: **Phase 09 — Security** is complete (see [Phase roadmap](#phase-roadmap)).

---

## Phase roadmap

| Phase | Deliverable | Status |
|------:|-------------|--------|
| 01 | Foundation: FastAPI, authentication, PostgreSQL, Docker artifacts. Two workspaces cannot see each other's datasets. | ✅ Complete |
| 02 | Ingestion: parse a workbook and a PDF; lineage, types, permissions, rejected rows | ✅ Complete |
| 03 | Relationships: schema graph, approve a key, reject an ambiguous join | ✅ Complete |
| 04 | Analytics: execute the page-7 JSON plan through an allowlisted Pandas registry | ✅ Complete |
| 05 | SQL: same plan against a read-only database, prove result parity | ✅ Complete |
| 06 | Retrieval: retrieval advisor, six-way benchmark, citation viewer | ✅ Complete |
| 07 | Agents: LangGraph, MCP and provider routing with failure handling | ✅ Complete |
| 08 | Memory: resume threads, invalidate outdated results, cache isolation | ✅ Complete |
| 09 | Security: redaction, permissions and model-boundary tests | ✅ Complete |
| 10 | Evaluation: regression fixtures and sanitised trace dashboard | Planned |
| 11 | Prediction: baseline model on a leakage-checked split | Planned |
| 12 | Release: staging deploy, rollback test, reproducible demo | Planned |

**Phase 01 exit condition (verified by tests):** two workspaces cannot see each other's
datasets — see `tests/integration/test_dataset_isolation.py`.

**Phase 02 exit condition (verified by tests):** parse a workbook and a PDF and record lineage,
types, permissions and rejected rows — see `tests/integration/test_ingestion.py`.

**Phase 03 exit condition (verified by tests):** render a schema graph, approve a key and reject an
ambiguous join — see `tests/integration/test_relationships.py` and the Streamlit UI in
`frontend/app.py`.

**Phase 04 exit condition (verified by tests):** execute the page-7 JSON plan through an allowlisted
Pandas registry and verify the expected Engineering/Operations result — see
`tests/integration/test_analytics.py`.

**Phase 05 exit condition (verified by tests):** execute the same validated plan through read-only
DuckDB SQL over the immutable Parquet snapshot and prove exact Pandas parity — see
`test_execute_sql_reproduces_pandas_result_with_read_only_query`.

**Phase 06 exit condition (verified by tests):** advise a retrieval strategy, run six deterministic
local baselines and return a permission-checked citation that can be opened — see
`tests/unit/test_retrieval.py` and `tests/integration/test_retrieval.py`.

**Phase 07 exit condition (verified by tests):** route a request through typed tool/provider
contracts, keep restricted data local, and fail closed when the chosen provider is unavailable —
see `tests/unit/test_agents.py` and `tests/integration/test_agents.py`.

**Phase 08 exit condition (verified by tests):** resume a scoped thread and invalidate its result
reference after a source version changes — see `tests/integration/test_memory.py`.

**Phase 09 exit condition (verified by tests):** redact common identifiers, block restricted data
from remote model boundaries, and restrict audit events to admin users — see
`tests/unit/test_security.py` and `tests/integration/test_security.py`.

---

## Architecture (Phase 09)

```
Next.js UI (frontend-next, port 5173)          Direct API clients / Swagger UI
        │  httpx + JWT bearer token                    │
        └──────────────────┬────────────────────────────┘
                           ▼
FastAPI (mindweave/backend)  ──  SQLAlchemy 2.0 + Alembic  ──►  PostgreSQL 16 (+ pgvector)
   auth · workspaces · datasets · versions · relationships · analytics · SQL parity    var/pgdata
   · keys · schema graph · join paths · health
        │
        ├──  Ingestion pipeline (mindweave/ingestion, in-process, local-only)
        │      register → inspect → extract → classify → profile → persist → publish
        │      XLSX (openpyxl) · CSV (csv) · PDF (PyMuPDF) → typed Parquet (PyArrow)
        │      var/storage/{uploads,parquet,rejected}/<workspace>/<dataset>/v<n>/
        │
         ├──  Relationship discovery + planning (mindweave/ingestion/relationships.py)
         │      candidate joins from profiles & Parquet values → approval → NetworkX paths
         │      pure-Python SVG schema graph (mindweave/ingestion/graph_render.py)
         │
         ├──  Analytics (mindweave/analytics + mindweave/backend/analytics)
         │      strict plan → schema/permission validation → fixed Pandas registry → result contract
         │
         ├──  SQL parity (mindweave/backend/analytics/sql.py)
         │      same plan → quoted SQL + bound values → SQLGlot policy → DuckDB read-only snapshot
         │
         ├──  Retrieval (mindweave/retrieval + mindweave/backend/retrieval)
         │      advisor → bounded local lexical/character baselines → opaque citation viewer
         │
         ├──  Agents (mindweave/agents + mindweave/gateway)
         │      typed state → policy-first provider route → bounded tool contracts/fallbacks
         │
         ├──  Memory (mindweave/backend/memory)
         │      owner-scoped threads → messages/result references → source-version invalidation
         │
          └──  Security boundary + Redis 8 (redaction/audit; health check today)
```

- **Package layout** follows the guide: `mindweave/backend` (API, auth, config, schemas, ORM models),
  `mindweave/security` (access control), `mindweave/ingestion` (parsers, profiling, local
  sensitive-column classification, Parquet writer, storage layout, relationship discovery and
  graph rendering), plus the strict allowlisted `analytics` package. The Streamlit client lives in
  `frontend/`.
- **Trust boundaries** are enforced in application code: every request verifies the session,
  every workspace route re-checks membership and role, and every dataset query is scoped by
  `workspace_id`. Non-members receive `404` so workspace existence is not disclosed.
- **Auth**: Argon2id password hashes, short-lived JWT access tokens (30 min) bound to a
  server-side session (`sid` claim), and single-use refresh tokens (14 days, stored only as
  SHA-256 digests, rotated on every refresh). Logout revokes the session immediately.
- **Ingestion** validates extension + magic bytes + size while streaming the upload to disk,
  hashes it with SHA-256 for lineage/dedupe, parses it locally, profiles every column, classifies
  sensitive/uncertain columns locally, writes typed Parquet and persists all metadata in one
  transaction. Nothing leaves the process during ingestion.

---

## Quick start (8 GB Mac profile)

Prerequisites: Python 3.12 (`python3.12` on PATH or via Homebrew), `make`. Docker is optional.

```bash
make setup        # .venv, Python deps (incl. bundled Postgres), .env with random JWT secret
make db-up        # start PostgreSQL 16 + pgvector from bundled binaries; creates databases
make migrate      # apply Alembic migrations
make redis-build  # one-time Redis build from source (~1 min)
make redis-up     # start Redis on 127.0.0.1:6379
make dev          # API + Swagger UI at http://127.0.0.1:8000/docs
  make ui           # Next.js UI at http://127.0.0.1:5173 (leave `make dev` running)
```

The Next.js UI signs in, selects a workspace, and exposes focused product screens for chat,
knowledge, data sources, agents, workflows, analytics, runs, models, and settings. The legacy
Streamlit UI remains available with `make streamlit`.
graph (with SVG download and rediscovery), key approval/revocation, relationship review, approved
join-path planning, and dataset/version uploads. It talks to the API over HTTP; set
`MINDWEAVE_API_URL` to point it elsewhere (default `http://127.0.0.1:8000/api/v1`).

Verify everything:

```bash
make check        # ruff + mypy (strict) + pytest (needs `make db-up`)
```

Uploads and Parquet files are written to `var/storage` by default (git-ignored).

### Why not Docker by default?

Docker Desktop on an 8 GB machine keeps a Linux VM resident at roughly 1.5–2.5 GB even when idle.
The local profile therefore runs backing services natively and keeps Docker only for CI parity
and later deployment:

| Service | How it runs locally | Typical RAM |
|---|---|---|
| PostgreSQL 16.2 + pgvector 0.6.2 | Bundled `pgserver` binaries, project-local cluster in `var/pgdata` | ~40–80 MB |
| Redis 8.12 | Binary built from source into `.tools/redis` | ~5–15 MB |
| FastAPI / Uvicorn | `.venv` | ~80–120 MB |
| Next.js UI (`make ui`) | Node.js | ~100–180 MB |

For later phases: run Ollama on the host with one of the small models already pulled
(`qwen2.5:1.5b`, `llama3.2:1b`, `gemma3:1b`), limit background workers to one job at a time,
prefer DuckDB over Parquet, and keep monitoring/training services off unless needed.
Port **8000** is used for the API (macOS AirPlay Receiver occupies 5000).

### Local backing services

`scripts/db.sh` manages the project-local PostgreSQL cluster:

```bash
./scripts/db.sh start | stop | status | psql [db] | reset | logs
```

- Data: `var/pgdata` (git-ignored) · logs: `var/postgres.log` · socket: `var/run`
- Role `mindweave` / password `mindweave`; databases `mindweave` and `mindweave_test`
- `vector` extension is pre-enabled in both databases (needed from Phase 06)
- `make db-reset` wipes the cluster and recreates it. Override the port with `MINDWEAVE_PGPORT`.

`scripts/build-redis.sh` downloads the official Redis 8.12.2 tarball and builds only
`redis-server` + `redis-cli` (no Redis Stack modules) into `.tools/redis/bin`.
`scripts/redis.sh start | stop | status | cli | logs` manages it (state in `var/redis`).

> Homebrew had no bottles for this machine's macOS version (27.x), which is why PostgreSQL comes
> from the pip-installable `pgserver` wheel and Redis is compiled from source. CI and containers
> use the official `pgvector/pgvector:pg16` and `redis:7-alpine` images instead.

---

## Configuration

Settings are read from environment variables and the repository-root `.env` (real environment
variables win). All keys use the `MINDWEAVE_` prefix — see `.env.example`.

| Variable | Default | Notes |
|---|---|---|
| `MINDWEAVE_ENVIRONMENT` | `development` | `development` / `test` / `production` |
| `MINDWEAVE_DATABASE_URL` | `postgresql+psycopg://mindweave:mindweave@localhost:5432/mindweave` | must use `postgresql+psycopg://` |
| `MINDWEAVE_TEST_DATABASE_URL` | same, `mindweave_test` DB | used by pytest only |
| `MINDWEAVE_REDIS_URL` | `redis://localhost:6379/0` | |
| `MINDWEAVE_JWT_SECRET` | — | ≥ 32 chars; production refuses the default |
| `MINDWEAVE_ACCESS_TOKEN_TTL_MINUTES` | `30` | 1–1440 |
| `MINDWEAVE_REFRESH_TOKEN_TTL_DAYS` | `14` | 1–90 |
| `MINDWEAVE_CORS_ORIGINS` | `["http://localhost:8501","http://localhost:5173", …]` | JSON array |
| `MINDWEAVE_STORAGE_DIR` | `<repo>/var/storage` | local root for originals + Parquet |
| `MINDWEAVE_MAX_UPLOAD_BYTES` | `52428800` (50 MB) | 1 KB–512 MB, enforced while streaming |
| `MINDWEAVE_MAX_WORKBOOK_SHEETS` | `50` | 1–500 |
| `MINDWEAVE_MAX_ROWS_PER_TABLE` | `50000` | 1–10,000,000 (sheet / CSV rows) |
| `MINDWEAVE_MAX_COLUMNS_PER_TABLE` | `200` | 1–2,000 |
| `MINDWEAVE_MAX_PDF_PAGES` | `500` | 1–10,000 |
| `MINDWEAVE_ANALYTICS_MAX_INPUT_ROWS` | `100000` | Input-row bound |
| `MINDWEAVE_ANALYTICS_MAX_INTERMEDIATE_ROWS` | `250000` | Join/intermediate-row bound |
| `MINDWEAVE_ANALYTICS_MAX_RESULT_ROWS` | `100000` | Inline result-row bound |
| `MINDWEAVE_ANALYTICS_MAX_MEMORY_MB` | `512` | Per-frame Pandas memory bound |
| `MINDWEAVE_ANALYTICS_MAX_STEPS` | `20` | Maximum operations in one plan |
| `MINDWEAVE_ANALYTICS_SQL_MAX_BYTES` | `200000` | Generated SQL byte bound |
| `MINDWEAVE_RETRIEVAL_MAX_CHUNKS` | `50000` | Local index chunk bound |
| `MINDWEAVE_RETRIEVAL_MAX_QUERY_CHARS` | `1000` | Query length bound |
| `MINDWEAVE_RETRIEVAL_CHUNK_CHARS` | `1536` | Chunk size |
| `MINDWEAVE_RETRIEVAL_CHUNK_OVERLAP_CHARS` | `192` | Chunk overlap |
| `MINDWEAVE_RETRIEVAL_MAX_TOP_K` | `20` | Maximum returned citations |

`.env` is created by `make setup` with a generated secret and is git-ignored; add any overrides
there or export them in the shell.

---

## API (v1, prefix `/api/v1`)

Interactive docs: `/docs` · OpenAPI: `/openapi.json`.

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/health` | public | App version, database and Redis status |
| `POST` | `/auth/register` | public | Create account + personal workspace; returns token pair (201) |
| `POST` | `/auth/login` | public | Email + password → token pair |
| `POST` | `/auth/refresh` | public | Rotate refresh token, get a new token pair |
| `POST` | `/auth/logout` | authenticated | Revoke the current session (204) |
| `GET` | `/auth/me` | authenticated | Current user |
| `POST` | `/workspaces` | authenticated | Create a workspace (creator becomes owner) (201) |
| `GET` | `/workspaces` | authenticated | List workspaces the caller belongs to |
| `GET` / `PATCH` / `DELETE` | `/workspaces/{workspace_id}` | member / admin+ / owner | Read, rename, delete workspace |
| `GET` | `/workspaces/{workspace_id}/members` | member | List members |
| `POST` | `/workspaces/{workspace_id}/members` | admin+ | Add a registered user by email (201) |
| `PATCH` / `DELETE` | `/workspaces/{workspace_id}/members/{user_id}` | admin+ | Change role / remove member |
| `POST` | `/workspaces/{workspace_id}/datasets` | member+ | Register dataset metadata (201) |
| `GET` | `/workspaces/{workspace_id}/datasets` | member | List datasets |
| `GET` / `PATCH` / `DELETE` | `/workspaces/{workspace_id}/datasets/{dataset_id}` | member / member+ / admin+ | Read, edit, delete dataset entry |
| `POST` | `/workspaces/{workspace_id}/datasets/{dataset_id}/versions` | member+ | Upload a `.xlsx`, `.csv` or `.pdf` file as the next version (multipart field `file`); parse + profile synchronously (201) |
| `GET` | `/workspaces/{workspace_id}/datasets/{dataset_id}/versions` | member | List versions, newest first |
| `GET` | `/workspaces/{workspace_id}/datasets/{dataset_id}/versions/{version}` | member | Version detail with tables, columns and profiles |
| `POST` | `/workspaces/{workspace_id}/datasets/{dataset_id}/versions/{version}/review` | admin+ | Set `{"external_processing_allowed": bool}`; records reviewer + time |
| `GET` | `/workspaces/{workspace_id}/schema-graph` | member | Active tables (columns, keys) and relationships as JSON |
| `GET` | `/workspaces/{workspace_id}/schema-graph/render` | member | Standalone SVG rendering of the schema graph (`image/svg+xml`) |
| `POST` | `/workspaces/{workspace_id}/relationships/discover` | member+ | Rescan active tables for candidate joins; existing decisions are kept |
| `GET` | `/workspaces/{workspace_id}/relationships?status=` | member | List relationships, optionally filtered by `proposed`/`approved`/`rejected` |
| `POST` | `/workspaces/{workspace_id}/relationships/{relationship_id}/review` | admin+ | `{"decision": "approve" \| "reject", "join_type"?, "note"?}`; approval revalidates the target and records approver + schema versions |
| `GET` | `/workspaces/{workspace_id}/join-paths?source_table_id=&target_table_id=` | member | Plan approved join paths with NetworkX (`resolved` / `ambiguous` / `none` / `rejected`) |
| `POST` / `GET` | `/workspaces/{workspace_id}/keys` | admin+ / member | Approve an ordered key tuple (`{"table_id", "columns"}`) / list approved keys |
| `DELETE` | `/workspaces/{workspace_id}/keys/{key_id}` | admin+ | Revoke an approved key |
| `POST` | `/workspaces/{workspace_id}/analytics/execute` | member | Execute a strict, bounded Pandas plan against the active schema |
| `POST` | `/workspaces/{workspace_id}/analytics/execute-sql` | member | Execute the same plan as read-only DuckDB SQL and return the exact Pandas parity proof |
| `GET` | `/workspaces/{workspace_id}/retrieval/advice?question=` | member | Recommend retrieval or keep a numerical question on analytics |
| `POST` | `/workspaces/{workspace_id}/retrieval/search` | member | Run a bounded local six-strategy text search |
| `GET` | `/workspaces/{workspace_id}/retrieval/citations/{citation_id}` | member | Recheck ownership and open one versioned citation |
| `POST` | `/workspaces/{workspace_id}/agents/route` | member | Select a policy-eligible provider without invoking external inference |
| `POST` / `GET` | `/workspaces/{workspace_id}/threads` | member | Create/list owner-scoped resumable conversation threads |
| `GET` | `/workspaces/{workspace_id}/threads/{thread_id}` | thread owner | Resume a thread with messages and result references |
| `POST` | `/workspaces/{workspace_id}/threads/{thread_id}/messages` | thread owner | Append a bounded local message |
| `POST` | `/workspaces/{workspace_id}/threads/{thread_id}/results` | thread owner | Store an opaque result reference with source versions |
| `GET` | `/workspaces/{workspace_id}/threads/results/{result_id}` | thread owner | Read a result reference and valid/invalidated status |
| `GET` | `/workspaces/{workspace_id}/security/events` | admin+ | Read sanitised workspace security audit events |

**Roles and permissions**

| Permission | owner | admin | member | viewer |
|---|:---:|:---:|:---:|:---:|
| Read workspace, members, datasets, versions, schema graph, keys, relationships, join paths | ✅ | ✅ | ✅ | ✅ |
| Register / edit datasets, upload versions, run relationship discovery | ✅ | ✅ | ✅ | — |
| Delete datasets, review versions, approve/revoke keys and relationships | ✅ | ✅ | — | — |
| Update workspace, manage members | ✅ | ✅ | — | — |
| Delete workspace | ✅ | — | — | — |

Analytics and SQL execution use `datasets:read`; they do not grant access to inactive versions, rejected
relationships or another workspace. The plan cannot choose a user, role, credential, engine other
than Pandas, or arbitrary Python.

The owner role belongs to the creator and can never be granted, changed or removed via the API.
Revoking a membership or changing a role takes effect on the very next request.

**Status codes**: `401` missing/invalid/expired token or revoked session · `403` member without
the required role, or disabled account · `404` resource missing *or belonging to a workspace you
are not a member of* · `409` conflicts (duplicate email, duplicate dataset name, duplicate
membership, identical file already uploaded to the dataset, reviewing a non-processed version,
approving a join whose target is no longer unique or whose tables were superseded by a newer
version) ·
`413` upload exceeds `MINDWEAVE_MAX_UPLOAD_BYTES` · `415` unsupported extension or content
signature mismatch (e.g. text renamed to `.xlsx`) · `422` validation errors (unknown fields are
rejected everywhere; empty uploads are rejected here).

---

## Datasets, versions and ingestion (Phase 02)

A **dataset** is the workspace-scoped registry entry; a **version** is one immutable upload with
its lineage, parsed Parquet partitions and column profiles.

- **Version numbering**: uploads are numbered 1, 2, 3… per dataset. `datasets.version` starts at
  the placeholder `1` and only moves when an upload succeeds: it then points at the active
  version and `datasets.status` becomes `ready` or `needs_review`. A newer successful upload
  marks the previously active version `retired` (its rows and profiles stay queryable). A
  failed upload is recorded as a `failed` version with a safe `error` message and leaves the
  previous active version untouched; if a dataset has never had a successful upload, its status
  becomes `failed`.
- **Duplicate content**: uploading bytes whose SHA-256 fingerprint already exists in the same
  dataset returns `409` naming the existing version. Other datasets may hold the same file.
- **Pre-parse rejection (no version created)**: unsupported extension (`415`), magic-byte
  mismatch (`415`), oversize (`413`), empty file (`422`). **Parse failure** (corrupt file, no
  data rows, password-protected PDF, resource limit exceeded) creates a `failed` version and
  returns `201` with `status: "failed"` and `error`.
- **Status values**: `registered` (no successful upload yet), `ready` (parsed, all columns
  classified as safe), `needs_review` (contains a column flagged for human review, e.g. free
  text), `failed` (parse error), `retired` (superseded), `processing` (reserved).
- **External processing gate**: `external_processing_allowed` is `false` by default whenever a
  version contains sensitive or `needs_review` columns. Only local processing happens in
  Phase 02; an admin+ review (`POST …/review`) records `reviewed_by_id`/`reviewed_at` and can
  allow or block external processing. Approving a `needs_review` version promotes it to `ready`.
- **Local sensitivity classification**: header keywords (credentials, payment/bank identifiers,
  national IDs such as Aadhaar/PAN/SSN/passport, email, phone, address, date of birth, personal
  names, salary/compensation, identifiers such as `*_id`/`uuid`) plus value-pattern checks on a
  sample (emails, phone numbers, PAN/Aadhaar, payment-card numbers) mark a column `sensitive`
  with a reason; free-text columns (notes/description/comment/remarks/summary/text/body, or long
  average text length) are marked `needs_review`. Sensitive takes precedence over needs-review.

### Supported formats and parsing rules

| Format | Parser | Rules |
|---|---|---|
| `.xlsx` | openpyxl, read-only, two passes | First non-empty row is the header; trailing blank headers are dropped, interior blanks become `column_N`, case-insensitive duplicates get `_2`, `_3`, long headers are truncated (warnings recorded). Trailing blank rows are ignored. Formula cells use the cached result; formulas are never evaluated and macros never run. Rows with a formula without a cached value, an Excel error cell (`#REF!`, `#N/A`, `#DIV/0!`, …), or non-empty cells beyond the header are rejected. Each non-empty sheet becomes one table. |
| `.csv` | stdlib `csv` | UTF-8 (BOM accepted) with Windows-1252 fallback; delimiter sniffed (comma, semicolon, tab or pipe); quoted fields and blank lines handled. Text columns are narrowed to integer, decimal, boolean, ISO date/datetime or string; leading zeros and >15-digit digit strings stay text so identifiers are not corrupted; timezone offsets are normalised to UTC. Extra-field rows and error-string cells are rejected. |
| `.pdf` | PyMuPDF | One table `pages` (`kind: "document"`) with `page_number` (int), `text` (string, needs-review free text) and `char_count` (int). Pages without extractable text are flagged; a fully scanned PDF is kept as `needs_review` with an OCR warning (OCR is not performed in Phase 02). Password-protected PDFs fail cleanly. |

Column types stored in profiles and Parquet: `integer` (`int64`), `decimal` (`decimal128(38,
scale)` via exact `Decimal`), `boolean`, `date` (`date32`), `datetime` (`timestamp[us]`),
`string`, `mixed` (stored as text + warning), `empty` (all null). Profiles include null counts
and rates, distinct counts, candidate-key flag (non-null, unique, not mixed/empty), role
(`key` / `measure` / `attribute`), allowed aggregations and per-type statistics (numeric
min/max/mean/p25/p50/p75, date min/max, string length stats, boolean counts).

Rejected rows are persisted per table in Parquet (`row_number`, `reason`; 1-based source row
numbers) alongside the typed table partition and surfaced as `rejected_row_count` + warnings.

### Storage layout

Under `MINDWEAVE_STORAGE_DIR` (default `var/storage`), using server-generated ids and sanitised
table names only; paths stored in the database are relative and resolved inside the root:

```
uploads/<workspace_id>/<dataset_id>/v<n>/original.<ext>
parquet/<workspace_id>/<dataset_id>/v<n>/<ordinal>_<table>.parquet
rejected/<workspace_id>/<dataset_id>/v<n>/<ordinal>_<table>.parquet   (only when rows were rejected)
```

Deleting a dataset removes its database rows (cascade) and all of its storage; deleting a
workspace removes every dataset's storage.

---

## Relationships, keys and join planning (Phase 03)

**Active schema.** Only the current version of each dataset is considered when its status is
`ready` or `needs_review` and `datasets.version` points at it. Its `data` tables are graph nodes;
`document` tables (PDF `pages`) stay readable in version detail but do not take part in joins.
Uploading a new version supersedes the old version's tables, keys and relationships from the
active schema (the old rows remain for history); discovery runs again over the new active schema.
Rejected relationships are never reopened, and unchanged active candidates keep their existing
decision, evidence and approver.

**Discovery** runs automatically after every successful upload and on demand via
`POST …/relationships/discover`. Candidate joins are produced from profiles *and* the actual
Parquet values — names alone never create a join:

- Both directions are evaluated; at most one orientation is proposed per column pair, preferring
  the larger source table then a deterministic table-id tie-break.
- Types must match exactly among `integer`, `string`, `decimal`, `date` and `datetime` (booleans,
  mixed and empty columns are ignored). Booleans/mixed/empty are never join keys.
- The target column must be physically unique: `null_count + distinct_count == row_count`,
  distinct > 0, re-checked from the values. Source columns must be non-null for the overlap test.
- Name scoring normalises names (camelCase → snake_case, case-insensitive); an exact non-generic
  name scores `1.0`. Generic target names (`id`, `code`, `key`, `uuid`, `no`, `number`, `name`)
  only match a table-qualified source column such as `department_id` → `departments.id` or
  `department_id` → `departments.code`, scoring `0.85`. A bare `id`, `code` or `name` never matches.
- The candidate's source distinct values must overlap the target by at least 50%; the overall score
  is `0.60 × overlap + 0.25 × name_score + 0.15 × target_unique`.
- Cardinality is `one_to_one` when source values are unique, otherwise `many_to_one`. Discovery
  never proposes `many_to_many`.
- **Ambiguity**: if a source column (`from_table`, `from_column`) has more than one non-rejected
  candidate target, every affected relationship is flagged `ambiguous` with a reason. Flags are
  recomputed after discovery and after every approval/rejection.

**Review evidence** is stored per relationship as JSON: source/target row, null, non-null, distinct
and duplicate counts, matched/unmatched distinct keys and rows, overlap fraction, name match and
score, types, target uniqueness, unmatched-key examples and duplicate-target examples. Example
values are masked to `***` whenever either column is `sensitive` or `needs_review`; otherwise they
are truncated to 48 characters.

**Approving a relationship** (`admin+`) records the join type (`left` default, `inner`, `right`
or `full`), the approver and the schema versions the decision was made against. Approval revalidates
from Parquet that the target is still unique — a non-unique target is refused with `409` and the
message names the many-to-many join — and refuses tables superseded by a newer version (`409`).
Unknown columns return `422`. `join_type` is rejected (`422`) when rejecting. Rejecting is allowed
from any non-approved state and is how an ambiguous candidate is dismissed; a rejected candidate
can later be re-approved explicitly.

**Declared keys** (`POST /keys`, `admin+`) store an ordered column tuple and a SHA-256 fingerprint
(unique per table). Validation loads the Parquet data and requires at least one column, at least one
row, no nulls in any key column and no duplicate tuples. Single-column profile candidates are
offered as shortcuts in the UI, but every approval goes through the same validation. Revoking a
key (`DELETE /keys/{key_id}`) is immediate and does not remove existing relationships.

**Join-path planning** (`GET /join-paths`) builds a NetworkX `MultiGraph` from approved relationships
only, treats tables as nodes and relationship ids as edge keys, and finds shortest paths (up to 5,
at most 8 hops). It returns:

| Status | Meaning |
|---|---|
| `resolved` | exactly one shortest approved path |
| `ambiguous` | two or more approved shortest paths — the caller must ask which join is meant |
| `rejected` | a shortest approved path includes an unbounded `many_to_many` relationship (approval refuses non-unique targets, so this only arises from legacy or DB-seeded rows) |
| `none` | no approved path connects the tables |

Each step reports direction (`forward`/`reverse`), columns on both sides, join type and effective
cardinality; reversing a `many_to_one` step yields `one_to_many` (and vice versa), and columns are
swapped accordingly.

**Graph rendering** (`GET …/schema-graph/render`) is pure Python + SVG with no CDN or JavaScript:
a deterministic spring layout (`seed=17`), table cards showing up to 12 columns plus `+N more`, key
and sensitivity/review badges, curved edges styled by status (approved green solid, proposed blue
dashed, ambiguous orange dashed, rejected grey dotted), arrow markers, a legend and an empty-state
message. All user-supplied text is XML-escaped. The Streamlit UI embeds the SVG in an iframe and
offers it as a download.

**Streamlit UI** (`frontend/app.py`, `make ui`): sign in/register, workspace selector, and tabs for
Schema graph (metrics, SVG, rediscovery, table overview), Keys, Relationships, Join paths and Data
& uploads. It now also exposes RAG search (local retrieval and citation viewer), Chat (citation-first
local chat), Agents (policy-checked route planning), Analytics (validated Pandas/DuckDB plan
execution) and Security (owner/admin audit events). It is a thin `httpx` client of the same public
API and stores tokens only in Streamlit session state.

The Chat and Agents tabs are intentionally honest about the current boundary: Phase 07/09 provides
deterministic routing, retrieval and policy enforcement, but no Ollama, Groq or Google inference
adapter is connected yet. The chat therefore returns local excerpts rather than generated answers.

---

## Database schema

Migrations:

- `mindweave/backend/migrations/versions/20261229_48059bc6a0d0_initial_foundation_schema.py`
- `mindweave/backend/migrations/versions/20261229_066c6feaab73_dataset_versions_and_ingestion_profiles.py`
- `mindweave/backend/migrations/versions/20261229_0bd63c906dc9_schema_keys_and_relationships.py`
- `mindweave/backend/migrations/versions/20261229_6a1f2e3d4c5b_retrieval_citations.py`
- `mindweave/backend/migrations/versions/20261229_7b2c3d4e5f6a_memory_threads_and_results.py`
- `mindweave/backend/migrations/versions/20261229_8c3d4e5f6a7b_security_events.py`

| Table | Purpose |
|---|---|
| `users` | id, normalised email (unique), Argon2id hash, full name, active flag, timestamps |
| `auth_sessions` | one row per login session: hashed refresh token, expiry, revocation, user agent |
| `workspaces` | id, name, creator, timestamps |
| `workspace_members` | `(workspace_id, user_id)` unique, role check constraint |
| `datasets` | workspace-scoped registry entry: name (unique per workspace), description, status, active version |
| `dataset_versions` | one immutable upload: dataset, version, status, source type/filename/media type/size, SHA-256 fingerprint, relative raw path, row/table/page/rejected counts, `external_processing_allowed`, error, uploader, reviewer + time, timestamps; unique `(dataset_id, version)` |
| `dataset_tables` | parsed sheet / CSV / PDF `pages`: version, ordinal, name, kind (`data` / `document`), counts, relative Parquet + rejected-row paths, warnings; unique `(version_id, name)` |
| `dataset_columns` | profile per column: table, ordinal, name, inferred type, nullable, null count/rate, distinct count, candidate key, role, allowed aggregations, stats JSON, sensitivity + reason |
| `table_keys` | approved key per table: ordered `columns` JSON, SHA-256 `fingerprint`, approver + time, timestamps; unique `(table_id, fingerprint)` |
| `table_relationships` | directed candidate/approved/rejected join between two tables: ordered `from_columns`/`to_columns` JSON, `fingerprint`, cardinality, join type, status, ambiguity flag/reason, score, evidence JSON, decider + time + note, timestamps; unique `(from_table_id, to_table_id, fingerprint)`, cascade on table delete |
| `retrieval_citations` | opaque workspace-scoped pointer to a versioned table row/text column and chunk offsets; raw excerpts are not stored; cascades on workspace/table delete |
| `conversation_threads` | owner-scoped resumable thread metadata |
| `conversation_messages` | bounded local user/assistant/system/tool messages attached to a thread |
| `result_references` | opaque result payload and source-version coordinates with valid/invalidated status and reason |
| `security_events` | sanitised workspace audit events; metadata is redacted before persistence |

All enum-like columns are `VARCHAR` + named `CHECK` constraints (no PostgreSQL enum types), so
adding values is a simple constraint change. `alembic check` must stay clean.

```bash
make migrate            # alembic upgrade head
make revision m="add relationships"   # autogenerate after model changes
make migration-check    # fails if models and migrations disagree
```

---

## Testing and quality

```bash
make lint          # ruff check + format check
make typecheck     # mypy --strict on mindweave/
make test          # pytest (needs PostgreSQL running)
make test-cov      # with coverage
make check         # all of the above
```

- **Unit tests** (`tests/unit`): password hashing, access-token claims/expiry/tampering, refresh
  token hashing, RBAC permission matrix, pure ingestion tests for type inference/statistics,
  sensitivity rules, header sanitisation, XLSX/CSV/PDF parsers and limits, storage path safety
  and Parquet round-trips, plus relationship tests for name normalisation, evidence masking,
  candidate scoring/ambiguity, key validation, join-path planning and SVG rendering.
- **Integration tests** (`tests/integration`) run against a real PostgreSQL `mindweave_test`
  database whose schema is rebuilt from the Alembic migrations once per session and truncated
  between tests (storage goes to a throwaway temp directory). They cover auth flows, workspace
  roles, member management, dataset rules, cross-workspace isolation, ingestion (XLSX/CSV/PDF
  uploads, lineage + profiles, typed Parquet + rejected rows, dedupe, failed-version lifecycle,
  sensitive/review gate, upload validation/limits, permissions and storage cleanup) and
  relationships (auto-discovery on upload, graph JSON + SVG, composite/single keys, ambiguous
  review, rejection/re-approval, path planning, supersession, permissions, workspace isolation and
  cascade cleanup). Analytics tests cover strict plan validation, null/decimal semantics, the
  page-7 expected result, unapproved-relationship rejection and unknown-field rejection.
  `test_models_match_migrations` keeps ORM models and the migration history in sync.
- **CI** (`.github/workflows/ci.yml`): GitHub Actions runs Ruff, strict mypy, `alembic upgrade
  head` + `alembic check`, and pytest against `pgvector/pgvector:pg16` + `redis:7-alpine`
  service containers.

### Docker artifacts

Not used by the default local profile (Docker daemon is not required), but kept for parity and
deployment:

- `deployment/Dockerfile` — non-root API image with healthcheck; runs migrations on start via
  `deployment/entrypoint.sh` (`MINDWEAVE_RUN_MIGRATIONS=false` to skip); storage in
  `/app/var/storage`.
- `deployment/compose.yaml` — `db` (`pgvector/pgvector:pg16`), `redis` (`redis:7-alpine`), `api`
  with a named `mindweave_storage` volume for uploads/Parquet.

```bash
make compose-config   # validate
make compose-up       # build + start (uses root .env for MINDWEAVE_JWT_SECRET)
make compose-down
```

---

## Analytics plans and Pandas execution (Phase 04)

`POST /workspaces/{workspace_id}/analytics/execute` accepts the page-7 JSON plan directly. Its
Pydantic discriminated union is keyed by `op`, rejects unknown fields and unsupported operations,
and validates metric aliases, field lists, comparison values and sort-array lengths. The supported
operations are `join`, `group_by`, `filter`, `sort`, `limit` and `select`; aggregate functions are
fixed registry entries (`sum`, `mean`, `min`, `max`, `count`, `nunique`, `median`, `std`, `var`).

Joins require an approved active relationship and matching cardinality. Source and target null join
keys are rejected because Pandas otherwise matches nulls unlike ordinary SQL equality. Each step
revalidates its columns and types. The response contains a generated `result_id`, active source
version, relationship ids, typed result columns, sanitised rows, chart metadata, duration and
`join_stats` with input/output/unmatched rows. Decimal output uses canonical strings to preserve
financial precision; fractional results use six decimal places with `ROUND_HALF_UP`.

Execution is bounded for the 8 GB profile by input rows, intermediate/result rows, plan steps and
Pandas memory. Exceeding a bound returns `413`; schema and operation violations return `422`;
stored-data or cardinality violations return `409`. No `eval`, `exec`, arbitrary dataframe
expressions or model-generated Python are executed.

## SQL parity (Phase 05)

`POST /workspaces/{workspace_id}/analytics/execute-sql` accepts the same plan, executes Pandas
first, compiles the plan to a single parameterised `SELECT`, parses that SQL with SQLGlot, then
executes it in an in-memory DuckDB connection over the immutable Parquet files. Server-resolved
paths and identifiers are quoted; filter values are bound parameters. The SQL policy rejects
writes, DDL, administrative commands, multiple statements and anything other than a `SELECT`.

The endpoint fails closed unless SQL and Pandas return identical column names, values and ordering.
Its response includes the generated SQL, `parity.checked`, `parity.matches`, the Pandas
`result_id`, compared row/column counts and the SQL result. DuckDB is used as the lightweight
read-only snapshot engine for the 8 GB local profile; a PostgreSQL reporting connector and
cross-database dialect matrix remain future hardening work.

## Retrieval and citations (Phase 06)

`GET …/retrieval/advice` classifies query shape without sending content to a model. Numerical
questions are routed back to typed analytics; identifiers such as `E402` prefer exact lookup;
explanatory questions prefer the spelling-tolerant semantic baseline; ordinary document lookup
defaults to hybrid search.

`POST …/retrieval/search` indexes active workspace text locally and returns one of six deterministic
strategies: `exact_field`, `bm25`, `tfidf`, `semantic`, `hybrid` (reciprocal-rank fusion) and
`rerank`. The semantic baseline is a bounded character n-gram cosine search, not a hidden resident
embedding model, which keeps the 8 GB profile offline and reproducible. Sensitive columns are
excluded from the index. Each result is an opaque citation pointer containing dataset, table,
version, row/page coordinate, score and excerpt coverage.

Citation pointers store only source coordinates, never raw excerpts. The viewer re-reads the
versioned Parquet partition, reapplies sensitivity policy, checks workspace ownership and returns
the source fingerprint. Six-way benchmark helpers report Recall@k, Precision@k, hit rate, MRR and
nDCG over frozen relevance labels. Search is local and bounded; embedding models, persistent
vector indexes and rerank cross-encoders are later optimisations.

## Agents and provider routing (Phase 07)

`POST …/agents/route` is a policy-first route planner, not an unrestricted model proxy. It keeps
identity, workspace and permissions server-bound; the request can supply a question and intent but
cannot grant itself a role, choose credentials or bypass data classification. Numerical intents
route to the deterministic analytics registry. Restricted/sensitive or `local_only` requests may
use only an available local provider; hosted Groq/Google routes are blocked. Manual provider
selection fails closed when the provider is unavailable, too small for the requested context or
blocked by policy.

`mindweave/agents/contracts.py` defines versioned tool names, required permissions, sensitivity
limits and maximum rows. `ToolRegistry.execute` rechecks workspace identity and permission at the
tool boundary. `mindweave/agents/orchestrator.py` carries an opaque request id, server-bound
identity marker, route decision and bounded retry/fallback counts. The local implementation is an
explicit typed state machine rather than a resident LangGraph worker, avoiding a large always-on
model process on the 8 GB profile; it can be replaced by LangGraph without changing tool
contracts.

## Memory and stale-result invalidation (Phase 08)

Threads, messages and result references are persisted in PostgreSQL and scoped to both workspace
and thread owner. A result reference stores an opaque payload plus the dataset/version coordinates
that produced it. When a new successful upload arrives for a referenced dataset, older references
are marked `invalidated` with a timestamp and reason; they are never silently reopened or served as
current. Dataset and workspace deletion cascades through the references.

There is intentionally no shared result cache yet. Owner and workspace predicates are applied on
every thread/result read, so two users cannot reopen each other's references. Redis remains
available for a future cache phase, but no cache key can bypass these database checks.

## Security boundaries and audit events (Phase 09)

`mindweave/security/redaction.py` provides deterministic recursive redaction for emails, payment
cards, phone numbers, bearer tokens, API-key-like secrets and SSNs. Redaction is applied before
security metadata is persisted. `mindweave/security/policy.py` is the model boundary: restricted
and sensitive content cannot cross to remote providers, local-only requests cannot select remote
providers, and sensitive local payloads are fully redacted.

Security audit events are workspace-scoped, sanitised and available only to owners/admins through
`/security/events`. The route records provider-routing decisions without storing questions or raw
model payloads. Existing workspace and tool permission checks remain server-side and are
re-evaluated per request.

## Current limitations (by design)

- Ingestion runs **synchronously inside the upload request** (appropriate for the local
  8 GB profile and the supported limits); a background worker and progress polling come later.
- Originals and Parquet live on the **local filesystem** (`var/storage`); an object-store backend
  can replace `mindweave/ingestion/storage.py` without changing the API.
- No raw-value preview API yet — responses expose lineage, schemas, types, profiles and
  rejected-row counts; raw values stay in Parquet for later analytics phases.
- Supported inputs are `.xlsx`, `.csv`, `.pdf`. Legacy `.xls`, JSON, Parquet, DOCX, PPTX, text,
  Markdown, HTML and scans with OCR are not yet accepted.
- Formulas are **not evaluated**: cached values are used and rows with uncached formulas are
  rejected. Recalculating workbooks is deliberately out of scope for untrusted uploads.
- Scanned PDFs are detected and flagged `needs_review`; OCR is not performed yet.
- Sensitive-column detection is a **local heuristic** (header rules + value patterns); it is a
  safety default, not a compliance certification — admins review uncertain versions.
- The Streamlit UI is a local first client (one process, session-state tokens); a richer
  multi-user web front end is future work. It must be started separately with `make ui`.
- Relationship discovery is a local heuristic over profiles and exact value overlap; it does not
  infer fuzzy/string-normalised joins, cross-type casts, composite-column joins, or joins involving
  `document` (PDF) tables. `page`/`char_count` columns are therefore not proposed as keys.
- Join paths cover the current active schema only; paths through retired versions or rejected
  relationships are not considered. Planning is bounded to 8 hops and 5 reported paths.
- Raw-value previews of table rows are still not exposed by the API; evidence exposes counts and
  masked examples only.
- Analytics currently executes synchronously in the API request and returns rows inline. A result
  store, downloadable exports, Plotly rendering and asynchronous jobs are future work.
- Phase 04 supports the page-7 Pandas operation subset only. SQL parity, read-only database
  compilation and cross-engine reconciliation are now implemented for DuckDB; PostgreSQL
  reporting views and dialect-specific parity remain future work.
- Phase 06 retrieval is a local lexical/character baseline over active text. It does not yet load
  Sentence Transformers, BM25S/OpenSearch or a cross-encoder; benchmark labels must be supplied by
  the caller and no model-based evaluation is performed.
- Phase 07 performs route planning and tool-contract enforcement but does not call Ollama, Groq or
  Google. Provider adapters, LangGraph checkpoints and MCP transport are deferred until their
  credentials/models and security tests are configured.
- Phase 08 stores resumable state in PostgreSQL but does not yet cache completed results, resume
  across a distributed worker, or implement conversational summarisation.
- Login/refresh rate limiting and distributed abuse controls remain future hardening work.
- Redis is only used by the health check until a later cache phase.
- JWT uses HS256 with one shared secret (single-service deployment); revisit for multi-service.

## Repository structure

```
mindweave/
  backend/        FastAPI app, config, database, ORM models, auth, workspaces, datasets, versions, schemas
    relationships/ schema graph, keys, discovery/review and join-path service + router
    analytics/    bounded Pandas execution service + API router
    retrieval/    advisor, six local search baselines, benchmark and citation service
    migrations/   Alembic environment and versions
  security/       workspace access control (roles → permissions)
  ingestion/      XLSX/CSV/PDF parsers, profiling, sensitivity rules, Parquet writer, storage layout,
                  relationship discovery/planning (relationships.py) and SVG rendering (graph_render.py)
  analytics/      strict plan models, allowlisted Pandas registry, rounding and errors
  retrieval/      advisor, six local search baselines, benchmark and citation service
  gateway/        provider capabilities and policy-first routing
  agents/         typed tool contracts and bounded orchestration state
  services/ ml/ evaluation/   (later phases)
frontend/         Streamlit UI (app.py)
scripts/          db.sh (PostgreSQL), redis.sh, build-redis.sh
tests/            unit/ and integration/
deployment/       Dockerfile, compose.yaml, entrypoint.sh
.github/workflows/ci.yml
alembic.ini · pyproject.toml · Makefile · .env.example · requirements.lock
```

## Next: Phase 10 — Evaluation

Add frozen regression fixtures, sanitised traces and quality dashboards without exposing raw
workspace content.
