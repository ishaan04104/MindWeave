# MindWeave

**A local-first AI Studio for building grounded RAG apps, custom agents, SQL/Excel analytics bots, and verifiable workflows over your own data.**

MindWeave lets teams connect PDFs, Word documents, Markdown runbooks, Excel workbooks, CSVs, and SQLite databases—then chat with them, deploy standalone AI assistants, verify every number against SQL, run automated quality evaluations, and enforce safety guardrails before every model call.

> For a deep dive into the system design, algorithms, security model, and launch instructions, see [`docs/MindWeave-Technical-and-Theoretical-Documentation.pdf`](docs/MindWeave-Technical-and-Theoretical-Documentation.pdf).

---

## Core Functionality

- **Multi-Format Data Workspace** — Upload `.csv`, `.xlsx`, `.pdf`, `.docx`, `.sqlite`/`.db`, `.txt`, and `.md` files with automatic schema profiling, sensitive-column detection, immutable versioning, and one-click synthetic enterprise demo data.
- **Relationship Discovery** — Automatically discovers foreign-key relationships across tables, checks cardinality, blocks fan-out joins, and lets you approve/reject joins before analytics plans use them.
- **Deployments Studio** — Build and run four distinct AI asset types, each with its own Playground, system prompt, model override, and attached data sources:
  - **RAG Apps** with per-asset chunking (`section`, `page`, `delimiter`, `fixed`), embedding model selection, dedicated vector indexes, live document embedding status (`EMBEDDED` / `STALE` / `NOT EMBEDDED`), and clickable citations.
  - **Analytics Bots** that translate natural-language questions into read-only DuckDB SQL and cross-verify exact parity against Pandas.
  - **Custom Agents** with configurable prompts, model routing, and tool allowlists.
  - **Hybrid Copilots** combining RAG retrieval, verified SQL analytics, and tool execution in one interface.
- **Real-Time Chat (SSE)** — Switch seamlessly between local models (Ollama) and cloud APIs (Groq, Google AI Studio, Hugging Face) with optional **Server-Sent Events** token streaming and grounded workspace search.
- **Workflows & Scheduling** — Chain multi-step pipelines (`retrieval_search → analytics_plan → sql_parity → llm_summarize`) and schedule recurring runs (hourly, every 6h, daily, weekly).
- **Per-Asset AI Evaluations & CSV Batch Testing** — Configure evaluators (**Built-in Grounding**, **RAGAS-local**, **DeepEval Safety-local**, **BLEU**, **ROUGE**) and pass/fail quality thresholds directly on each RAG or agent. Upload a `question,expected` CSV to batch-evaluate assets and inspect full per-case and per-framework breakdowns.
- **Safety Guardrails & Access Control** — Centralized pre/post-call layer that blocks high-severity prompt injections before any LLM request is sent, redacts secrets/PII on both inputs and streamed outputs, enforces workspace RBAC, and logs security audit events.
- **Selective Persistent Memory** — Separates durable user preferences/facts (infused into future prompts) from ordinary chat transcripts (stored purely as session history).
- **Observability & Exports** — Built-in latency summary (`p50`/`p95`/`p99`), Prometheus metrics, scoped cache hit tracking, and formula-safe CSV/JSON audit exports.

---

## High-Level Technical Specification

```
Next.js 15 Studio UI (TypeScript, React 19)
              │   REST + SSE Streaming (JWT Bearer Auth)
              ▼
FastAPI Backend (Python 3.12, Pydantic v2)
  ├── Auth & Security     Argon2id · rotating JWT sessions · RBAC · rate limiting
  ├── Guardrail Layer     Prompt-injection blocker · secret/PII redactor (sync + SSE)
  ├── Ingestion Plane     Signature checks · profiling · SHA-256 versioned Parquet
  ├── Schema Graph        PK/FK discovery · NetworkX join-path planning
  ├── RAG Engine          BM25 · TF-IDF · float32 Cosine · weighted Hybrid RRF · rerank
  ├── Analytics Engine    Allowlisted Pandas plans · SQLGlot AST check · DuckDB parity
  ├── Evaluation Suite    Grounding · RAGAS-local · DeepEval-local · BLEU · ROUGE
  ├── Memory & Cache      Selective durable facts · tenant-scoped Redis TTL cache
  └── Model Gateway       Ollama · Groq · Google AI Studio · Hugging Face (Fernet keys)
              │
   PostgreSQL 16 (metadata, vector indexes, evals)   ·   Redis 7 (cache & rate limits)
```

| Layer | Technology | Why It Is Used |
|---|---|---|
| **Web Studio** | Next.js 15, React 19, TypeScript | Responsive app-router UI with fast production builds and zero heavy UI-kit bloat. |
| **API & Validation** | FastAPI, Pydantic v2, Uvicorn | Typed request/response contracts, dependency-injected auth/RBAC, native SSE streaming. |
| **Persistence** | PostgreSQL 16, SQLAlchemy 2.0, Alembic | Transactional metadata, user-scoped sessions, float32 vector storage, reproducible migrations. |
| **Caching & Limits** | Redis 7 (automatic in-memory fallback) | Tenant-scoped response/retrieval caching and sliding-window rate limiting. |
| **Data & Analytics** | PyArrow (Parquet), Pandas, DuckDB, SQLGlot | Immutable columnar snapshots, deterministic plans, read-only SQL verification, AST injection defense. |
| **Document Parsing** | PyMuPDF, OpenPyXL, stdlib (`.docx`, `.sqlite`, `.md`, `.csv`) | Local, offline ingestion without heavy external binaries. |
| **Graph & Math** | NetworkX, NumPy | Directed schema join planning and fast vectorized cosine similarity. |
| **Security** | Argon2id, PyJWT, Cryptography (Fernet) | Memory-hard password hashing, short-lived tokens, encrypted-at-rest API keys. |

---

## How to Launch the Application

### Option 1: Docker Compose (Fastest — Recommended)

**Prerequisites:** Docker Desktop (or Docker Engine + Compose v2).

1. **Clone & configure environment variables**
   ```bash
   git clone <your-repo-url>
   cd MindWeave
   cp .env.example .env
   ```
   Open `.env` and set a strong secret (at least 32 characters):
   ```env
   MINDWEAVE_JWT_SECRET=replace-with-a-random-string-at-least-32-chars-long
   ```

2. **Start the full stack** (PostgreSQL, Redis, FastAPI backend, Next.js UI):
   ```bash
   docker compose -f deployment/compose.yaml up --build -d
   ```
   *(Optional)* Include a local Ollama container if you want offline LLM inference inside Docker:
   ```bash
   docker compose -f deployment/compose.yaml --profile local-llm up --build -d
   ```

3. **Open the app**
   - **MindWeave Studio UI:** `http://localhost:5173`
   - **Interactive API Docs (Swagger):** `http://localhost:8000/docs`
   - **Health Check:** `http://localhost:8000/api/v1/health`

4. **Stop the stack**
   ```bash
   docker compose -f deployment/compose.yaml down
   ```

---

### Option 2: Local Development Setup

**Prerequisites:** Python `3.12+`, Node.js `20+`, PostgreSQL `16` (Redis `7` is optional—cache and rate limits fall back to in-memory if Redis isn't running).

1. **Backend setup & database migrations**
   ```bash
   cp .env.example .env
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -e ".[dev]"

   # Ensure PostgreSQL matches MINDWEAVE_DATABASE_URL in .env
   alembic upgrade head
   ```

2. **Start the backend API**
   ```bash
   uvicorn mindweave.backend.main:app --reload --port 8000
   ```

3. **Start the Next.js Studio UI** (in a second terminal)
   ```bash
   npm --prefix frontend-next install
   npm --prefix frontend-next run dev
   ```

4. **Open `http://localhost:5173`** and create your first workspace account.

---

### First-Time Walkthrough (After Launching)

1. **Sign up** at `http://localhost:5173` (automatically creates your personal workspace).
2. **Seed sample data** — go to **Data Sources** and click **`Create / Refresh Synthetic Demo`**. This populates an Employee SQLite DB, Spend Analytics Excel workbook, Policy Word/PDF docs, Incident Runbook, linked CSVs, vector indexes, workflows, and 4 ready-to-use deployments.
3. **Configure a model** — either run `ollama serve && ollama pull qwen2.5:1.5b` locally, **or** open **Models & APIs** to add a free-tier API key for **Groq**, **Google AI Studio**, or **Hugging Face**.
4. **Try a deployment** — open **Deployments Studio**, click **`Open Playground →`** on any RAG App, Analytics Bot, Agent, or Hybrid Copilot, and send a question.

---

### Running Tests & Checks

```bash
ruff check .
mypy
pytest -q
npm --prefix frontend-next run build
```

---

### Hosting Without Ollama (Cloud APIs Only)

MindWeave works with zero local GPU by using cloud LLM APIs (**Groq**, **Google AI Studio**, or **Hugging Face Router**) and the built-in CPU-only `local_tfidf` embedder:
- **Frontend:** Vercel (`NEXT_PUBLIC_API_URL=https://<api-host>/api/v1`)
- **Backend:** Render or Hugging Face Spaces using `deployment/Dockerfile`
- **Database:** Neon or Supabase PostgreSQL (`postgresql+psycopg://...`)
- **Cache (optional):** Upstash Redis (falls back to in-memory automatically)
- Set `MINDWEAVE_ENVIRONMENT=production`, `MINDWEAVE_JWT_SECRET`, `MINDWEAVE_CREDENTIAL_ENCRYPTION_KEY`, and `MINDWEAVE_CORS_ORIGINS` on the backend.

---

## Project Layout

```
MindWeave/
├── mindweave/
│   ├── backend/        # FastAPI routes, ORM models, Alembic migrations
│   ├── ingestion/      # File parsers, profiling, Parquet storage
│   ├── retrieval/      # Chunking, embeddings, lexical/semantic/RRF search
│   ├── analytics/      # Allowlisted Pandas plans & validation
│   ├── evaluation/     # Grounding, RAGAS-local, DeepEval-local, BLEU, ROUGE
│   ├── security/       # Auth, RBAC, Fernet encryption, prompt/PII guardrails
│   ├── services/       # Caching, rate limiting, scheduler, metrics
│   ├── gateway/        # Provider contracts
│   ├── agents/         # Routing & tool helpers
│   └── ml/             # Baseline tabular predictor
├── frontend-next/      # Next.js 15 Studio UI
├── deployment/         # Dockerfile, docker-compose, Prometheus config
├── docs/               # Technical & Theoretical Documentation PDF
├── examples/           # Synthetic enterprise demo files
├── scripts/            # Demo data generator
└── tests/              # Unit & PostgreSQL integration tests
```

---

## Author

Built by **Ishaan Pothapragada**.
