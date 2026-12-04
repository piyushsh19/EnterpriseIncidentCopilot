FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_DIR=/app/models

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Cloud images bake the embedding model in (about 550 MB) so cold starts don't download it.
# Local Docker uses Ollama for embeddings and skips this.
ARG PRELOAD_FASTEMBED=false
RUN if [ "$PRELOAD_FASTEMBED" = "true" ]; then \
      python -c "from fastembed import TextEmbedding; TextEmbedding('nomic-ai/nomic-embed-text-v1.5', cache_dir='/app/models')"; \
    fi

COPY app ./app
COPY scripts ./scripts
COPY data/sample_runbooks ./data/sample_runbooks
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Non-root user; SQLite files go to a mounted volume. The entrypoint fixes the volume's
# owner (cloud volumes mount as root) and then drops to appuser.
RUN useradd -m appuser && mkdir -p data/sqlite models && chown -R appuser /app \
    && chmod +x /usr/local/bin/docker-entrypoint.sh

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"

ENTRYPOINT ["docker-entrypoint.sh"]
# Single worker: one SQLite checkpointer per process
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
