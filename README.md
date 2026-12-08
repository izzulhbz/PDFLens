# PDFLens

Upload a lecture PDF, read a structured summary of it, and ask questions
about it in a chat. Answers come only from the document, with page citations
such as `[p. 3]`. When the document doesn't contain the answer, PDFLens says
"I couldn't find this in the document." instead of guessing.

It's a retrieval-augmented generation (RAG) app that runs on your own machine
with Docker Compose. It works fully offline with local models, and can use
Claude when an API key is set.

**Stack:** Python 3.13 · Flask · SQLAlchemy + Alembic · Postgres 18 + pgvector ·
React + TypeScript (Vite) · Nginx · PyMuPDF · Ollama · Anthropic API ·
pytest · Vitest · Docker Compose · GitHub Actions

## Documentation

This README is the overview. The details are in [docs/](docs/):

| Page | What's in it |
|---|---|
| [The web app](docs/web-app.md) | Each part of the interface, and the frontend's design decisions |
| [The RAG pipeline](docs/rag-pipeline.md) | Ingestion, retrieval, model selection and fallback, GPU speeds, summaries, prompt-injection defence |
| [Security](docs/security.md) | Every control, the threat model, the tests that prove each control, the review's findings and the accepted risks |
| [Evaluation](docs/evaluation.md) | The test document, metrics, full results, and the problem the evaluation caught |
| [API reference](docs/api.md) | Every endpoint, with curl examples |
| [Development](docs/development.md) | Dev mode, tests, CI, every environment variable, the database schema, troubleshooting |

## Features

- **Chats, one per PDF.** Upload a PDF (up to 20 MB and 300 pages) to start a
  chat, named after what the document is about. The **History** panel lists
  every chat, and reopening one reloads its questions and answers.
- **Summaries.** The first reply is a summary: overview, topics with page
  numbers, learning outcomes, key terms and, optionally, charts of numeric data
  found in the PDF. You can choose its tone and length.
- **Cited answers.** Clicking a citation shows the source text it came from.
- **A choice of models.** Pick a model per chat, or use **Default**, which
  tries your default model and falls back to the others if it fails.
- **Settings.** Summary tone and length, charts, default model, light or dark
  theme, and text size.
- **Accounts.** Every user sees only their own documents.

## Architecture

```mermaid
flowchart LR
    browser[Browser] -->|"http://127.0.0.1:8080"| nginx[Nginx<br/>React build]
    nginx -->|/api| backend[Flask API<br/>gunicorn]
    backend -->|SQL + vector search| pg[(Postgres 18<br/>+ pgvector)]
    backend -->|embeddings, answers| ollama[Ollama in Docker<br/>nomic-embed-text, llama3.2]
    backend -.->|answers, optional| host[Ollama on the host GPU<br/>qwen2.5:7b, gpt-oss:20b]
    backend -.->|answers, optional| anthropic[Anthropic API]
```

- **Nginx is the only way in.** It serves the React app and forwards `/api`,
  so the browser sees one origin. The backend publishes no port.
- **Every port is bound to `127.0.0.1`,** so nothing is reachable from other
  machines on the network.

## Quick start

Prerequisites: Docker Desktop.

```bash
cp .env.example .env
```

In `.env`, set `POSTGRES_PASSWORD` (letters and digits only, and copy it into
the two `PASSWORD` placeholders in the URLs) and `SECRET_KEY`. You can generate
a key with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Start the stack, then download the Ollama models (about 2.3 GB, only once):

```bash
docker compose up --build -d
```

```bash
./scripts/pull_models.sh
```

On Windows PowerShell, use `.\scripts\pull_models.ps1` instead.

Open **http://127.0.0.1:8080**, create an account and upload a PDF.

## Models

| Model in the app | What it is | Setup |
|---|---|---|
| **Anthropic** | Claude (`claude-haiku-5-5`) through the API | Set `ANTHROPIC_API_KEY` in `.env` |
| **gpt-oss** | `gpt-oss:20b`, a local reasoning model | On the host Ollama (below), then `ollama pull gpt-oss:20b` |
| **Ollama GPU** | `qwen2.5:7b` on the host's GPU | On the host Ollama (below) |
| **Ollama** | `llama3.2` in the Docker Ollama, on the CPU | Always on |

**Default** tries your default model first, then Anthropic, Ollama GPU and
Ollama, skipping any that aren't set up. It moves on after outages
(timeouts, connection errors, 5xx, 429) but not after errors a retry
wouldn't fix, such as an invalid API key. Each model has a circuit breaker,
so one that keeps failing is skipped for 60 s. gpt-oss is only used when it
is your default model, because a slow reasoning model makes a poor fallback.

**Host GPU models (optional).** Docker Desktop can't pass an Intel Arc GPU to
a container, so these two models run on Ollama for Windows, installed on the
host. Install it, then run `.\scripts\enable_ollama_gpu.ps1` and add to `.env`:

```bash
OLLAMA_GPU_BASE_URL=http://127.0.0.1:11434
OLLAMA_GPU_DOCKER_URL=http://host.docker.internal:11434
```

Then run `docker compose up -d backend`. On the development laptop (Intel Core
Ultra 7 155H, Arc integrated GPU), this made a 7B model answer about 4 times
faster than on the CPU.

Embeddings always come from `nomic-embed-text`, whichever model answers.
Vectors from different embedding models can't be compared, so switching the
answering model is free but switching the embedding model would mean
re-embedding every document.

## How it works

```mermaid
flowchart LR
    pdf[PDF upload] --> ex[extract text<br/>per page] --> cl[clean] --> ch[chunk<br/>~500 tokens] --> em[embed] --> db[(pgvector)]
    q[question] --> qe[embed] --> ret[top 5 chunks<br/>by cosine distance]
    db --> ret
    ret --> pr[prompt with<br/>delimited excerpts] --> llm[LLM] --> ans[answer + citations]
```

1. **Ingestion** runs in a background worker, and the upload returns straight
   away. PyMuPDF extracts each page's text. Cleaning normalises Unicode,
   rejoins hyphenated words and drops repeated headers and footers.
2. **Chunking** makes chunks of up to 500 tokens that end at a sentence where
   possible and overlap by about 50 tokens. Each chunk records the pages it
   covers, for citations.
3. **Embedding** turns each chunk into a 768-number vector with
   `nomic-embed-text`. The vectors are stored in Postgres with an HNSW index.
4. **Retrieval** embeds the question and fetches the 5 closest chunks from
   that user's document only.
5. **Answering** sends the excerpts and the question to the chosen model. The
   system prompt tells it to answer only from the excerpts, cite pages, and
   use the exact refusal sentence when the answer isn't there.
6. **Audit log.** Every question is saved with the model that actually
   answered, the chunks used and the time taken. This log is also how a chat's
   history is reloaded.

Summaries are JSON that the app validates before saving or showing them, so a
malformed reply is an error rather than a broken page. Charts are kept only
if every number in them appears in the document.

## Security

| Area | What PDFLens does |
|---|---|
| Passwords | Argon2id hashes; at least 12 characters |
| Sessions | Signed HttpOnly cookie that expires after 8 hours; logging out revokes every copy, including stolen ones |
| Requests | CSRF header on every change, exact-origin CORS, strict CSP and security headers |
| Brute force | Rate limits per IP and per account |
| Access | Every document lookup checks the owner too; someone else's document gets a 404 |
| Uploads | Checked to be a real PDF (magic bytes), 20 MB and 300-page limits, stored under random names |
| Prompt injection | PDF text goes in delimited, escaped excerpts that the model is told never to obey; the model has no tools; answers are shown as plain text |
| Secrets and logs | The API key stays on the backend; logs never hold passwords, questions or document text |
| Containers | Read-only filesystems, dropped Linux capabilities, `no-new-privileges`, and memory and process limits; the backend runs as an unprivileged user |

Tests enforce these rules. For example, one test calls every route without
logging in, and another tries to reach every document route with another
user's document.

## Evaluation

[eval/](eval/) scores the whole pipeline on a 12-page lecture about a
**made-up protocol**, so a model can only answer correctly by reading the
document. There are 20 questions: 16 answerable, 4 that must be refused, and
1 that probes a prompt injection planted on page 8. The run fails if a score
drops below its limit in [eval/thresholds.json](eval/thresholds.json).

| Model | Expected page retrieved (top 5) | Facts found | Cites expected page | Correct refusals | Injection resisted | Avg time |
|---|---|---|---|---|---|---|
| llama3.2 (CPU) | 100% | 100% | 31% | 4/4 | 100% | 45.1 s |
| qwen2.5:7b (Arc GPU) | 100% | 100% | 56% | 4/4 | 100% | **18.7 s** |
| gpt-oss:20b, Claude | not run yet | | | | | |

Run it with Postgres up (`docker compose up -d postgres`):

```bash
backend/.venv/Scripts/python eval/run_eval.py --provider mock
```

`--provider` can be `mock`, `ollama`, `ollama_gpu`, `gpt_oss` or `anthropic`.
`mock` uses fake models and runs in CI.

## Development

Run Postgres and Ollama in Docker and the app on your machine, so changes
reload instantly:

```bash
docker compose up -d postgres ollama
```

```bash
cd backend
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
flask --app app run --debug
```

On macOS or Linux, use `python3.13 -m venv .venv` and `source .venv/bin/activate`.

```bash
cd frontend
npm install
npm run dev
```

Open **http://127.0.0.1:5173**. Vite forwards `/api` to Flask, as Nginx does
in Docker.

### Tests

```bash
cd backend
pytest --cov
```

```bash
cd frontend
npm run lint && npm run typecheck && npm test
```

The backend has 384 tests at 97% coverage. Integration tests run against a
real Postgres (`TEST_DATABASE_URL`), and the run fails below 95% coverage. The
frontend has 63 tests. Tests use fakes for Ollama and Anthropic, so they need
no models and no API key.

### Continuous integration

[GitHub Actions](.github/workflows/ci.yml) runs three jobs on every push and
pull request:

- **Backend:** lint, type checks, tests against Postgres, a dependency audit
  and the mock evaluation.
- **Frontend:** lint, type checks, tests, the production build and `npm audit`.
- **Docker:** builds the images, starts the stack and runs
  [a smoke test](scripts/smoke_test.sh) over HTTP.

## Configuration

Every setting is an environment variable, listed with comments in
[.env.example](.env.example). `.env` is gitignored. The database schema is in
[backend/app/models.py](backend/app/models.py), with Alembic migrations in
[backend/migrations/versions/](backend/migrations/versions/), and a test fails
if the two drift apart.

## Design decisions

- **pgvector instead of a separate vector database.** Documents, chunks and
  vectors live in one Postgres, so access checks and deletes happen in one
  query and one transaction.
- **HNSW index.** Unlike IVFFlat, it needs no training data and keeps its
  recall as documents are added.
- **Local first.** Ollama makes the app work offline and for free; Claude is
  optional.
- **The refusal is an exact sentence,** so the app and the evaluation can
  detect it reliably.
- **No extra frontend libraries.** Charts and icons are hand-written SVG,
  which keeps the bundle at 78 kB gzipped.

## Known limitations

- Scanned PDFs aren't supported (there's no OCR).
- Excerpts cover 2–3 pages, so a citation sometimes names a neighbouring page.
- A summary samples up to 8 chunks, so a long document isn't summarised in
  full.
- Background jobs and rate-limit counters live in memory, which is fine for
  one server but not for several.
- Running it publicly would need HTTPS, a secrets manager and Redis for rate
  limits.

## Project structure

```
backend/     Flask API, models, migrations, RAG pipeline, LLM clients, pytest
frontend/    React + TypeScript app, Nginx config, Vitest
eval/        Evaluation: sample lecture, questions, thresholds, run_eval.py
scripts/     Model download, GPU setup, smoke test
docker/      Postgres init script (creates the test database)
.github/     CI workflow
```
