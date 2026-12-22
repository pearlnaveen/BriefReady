# BriefReady

**BriefReady** is an evidence-backed project brief review application that transforms informal, unstructured client project requests into clear, structured, and verifiable project briefs.

Instead of trusting an LLM to invent or paraphrase source quotes, BriefReady uses a **hybrid architecture**: **Python deterministically extracts, verifies, and constructs**, while a pluggable LLM provider (**Groq `openai/gpt-oss-20b`** in production, or local **Ollama `qwen3:1.7b`** for development) interprets and classifies only registered evidence IDs.

---

## Problem Statement & Solution

**Problem:** Informal client project requests routinely contain subjective wording (*modern*, *fast*, *scalable*), implicit assumptions, and omitted decisions. Building directly from raw asks causes scope creep, rework, and disputes.

**Solution:** BriefReady separates **what the client literally said** from **what needs clarification** and **what is missing**, linking every confirmed or unclear requirement and ambiguity flag to an exact verbatim source quote (`source[start:end] == text`). Teams can then assess readiness, record client clarification answers separately without corrupting AI evidence, compare manual brief edits against an immutable original snapshot, and export clean Markdown or multi-page PDF reports.

---

## Key Features (Round 2)

1. **Evidence-Grounded AI Project Brief Generation** — Structured brief generated strictly from verified classifications.
2. **Deterministic Evidence Extraction** — Clause-level spans (`E1`, `E2`, …) and vague-term candidates (`A1`, `A2`, …) with verified character offsets.
3. **Confirmed, Unclear & Missing Requirement Identification** — Filterable by status across 9 standard categories (`Functional`, `Non-Functional`, `Design`, `Integration`, `Timeline`, `Scope`, `Delivery`, `Security`, `Performance`).
4. **Exact Evidence Quote Verification** — Strict Pydantic + independent verification gate rejects fabricated IDs and non-verbatim quotes.
5. **Ambiguity Detection** — Flags subjective terms with exact source quotes and clarification questions.
6. **Unresolved Decision Identification** — Highlights material omitted decisions, with a focused domain-agnostic second-pass review when pass 1 returns no gaps.
7. **Prioritized Client Clarification Questions** — Deduplicated, prioritized (`HIGH` / `MEDIUM` / `LOW`) questions linked to evidence/ambiguity context.
8. **Editable Draft Project Brief** — Edit title, objective, scope summary, confirmed scope, unresolved fields, and assumptions while keeping original AI evidence immutable.
9. **Project Readiness Indicator** — Deterministically classifies the brief as `READY`, `NEEDS_CLARIFICATION`, or `INCOMPLETE` with prioritized blockers and traceability links.
10. **Interactive Clarification Resolution** — Save, edit, mark resolved, reopen, or clear client answers independently of original AI requirements and evidence quotes.
11. **Client Clarification Persistence** — Persists client responses per request hash in browser `localStorage` (bounded to the 20 most recent analyses, sanitized on read).
12. **Markdown Export** — Copy or download `.md` briefs with `[x]`/`[ ]` checklist syntax and clearly separated client clarification responses.
13. **PDF Export with Clarification Responses** — Multi-page ReportLab `.pdf` report including pagination (`Page X of Y`), long-answer chunking, optional clarification responses section (omitted when empty), and safe XML/Unicode handling.
14. **Before & After Brief Comparison** — Side-by-side and unified diff views comparing the deeply frozen original AI snapshot against current manual edits.
15. **Immutable Original Brief Snapshot** — Deeply frozen copy (`Object.freeze`) captured on analysis so edits never mutate original AI output.
16. **Reset-to-Original Functionality** — One-click (confirmed) reset back to the original AI draft while preserving clarification responses and checklist state.
17. **API Health Monitoring & Cold-Start Recovery** — Bounded backoff health probe (`checking` → `waking` → `online`/`offline`) with a 90s cold-start timeout tailored for Render Free.
18. **Clear, Separated Status Model** — Distinguishes requirement specification clarity (`Confirmed` / `Unclear` / `Missing`), checklist specification vs. delivery progress (`Confirmed scope` / `Needs confirmation` vs. `Not started` / `Completed`, keeping wire enums `ready` / `to_confirm` backward-compatible), and project readiness (`READY` / `NEEDS_CLARIFICATION` / `INCOMPLETE`).
19. **Two-Tier Acceptance Criteria** — Separates **evidence-supported** criteria (`basis="explicit"`, `requires_confirmation=False`, traced to a confirmed `REQ-###` and exact quote) from **suggested** criteria (`basis="suggested"`, `requires_confirmation=True`, `evidence_quote=None`). Suggested criteria **require client confirmation** and never affect `confirmed_scope` or project readiness.

---

## System Architecture

### Production Deployment

- **Frontend:** React 18 + TypeScript + Vite + Tailwind CSS on **Cloudflare Pages**
  - Production URL: https://briefready-410.pages.dev
- **Backend:** FastAPI + Python on **Render Free**
  - Production URL: https://briefready-api-ht7c.onrender.com
- **AI Provider (Production):** **Groq API** (`openai/gpt-oss-20b`, OpenAI-compatible Chat Completions API)
- **AI Provider (Local Dev):** **Ollama** (`qwen3:1.7b`)
- **No Silent Fallback:** `LLM_PROVIDER` selects exactly one provider. If `groq` fails or lacks `GROQ_API_KEY`, the API returns an explicit error (`502`/`503`) rather than silently falling back to Ollama.

```mermaid
flowchart LR
    U["Browser (React + Vite)"] --> CP["Cloudflare Pages"]
    U -->|HTTPS REST + CORS| RF["Render Free (FastAPI)"]
    RF --> RL["In-Memory Rate Limiter & Input Validation"]
    RL --> EV["Python Evidence Extractor (E#, A#)"]
    EV --> DL["Shared Total Analysis Deadline (240s)"]
    DL --> LLM["Explicit Provider: Groq (Prod) or Ollama (Local)"]
    LLM --> VER["Pydantic & Exact Quote Verification Gate"]
    VER --> BLD["Brief, Checklist & Questions Builder"]
    BLD --> U
    RF --> PDF["ReportLab PDF Exporter (Bounded & Error-Guarded)"]
    PDF --> U
```

### Frontend Architecture
- `App.tsx` — Top-level workspace, 6 review/edit tabs (`Requirement review`, `Clarifications`, `Draft brief`, `Compare changes`, `Deliverables`, `Client questions`), tracked timer lifecycle, export actions, and theme toggle.
- `api.ts` — Provider-neutral API client (`checkHealth`, `analyseRequest` with 260s abort timeout, `downloadBriefPdf` with 30s timeout, and `parseApiErrorDetail`).
- `healthMonitor.ts` — Non-overlapping health check coordinator with bounded backoff (`2s`, `5s`, `10s`) and automatic promotion to `online` after a successful `/api/analyze` call.
- `readiness.ts` & `components/ReadinessPanel.tsx` — Deterministic readiness engine and UI.
- `clarifications.ts` & `components/ClarificationWorkspace.tsx` — FNV-1a hashed decision IDs, client answer CRUD, validation, and `localStorage` persistence.
- `briefDiff.ts` & `components/BriefComparisonWorkspace.tsx` — Frozen snapshot management and LCS-based diff engine (with O(n+m) fallback for very large edits).
- `formatters.ts` — Markdown formatters separating AI-generated evidence from client-provided clarifications.

### Backend Architecture
- `app/main.py` — FastAPI app, CORS allow-list (`GET`, `POST`, `OPTIONS`), `/health`, rate-limited `/api/analyze`, and error-bounded `/api/export/pdf`.
- `app/config.py` — Centralized `pydantic-settings` configuration (`max_request_chars`, `analysis_timeout_seconds`, rate limit knobs, provider settings, CORS origins with `localhost` ↔ `127.0.0.1` aliasing).
- `app/rate_limit.py` — Thread-safe, bounded sliding-window rate limiter keyed on direct peer address (`request.client.host`).
- `app/evidence.py` — Deterministic clause-level evidence span (`E#`) and ambiguity term (`A#`) extractor with offset verification.
- `app/prompts.py` — Injection-hardened classification and second-pass decision review prompts.
- `app/providers.py` — Provider-independent `LLMProvider` interface (`GroqProvider`, `OllamaProvider`), shared `ContextVar` monotonic deadline (`analysis_deadline`), `effective_call_timeout`, strict `json_schema` mode with `json_object` fallback (local validation unchanged), and sanitized error/log handling.
- `app/analyzer.py` — Hybrid pipeline, retry-once feedback loop, irrelevant generic-decision filtering, pass-2 decision review merge (preserving verified pass-1 output on failure/timeout), and independent integrity verification.
- `app/schemas.py` — Request, response, intermediate LLM, and bounded PDF export Pydantic v2 schemas referencing `settings.max_request_chars`.
- `app/pdf_export.py` — Two-pass ReportLab PDF generator (`Page X of Y`), long-text chunking, orphan-heading prevention, WinAnsi/XML escaping, and optional client clarification responses section.

### Persistence Design
- **Backend:** Stateless (no database; client requests are processed in memory and not stored).
- **Frontend:** Browser `localStorage` stores:
  - `briefready-theme` (`light` / `dark`)
  - `briefready-clarifications-v1` (keyed by FNV-1a hash of normalized request text, bounded to the 20 most recent analyses, sanitized on read so blank answers can never stay `resolved`).
- Checklist completion toggles and manual brief edits are session-local in React state.

---

## Timeout & Reliability Budget

| Layer | Timeout | Behavior |
| :--- | :--- | :--- |
| Frontend `analyseRequest` | `260s` | Provider-neutral message: `"The analysis request timed out. Please retry in a moment."` |
| Backend total deadline (`ANALYSIS_TIMEOUT_SECONDS`) | `240s` | Single monotonic deadline shared across pass-1 attempt 1, retry attempt 2, schema fallback calls, and pass-2 decision review. Never resets on retries; refuses to start calls when `< 0.05s` remains. |
| Groq per-call timeout (`GROQ_TIMEOUT`) | `60s` | Clamped to `min(GROQ_TIMEOUT, remaining_budget)`. |
| Ollama per-call timeout (`OLLAMA_TIMEOUT`) | `120s` | Clamped to `min(OLLAMA_TIMEOUT, remaining_budget)`. |
| Frontend `checkHealth` | `90s` per probe | Retries with `2s / 5s / 10s` backoff, displaying `Waking up…` during Render Free cold starts. |
| Frontend `downloadBriefPdf` | `30s` | Returns clear timeout error if aborted. |

If pass-2 decision review fails or exhausts the remaining budget, the verified pass-1 `AnalysisResponse` is preserved and returned cleanly.

---

## API Reference

### `GET /health`
Returns service readiness (never rate-limited):
```json
{ "status": "ok", "service": "briefready-api" }
```

### `POST /api/analyze`
Analyses a client project request and returns an evidence-verified `AnalysisResponse`.

**Request body:**
```json
{ "request_text": "Build a website where users can upload project documents and search their contents." }
```
- `request_text`: `min_length=12`, `max_length=MAX_REQUEST_CHARS` (default `12000`).

**Response (`200 OK`):** `original_request`, `requirements`, `ambiguity_flags`, `unresolved_decisions`, `brief`, `deliverables_checklist`, `client_questions`, `analysis_note`.

**Error codes:**
- `422` — Input validation failed (`detail` is a list of error objects).
- `429` — Rate limit exceeded (`Retry-After` header included).
- `502` — Provider failure, deadline exceeded, or evidence validation failed.
- `503` — Unsupported provider or missing credentials (e.g., `GROQ_API_KEY`).

### `POST /api/export/pdf`
Generates and returns a formatted PDF (`application/pdf`) with `Content-Disposition: attachment; filename="briefready-<slug>-brief.pdf"`.

Bounded request limits (`422` if exceeded):
- `original_request`: max `MAX_REQUEST_CHARS` (`12000`)
- `requirements`, `ambiguity_flags`, `deliverables_checklist`, `completed_checklist_ids`, `client_questions`: max `100` items
- `unresolved_decisions`, `clarification_responses`: max `50` items
- `acceptance_criteria`: max `20` items (`criterion` ≤ `1000` chars; `explicit` requires `requires_confirmation=False`, a confirmed `source_requirement_id`, and exact verbatim `evidence_quote`; `suggested` requires `requires_confirmation=True` and `evidence_quote=null` — proposals only, requiring client confirmation)
- `clarification_responses[*].decision_id`: max `128` chars
- `clarification_responses[*].question`: max `2000` chars
- `clarification_responses[*].answer`: max `12000` chars
- `clarification_responses[*].updated_at`: max `64` chars
- `analysis_note`: max `1000` chars
- `brief.project_title`: max `300` chars; `objective` / `scope_summary`: max `12000` chars; list sections: max `100` items (`2000` chars each)

Unexpected ReportLab failures return HTTP `500` with a generic message (`"Failed to generate PDF brief. Please try again."`), logging only the exception class name.

---

## Security & Privacy Design

- **No Secrets in Frontend or Git:** Only `.env.example` templates are tracked; `.env` files are gitignored. Production secrets live exclusively in Render environment variables.
- **CORS Allow-List:** Explicit origin list (`FRONTEND_ORIGINS`), `allow_credentials=False`, restricted methods (`GET`, `POST`, `OPTIONS`) and headers (`Content-Type`), exposing `Content-Disposition` and `Retry-After`.
- **Evidence Integrity:** Confirmed/unclear requirements and ambiguity flags must reference Python-generated IDs (`E#`, `A#`) verified verbatim against `original_request`. Client clarification answers and manual brief edits never alter AI-verified evidence.
- **Anti-Prompt-Injection:** Client text is wrapped as untrusted data; Python validation remains authoritative over model output.
- **Production Logging (INFO):** API keys are never logged (and redacted if echoed in provider error bodies). Raw client requests, raw LLM outputs, invalid JSON snippets, and Pydantic `input_value` echoes are **not** logged at `INFO`/`WARNING`.
- **DEBUG Logging Warning:** Setting log level to `DEBUG` enables verbose output of prompts, evidence spans, and raw LLM responses. **Never enable `DEBUG` logging in production.**
- **Public API Rate Limiting:** Lightweight sliding-window limiter (`15 req / 60s` per peer IP by default) protects Groq free-tier quota without paid infrastructure. See **Known Limitations** below for single-process/proxy caveats.

---

## Deployment Configuration

### 1. Frontend — Cloudflare Pages (Production)
- **Root directory:** `frontend`
- **Build command:** `npm run build`
- **Build output directory:** `dist`
- **Environment variable:** `VITE_API_BASE_URL=https://briefready-api-ht7c.onrender.com`
- **Production URL:** https://briefready-410.pages.dev

### 2. Backend — Render Free (Production)
- **Runtime:** Python (do **not** deploy using `backend/Dockerfile` on Render — see below)
- **Root directory:** `backend`
- **Build command:** `pip install -r requirements.txt`
- **Start command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Health check path:** `/health`
- **Required environment variables:**
  - `LLM_PROVIDER=groq`
  - `GROQ_API_KEY=<set in Render dashboard — never commit>`
  - `GROQ_MODEL=openai/gpt-oss-20b`
  - `GROQ_BASE_URL=https://api.groq.com/openai/v1`
  - `GROQ_TIMEOUT=60`
  - `GROQ_MAX_COMPLETION_TOKENS=4096`
  - `GROQ_REASONING_EFFORT=low`
  - `GROQ_SEED=42`
  - `FRONTEND_ORIGINS=https://briefready-410.pages.dev`
  - `MAX_REQUEST_CHARS=12000`
  - `ANALYSIS_TIMEOUT_SECONDS=240`
  - `RATE_LIMIT_ENABLED=true`
  - `RATE_LIMIT_MAX_REQUESTS=15`
  - `RATE_LIMIT_WINDOW_SECONDS=60`
- **Cold starts:** Render Free services spin down after inactivity. The frontend health monitor uses a 90s timeout with bounded retries and shows `Waking up…` until `/health` responds.
- **Proxy headers & rate limiting:** With the default start command above, Uvicorn does not rewrite `request.client.host` behind Render's reverse proxy, so traffic shares the proxy peer IP bucket (`15 req / 60s` per worker). Do **not** parse arbitrary `X-Forwarded-For` headers in app code or pass `--forwarded-allow-ips="*"` to an exposed server. For true per-client limiting behind a known proxy, pass `--proxy-headers --forwarded-allow-ips="<trusted-proxy-IP-or-CIDR>"`; for distributed production protection, use Cloudflare Rate Limiting/WAF or a shared store (e.g., Redis).

### 3. Legacy / Alternate Docker Configuration (`backend/Dockerfile` & `backend/entrypoint.sh`)
`backend/Dockerfile` and `backend/entrypoint.sh` bundle **FastAPI + local Ollama + baked `qwen3:1.7b`** inside a single container designed for **alternate self-hosted or Google Cloud Run** deployments (private loopback `127.0.0.1:11434`, warm-up, `~2.26 GiB` RAM measured).

> **Important:** Do **not** use `backend/Dockerfile` as the Render Free production deployment. Render Free runs FastAPI directly with hosted Groq inference (`LLM_PROVIDER=groq`). Keep `Dockerfile` and `entrypoint.sh` only for local container testing or optional self-hosted Ollama deployments.

---

## Local Setup

### Prerequisites
- Python 3.11+ (tested on 3.14)
- Node.js 18+ (tested on v24)
- [Ollama](https://ollama.com/) with `qwen3:1.7b` pulled (`ollama pull qwen3:1.7b`) for local AI analysis

### Backend (Terminal 1)
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn app.main:app --reload --port 8000
```

### Frontend (Terminal 2)
```powershell
cd frontend
npm install
Copy-Item .env.example .env
npm run dev
```

Open http://localhost:5173 (health badge should show **API online**).

---

## Environment Variable Reference

| Variable | Side | Default | Purpose |
| :--- | :--- | :--- | :--- |
| `LLM_PROVIDER` | Backend | `ollama` | `groq` (production) or `ollama` (local dev); no silent fallback |
| `GROQ_API_KEY` | Backend | *(empty)* | Required when `LLM_PROVIDER=groq` (secret) |
| `GROQ_BASE_URL` | Backend | `https://api.groq.com/openai/v1` | Groq OpenAI-compatible base URL |
| `GROQ_MODEL` | Backend | `openai/gpt-oss-20b` | Groq model identifier |
| `GROQ_TIMEOUT` | Backend | `60` | Per-call Groq timeout in seconds |
| `GROQ_MAX_COMPLETION_TOKENS` | Backend | `4096` | Max completion tokens (including reasoning tokens) |
| `GROQ_REASONING_EFFORT` | Backend | `low` | Reasoning effort for `gpt-oss` models (`low`/`medium`/`high`) |
| `GROQ_SEED` | Backend | `42` | Optional best-effort reproducibility seed |
| `OLLAMA_BASE_URL` | Backend | `http://localhost:11434` | Local Ollama endpoint |
| `OLLAMA_MODEL` | Backend | `qwen3:1.7b` | Local Ollama model tag |
| `OLLAMA_TIMEOUT` | Backend | `120` | Per-call Ollama timeout in seconds |
| `OLLAMA_NUM_CTX` | Backend | `4096` | Ollama context window |
| `FRONTEND_ORIGINS` | Backend | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated CORS allow-list |
| `MAX_REQUEST_CHARS` | Backend | `12000` | Centralized max length for `AnalyzeRequest` and `ExportPdfRequest.original_request` |
| `ANALYSIS_TIMEOUT_SECONDS` | Backend | `240` | Shared total analysis deadline (must stay below frontend `260s` timeout) |
| `RATE_LIMIT_ENABLED` | Backend | `true` | Enable/disable in-memory `/api/analyze` rate limiter |
| `RATE_LIMIT_MAX_REQUESTS` | Backend | `15` | Max `/api/analyze` requests per IP per window |
| `RATE_LIMIT_WINDOW_SECONDS` | Backend | `60` | Sliding window duration in seconds |
| `VITE_API_BASE_URL` | Frontend | `http://localhost:8000` | Backend base URL baked at Vite build time |

---

## Testing Instructions

All automated backend and frontend tests are mocked/hermetic and make **zero** live calls to Groq or Ollama.

```powershell
# Backend tests & compilation
cd backend
python -m pytest -v
python -m compileall app

# Frontend tests & production build
cd frontend
npm test
npm run build

# Whitespace / patch hygiene
git diff --check
```

Optional live evaluation against local Ollama or Groq:
```powershell
cd backend
python -m evals.run_live_eval
```

### Verified Round 2 Release Candidate Baseline
- **Backend (`pytest -q`):** `192 passed, 1 skipped, 0 failed` (`pypdf` optional skip)
- **Backend (`compileall app`):** passed
- **Frontend (`npm test`):** `49 passed, 0 failed` (9 suites)
- **Frontend (`npm run build`):** passed (`tsc -b && vite build`)
- **Patch hygiene (`git diff --check`):** passed

---

## Project Structure

```text
briefready_round2/
├── backend/
│   ├── app/
│   │   ├── main.py                      # FastAPI app, CORS, /health, /api/analyze, /api/export/pdf
│   │   ├── config.py                    # Centralized pydantic-settings config
│   │   ├── rate_limit.py                # Bounded in-memory sliding-window rate limiter
│   │   ├── evidence.py                  # Deterministic clause & ambiguity span extractor (E#, A#)
│   │   ├── evidence_extractor.py        # Legacy sentence-level extractor (unit tested)
│   │   ├── schemas.py                   # API, LLM intermediate & bounded PDF export schemas
│   │   ├── prompts.py                   # Injection-hardened classification & review prompts
│   │   ├── providers.py                 # Groq & Ollama providers + shared monotonic deadline
│   │   ├── analyzer.py                  # Hybrid pipeline, relevance filter & builders
│   │   └── pdf_export.py                # ReportLab multi-page PDF generator
│   ├── evals/
│   │   ├── eval_dataset.json            # 10-domain evaluation dataset
│   │   └── run_live_eval.py             # Optional live provider evaluation script
│   ├── tests/
│   │   ├── conftest.py                  # Env isolation, rate-limit reset & HTTP guard
│   │   ├── test_analysis_deadline.py          # Shared deadline & pass-2 timeout tests
│   │   ├── test_phase9_hardening.py           # Validation bounds, PDF 500 guard, 429 & log privacy tests
│   │   ├── test_phase10_scope_preservation.py # Clause splitting, neutral summary & contract tests
│   │   ├── test_phase10_structural_ambiguity.py # Multi-domain structural ambiguity & priority tests
│   │   ├── test_phase10_brief_differentiation.py # Objective rules & conservative overlap fallback tests
│   │   ├── test_phase10_acceptance_criteria.py # Two-tier explicit vs. suggested criteria tests
│   │   └── ...                                # Evidence, schema, relevance, Groq, API & PDF tests
│   ├── Dockerfile                       # Alternate Cloud Run + bundled Ollama image (not for Render)
│   ├── entrypoint.sh                    # Loopback Ollama startup script (not for Render)
│   ├── .env.example
│   ├── pytest.ini
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.tsx                      # Main workspace & 6 tabs
│   │   ├── api.ts                       # Provider-neutral API client
│   │   ├── healthMonitor.ts             # Cold-start aware health probe coordinator
│   │   ├── readiness.ts                 # Deterministic project readiness evaluator
│   │   ├── clarifications.ts            # Clarification records & localStorage persistence
│   │   ├── briefDiff.ts                 # Immutable snapshot & LCS diff engine
│   │   ├── formatters.ts                # Markdown & clarification export formatters
│   │   ├── types.ts                     # TypeScript contracts mirroring backend schemas
│   │   ├── components/
│   │   │   ├── BriefComparisonWorkspace.tsx
│   │   │   ├── BriefReadyLogo.tsx
│   │   │   ├── ClarificationWorkspace.tsx
│   │   │   └── ReadinessPanel.tsx
│   │   └── *.test.mjs                   # Node.js test suite (npm test)
│   ├── .env.example
│   ├── index.html
│   ├── package.json
│   └── vite.config.ts
├── .gitignore
└── README.md
```

---

## Demo Instructions

1. Open https://briefready-410.pages.dev and wait for the header badge to transition from **Waking up…** to **API online**.
2. Click one of the built-in samples (e.g., **E-commerce** or **Portfolio**) and press **Analyse request**.
3. Inspect **Requirement review** (click any quote to highlight it inside the preserved original request), **Vague wording**, and **Decisions still missing**.
4. Check the **Project Readiness** panel (`Needs Clarification` or `Incomplete`) and jump to blockers via traceability links.
5. Open **Clarifications**, record a client answer, mark it **Resolved**, refresh the page to confirm persistence, and reopen it to verify pending status returns.
6. Edit fields in **Draft brief**, then open **Compare changes** (Side-by-side & Unified diff). Test **Reset to original** and verify clarification responses and checklist states stay preserved.
7. Export both **Download .md** and **Download PDF** (confirming client clarification responses are separated from original AI evidence and no empty clarification section appears when none exist).

---

## Known Limitations

- **In-memory rate limiting:** `backend/app/rate_limit.py` stores state per Python worker process and resets on Render restart, redeploy, or sleep. It is not distributed across multiple instances/workers. Behind Render's reverse proxy, `request.client.host` reflects the shared proxy IP unless Uvicorn is started with `--proxy-headers --forwarded-allow-ips="<trusted-proxy-IP-or-CIDR>"`. For distributed per-client production protection, add an edge rate-limit rule (e.g., Cloudflare WAF/Rate Limiting) or a shared store (e.g., Redis).
- **Client-side persistence only:** No backend database, user authentication, or shared multi-user history exists. Clarification answers live in browser `localStorage`; manual brief edits and checklist toggles are session-local.
- **PDF typography:** Standard Helvetica (WinAnsi/Latin-1) is used; unsupported non-Latin characters are replaced with safe placeholder characters.
- **LLM non-determinism:** Even with `temperature=0` and `seed=42`, hosted Groq inference provides best-effort reproducibility rather than strict bit-for-bit determinism.
- **Optional PDF layout test skip:** `test_pdf_portfolio_and_multipage_layout_validity` skips when optional dependency `pypdf` is not installed (other PDF tests decode ReportLab streams using stdlib).
- **Render Free cold starts:** First request after idle spin-down can take 30–60+ seconds.

---

© 2026 BriefReady · Team cosmic
