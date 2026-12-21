FROM python:3.12-slim

ARG OLLAMA_MODEL=qwen3:1.7b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    OLLAMA_MODELS=/models \
    OLLAMA_HOST=127.0.0.1:11434 \
    OLLAMA_NUM_PARALLEL=1 \
    OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_KEEP_ALIVE=-1 \
    LLM_PROVIDER=ollama \
    OLLAMA_BASE_URL=http://127.0.0.1:11434 \
    OLLAMA_MODEL=${OLLAMA_MODEL} \
    OLLAMA_TIMEOUT=120 \
    OLLAMA_NUM_CTX=4096 \
    MAX_REQUEST_CHARS=12000 \
    FRONTEND_ORIGINS=http://localhost:5173 \
    PORT=8080

# Install system dependencies required by Ollama installer, then install Ollama.
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl ca-certificates zstd && \
    curl -fsSL https://ollama.com/install.sh | sh && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies first for better layer caching.
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# Pre-pull and bake the target model into the image layer for deterministic cold starts.
RUN mkdir -p /models && \
    OLLAMA_HOST=127.0.0.1:11434 OLLAMA_MODELS=/models ollama serve > /tmp/ollama-build.log 2>&1 & \
    OLLAMA_PID=$! && \
    for i in $(seq 1 30); do \
        if curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then \
            break; \
        fi; \
        sleep 1; \
    done && \
    curl -fsS http://127.0.0.1:11434/api/tags >/dev/null && \
    OLLAMA_HOST=127.0.0.1:11434 OLLAMA_MODELS=/models ollama pull "${OLLAMA_MODEL}" && \
    kill "${OLLAMA_PID}" && \
    wait "${OLLAMA_PID}" || true && \
    rm -f /tmp/ollama-build.log

# Copy only required backend runtime files (no .env, .venv, tests, evals, or caches).
COPY app /app/app
COPY entrypoint.sh /app/entrypoint.sh

# Normalize line endings in case image is built from Windows CRLF checkout.
RUN sed -i 's/\r$//' /app/entrypoint.sh && chmod +x /app/entrypoint.sh

# Expose only FastAPI ($PORT). Ollama remains strictly internal on 127.0.0.1:11434.
EXPOSE 8080

CMD ["/app/entrypoint.sh"]
