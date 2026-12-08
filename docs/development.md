# Development

[Back to the README](../README.md)

Dev mode, tests, CI, environment variables, the database schema and troubleshooting.

## Dev mode

Run only Postgres and Ollama in Docker, and Flask directly on your machine, so
code changes reload instantly.

```bash
docker compose up -d postgres ollama
```

```bash
cd backend
python3.13 -m venv .venv          # Windows: py -3.13 -m venv .venv
source .venv/bin/activate         # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
flask --app app run --debug
```

In a second terminal, run the React dev server, which reloads on every save:

```bash
cd frontend
npm install
npm run dev
```

Open **http://127.0.0.1:5173**. Vite forwards `/api` to Flask on port 5000
([vite.config.ts](../frontend/vite.config.ts)), just as Nginx does in Docker, so
the cookie and CSRF behaviour are identical in both setups.

Flask, Alembic and pytest read the repo-root `.env` automatically (through
python-dotenv). The URLs there use `127.0.0.1` rather than `localhost`: on
Windows, `localhost` tries IPv6 first, and because Docker only publishes on
IPv4, every new connection would stall for seconds.

## Tests

```bash
cd backend
pytest --cov
```

- **Unit tests** (`tests/unit`) need nothing running.
- **Integration tests** (`tests/integration`) run against the `pdflens_test`
  database in the Compose Postgres (`TEST_DATABASE_URL`). They are skipped if
  that variable isn't set, and refuse to run against a database whose name
  doesn't end in `_test`, because they drop and rebuild the schema.
- Ollama is never called in tests: the app gets an httpx client whose
  `MockTransport` returns canned responses.

Run only the unit tests with `pytest -m "not integration"`.

Lint, type checks and the dependency audit:

```bash
ruff check . && ruff format --check . && mypy && pip-audit
```

Current result: 384 tests passing, 97% coverage of `app/` (lines and
branches). Coverage below 95% fails the run (`fail_under` in
[pyproject.toml](../backend/pyproject.toml)).

Frontend (Vitest with Testing Library and jsdom):

```bash
cd frontend
npm run lint && npm run typecheck && npm test
```

Current result: 63 tests passing. They cover the API client (CSRF header,
errors), login, upload validation (picked and dropped files), History
(titles, confirm-before-delete, cancel, failures), settings (each control,
localStorage with hand-edited values replaced by defaults, theme and text
size on `<html>`), loading and error states, citation clicks, the
summary-first flow (load, generate with settings, fail, retry, outdated
settings), reopening a chat from the server, charts (ticks, bars, lines,
hover tooltip, data table), and model output rendered as text only.

## Continuous integration

[.github/workflows/ci.yml](../.github/workflows/ci.yml) runs on every push to
`main` and every pull request: three jobs in parallel, and all must pass.

| Job | What it checks |
|---|---|
| **Backend** (Python 3.13, Postgres 18 + pgvector as a service) | `ruff` lint and format, strict `mypy` (app, tests, migrations, eval), all 384 tests against a real database with a 95% coverage floor, `pip-audit --strict` on every installed package, and the evaluation in mock mode against its thresholds |
| **Frontend** (Node 24) | ESLint, `tsc`, the 63 Vitest tests, the production build, and `npm audit` |
| **Docker** | Builds both images, starts Postgres, backend and frontend with throwaway secrets, runs [scripts/smoke_test.sh](../scripts/smoke_test.sh) over HTTP, and checks the container hardening is really in effect |

- **No secrets and no models.** Tests and the evaluation use fakes for
  Ollama and Anthropic, so CI needs no API key and no multi-GB download. The
  Docker job starts the stack without Ollama (`--no-deps`), which the smoke
  test doesn't need, and generates its own database password and signing key.
- **The smoke test** checks what a deployment can get wrong and unit tests
  can't see: the stack boots under its read-only, no-capability containers,
  the database is reachable with pgvector, Nginx serves the CSP and hides its
  version, the API sets its headers, login and the CSRF header are enforced,
  and logging out revokes a copied session cookie. Run it locally against a
  running stack with `sh scripts/smoke_test.sh`; it creates one throwaway account.
- **The workflow is hardened too.** Actions are pinned to full commit SHAs
  (a tag can be moved to point at other code), the token is read-only, and
  checkout doesn't keep it in `.git`.
- **Verified before pushing.** Each job's commands were run in clean Linux
  containers (`python:3.13-slim` with a fresh pgvector, `node:24.22.2-alpine`,
  and the Docker flow as a separate Compose project with no `.env`).

## Environment variables

See [.env.example](../.env.example) for the full, commented list.

| Variable | Used by | Purpose |
|---|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Compose | Initialise the database |
| `POSTGRES_HOST_PORT`, `OLLAMA_HOST_PORT` | Compose | Host ports (defaults 5433, 11435) |
| `DATABASE_URL` | backend, Alembic | Dev-mode database URL (Compose sets its own) |
| `EVAL_DATABASE_URL` | eval | Optional database for the evaluation; defaults to `TEST_DATABASE_URL` |
| `TEST_DATABASE_URL` | pytest | Integration-test database; must end in `_test` |
| `SECRET_KEY` | backend | Signs session cookies; at least 32 characters |
| `LOG_LEVEL` | backend | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `SESSION_COOKIE_SECURE` | backend | HTTPS-only cookie; `true` unless set. `.env.example` sets `false` for local HTTP |
| `SESSION_LIFETIME_HOURS` | backend | Session expiry (default 8) |
| `CORS_ALLOWED_ORIGINS` | backend | Extra browser origins allowed to call the API; empty by default |
| `TRUSTED_PROXY_COUNT` | backend | Proxies whose `X-Forwarded-For` is trusted: `0` in dev mode (`.env`); Compose sets `1` (Nginx) |
| `FRONTEND_HOST_PORT` | Compose | Host port for the web app (default 8080) |
| `RATE_LIMIT_LOGIN`, `RATE_LIMIT_REGISTER` | backend | Per-IP limits, e.g. `5 per minute;30 per hour` |
| `RATE_LIMIT_LOGIN_ACCOUNT` | backend | Failed logins per account from any IP (default `10 per hour`) |
| `RATE_LIMIT_UPLOAD` | backend | Per-user upload limit (default `20 per hour`) |
| `RATE_LIMIT_SUMMARY` | backend | Per-user summary limit (default `20 per hour`) |
| `RATE_LIMIT_ASK` | backend | Per-user question limit (default `10 per minute;100 per hour`) |
| `LLM_PROVIDER` | backend | Default provider: `anthropic`, `gpt_oss`, `ollama_gpu`, `ollama` or `auto` (default) |
| `ANTHROPIC_API_KEY` | backend | Optional; empty means Ollama only. Never sent to the browser |
| `ANTHROPIC_MODEL`, `ANTHROPIC_TIMEOUT_SECONDS` | backend | Claude model (default `claude-haiku-5-5`) and the timeout before fallback (default 10) |
| `OLLAMA_CHAT_TIMEOUT_SECONDS` | backend | Time limit for a local answer (default 180) |
| `RETRIEVAL_TOP_K` | backend | Chunks sent to the LLM per question (default 5) |
| `UPLOAD_DIR` | backend | Where PDFs are stored in dev mode (Compose uses the `uploads` volume) |
| `OLLAMA_EMBED_TIMEOUT_SECONDS` | backend | Time limit for one embedding request (default 120) |
| `OLLAMA_BASE_URL` | backend | Dev-mode Ollama URL (Compose sets its own) |
| `OLLAMA_EMBED_MODEL` | backend, scripts | Embedding model (`nomic-embed-text`) |
| `OLLAMA_CHAT_MODEL` | backend, scripts | Local answering model (`llama3.2`) |
| `OLLAMA_GPU_BASE_URL`, `OLLAMA_GPU_DOCKER_URL` | backend, eval | The native, GPU-capable Ollama for the `ollama_gpu` provider, in dev mode and from Docker. Empty (default) turns it off |
| `OLLAMA_GPU_CHAT_MODEL`, `OLLAMA_GPU_CHAT_TIMEOUT_SECONDS` | backend, eval | Its model (`qwen2.5:7b`) and time limit, which is also how long auto mode waits before falling back (default 120) |
| `GPT_OSS_MODEL`, `GPT_OSS_TIMEOUT_SECONDS`, `GPT_OSS_THINK` | backend, eval | The `gpt_oss` provider's model (`gpt-oss:20b`), time limit (default 300) and reasoning level (`low`, `medium` or `high`; default `low`). Served by the `OLLAMA_GPU_*` Ollama |

## Database schema

Defined in [backend/app/models.py](../backend/app/models.py) and created by the
hand-written migrations in
[backend/migrations/versions/](../backend/migrations/versions/) (`0001` the
initial schema, `0002` the summary, `0003` the summary's settings, `0004` the `ollama_gpu` provider, `0005` the CHECK constraint names, `0006` session versions, `0007` the `gpt_oss` provider).
A test (`test_models_match_migrations`) fails if the two ever drift apart.

```mermaid
erDiagram
    users ||--o{ documents : owns
    users ||--o{ queries : asked
    documents ||--o{ chunks : "split into"
    documents |o--o{ queries : about
    users { bigint id PK
            varchar email UK "always lowercase"
            text password_hash
            int session_version "incremented on logout"
            timestamptz created_at }
    documents { bigint id PK
                bigint user_id FK "ON DELETE CASCADE"
                varchar original_filename "display only"
                varchar stored_filename UK "random, server-generated"
                int page_count
                varchar status "processing | ready | failed"
                varchar error_message
                timestamptz created_at
                jsonb summary "nullable"
                jsonb summary_options "tone, length, include_charts"
                varchar summary_provider
                timestamptz summary_created_at }
    chunks { bigint id PK
             bigint document_id FK "ON DELETE CASCADE"
             int chunk_index
             int page_start
             int page_end
             text text
             vector embedding "vector(768)" }
    queries { bigint id PK
              bigint user_id FK "ON DELETE CASCADE"
              bigint document_id FK "ON DELETE SET NULL"
              text question
              text answer
              varchar provider "anthropic | gpt_oss | ollama_gpu | ollama | mock"
              bigint[] retrieved_chunk_ids
              int latency_ms
              timestamptz created_at }
```

Key decisions (each is explained in a code comment too):

- **Indexes.** `chunks.embedding` has an **HNSW** index with
  `vector_cosine_ops`. HNSW needs no training data, unlike IVFFlat, and gives
  a better speed/recall trade-off. Its operator class matches the cosine
  distance operator (`<=>`) used by retrieval. The
  `UNIQUE (document_id, chunk_index)` constraint's B-tree doubles as the
  `document_id` index.
- **Constraints.** `CHECK` constraints are used instead of Postgres `ENUM`
  types, because adding a status later is then a one-line migration. Other
  constraints enforce lowercase emails, valid page ranges and the 768-dimension
  vector.
- **Audit trail.** `queries.document_id` is `ON DELETE SET NULL`, so audit
  records outlive deleted documents.
- **Chat history is the audit log.** Reopening a chat reads its questions
  and answers back from `queries` (the sources are looked up again by the
  recorded chunk IDs), so there's no second copy of every message to keep in
  sync. The trade-off: deleting a chat removes it from the app but leaves
  its questions and answers in the audit log, detached from any document.
- **No app imports in migrations.** Migrations never import app code, so
  they keep producing the same schema as the code evolves.
- **Constraint names are tested too.** Alembic's drift check ignores CHECK
  constraints, and migrations 0001-0004 had passed already-prefixed names
  that the naming convention prefixed again (`ck_queries_ck_queries_provider_valid`).
  Migration `0005` renames them, and
  `test_check_constraints_have_the_names_the_models_give_them` compares every
  CHECK constraint's name with the models'. Earlier migrations were left
  unchanged, so existing and new databases reach the same state.

## Troubleshooting

- **`docker pull` fails with `EOF` from `production.cloudfront.docker.com`.**
  This is a Docker Desktop proxy issue, not a project issue; restarting Docker
  Desktop often fixes it. As a workaround, pull the identical image from
  Google's Docker Hub mirror and retag it, for example:
  `docker pull mirror.gcr.io/pgvector/pgvector:0.8.7-pg18-trixie` then
  `docker tag mirror.gcr.io/pgvector/pgvector:0.8.7-pg18-trixie pgvector/pgvector:0.8.7-pg18-trixie`.
- **The `pdflens_test` database doesn't exist.** The init script only runs
  when the Postgres volume is first created. Either run
  `docker compose exec postgres createdb -U pdflens pdflens_test`, or recreate
  the volume with `docker compose down -v` (this deletes all data).
