from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from .analyzer import analyze_request, AnalyzerNotConfigured, AnalyzerFailure
from .config import settings
from .schemas import AnalyzeRequest, AnalysisResponse

app = FastAPI(title="BriefReady API", version="0.1.0", description="Evidence-backed project request analysis")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.get("/health")
def health():
    return {"status": "ok", "service": "briefready-api"}


@app.post("/api/analyze", response_model=AnalysisResponse)
def analyze(payload: AnalyzeRequest):
    try:
        return analyze_request(payload.request_text)
    except AnalyzerNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except AnalyzerFailure as exc:
        raise HTTPException(status_code=502, detail=str(exc))
