# MindWeave

A conversational platform for documents, spreadsheets and databases — *from a question to a verifiable answer*.

This repository implements the **MindWeave Implementation Guide (v1.0)** phase by phase.
Current status: **Phase 01 — Foundation** is complete (see [Phase roadmap](#phase-roadmap)).

---

## Phase roadmap

| Phase | Deliverable | Status |
|------:|-------------|--------|
| 01 | Foundation: FastAPI, authentication, PostgreSQL, Docker artifacts. Two workspaces cannot see each other's datasets. | ✅ Complete |
| 02 | Ingestion: parse a workbook and a PDF; lineage, types, permissions, rejected rows | ⏳ Next |
| 03 | Relationships: schema graph, approve a key, reject an ambiguous join | Planned |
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

---

## Architecture (Phase 01)

```
Browser / API client
        │  HTTPS + JWT bearer token
        ▼
FastAPI (mindweave/backend)  ──  SQLAlchemy 2.0 + Alembic  ──►  PostgreSQL 16 (+ pgvector)
   auth · workspaces · datasets · health                          var/pgdata (local cluster)
        │
        └──  Redis 8 (health check today; cache from Phase 08)
```

- **Package layout** follows the guide: `mindweave/backend` (API, auth, config, schemas, ORM models),
  `mindweave/security` (access control), plus placeholder packages for `ingestion`, `analytics`,
  `retrieval`, `gateway`, `agents`, `services`, `ml`, `evaluation`.
- **Trust boundaries** are enforced in application code: every request verifies the session,
  every workspace route re-checks membership and role, and every dataset query is scoped by
  `workspace_id`. Non-members receive `404` so workspace existence is not disclosed.
- **Auth**: Argon2id password hashes, short-lived JWT access tokens (30 min) bound to a
  server-side session (`sid` claim), and single-use refresh tokens (14 days, stored only as
  SHA-256 digests, rotated on every refresh). Logout revokes the session immediately.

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

`.env` is created by `make setup` with a generated secret and is git-ignored.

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

**Roles and permissions**

| Permission | owner | admin | member | viewer |
|---|:---:|:---:|:---:|:---:|
| Read workspace, members, datasets | ✅ | ✅ | ✅ | ✅ |
| Register / edit datasets | ✅ | ✅ | ✅ | — |
| Delete datasets | ✅ | ✅ | — | — |
| Update workspace, manage members | ✅ | ✅ | — | — |
| Delete workspace | ✅ | — | — | — |

The owner role belongs to the creator and can never be granted, changed or removed via the API.
Revoking a membership or changing a role takes effect on the very next request.

**Status codes**: `401` missing/invalid/expired token or revoked session · `403` member without
the required role, or disabled account · `404` resource missing *or belonging to a workspace you
are not a member of* · `409` conflicts (duplicate email, duplicate dataset name, duplicate
membership) · `422` validation errors (unknown fields are rejected everywhere).

**Dataset registry (Phase 01 scope)**: name, description, `status` (`registered` today;
`processing` / `ready` / `failed` / `retired` reserved for ingestion) and `version` (1).
Names are unique per workspace, case-insensitively. `PATCH` applies only supplied fields;
`"description": null` clears it. Upload and lifecycle transitions arrive in Phase 02.

---

## Database schema

Migration: `mindweave/backend/migrations/versions/20261229_48059bc6a0d0_initial_foundation_schema.py`.

| Table | Purpose |
|---|---|
| `users` | id, normalised email (unique), Argon2id hash, full name, active flag, timestamps |
| `auth_sessions` | one row per login session: hashed refresh token, expiry, revocation, user agent |
| `workspaces` | id, name, creator, timestamps |
| `workspace_members` | `(workspace_id, user_id)` unique, role check constraint |
| `datasets` | workspace-scoped registry entry: name (unique per workspace), description, status, version |

```bash
make migrate            # alembic upgrade head
make revision m="add dataset versions"   # autogenerate after model changes
make migration-check    # fails if models and migrations disagree
```

---

## Testing and quality

```bash
make lint          # ruff check + format check
make typecheck     # mypy --strict on mindweave/
make test          # pytest (59 tests)
make test-cov      # with coverage
make check         # all of the above
```

- **Unit tests** (`tests/unit`): password hashing, access-token claims/expiry/tampering, refresh
  token hashing, RBAC permission matrix.
- **Integration tests** (`tests/integration`) run against a real PostgreSQL `mindweave_test`
  database whose schema is rebuilt from the Alembic migrations once per session and truncated
  between tests. They cover auth flows (registration, login, refresh rotation/reuse, logout
  revocation, expired tokens, disabled users), workspace roles, member management, dataset
  rules, and cross-workspace isolation. `test_models_match_migrations` keeps ORM models and the
  migration history in sync.
- **CI** (`.github/workflows/ci.yml`): GitHub Actions runs Ruff, strict mypy, `alembic upgrade
  head` + `alembic check`, and pytest against `pgvector/pgvector:pg16` + `redis:7-alpine`
  service containers.

### Docker artifacts

Not used by the default local profile (Docker daemon is not required), but kept for parity and
deployment:

- `deployment/Dockerfile` — non-root API image with healthcheck; runs migrations on start via
  `deployment/entrypoint.sh` (`MINDWEAVE_RUN_MIGRATIONS=false` to skip).
- `deployment/compose.yaml` — `db` (`pgvector/pgvector:pg16`), `redis` (`redis:7-alpine`), `api`.

```bash
make compose-config   # validate
make compose-up       # build + start (uses root .env for MINDWEAVE_JWT_SECRET)
make compose-down
```

---

## Phase 01 limitations (by design)

- Datasets are metadata only — no upload/parsing yet (Phase 02).
- No UI yet; Streamlit is planned as the first client (CORS already allows port 8501).
- No rate limiting on login/refresh yet; hardening and audit logging come with Phase 09.
- Redis is only used by the health check until the cache lands in Phase 08.
- JWT uses HS256 with one shared secret (single-service deployment); revisit for multi-service.

## Repository structure

```
mindweave/
  backend/        FastAPI app, config, database, ORM models, auth, workspaces, datasets, schemas
    migrations/   Alembic environment and versions
  security/       workspace access control (roles → permissions)
  ingestion/ analytics/ retrieval/ gateway/ agents/ services/ ml/ evaluation/   (later phases)
scripts/          db.sh (PostgreSQL), redis.sh, build-redis.sh
tests/            unit/ and integration/
deployment/       Dockerfile, compose.yaml, entrypoint.sh
.github/workflows/ci.yml
alembic.ini · pyproject.toml · Makefile · .env.example · requirements.lock
```

## Next: Phase 02 — Ingestion

Upload an Excel workbook and a PDF, register immutable dataset versions with content
fingerprints, parse sheets/headers/formulas and PDF pages, profile columns (types, nulls,
distinct counts, candidate keys), classify sensitive columns locally, persist typed Parquet
partitions, and record rejected rows.
