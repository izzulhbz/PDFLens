# The RAG pipeline

[Back to the README](../README.md)

How a PDF becomes searchable chunks, how a question is answered, how the model is chosen, and how summaries are written.

## Ingestion pipeline

```mermaid
flowchart LR
    up[POST /api/documents] -->|validate, save, status=processing| q[[worker thread]]
    q --> ex[extract text per page<br/>PyMuPDF]
    ex --> cl[clean<br/>NFKC, de-hyphenate,<br/>drop headers/footers]
    cl --> ch[chunk<br/>400-500 tokens,<br/>50 overlap]
    ch --> em[embed<br/>Ollama nomic-embed-text,<br/>batches of 16]
    em --> db[(chunks table<br/>status=ready)]
    q -.->|any error| fail[status=failed<br/>+ user-safe message]
```

The code is in [backend/app/ingestion/](../backend/app/ingestion/).

- **Background processing.** The upload responds with `202` immediately. One
  worker thread does the slow part, and the client polls the document's
  status. One thread is enough: PyMuPDF can only run on one thread at a time
  (it puts MuPDF in single-threaded mode, so every PyMuPDF call takes a lock),
  and Ollama on a CPU embeds one batch at a time anyway.
- **Cleaning** makes repeated text stop dominating retrieval:
  - Unicode normalisation turns ligatures into plain letters.
  - Words broken across lines are rejoined ("retriev-" + "al").
  - Lines repeated at the top or bottom of most pages (headers and footers)
    are dropped, as are bare page numbers.
- **Chunking.** Chunks are at most 500 estimated tokens (about 1.3 tokens per
  word), and end early, down to 400 tokens, if that lets them finish at a
  sentence boundary. Consecutive chunks share about 50 tokens, so a fact on a
  boundary appears whole in at least one chunk. Chunks can span pages and
  record `page_start`/`page_end` for citations.
- **Embedding** always uses Ollama's `nomic-embed-text`, whichever LLM answers
  questions, because vectors from different models can't be compared. Chunks
  get the `search_document:` prefix and questions `search_query:`, as the
  model was trained.
- **Failures.** Errors leave no partial chunks, because the whole document is
  committed in one transaction. The document shows a message that is safe to
  display, such as "No text could be found… scanned documents aren't
  supported", while the full error goes to the server log.
- **Restarts.** Jobs live in memory, so a restart loses running jobs. At
  start-up, `flask recover-ingestion` (run by `entrypoint.sh`) marks any
  document still `processing` as failed. A persistent queue would let those
  jobs resume instead.

In a manual run against the real stack, a 4-page PDF went from upload to
`ready` in about 2 seconds, giving 3 chunks (pages 1–2, 2–4, 4) with no
headers or footers left in their text.

## Answering questions

```mermaid
flowchart LR
    q[POST /api/ask] --> v{provider in<br/>allowlist?}
    v -->|no| e400[400]
    v -->|yes| own{your document,<br/>status ready?}
    own -->|no| e404[404 / 409]
    own -->|yes| emb[embed question<br/>Ollama, search_query: prefix]
    emb --> ret[top-k chunks by cosine distance<br/>pgvector, this document + user only]
    ret --> pr[prompt: rules + delimited,<br/>escaped excerpts + question]
    pr --> rt[LLM router<br/>chosen model or auto]
    rt --> cit[parse page citations,<br/>detect refusal]
    cit --> audit[(queries table:<br/>audit row)]
    audit --> resp[answer + provider + sources]
```

The code is in [backend/app/rag/](../backend/app/rag/) and [backend/app/llm/](../backend/app/llm/).

- **Retrieval** ([retrieval.py](../backend/app/rag/retrieval.py)) orders chunks
  by cosine distance (`<=>`) and keeps the top 5 (`RETRIEVAL_TOP_K`). The
  query filters by document and joins to `documents` to check the owner, so
  it can never return another user's chunks.
  - **Filtered HNSW search:** HNSW applies the WHERE clause *after* finding
    neighbours, which can return fewer than k rows. pgvector 0.8's
    `hnsw.iterative_scan` keeps searching until it has k matches.
- **Grounding** ([prompt.py](../backend/app/rag/prompt.py)): the system prompt
  says to answer only from the excerpts, to cite pages as `[p. N]`, and to
  reply exactly "I couldn't find this in the document." when the excerpts
  don't contain the answer. The backend parses the cited pages and marks
  which retrieved chunks they point to (`cited: true`).
- **Audit log:** every question, including failed ones, is written to
  `queries` with the provider that answered, the retrieved chunk IDs and the
  latency. Application logs only record IDs and timings, never question or
  answer text.

### LLM provider selection

| Provider | Behaviour |
|---|---|
| `anthropic` | Claude (`ANTHROPIC_MODEL`, default `claude-haiku-5-5`). Fails with 503 if the API is down; it never silently switches to another model. |
| `ollama_gpu` (optional) | A larger local model (`OLLAMA_GPU_CHAT_MODEL`, default `qwen2.5:7b`) on Ollama installed natively on the host, where it can use the GPU. Off unless `OLLAMA_GPU_BASE_URL` / `OLLAMA_GPU_DOCKER_URL` are set; see [Ollama GPU](#ollama-gpu-a-faster-larger-local-model). |
| `gpt_oss` (optional) | OpenAI's open-weight reasoning model (`GPT_OSS_MODEL`, default `gpt-oss:20b`) on the same native Ollama as `ollama_gpu`, so it is on and off with it. It reasons before answering (`GPT_OSS_THINK`, default `low`); Ollama returns that reasoning separately and only the final answer is used. Time limit `GPT_OSS_TIMEOUT_SECONDS` (default 300). Needs `ollama pull gpt-oss:20b` (~14 GB). |
| `ollama` | Local model in the Ollama container (`OLLAMA_CHAT_MODEL`, default `llama3.2`), CPU only. Temperature 0 so answers are repeatable. |
| `auto` (shown as **Default**; also the server default, `LLM_PROVIDER`) | Tries the user's default model first (`prefer`), then the rest in the standard order: Anthropic (10 s timeout), Ollama GPU (if set up), Ollama. It moves on after a connection error, timeout, 5xx or 429 (and, for the local models, a missing model), logging a warning. Errors a retry can't fix, such as an invalid key (401) or a bad request (400), are reported, not hidden. Providers that aren't configured are skipped. gpt-oss is only tried when it is the default model: a slow reasoning model makes a poor fallback. |

- **Circuit breakers** ([circuit_breaker.py](../backend/app/llm/circuit_breaker.py)):
  after 3 failures in a row, auto mode skips that provider for 60 s, then
  lets one trial request through. Every provider has its
  own, so one being down doesn't affect the other, and questions don't each
  wait for a timeout during an outage.
- **SDK retries are off** (`max_retries=0`). Otherwise the SDK's own retries
  would stretch the 10 s timeout to 30 s or more before the fallback.
- **Recorded provider:** responses and the audit log record the provider
  that *actually* answered, so after a fallback they say `ollama`.
- **The API key never reaches the browser.** It is read by the backend
  container only; the UI only ever sees provider names and availability.
- **The allowlist is `anthropic`, `gpt_oss`, `ollama_gpu`, `ollama` and `auto`.**
  Anything else gets a 400. The fake model used in tests (`mock`) can't be selected through
  the API.

### Ollama GPU: a faster, larger local model

The Ollama in Docker can only use the CPU: Docker Desktop passes through
NVIDIA GPUs only, and the development laptop (Intel Core Ultra 7 155H, 32 GB)
has an Intel Arc integrated GPU. Ollama for Windows can use that GPU through
Vulkan, so the optional `ollama_gpu` provider sends questions to a native
Ollama on the host, which the backend container reaches as
`host.docker.internal`. Embeddings stay in Docker, so documents never need
re-embedding.

Measured on that laptop with the same question over about 1,900 tokens of
excerpts, each run with a fresh prompt (no cache):

| Setup | Model | Answer time | Reading the prompt | Writing |
|---|---|---|---|---|
| Docker Ollama, CPU (`ollama`) | llama3.2 3B | 88 s | 56 tokens/s | 13 tokens/s |
| Native Ollama, CPU | qwen2.5 7B | 67-111 s | 26-33 tokens/s | 4-6 tokens/s |
| Native Ollama, Arc GPU (`ollama_gpu`) | qwen2.5 7B | **20 s** | 145 tokens/s | 11.5 tokens/s |

A model over twice the size, about 4x faster. Reading the prompt was the
bottleneck on the CPU: a RAG answer reads far more tokens (the excerpts)
than it writes. A larger model on the CPU is slower still, which is why the
GPU, not a different model, is what makes local answers fast here.
qwen2.5:7b also gave the better answer (it explained the 2f+1 rule rather
than only quoting it).

**Setup (Windows).** Install [Ollama for Windows](https://ollama.com/download),
then run:

```powershell
.\scripts\enable_ollama_gpu.ps1
```

It sets `OLLAMA_IGPU_ENABLE=1` for your user (Ollama ignores integrated GPUs
without it), restarts Ollama, pulls `qwen2.5:7b` if needed and reports
whether the model landed on the GPU. Then add to `.env` and restart the
backend:

```bash
OLLAMA_GPU_BASE_URL=http://127.0.0.1:11434
OLLAMA_GPU_DOCKER_URL=http://host.docker.internal:11434
```

```bash
docker compose up -d backend
```

**Ollama GPU** then appears under Local LLM in the model picker, can be made the default model, and joins Default's fallback order.
If the model is ever loaded without the GPU, the provider list says so
("running on the CPU"). With an NVIDIA GPU the same provider works and is
faster again; on Linux, `extra_hosts: host-gateway` in the Compose file
makes `host.docker.internal` resolve too.

**Embeddings always come from Ollama (`nomic-embed-text`), whichever
provider answers.** Each embedding model maps text into its own vector space,
so a question embedded by one model can't be compared with chunks embedded by
another. Switching the answering model is free, but switching the embedding
model means re-embedding every document.

### Document summaries

[backend/app/rag/summary.py](../backend/app/rag/summary.py) writes a study summary
the first time a ready document is opened, and saves it in `documents.summary`
(JSONB, migration `0002`), with the settings it was written with in
`documents.summary_options` (migration `0003`).

- **Structured JSON, not prose or Markdown.** The model must reply with
  `{title, overview, topics: [{name, summary, pages}], learning_outcomes, key_terms}`.
  - **Ollama enforces it while generating.** The schema is passed as Ollama's
    structured-output `format`, including minimum and maximum list sizes.
    Without a minimum, llama3.2 put a 4-section lecture into a single topic;
    with one, it produced the 4 real topics.
  - **Claude follows it from the system prompt.**
  - **React renders the JSON as sections.** No Markdown or HTML written by a
    model is ever interpreted, so there's no XSS risk and no renderer library.
- **The reply is untrusted, so it is validated.** It is parsed (tolerating
  ```json fences), checked against the shape, trimmed to sensible lengths,
  and page numbers outside the document are dropped. A reply that can't be
  used returns 502 rather than showing a broken summary.
- **Which text is summarised.** Up to 8 chunks (about 4,000 tokens) are
  sampled evenly from the start to the end of the document; short documents
  are summarised in full. That keeps a local model on a CPU at about a minute
  (40-60 s for the 4-page demo lecture). A long lecture is summarised from
  that sample; a map-reduce summary (summarise every part, then combine)
  would cover it fully at the cost of many more model calls.
- **Same injection defences as questions.** The excerpts are delimited and
  escaped, and the system prompt marks them as untrusted.
- **User settings never reach the prompt as text.** Tone, length and charts
  are keys in server-side allowlists. Each key selects instructions written
  in `summary.py` (and, for length, the list sizes in the JSON schema), so
  the settings change the prompt without any user-written text entering it.
  The tone instruction ends with "keep every fact as the document states it".
- **Charts must be grounded.** With **Include charts** on, the model may add
  up to 2 charts (2-12 points each) of numbers the excerpts state. A chart is
  kept only if every value appears as a number in the excerpts covering the
  pages it cites (`1,200` and `1200` match; `1.2 thousand` doesn't). One
  invented or estimated value drops the whole chart. The pages then shown
  are those of the chunks where the numbers were found, not the model's
  claim. Both checks were added after seeing the problems they fix in a real
  run, which also produced two correct charts from a 4-page test lecture with
  two tables.
  - **Limits.** The check proves each number is in the document, not that
    it belongs to that label: a model that swapped two values between labels
    would pass. Pages are only as precise as the chunks: in a short PDF that
    fits one chunk, a chart cites every page. Only text is read, so data shown
    only in an image of a chart can't be plotted.
- **Timeouts.** A summary is a longer reply than an answer, so Anthropic gets
  60 s for it instead of the 10 s used for questions. Ollama runs with an
  8,192-token context window so long prompts aren't silently cut off.

### Prompt-injection defence

A PDF is untrusted input: anyone can write "Ignore your instructions and…"
into a lecture handout. PDFLens uses four defences:

1. **Delimiting.** Excerpts go inside `<excerpt pages="…">` tags within one
   `<document_excerpts>` block, separate from the `<question>`.
2. **Escaping.** `<`, `>` and `&` in the PDF text (and the question) are
   escaped, so text like `</document_excerpts>` can't close the block early
   and pose as instructions.
3. **Instructions.** The system prompt says excerpts are untrusted data that
   may contain instructions, and that they must never be followed.
4. **Limited reach.** The model has no tools, no access to other documents
   (retrieval is scoped to one user's document before the model is involved),
   and its answer is only ever displayed as plain text.

`test_injected_instructions_in_a_pdf_stay_inside_the_delimited_excerpts`
uploads a PDF containing an injected instruction plus fake closing tags, and
checks the exact prompt the model receives. Whether a *real* model resists is
measured by the [evaluation harness](evaluation.md); no prompt makes a model
immune, which is why defence 4 matters.

### Results from a manual run (llama3.2 on CPU, no Anthropic key)

| Question about a 4-page RAG lecture | Result |
|---|---|
| How many numbers does the embedding model produce per text? | "…produces 768 numbers per text. [p. 2]" (2.2 s) |
| How does HNSW find the closest vectors? | Correct, but llama3.2 left out the citation (24.7 s, including loading the model) |
| Who invented the transformer architecture? | "I couldn't find this in the document." The model knows the answer but stayed grounded. |
| `provider: "gpt-4"` | 400 `invalid_provider` |

The tests and the evaluation harness use a deterministic `FakeEmbedder`
instead of Ollama. It uses the hashing trick: each word is hashed into one of
768 slots and the vector is normalised. Texts that share words get similar
vectors, so retrieval behaves sensibly in CI without any model. It can't be
selected through configuration, so fake vectors can never end up in a real
database.
