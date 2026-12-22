import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from .analyzer import analyze_request, AnalyzerNotConfigured, AnalyzerFailure
from .config import settings
from .pdf_export import build_pdf_filename, generate_brief_pdf
from .rate_limit import analyze_rate_limiter
from .schemas import AnalyzeRequest, AnalysisResponse, ExportPdfRequest

logger = logging.getLogger("briefready.api")

app = FastAPI(title="BriefReady API", version="0.1.0", description="Evidence-backed project request analysis")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
    expose_headers=["Content-Disposition", "Retry-After"],
)


def _client_key(request: Request) -> str:
    """Use direct peer address without trusting spoofable client-supplied headers."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@app.get("/health")
def health():
    return {"status": "ok", "service": "briefready-api"}


@app.post("/api/analyze", response_model=AnalysisResponse)
def analyze(payload: AnalyzeRequest, request: Request):
    if settings.rate_limit_enabled:
        allowed, retry_after = analyze_rate_limiter.check(
            _client_key(request),
            settings.rate_limit_max_requests,
            settings.rate_limit_window_seconds,
        )
        if not allowed:
            logger.warning("Rate limit exceeded on /api/analyze.")
            raise HTTPException(
                status_code=429,
                detail="Too many analysis requests. Please wait a moment and try again.",
                headers={"Retry-After": str(retry_after)},
            )

    try:
        return analyze_request(payload.request_text)
    except AnalyzerNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except AnalyzerFailure as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/export/pdf")
def export_pdf(payload: ExportPdfRequest):
    try:
        pdf_bytes = generate_brief_pdf(payload)
    except Exception as exc:
        # Log only exception class so raw client text and stack details never leak.
        logger.error("PDF generation failed (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Failed to generate PDF brief. Please try again.",
        ) from exc

    filename = build_pdf_filename(payload.brief.project_title)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
