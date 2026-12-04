# Enterprise Incident Response AI Copilot

An on-call engineer opens an incident, describes symptoms ("RDS CPU at 98%, API p99 4s"),
and gets ranked troubleshooting steps with citations to the runbook, SOP or postmortem they
came from. A LangGraph **Self-RAG** graph grades its own retrieval, rewrites weak queries,
falls back to **Tavily** web search when internal docs don't cover it, checks its answer for
hallucinations and usefulness, and remembers each incident's conversation in **SQLite**.
Every request is audit-logged.

**Stack:** LangGraph · local LLMs via **Ollama** (`qwen2.5:7b`, `nomic-embed-text`) or OpenAI · Pinecone
serverless · Tavily · FastAPI · plain HTML/CSS/JS · SQLite · Docker

---

## How it works

```
                ┌──────────────┐
  question ───► │ contextualize│  follow-up → standalone question (uses chat memory)
                └──────┬───────┘
                       ▼
                ┌──────────────┐
          ┌───► │   retrieve   │  Pinecone top-k
          │     └──────┬───────┘
          │            ▼
          │     ┌──────────────┐
          │     │grade_documents│ drop irrelevant chunks (gpt-4o-mini, yes/no)
          │     └──────┬───────┘
          │            ▼  decide_to_generate
          │   ┌────────┼──────────────┬───────────┐
          │   ▼        ▼              ▼           ▼
   ┌──────────────┐ generate ◄── web_search    give_up
   │transform_query│   │  ▲     (rewrites used up)  │
   └──────────────┘   │  │ not grounded → retry     │
          ▲           ▼  │                          │
          │   check_answer → grade_generation ─ useful ─► finalize ─► END
          └──── not useful
```

Loop caps (`MAX_REWRITES=2`, `MAX_GENERATIONS=3`) guarantee the graph always ends. When a cap
is hit it returns "insufficient evidence, escalate" instead of guessing.

## Project layout

```
app/
  main.py              FastAPI app: routers + static UI
  config.py            settings from .env (keys, models, loop limits)
  api/                 health, incidents, chat, ingest, audit endpoints
  graph/
    state.py           GraphState TypedDict
    prompts.py         every prompt in one place
    nodes/             contextualize, retrieve, grade_documents, transform_query,
                       web_search, generate (+ finalize, give_up), graders
    edges.py           decide_to_generate, grade_generation routers
    builder.py         StateGraph wiring + SqliteSaver checkpointer
  ingestion/           loaders (pdf/md/txt/docx), chunker, pipeline (hash→dedupe→embed→upsert)
  services/            llm.py (OpenAI), vectorstore.py (Pinecone), audit.py
  db/                  SQLite schema + connection helper
  static/              index.html, styles.css, app.js
data/
  sample_runbooks/     seed docs (RDS, K8s, Sev1 SOP, TLS postmortem) — add more
  sqlite/              checkpoints.db, app.db (Docker volume)
scripts/               check_setup.py, seed_ingest.py, ask.py
tests/                 unit/, integration/, e2e/
```

---

## Phase-by-phase procedure

Each phase ends with a **done check**. Don't move on until it passes.

### Phase 0 — Setup (Day 1, ~1 h)

1. **Install Ollama and pull the local models** (free, runs on your Mac)
   ```bash
   brew install ollama
   brew services start ollama          # keeps the Ollama server running in the background
   ollama pull qwen2.5:7b              # ~4.7 GB, answers + graders
   ollama pull nomic-embed-text        # ~270 MB, embeddings (768 dims)
   ollama list                         # both should be listed
   ```
   No Homebrew? Download the app from https://ollama.com/download instead.
   To use OpenAI instead, set `LLM_PROVIDER=openai` and the OpenAI model names in `.env`
   (see `.env.example`), with `EMBEDDING_DIM=1536` and a matching index name.
2. **Get API keys**
   - OpenAI (only if `LLM_PROVIDER=openai`): https://platform.openai.com/api-keys
   - Pinecone: https://app.pinecone.io → API Keys
   - Tavily: https://app.tavily.com
3. **Create your env file**
   ```bash
   cp .env.example .env
   ```
   Open `.env` and paste the three keys.
4. **Create the virtualenv and install**
   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
   (or `make install`). In VS Code: `Cmd+Shift+P` → *Python: Select Interpreter* → `.venv`.
5. **Check the model + Pinecone** — this also creates the `incident-kb-768` index (768 dims, cosine):
   ```bash
   python scripts/check_setup.py
   ```

✅ **Done when** it prints `Embedding OK, dim=768` and `Pinecone OK, match: setup-check`.

Files: `app/config.py`, `app/services/llm.py`, `app/services/vectorstore.py`

### Phase 1 — Ingestion pipeline (Day 1, ~3 h)

1. Add more docs to `data/sample_runbooks/` (aim for 8–10: Redis eviction, DNS outage,
   rollback SOP, IAM access denied…). File names drive the doc type: `runbook_*`, `sop_*`,
   `postmortem_*`; the second word becomes the `service` metadata.
2. Read through `app/ingestion/` — loaders → chunker (~800 tokens, 100 overlap) → pipeline,
   which hashes each file (SHA-256) so re-uploads are skipped and a changed file replaces its
   old vectors.
3. Seed Pinecone:
   ```bash
   python scripts/seed_ingest.py
   ```

✅ **Done when** every doc prints `ingested`, a second run prints `duplicate` for all of them,
and in the Pinecone console a query for "database CPU spike" returns the RDS runbook.

### Phase 2 — Baseline RAG (Day 1, ~2–3 h)

1. `app/services/vectorstore.py:get_retriever` returns top-k (optionally filtered by service).
2. `app/graph/prompts.py:GENERATE_PROMPT` forces the answer format: Probable cause /
   Troubleshooting steps / Escalation / Sources.
3. Try it from the CLI:
   ```bash
   python scripts/ask.py INC-test "RDS CPU at 98%, queries slow"
   ```

✅ **Done when** 5 sample questions return answers citing the right doc.

### Phase 3 — Self-RAG LangGraph (Day 2, ~4–5 h)

The core of the project. Open these side by side:
- `app/graph/state.py` — what flows between nodes (`question`, `documents`, `generation`,
  `rewrite_count`, `generation_count`, `route_trace`, `messages`…)
- `app/graph/nodes/graders.py` — three structured yes/no graders: **relevance**,
  **hallucination** (grounded?), **usefulness** (answers the question?)
- `app/graph/edges.py` — the two routers that make it self-correcting
- `app/graph/builder.py` — the wiring shown in the diagram above

- `check_answer` (in `edges.py`) is a node, not just a router, so the hallucination and
  usefulness verdicts are saved in `grader_scores` for the audit log. If web search comes back
  empty, the graph goes straight to the safe "escalate" answer instead of answering from nothing.

Work through it:
1. Docs declare their service in a `Service: rds` header line; ingestion stores it as metadata.
   After changing docs or metadata, re-index with `python scripts/seed_ingest.py --force`.
2. Run `scripts/ask.py` with questions in and out of the knowledge base and read the `route:` line.
3. Tune `GRADE_DOCUMENT_PROMPT` if relevant docs are graded "no" (the common first problem:
   the grader is meant to be lenient, the answer checks are strict).
4. Run the tests: `pytest -q`. `tests/integration/test_graph_paths.py` runs the real graph with
   fake models for scenarios S1–S11, so it needs no API keys or Ollama.

✅ **Done when** scenarios S1–S7 from the plan reproduce and `route_trace` matches the expected path.

### Phase 4 — Web fallback + persistent memory (Day 2, ~2–3 h)

1. **Tavily**: `app/graph/nodes/web_search.py` runs after rewrites are used up; web results
   are tagged `doc_type: web` and the prompt labels those steps "external, verify before applying".
   Try something not in your KB: `python scripts/ask.py INC-web "Azure Front Door 502 errors"`.
2. **Memory**: `builder.get_graph()` compiles with `SqliteSaver` at `data/sqlite/checkpoints.db`.
   `thread_id` = incident id, so each incident has its own history.
   `nodes/contextualize.py` rewrites follow-ups into standalone questions.
   ```bash
   python scripts/ask.py INC-1 "RDS CPU at 98%"
   python scripts/ask.py INC-1 "what if that doesn't help?"
   ```

✅ **Done when** the second question is understood as being about RDS, even when run as a
separate process (memory survives restarts).

### Phase 5 — FastAPI + audit logging (Day 3, ~2–3 h)

```bash
uvicorn app.main:app --reload --port 8000     # or: make run
```
Open http://localhost:8000/docs (Swagger) and try each endpoint:

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | quick checks; `?deep=true` also calls the LLM, embeddings and Pinecone |
| POST | `/api/incidents` | create incident `{title, service, severity}` |
| GET | `/api/incidents` | list incidents, optional `?status=` |
| GET | `/api/incidents/{id}` | one incident |
| PATCH | `/api/incidents/{id}` | change `status` (open/investigating/mitigated/resolved) or `severity` |
| POST | `/api/chat` | `{incident_id, message}` → audit_id, answer, status, sources, route_trace, grader_scores |
| POST | `/api/chat/stream` | same body; server-sent events: `step` (a graph step finished), `token` (draft text as it is written), `done` (final answer, same shape as `/api/chat`), `error` |
| GET | `/api/chat/{incident_id}/history` | conversation from the checkpointer; answers carry `audit_id` and your `rating` |
| POST | `/api/feedback` | `{audit_id, rating: up/down, comment?}`; a second vote replaces the first |
| GET | `/api/feedback` | rated answers with question, answer, sources, route; `?rating=down`; helpful rate |
| POST | `/api/ingest` | multipart upload (pdf/md/txt/docx, ≤10 MB), optional `service`, `doc_type` |
| GET | `/api/documents` | indexed documents |
| DELETE | `/api/documents/{doc_id}` | remove a document's vectors and record |
| GET | `/api/audit` | audit rows, filter by `incident_id`, `action`, `status`, `limit` |

Every `/api/*` route except sign-in needs a logged-in session (see [Login](#login)). The
signed-in username is what the audit log records.

**Audit log.** Every chat call writes exactly one row to `audit_log`, even when it fails:
user, question, rewritten queries, doc ids used, `web_used`, `route_trace`, grader scores
(including each answer check), latency and status. Incident changes and uploads are audited too.

| Status | Meaning |
|---|---|
| `ok` | grounded, useful answer |
| `degraded` | safe "escalate" answer (loop limits hit) or web search failed |
| `error` | an outside service failed after a retry (API returned 502) or an internal error (500) |

**Errors.** 400 bad file or empty patch · 404 unknown incident · 413 file over 10 MB ·
422 invalid body (empty/blank message, bad severity) · 502 Ollama/OpenAI/Pinecone/Tavily down.
Every outside call is retried once with backoff (`app/services/retry.py`). A Tavily failure
does not fail the request: the graph returns the safe answer and the audit row says `degraded`.

✅ **Done when** every endpoint works in Swagger and each chat call adds exactly one audit row.

### Phase 6 — Incident management UI (Day 3, ~2–3 h)

```bash
make run      # then open http://localhost:8000
```

Plain HTML, CSS and JavaScript in `app/static/`, served by FastAPI. No build step.

- **Top bar:** who is signed in, their role, change password and sign out
  and a health dot. Hover it for each check; click it for a deep check.
- **Left, incidents:** create an incident (title, service, severity), filter by status.
  Each row shows severity, status and age.
- **Centre, chat:** answers render as formatted sections (cause, numbered steps, escalation).
  `CONFIRM FIRST` and web-sourced steps are highlighted. Under each answer:
  status (`ok` / `degraded`), source chips (📘 your runbooks, 🌐 web links that open the page)
  and **How I got this** with the node path and each answer check. A timer
  shows while the model works. Suggested follow-ups appear under the answer.
  Answers stream in: each graph step appears as a chip as it finishes, and the draft types
  out word by word (first words after about 4 s instead of waiting about 8 s for the whole
  answer). If a draft fails the answer checks, the bubble says so and the stricter rewrite
  replaces it; the checked final answer always replaces the live draft.
  Change the incident's status or severity from the dropdowns at the top.
- **Right, Runbooks tab:** drag a file in (or click), optional service and type, upload
  progress bar, and the list of indexed documents.
- **Right, Audit log tab:** latest 50 rows, filter by action, status or "only this incident";
  click a row for the full detail (docs, route, grader verdicts, errors).

All text from users, documents and the model is escaped before display.

If the answer checks keep failing but a relevant runbook was found, the safe answer now
quotes that runbook word for word (marked `degraded`) instead of only saying "escalate".

✅ **Done when** in the browser you can create an incident, ask, follow up, upload a new
runbook, ask again and see it cited.

### Phase 7 — Docker, tests, demo (Day 3, ~2 h)

**Run it in Docker.** Ollama keeps running on your Mac; the container reaches it at
`host.docker.internal:11434` (set in `docker-compose.yml`).

```bash
docker compose up --build -d                                  # make docker-up
docker compose exec copilot python scripts/seed_ingest.py     # make docker-seed (first time)
docker compose logs -f                                        # make docker-logs
```

Open http://localhost:8000. The container runs as a non-root user with one uvicorn worker
and a health check on `/health`. Incidents, chat memory and the audit log live in the
`sqlite_data` volume, so they survive `docker compose restart` and rebuilds.
`docker compose down -v` deletes that volume (and all history).

**Tests.**

```bash
pytest -q          # 34 unit + integration tests, fake models, no keys or Ollama needed
make e2e           # 8 end-to-end tests against the running container (real models)
```

| Suite | What it covers |
|---|---|
| `tests/unit` | routers, answer checks, chunker, service detection |
| `tests/integration/test_graph_paths.py` | the real graph with fake models: scenarios S1–S11 |
| `tests/integration/test_api.py` | every endpoint, validation, audit rows, 502s (S8, S13–S20) |
| `tests/e2e` | deep health, UI served, chat + memory, duplicate upload, bad requests (cleans up after itself) |

**Demo.** Follow [DEMO.md](DEMO.md): a 10-minute walkthrough of S1, S9, S4, ingestion,
the safety net and the audit log.

✅ **Done when** `docker compose up` on a clean machine serves the UI, memory survives a
restart, and all tests pass.

---

## Measuring quality

`scripts/evaluate.py` runs 19 labelled questions (`data/eval/questions.jsonl`) through the
real graph and reports how often the right runbook is cited (or the web is used when the
runbooks don't cover it), how often it answers instead of falling back, how often the first
draft passes both answer checks, and latency. It uses in-memory chat memory, so your
incidents are untouched. A JSON report goes to `data/eval/results/`.

```bash
python scripts/evaluate.py                    # make eval
python scripts/evaluate.py --only rds-1 web-1
python scripts/evaluate.py --min-hit-rate 0.9 # exit 1 below 90%, handy before merging prompt changes
```

Baseline (2026-12-03, Ollama `qwen2.5:7b` + `nomic-embed-text`, 10 sample docs):

| Metric | Result |
|---|---|
| Right source (or web when expected) | 19/19 (100%) |
| Answered, not the safe fallback | 18/19 (95%) |
| First draft accepted | 15/19 (79%) |
| Latency | median 7.4 s, max 14.8 s (web questions are slowest) |

Run it after changing a prompt, model or `RETRIEVAL_K` and compare with this table.
Add a line to `questions.jsonl` for every new runbook you add.

## Answer feedback

Every answer has 👍 / 👎 buttons. A 👎 opens an optional "what was wrong?" box. Votes are
stored per user (a new vote replaces the old one), written to the audit log (action
`feedback`, status `up`/`down`), and kept after a page reload. The **Feedback** tab shows
the helpful rate and every 👎 answer with its question, comment, sources and a link to the
incident, so you can see which runbooks are missing or which prompts need work.

Close the loop by turning bad answers into evaluation questions:

```bash
make feedback-eval      # python scripts/feedback_to_eval.py -> data/eval/candidates.jsonl
```

Each draft line has the question, the earlier questions in the incident and the comment.
Fill in `expect_docs` (the runbook that should have been used), remove `_review`, and move it
into `data/eval/questions.jsonl`. `make eval` then keeps checking it stays fixed.

## Login

Simple local accounts, nothing external to sign up for. Passwords are hashed with scrypt;
the browser gets an HTTP-only session cookie and only a hash of that token is stored in
SQLite. Five wrong passwords lock the username for 15 minutes. Sign-ins, failures,
lockouts, sign-outs, new users and password changes all go to the audit log.

Create the first admin (the password is asked for and never echoed):

```bash
python scripts/create_user.py alice --admin                          # local
docker compose exec copilot python scripts/create_user.py alice --admin   # Docker
python scripts/create_user.py --list
python scripts/create_user.py alice --reset                          # forgot password
```

Admins see a **Users** tab in the UI to add responders. Anyone can change their own
password from the top bar, which signs out their other sessions.

| Method | Path | What it does |
|---|---|---|
| POST | `/api/auth/login` | `{username, password}`, sets the session cookie |
| POST | `/api/auth/logout` | ends the session |
| GET | `/api/auth/me` | who is signed in (401 if nobody) |
| POST | `/api/auth/password` | change your own password |
| GET / POST | `/api/users` | list or add users (admins only) |

Set `AUTH_ENABLED=false` to switch login off for local hacking; then the `X-User` header
(or `anonymous`) is recorded as the user. Set `COOKIE_SECURE=true` once you serve over HTTPS.

## Public deployment

[DEPLOY.md](DEPLOY.md) puts the app on Fly.io with HTTPS and login. In the cloud there is
no Ollama, so answers and graders run on Groq's hosted open models (free tier) and the
embedding model runs inside the app (`EMBEDDING_PROVIDER=fastembed`, same vectors as
Ollama's `nomic-embed-text`). Config lives in `fly.toml`.

## CI

`.github/workflows/ci.yml` runs on every push to `main` and every pull request: the offline
test suite (fake models, no secrets) and a Docker build. The live evaluation and e2e tests
stay local because they need Ollama and your Pinecone and Tavily keys.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `ollama` | `ollama` (local) or `openai` |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Docker overrides to `host.docker.internal` |
| `OPENAI_API_KEY` | — | only for `LLM_PROVIDER=openai` |
| `PINECONE_API_KEY` | — | required |
| `TAVILY_API_KEY` | — | required for web fallback |
| `LLM_MODEL` | `qwen2.5:7b` | final answer model |
| `GRADER_MODEL` | `qwen2.5:7b` | graders, rewrites, contextualize |
| `EMBEDDING_MODEL` / `EMBEDDING_DIM` | `nomic-embed-text` / `768` | must match the index |
| `PINECONE_INDEX` / `_CLOUD` / `_REGION` | `incident-kb-768` / `aws` / `us-east-1` | serverless index |
| `RETRIEVAL_K` | `4` | chunks retrieved |
| `MAX_REWRITES` / `MAX_GENERATIONS` | `2` / `3` | Self-RAG loop caps |
| `WEB_RESULTS` | `3` | Tavily results |
| `CHECKPOINT_DB` / `APP_DB` | `data/sqlite/...` | SQLite paths |
| `MAX_UPLOAD_MB` | `10` | upload limit |
| `GROQ_API_KEY` / `LLM_BASE_URL` | — | for `LLM_PROVIDER=groq`; base URL overrides any OpenAI-compatible API |
| `EMBEDDING_PROVIDER` | follows provider | `ollama`, `openai` or `fastembed` (in-process) |
| `AUTH_ENABLED` | `true` | require sign-in for the API and UI |
| `SESSION_HOURS` | `12` | how long a sign-in lasts |
| `COOKIE_SECURE` | `false` | send the cookie over HTTPS only |

## Common commands

```bash
make install     # venv + deps
make check       # Phase 0 check
make seed        # ingest sample runbooks
make ask         # CLI question
make run         # dev server with reload
make test        # pytest
make docker-up   # build + run container
make docker-seed # load sample runbooks inside the container
make e2e         # end-to-end tests (set E2E_USERNAME / E2E_PASSWORD when login is on)
make fly-deploy  # deploy to Fly.io (DEPLOY.md)
make eval        # quality evaluation on 19 labelled questions
make feedback-eval # turn 👎 answers into draft evaluation questions
```

## Troubleshooting

- **`Connection refused` on port 11434** → Ollama isn't running: `brew services start ollama`.
- **Slow answers** → each question makes several model calls (graders); `qwen2.5:7b` takes a few seconds each on Apple Silicon. Try `qwen2.5:14b` for quality or `qwen2.5:3b` for speed.

- **Everything goes to web search** → grader too strict; loosen `GRADE_DOCUMENT_PROMPT` and
  check that `seed_ingest.py` actually ingested docs.
- **`dimension mismatch` from Pinecone** → index was created with a different dim; delete it
  in the console and rerun `check_setup.py`.
- **`database is locked`** → keep a single uvicorn worker (SQLite checkpointer is per process).
