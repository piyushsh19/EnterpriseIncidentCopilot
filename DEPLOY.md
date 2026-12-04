# Deploy to the internet (Fly.io)

The same Docker image runs on [Fly.io](https://fly.io) with HTTPS, login, and a persistent
volume for incidents, users, the audit log and chat memory.

| Piece | Local | Cloud |
|---|---|---|
| Answers and graders | Ollama `qwen2.5:7b` | Groq `llama-3.3-70b-versatile` / `llama-3.1-8b-instant` |
| Embeddings | Ollama `nomic-embed-text` | same model run inside the app (fastembed) |
| Vector index | Pinecone `incident-kb-768` | Pinecone `incident-kb-prod` (its own index) |
| SQLite | Docker volume | Fly volume `copilot_data` |

**Cost:** the machine (shared CPU, 2 GB) sleeps when nobody is using it and wakes on the
next request (about 10–20 s), so you pay only while it runs: a few dollars a month for light
use, plus about $0.15/month for the 1 GB volume. Groq, Pinecone and Tavily have free tiers.
Fly needs a card on file.

## What you need

1. A Fly.io account, and the CLI: `brew install flyctl`, then `fly auth login`.
2. A Groq API key from https://console.groq.com/keys (free).
3. Your existing Pinecone and Tavily keys.

## First deploy (about 10 minutes)

```bash
# 1. Pick a unique app name: edit `app = "..."` in fly.toml, then create the app
fly launch --no-deploy --copy-config

# 2. A 1 GB volume for SQLite, in the same region as the app
fly volumes create copilot_data --size 1 --region iad

# 3. Secrets (typed into your terminal, stored encrypted by Fly, never in git)
fly secrets set GROQ_API_KEY=... PINECONE_API_KEY=... TAVILY_API_KEY=...

# 4. Build and start (the first build bakes in the embedding model, a few minutes)
fly deploy

# 5. Load the sample runbooks into the cloud index, and create your admin
fly ssh console -C "python scripts/seed_ingest.py"
fly ssh console --pty -C "python scripts/create_user.py yourname --admin"
```

Open `https://<your-app>.fly.dev`, sign in, and add teammates from the **Users** tab.
Check `https://<your-app>.fly.dev/health?deep=true` (every check should be ok).

## Later

```bash
fly deploy                 # ship a new version (make fly-deploy)
fly logs                   # live logs (make fly-logs)
fly status                 # machine and volume state
fly ssh console --pty -C "python scripts/create_user.py alice --reset"   # reset a password
```

Run the end-to-end tests against the cloud:

```bash
E2E_BASE_URL=https://<your-app>.fly.dev E2E_USERNAME=... E2E_PASSWORD=... pytest tests/e2e -v
```

## Notes

- **Groq models.** Groq retires models from time to time. If answers fail with a "model not
  found" error, pick current ones at https://console.groq.com/docs/models and change
  `LLM_MODEL` / `GRADER_MODEL` in `fly.toml`.
- **Groq free tier limits.** One question makes about 6–12 model calls (grading, checks,
  rewrites). Heavy use can hit the free per-minute limits; the app retries once and then
  returns a 502 that shows up in the audit log. Groq's paid tier removes this.
- **OpenAI instead of Groq.** Set `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-4o`,
  `GRADER_MODEL=gpt-4o-mini` in `fly.toml` and `fly secrets set OPENAI_API_KEY=...`. Keep
  `EMBEDDING_PROVIDER=fastembed` so the 768-dimension index still fits.
- **One machine only.** SQLite and the chat-memory checkpointer live on one volume, so
  don't scale beyond one machine (`fly scale count 1`).
- **Backups.** Fly snapshots volumes daily and keeps them 5 days (`fly volumes snapshots list`).
