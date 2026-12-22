# BriefReady

**BriefReady** is an evidence-backed project brief review application that transforms informal, unstructured client project requests into clear, structured, and verifiable project briefs.

Instead of trusting an LLM to invent or paraphrase source quotes, BriefReady uses a **hybrid architecture**: **Python deterministically extracts, verifies, and constructs**, while a pluggable LLM provider (**Groq `openai/gpt-oss-20b`** for hosted inference or local **Ollama `qwen3:1.7b`** for development) interprets and classifies only registered evidence IDs.

---

## Features

- **Pluggable AI Providers (No Silent Fallback)**: Switch explicitly between hosted **Groq** (`LLM_PROVIDER=groq`, `openai/gpt-oss-20b` via OpenAI-compatible API) and local **Ollama** (`LLM_PROVIDER=ollama`, `qwen3:1.7b`). Production never silently falls back to Ollama if Groq fails or lacks a key.

- **Deterministic Evidence Extraction**: Splits client requests into exact clause-level spans (`E1`, `E2`, ...) and candidate vague terms (`A1`, `A2`, ...) while preserving exact wording and character offsets (`source[start:end] == text`).
- **Evidence-Grounded Requirement Review**: Classifies requirements into **Confirmed**, **Unclear**, and **Missing** across standard categories (`Functional`, `Non-Functional`, `Design`, `Integration`, `Timeline`, `Scope`, `Delivery`, `Security`, `Performance`). Filter by status and inspect verbatim source quotes.
- **Ambiguity & Missing-Decision Detection**: Surfaces subjective terms (e.g., *modern*, *fast*, *user-friendly*, *scalable*, *real-time*) with exact source quotes and flags high-impact decisions omitted from the request.
- **Strict Validation Pipeline**: Uses per-request JSON schemas with required, enum-constrained `evidence_id` fields, retries once with validation feedback, and fails strictly if evidence integrity cannot be verified.
- **Editable Draft Brief**: Displays and lets you edit the title, objective, scope summary, confirmed scope, unresolved fields, and assumptions while keeping the original request and AI evidence strictly immutable. Clearly tracks **AI-generated draft** vs **Edited by you** status with one-click reset.
- **Traceable Deliverables Checklist**: Separates interactive completion checkboxes (`[x]` / `[ ]`) from analysis status (`Ready` / `To confirm`) and links each item back to its source requirement ID (`REQ-###`).
- **Prioritized Client Clarification Questions**: Aggregates, deduplicates, and prioritizes (`HIGH` / `MEDIUM` / `LOW`) questions with linked evidence or ambiguity context and copy buttons.
- **Export & Share**: Copy individual sections or the full brief as clean Markdown, or click **Download PDF** to generate a formatted, multi-page `.pdf` report via ReportLab.
- **Live API Health Indicator**: Shows backend connectivity (`API online` / `API offline`) directly in the app header.

---

## Architecture

```mermaid
flowchart LR
    A["Client Request Text"] --> B["Python Evidence Extractor (E#, A#)"]
    B --> C["Per-Request Strict JSON Schema"]
    C --> D["LLM Provider (Groq or Ollama)"]
    D --> E["Pydantic & Strict ID Validation"]
    E --> F["Brief, Checklist & Questions Builder"]
    F --> G["React UI / Markdown / PDF Export"]
```

- **Backend**: FastAPI, Pydantic v2, `pydantic-settings`, `httpx`, ReportLab, Pytest
- **LLM Providers**:
  - **Hosted (Groq)**: OpenAI-compatible API (`https://api.groq.com/openai/v1`) running `openai/gpt-oss-20b` (strict `json_schema` mode with `json_object` fallback + strict local validation)
  - **Local (Ollama)**: Local [Ollama](https://ollama.com/) running `qwen3:1.7b` (with `"think": false`, `num_ctx: 4096`, and `temperature: 0`)
- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, `lucide-react`

---

## Prerequisites

Install the following before running BriefReady locally:

| Tool | Recommended Version | Purpose |
| :--- | :--- | :--- |
| **Python** | 3.11+ (tested on 3.14) | FastAPI backend, validation pipeline, PDF export, and tests |
| **Node.js & npm** | Node 18+ (tested on v24) | React + Vite frontend dev server and production build |
| **Ollama** | Latest | Local LLM runtime for `qwen3:1.7b` |
| **Model (`qwen3:1.7b`)** | ~1.4 GB download | Requirement classification and ambiguity analysis |

Verify your installations:

```powershell
python --version
node --version
npm --version
ollama --version
```

Pull the model and make sure Ollama is running:

```powershell
ollama pull qwen3:1.7b
ollama serve
```

> If the Ollama desktop app is already running in your system tray, you do not need to run `ollama serve` manually.

---

## Quick Start (Local Setup)

Run the **backend** and **frontend** in two separate terminals.

### 1. Backend Setup (Terminal 1)

#### Windows (PowerShell)
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn app.main:app --reload --port 8000
```

> **PowerShell tip**: If script activation is blocked, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or invoke the venv executable directly: `.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000`.

#### macOS / Linux
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m uvicorn app.main:app --reload --port 8000
```

- Health check: http://localhost:8000/health
- Interactive API docs (Swagger): http://localhost:8000/docs

### 2. Frontend Setup (Terminal 2)

#### Windows (PowerShell)
```powershell
cd frontend
npm install
Copy-Item .env.example .env
npm run dev
```

#### macOS / Linux
```bash
cd frontend
npm install
cp .env.example .env
npm run dev
```

Open http://localhost:5173 in your browser. The header badge should display **API online**.

---

## Environment Variables

### Backend (`backend/.env`)

```env
# Choose "groq" (hosted) or "ollama" (local dev)
LLM_PROVIDER=ollama

# Local Ollama settings
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen3:1.7b
OLLAMA_TIMEOUT=120
OLLAMA_NUM_CTX=4096

# Hosted Groq settings (OpenAI-compatible API — never commit real keys)
GROQ_API_KEY=your_groq_api_key_here
GROQ_BASE_URL=https://api.groq.com/openai/v1
GROQ_MODEL=openai/gpt-oss-20b
GROQ_TIMEOUT=60
GROQ_MAX_COMPLETION_TOKENS=4096
GROQ_REASONING_EFFORT=low

FRONTEND_ORIGINS=http://localhost:5173,http://localhost:5174
MAX_REQUEST_CHARS=12000
```

| Variable | Default | Description |
| :--- | :--- | :--- |
| `LLM_PROVIDER` | `ollama` | Active LLM provider (`groq` or `ollama`; no silent fallback) |
| `GROQ_API_KEY` | *(empty)* | Required when `LLM_PROVIDER=groq` (never expose in frontend or Git) |
| `GROQ_BASE_URL` | `https://api.groq.com/openai/v1` | Groq OpenAI-compatible API base URL |
| `GROQ_MODEL` | `openai/gpt-oss-20b` | Groq model identifier |
| `GROQ_TIMEOUT` | `60` | Per-attempt HTTP timeout (seconds) for Groq requests |
| `GROQ_MAX_COMPLETION_TOKENS` | `4096` | Max completion tokens (including reasoning tokens) for Groq |
| `GROQ_REASONING_EFFORT` | `low` | Reasoning effort for `gpt-oss` models (`low`, `medium`, `high`) |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Local or remote Ollama server URL |
| `OLLAMA_MODEL` | `qwen3:1.7b` | Ollama model tag used for classification |
| `OLLAMA_TIMEOUT` | `120` | Per-attempt HTTP timeout (seconds) for Ollama (`2 × 120s = 240s`, fitting inside Cloud Run's `300s` limit) |
| `OLLAMA_NUM_CTX` | `4096` | Ollama context window size to bound KV-cache memory in containers |
| `FRONTEND_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed CORS origins (`localhost` ↔ `127.0.0.1` loopback aliases are handled automatically) |
| `MAX_REQUEST_CHARS` | `12000` | Maximum accepted project request length |

### Frontend (`frontend/.env`)

```env
VITE_API_BASE_URL=http://localhost:8000
```

Never commit `.env` files or place secrets in frontend code.

---

## How to Use BriefReady

1. **Paste a client request**: Enter at least 12 characters (up to 12,000) in **Step 01**, or click **Use sample request**. Use `Ctrl+Enter` / `Cmd+Enter` or click **Analyse request**.
2. **Review Requirements** (*Requirement review* tab):
   - Filter between **All**, **Confirmed**, **Unclear**, and **Missing**.
   - Check the exact verbatim `evidence_quote` supporting each confirmed or unclear item.
   - Review **Vague wording** (with source quotes) and **Decisions still missing** (with priority and suggested questions).
3. **Edit the Draft Brief** (*Draft brief* tab):
   - Refine the title, objective, scope summary, confirmed scope, unresolved fields, and assumptions.
   - The badge changes from **AI-generated draft** to **Edited by you**, while the original request and evidence quotes remain unchanged.
   - Use **Reset to AI draft** anytime to revert your edits.
4. **Track Deliverables** (*Deliverables* tab):
   - Check off completed items (exported as `[x]` / `[ ]` in Markdown and PDF).
   - Click any `Source: REQ-###` link to jump directly to and highlight its backing requirement.
5. **Prepare Client Questions** (*Client questions* tab):
   - Edit prioritized questions, review their linked evidence/ambiguity context, and copy individual questions or the full list.
6. **Export & Share**:
   - Click **Copy complete brief** for clean Markdown (including `[x]`/`[ ]` checklist syntax), or
   - Click **Download PDF** to download a formatted `.pdf` file reflecting your latest edits and checklist completion states.

---

## API Reference

### `GET /health`
Returns service readiness:
```json
{ "status": "ok", "service": "briefready-api" }
```

### `POST /api/analyze`
Analyses a project request and returns an evidence-verified brief.

**Request body:**
```json
{
  "request_text": "Build a website where users can upload project documents and search their contents."
}
```

**Response (`200 OK`):** `AnalysisResponse` containing:
- `original_request`
- `requirements` (`id`, `category`, `statement`, `status`, `evidence_quote`, `explanation`, `client_question`)
- `ambiguity_flags` (`term`, `evidence_quote`, `why_unclear`, `clarification_needed`)
- `unresolved_decisions` (`decision`, `why_it_matters`, `suggested_question`, `priority`)
- `brief` (`project_title`, `objective`, `scope_summary`, `confirmed_scope`, `unresolved_fields`, `assumptions`)
- `deliverables_checklist` (`id`, `item`, `detail`, `status`, `source_requirement_id`)
- `client_questions` (`id`, `question`, `reason`, `priority`)
- `analysis_note`

**Error codes:** `422` (validation error, `detail` is a list), `502` (Ollama/analysis/validation failure), `503` (unsupported provider).

### `POST /api/export/pdf`
Generates and returns a formatted PDF (`application/pdf`) with `Content-Disposition: attachment; filename="briefready-<slug>-brief.pdf"`. Accepts the current edited `brief`, `deliverables_checklist`, `completed_checklist_ids`, `client_questions`, `requirements`, `ambiguity_flags`, `unresolved_decisions`, `original_request`, `analysis_note`, and `edited` flag.

---

## Testing & Evaluation

All backend unit and API contract tests use mocked Ollama responses and do **not** require a running Ollama server.

```powershell
cd backend
python -m pytest -v
python -m compileall app
```

Test suites:
- `tests/test_evidence.py` — Deterministic span extraction, offsets, lists, deduplication, ambiguity terms
- `tests/test_evidence_extractor.py` — Sentence extraction and position verification
- `tests/test_schemas.py` — Request length and exact-quote schema rules
- `tests/test_evidence_id_regression.py` — Required/enum `evidence_id` rules and retry behavior
- `tests/test_decision_relevance.py` — Prompt priming regression and irrelevant capability decision filtering
- `tests/test_hybrid_pipeline.py` — Hybrid ID-to-quote binding and strict failure handling
- `tests/test_phase2_pipeline.py` — End-to-end mocked pipeline scenarios (including prompt injection, timeouts, malformed JSON, traceability, priority ordering, `num_ctx`)
- `tests/test_api_contract.py` — `/health`, CORS loopback aliasing, `422`/`502`/`503`/`200` contracts
- `tests/test_groq_provider.py` — Mocked Groq provider tests (missing key, strict `json_schema`, `json_object` fallback, timeout, 429, auth secrecy, malformed JSON, retry-once, integrity check)
- `tests/test_pdf_export.py` — PDF generation, filename sanitization, XML/Unicode safety, `/api/export/pdf`

**Previous Ollama verified baseline:** `89 passed`, `python -m compileall app` passed, `10 / 10` live Ollama evals passed. Re-run `python -m pytest -v` and `python -m evals.run_live_eval` after switching `LLM_PROVIDER=groq`.

### Optional Live Ollama Evaluation

With Ollama running and `qwen3:1.7b` pulled, run the 10-domain evaluation suite:

```powershell
cd backend
python -m evals.run_live_eval
```

Add `--debug` to inspect extracted spans, the generated prompt, the constrained JSON schema, raw model output, and `evidence_id` diagnostics for the first case:

```powershell
python -m evals.run_live_eval --debug
```

### Frontend Production Build Check

```powershell
cd frontend
npm run build
```

---

## Run with Docker (Single Private-Ollama Container)

The backend ships with a production [Dockerfile](backend/Dockerfile) that bundles **FastAPI + Ollama + baked `qwen3:1.7b`** in one container. Ollama binds strictly to `127.0.0.1:11434` inside the container (port `11434` is never published).

```powershell
# Build image
cd backend
docker build -t briefready-api .
docker images briefready-api

# Run locally (host 8081 -> container 8080)
docker run --rm --name briefready-api -p 8081:8080 -e FRONTEND_ORIGINS=http://localhost:5173 briefready-api
```

Verify from a second PowerShell terminal (use `curl.exe` on Windows PowerShell 5.1, since `curl` aliases `Invoke-WebRequest`):

```powershell
curl.exe http://localhost:8081/health
docker stats --no-stream briefready-api

Invoke-RestMethod -Method Post -Uri "http://localhost:8081/api/analyze" `
  -ContentType "application/json" `
  -Body '{"request_text":"Build a modern portfolio website. Include an About page and a Projects gallery."}' |
  ConvertTo-Json -Depth 6
```

- **Measured container RAM after inference:** `~2.26 GiB` (with `OLLAMA_NUM_CTX=4096`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_KEEP_ALIVE=-1`).
- To point the local frontend at the Docker container, set `VITE_API_BASE_URL=http://localhost:8081` in `frontend/.env` and restart `npm run dev`.

---

## Deployment Overview (Cloud Run + Vercel)

- **Backend (Google Cloud Run)**
  - Recommended sizing: `--cpu 2 --memory 4Gi --concurrency 1 --timeout 300 --min-instances 0 --max-instances 1`.
  - Timeout budget: backend `2 × 120s = 240s` max, frontend `260s`, Cloud Run `300s`.
  - Required env vars: `LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL=http://127.0.0.1:11434`, `OLLAMA_MODEL=qwen3:1.7b`, `OLLAMA_TIMEOUT=120`, `OLLAMA_NUM_CTX=4096`, `MAX_REQUEST_CHARS=12000`, `FRONTEND_ORIGINS=https://<your-vercel-app>.vercel.app`.
  - **Note on free-tier storage**: Baking `qwen3:1.7b` into the container increases the Docker image above Artifact Registry's `0.5 GB` Always Free storage allowance; set a low GCP budget alert before deploying publicly.
- **Frontend (Vercel Hobby)**
  - Root Directory: `frontend` · Build Command: `npm run build` · Output Directory: `dist`.
  - Set `VITE_API_BASE_URL=https://<your-cloud-run-url>` **before** building.

---

## Project Structure

```text
briefready_round2/
├── backend/
│   ├── app/
│   │   ├── main.py                # FastAPI app, CORS, /health, /api/analyze, /api/export/pdf
│   │   ├── config.py              # Pydantic settings, num_ctx, timeout & CORS origin aliasing
│   │   ├── evidence.py            # Deterministic clause & ambiguity span extractor (E#, A#)
│   │   ├── evidence_extractor.py  # Legacy sentence-level extractor (covered by unit tests)
│   │   ├── schemas.py             # Public API, LLM intermediate & PDF export schemas
│   │   ├── prompts.py             # Compact, injection-hardened prompts
│   │   ├── providers.py           # Provider-independent interface (Groq + Ollama)
│   │   ├── analyzer.py            # Hybrid analysis pipeline, relevance guard & builders
│   │   └── pdf_export.py          # ReportLab PDF generator
│   ├── evals/
│   │   ├── eval_dataset.json      # 10-domain representative evaluation requests
│   │   └── run_live_eval.py       # Optional live Ollama evaluation script (--debug supported)
│   ├── tests/                     # Pytest unit, regression, relevance, API contract & PDF tests
│   ├── Dockerfile                 # Single-container FastAPI + private Ollama + qwen3:1.7b
│   ├── entrypoint.sh              # Loopback Ollama startup, readiness check, warm-up & Uvicorn
│   ├── .dockerignore
│   ├── .env.example
│   ├── pytest.ini
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.tsx                # Main React workspace & 4 review/edit tabs
│   │   ├── api.ts                 # API client (health check, analyze, PDF download)
│   │   ├── formatters.ts          # Markdown export & question context helpers
│   │   ├── types.ts               # TypeScript contracts mirroring backend schemas
│   │   ├── index.css              # Responsive stylesheet
│   │   └── main.tsx               # App entry point
│   ├── .env.example
│   ├── index.html
│   ├── package.json
│   └── vite.config.ts
├── .gitignore
└── README.md
```

---

## Troubleshooting

- **`uvicorn` is not recognized (Windows)**: Your Python `Scripts` folder is not on `PATH`. Run `python -m uvicorn app.main:app --reload --port 8000` instead (or activate `.venv`).
- **`OPTIONS /api/analyze 400 Bad Request` or `Cannot reach the BriefReady API` (when `/health` works)**: In browsers, a blocked CORS preflight surfaces as `Failed to fetch`. Make sure you open **`http://localhost:5173/`** (not one of the extra `Network:` IPs printed by `vite --host 0.0.0.0`), ensure there are no duplicate `FRONTEND_ORIGINS` lines in `backend/.env`, and **restart `uvicorn`** after editing `.env` (`--reload` does not reload `.env`).
- **Multiple `Network:` URLs in Vite output**: `npm run dev` runs `vite --host 0.0.0.0`, which prints an address for each adapter (Wi-Fi, VirtualBox, WSL/Docker). Use the `Local:` URL (`http://localhost:5173/`), or remove `--host 0.0.0.0` from `frontend/package.json` if you only want local access.
- **PowerShell `curl` shows a script execution warning**: Windows PowerShell 5.1 aliases `curl` to `Invoke-WebRequest`. Use `curl.exe` instead.
- **`Cannot connect to Ollama`**: Confirm Ollama is running (`ollama list` or check the tray icon) and `OLLAMA_BASE_URL` matches `http://localhost:11434`.
- **Analysis takes too long / times out**: The first call after starting Ollama loads `qwen3:1.7b` into memory. Increase `OLLAMA_TIMEOUT` in `backend/.env` if running on a slower CPU.
- **PDF export fails with `ModuleNotFoundError: reportlab`**: Run `pip install -r requirements.txt` inside your active backend virtual environment.

---

## Safety & Product Rules

- **Confirmed** and **Unclear** requirements and **Ambiguity flags** must map to registered Python-extracted evidence IDs with exact verbatim source quotations (`source[start:end] == text`).
- **Missing** requirements must have `evidence_quote: null` and are never included in `confirmed_scope` or the deliverables checklist.
- Client requests are treated strictly as untrusted data with anti-injection delimiters; Python validation remains authoritative over model output.
- Output is an **AI-generated draft** — always review with the user and obtain client agreement before committing scope, cost, or timeline.

---

## Known Limitations

- In-memory frontend state only (no database, authentication, or saved history yet).
- Checklist completion toggles are session-local and reflected in Markdown/PDF exports without changing backend requirement status.
- PDF export uses standard Helvetica (WinAnsi/Latin-1); non-Latin scripts are replaced with safe placeholder characters.

---

© 2026 BriefReady · Team cosmic
