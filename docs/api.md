# API reference

[Back to the README](../README.md)

Every endpoint, with examples using curl.

Errors always have the same shape: `{"error": {"code": "...", "message": "..."}}`.
Every `POST`/`DELETE` must send the header `X-PDFLens-CSRF: 1` (see below).

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /api/health` | – | Liveness: the process is up. Used by Docker's healthcheck. |
| `GET /api/health/ready` | – | Readiness: Postgres reachable with pgvector installed, Ollama reachable with the embedding model pulled. Returns 503 if the database is down. Ollama being down is reported but doesn't make it 503, because login and document listing still work without it. |
| `POST /api/auth/register` | – | `{"email", "password"}` → 201 `{"user"}`, logged in. 409 if the email is taken. Rate-limited. |
| `POST /api/auth/login` | – | `{"email", "password"}` → 200 `{"user"}`, logged in. 401 on any failure. Rate-limited. |
| `POST /api/auth/logout` | – | 204, clears the session cookie. |
| `GET /api/auth/me` | session | 200 `{"user"}`, or 401. |
| `POST /api/documents` | session | Multipart field `file`: a PDF up to 20 MB and 300 pages → 202 `{"document"}` with status `processing`. Rate-limited per user. |
| `GET /api/documents` | session | 200 `{"documents": [...]}`, your own only, newest first. |
| `GET /api/documents/<id>` | session | 200 `{"document"}` with `title` (from the summary, or null), `status` (`processing`, `ready` or `failed`) and `error_message`; 404 if it isn't yours. |
| `DELETE /api/documents/<id>` | session | 204. Deletes the document, its chunks and its PDF file. Its rows in the `queries` audit log stay, with `document_id` set to NULL. 409 `document_processing` while it's still being processed; 404 if it isn't yours. |
| `GET /api/documents/<id>/messages` | session | 200 `{"messages": [{"question", "asked_at", "answer", "provider", "refused", "sources", "latency_ms"}]}`: the chat so far, oldest first (the latest 100). Rebuilt from the audit log; failed attempts are left out. |
| `POST /api/ask` | session | `{"document_id", "question", "provider"?, "prefer"?}`, where `provider` is `anthropic`, `gpt_oss`, `ollama_gpu`, `ollama` or `auto` (shown as Default), and `prefer` is the model `auto` tries first: `anthropic`, `gpt_oss`, `ollama_gpu` or `ollama`. Anything else is a 400. Returns 200 `{"answer", "provider", "refused", "sources": [{"page_start", "page_end", "snippet", "cited"}], "latency_ms"}`. 409 if the document isn't ready; 503 if the provider is down. Rate-limited per user. |
| `GET /api/documents/<id>/summary` | session | 200 `{"summary", "options", "provider", "created_at"}`, or 404 `summary_not_found` if none has been written yet. `options` are the settings it was written with. |
| `POST /api/documents/<id>/summary` | session | `{"provider"?, "prefer"?, "tone"?, "length"?, "include_charts"?}` (`provider` and `prefer` as for `/api/ask`), where `tone` is `professional` (default), `simple`, `friendly` or `academic`, `length` is `brief`, `standard` (default) or `detailed`, and `include_charts` is a boolean (default false). Anything else is a 400 `invalid_option`. Writes and saves the study summary (or rewrites it), returning the same shape. 409 if not ready, 502 if the model's output is unusable, 503 if the provider is down. Rate-limited per user. |
| `GET /api/providers` | session | `{"default", "providers": [{"name", "model", "available", "detail"}]}`. Anthropic counts as available when a key is set and the API accepts it; Ollama when it's reachable and the chat model is pulled. |

Trying it with curl (the cookie jar keeps the session between calls):

```bash
curl -c jar.txt -b jar.txt -H "X-PDFLens-CSRF: 1" -H "Content-Type: application/json" \
  -d '{"email": "me@example.com", "password": "correct horse battery staple"}' \
  http://127.0.0.1:8080/api/auth/register
```

```bash
curl -b jar.txt http://127.0.0.1:8080/api/auth/me
```

Upload a PDF, using the full path to a real file on your machine:

```bash
curl -b jar.txt -H "X-PDFLens-CSRF: 1" -F "file=@C:\path\to\lecture.pdf" http://127.0.0.1:8080/api/documents
```

When `GET /api/documents/1` shows `"status": "ready"`, ask a question:

```bash
curl -b jar.txt -H "X-PDFLens-CSRF: 1" -H "Content-Type: application/json" \
  -d '{"document_id": 1, "question": "What is HNSW?", "provider": "ollama"}' \
  http://127.0.0.1:8080/api/ask
```
