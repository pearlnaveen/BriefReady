from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from .analyzer import analyze_request, AnalyzerNotConfigured, AnalyzerFailure
from .config import settings
from .pdf_export import build_pdf_filename, generate_brief_pdf
from .schemas import AnalyzeRequest, AnalysisResponse, ExportPdfRequest

app = FastAPI(title="BriefReady API", version="0.1.0", description="Evidence-backed project request analysis")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
    expose_headers=["Content-Disposition"],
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


@app.post("/api/export/pdf")
def export_pdf(payload: ExportPdfRequest):
    pdf_bytes = generate_brief_pdf(payload)
    filename = build_pdf_filename(payload.brief.project_title)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
