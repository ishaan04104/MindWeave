# MindWeave

A conversational platform for documents, spreadsheets and databases — *from a question to a verifiable answer*.

This repository implements the **MindWeave Implementation Guide (v1.0)** phase by phase.
Current status: **Phase 02 — Ingestion** is complete (see [Phase roadmap](#phase-roadmap)).

---

## Phase roadmap

| Phase | Deliverable | Status |
|------:|-------------|--------|
| 01 | Foundation: FastAPI, authentication, PostgreSQL, Docker artifacts. Two workspaces cannot see each other's datasets. | ✅ Complete |
| 02 | Ingestion: parse a workbook and a PDF; lineage, types, permissions, rejected rows | ✅ Complete |
| 03 | Relationships: schema graph, approve a key, reject an ambiguous join | ⏳ Next |
| 04 | Analytics: execute the page-7 JSON plan through an allowlisted Pandas registry | Planned |
| 05 | SQL: same plan against a read-only database, prove result parity | Planned |
| 06 | Retrieval: retrieval advisor, six-way benchmark, citation viewer | Planned |
| 07 | Agents: LangGraph, MCP and provider routing with failure handling | Planned |
| 08 | Memory: resume threads, invalidate outdated results, cache isolation | Planned |
| 09 | Security: redaction, permissions and model-boundary tests | Planned |
| 10 | Evaluation: regression fixtures and sanitised trace dashboard | Planned |
| 11 | Prediction: baseline model on a leakage-checked split | Planned |
| 12 | Release: staging deploy, rollback test, reproducible demo | Planned |

**Phase 01 exit condition (verified by tests):** two workspaces cannot see each other's
datasets — see `tests/integration/test_dataset_isolation.py`.

**Phase 02 exit condition (verified by tests):** parse a workbook and a PDF and record lineage,
types, permissions and rejected rows — see `tests/integration/test_ingestion.py`.

---

## Architecture (Phase 02)

```
Browser / API client
        │  HTTPS + JWT bearer token · multipart upload
        ▼
FastAPI (mindweave/backend)  ──  SQLAlchemy 2.0 + Alembic  ──►  PostgreSQL 16 (+ pgvector)
   auth · workspaces · datasets · versions · health               var/pgdata (local cluster)
        │
        ├──  Ingestion pipeline (mindweave/ingestion, in-process, local-only)
        │      register → inspect → extract → classify → profile → persist → publish
        │      XLSX (openpyxl) · CSV (csv) · PDF (PyMuPDF) → typed Parquet (PyArrow)
        │      var/storage/{uploads,parquet,rejected}/<workspace>/<dataset>/v<n>/
        │
        └──  Redis 8 (health check today; cache from Phase 08)
```

- **Package layout** follows the guide: `mindweave/backend` (API, auth, config, schemas, ORM models),
  `mindweave/security` (access control), `mindweave/ingestion` (parsers, profiling, local
  sensitive-column classification, Parquet writer and storage layout), plus placeholder packages
  for `analytics`, `retrieval`, `gateway`, `agents`, `services`, `ml`, `evaluation`.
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
```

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

**Roles and permissions**

| Permission | owner | admin | member | viewer |
|---|:---:|:---:|:---:|:---:|
| Read workspace, members, datasets, versions | ✅ | ✅ | ✅ | ✅ |
| Register / edit datasets, upload versions | ✅ | ✅ | ✅ | — |
| Delete datasets, review versions | ✅ | ✅ | — | — |
| Update workspace, manage members | ✅ | ✅ | — | — |
| Delete workspace | ✅ | — | — | — |

The owner role belongs to the creator and can never be granted, changed or removed via the API.
Revoking a membership or changing a role takes effect on the very next request.

**Status codes**: `401` missing/invalid/expired token or revoked session · `403` member without
the required role, or disabled account · `404` resource missing *or belonging to a workspace you
are not a member of* · `409` conflicts (duplicate email, duplicate dataset name, duplicate
membership, identical file already uploaded to the dataset, reviewing a non-processed version) ·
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

## Database schema

Migrations:

- `mindweave/backend/migrations/versions/20261229_48059bc6a0d0_initial_foundation_schema.py`
- `mindweave/backend/migrations/versions/20261229_066c6feaab73_dataset_versions_and_ingestion_profiles.py`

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
  token hashing, RBAC permission matrix, plus pure ingestion tests for type inference/statistics,
  sensitivity rules, header sanitisation, XLSX/CSV/PDF parsers and limits, storage path safety
  and Parquet round-trips.
- **Integration tests** (`tests/integration`) run against a real PostgreSQL `mindweave_test`
  database whose schema is rebuilt from the Alembic migrations once per session and truncated
  between tests (storage goes to a throwaway temp directory). They cover auth flows, workspace
  roles, member management, dataset rules, cross-workspace isolation, and ingestion: XLSX/CSV/PDF
  uploads, lineage + profiles, typed Parquet + rejected rows, dedupe, failed-version lifecycle,
  sensitive/review gate, upload validation/limits, permissions and storage cleanup.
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
- No UI yet; Streamlit is planned as the first client (CORS already allows port 8501).
- No rate limiting on login/refresh yet; hardening and audit logging come with Phase 09.
- Redis is only used by the health check until the cache lands in Phase 08.
- JWT uses HS256 with one shared secret (single-service deployment); revisit for multi-service.

## Repository structure

```
mindweave/
  backend/        FastAPI app, config, database, ORM models, auth, workspaces, datasets, versions, schemas
    migrations/   Alembic environment and versions
  security/       workspace access control (roles → permissions)
  ingestion/      XLSX/CSV/PDF parsers, profiling, sensitivity rules, Parquet writer, storage layout
  analytics/ retrieval/ gateway/ agents/ services/ ml/ evaluation/   (later phases)
scripts/          db.sh (PostgreSQL), redis.sh, build-redis.sh
tests/            unit/ and integration/
deployment/       Dockerfile, compose.yaml, entrypoint.sh
.github/workflows/ci.yml
alembic.ini · pyproject.toml · Makefile · .env.example · requirements.lock
```

## Next: Phase 03 — Relationships

Build the schema graph across datasets and versions, propose candidate keys and joins from
column profiles (types, overlap, naming), and let workspace members approve keys/joins or reject
ambiguous ones — with relationship decisions recorded per version.
