#!/usr/bin/env bash
set -euo pipefail

# Enforce private loopback binding so Ollama is never exposed publicly.
export OLLAMA_HOST="127.0.0.1:11434"
export OLLAMA_MODELS="${OLLAMA_MODELS:-/models}"
export OLLAMA_BASE_URL="http://127.0.0.1:11434"
MODEL="${OLLAMA_MODEL:-qwen3:1.7b}"
NUM_CTX="${OLLAMA_NUM_CTX:-4096}"
APP_PORT="${PORT:-8080}"

OLLAMA_PID=""
UVICORN_PID=""

cleanup() {
    local code=$?
    echo "[entrypoint] Shutting down child processes (exit=${code})..."
    if [[ -n "${UVICORN_PID}" ]] && kill -0 "${UVICORN_PID}" 2>/dev/null; then
        kill "${UVICORN_PID}" 2>/dev/null || true
    fi
    if [[ -n "${OLLAMA_PID}" ]] && kill -0 "${OLLAMA_PID}" 2>/dev/null; then
        kill "${OLLAMA_PID}" 2>/dev/null || true
    fi
    wait || true
    exit "${code}"
}

trap cleanup EXIT INT TERM

echo "[entrypoint] Starting Ollama on ${OLLAMA_HOST} (models=${OLLAMA_MODELS})..."
ollama serve &
OLLAMA_PID=$!

echo "[entrypoint] Waiting for Ollama readiness..."
READY=0
for i in $(seq 1 60); do
    if ! kill -0 "${OLLAMA_PID}" 2>/dev/null; then
        echo "[entrypoint] ERROR: Ollama process exited prematurely during startup." >&2
        exit 1
    fi
    if curl -fsS "http://127.0.0.1:11434/api/tags" >/dev/null 2>&1; then
        READY=1
        break
    fi
    sleep 1
done

if [[ "${READY}" -ne 1 ]]; then
    echo "[entrypoint] ERROR: Ollama did not become ready within 60 seconds." >&2
    exit 1
fi
echo "[entrypoint] Ollama is ready."

echo "[entrypoint] Verifying model availability: ${MODEL}"
TAGS_JSON="$(curl -fsS "http://127.0.0.1:11434/api/tags")"
if ! python -c '
import json, sys
target = sys.argv[1]
data = json.loads(sys.argv[2])
names = [m.get("name", "") for m in data.get("models", [])]
matches = any(n == target or n == f"{target}:latest" for n in names)
if not matches:
    print(f"Available models: {names}", file=sys.stderr)
    sys.exit(1)
' "${MODEL}" "${TAGS_JSON}"; then
    echo "[entrypoint] ERROR: Required model '${MODEL}' is not available in ${OLLAMA_MODELS}." >&2
    exit 1
fi
echo "[entrypoint] Model '${MODEL}' verified."

# Warm up model into memory with bounded context (non-fatal warning if slow).
echo "[entrypoint] Warming up '${MODEL}' (num_ctx=${NUM_CTX})..."
if curl -fsS --max-time 90 -X POST "http://127.0.0.1:11434/api/generate" \
    -H "Content-Type: application/json" \
    -d "{\"model\":\"${MODEL}\",\"prompt\":\"\",\"stream\":false,\"keep_alive\":-1,\"options\":{\"num_ctx\":${NUM_CTX},\"num_predict\":1}}" \
    >/dev/null 2>&1; then
    echo "[entrypoint] Model warm-up complete."
else
    echo "[entrypoint] WARNING: Model warm-up did not finish cleanly; continuing startup." >&2
fi

echo "[entrypoint] Starting Uvicorn on 0.0.0.0:${APP_PORT}..."
uvicorn app.main:app --host 0.0.0.0 --port "${APP_PORT}" &
UVICORN_PID=$!

# Exit immediately if either Ollama or Uvicorn crashes so Cloud Run restarts cleanly.
set +e
wait -n "${OLLAMA_PID}" "${UVICORN_PID}"
EXIT_CODE=$?
set -e

if ! kill -0 "${OLLAMA_PID}" 2>/dev/null; then
    echo "[entrypoint] ERROR: Ollama exited unexpectedly (code=${EXIT_CODE})." >&2
elif ! kill -0 "${UVICORN_PID}" 2>/dev/null; then
    echo "[entrypoint] ERROR: Uvicorn exited unexpectedly (code=${EXIT_CODE})." >&2
fi

exit "${EXIT_CODE}"
