# BriefReady — Round 2 MVP

A working brief-review application: paste a project request, analyse it, inspect evidence-linked Confirmed / Unclear / Missing requirements, edit the brief and checklist, and copy client questions.

## Stack
- React + TypeScript + Vite + Tailwind CSS
- FastAPI + Pydantic
- Gemini API via Google's `google-genai` SDK

## Run locally

### Backend
```bash
cd backend
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
# Copy .env.example to .env and set GEMINI_API_KEY
uvicorn app.main:app --reload --port 8000
```
Health: http://localhost:8000/health · API docs: http://localhost:8000/docs

### Frontend (new terminal)
```bash
cd frontend
npm install
# Copy .env.example to .env
npm run dev
```
Open http://localhost:5173.

## Environment
Backend `.env`:
```env
GEMINI_API_KEY=your_key
GEMINI_MODEL=gemini-3.8-flash
FRONTEND_ORIGINS=http://localhost:5173
MAX_REQUEST_CHARS=12000
```
Frontend `.env`:
```env
VITE_API_BASE_URL=http://localhost:8000
```
Never put the Gemini key in frontend code or commit `.env`.

## API
`POST /api/analyze` with `{ "request_text": "..." }`.
The API returns original text, requirements with evidence, ambiguity flags, unresolved decisions, a draft brief, deliverables checklist and prioritised questions.

## Deployment
Backend: deploy `backend` as a Python service; build `pip install -r requirements.txt`; start `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Configure `GEMINI_API_KEY`, `GEMINI_MODEL`, and `FRONTEND_ORIGINS`.
Frontend: deploy `frontend` to Vercel/Netlify; build `npm run build`, output `dist`; configure `VITE_API_BASE_URL` to the backend URL.

## Safety / product rules
- Confirmed and Unclear items require exact source quotations.
- Missing items must not have evidence quotations.
- The model is instructed not to invent dates, page counts, budget, providers, scope or responsibilities.
- The brief's confirmed scope contains only Confirmed requirements; unresolved fields remain To be confirmed.
- This is an AI-generated draft. Users must review it and obtain client agreement.
