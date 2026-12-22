import type { AnalysisResponse, ExportPdfRequest } from "./types";

const VITE_API_BASE = (import.meta as { env?: Record<string, string | undefined> }).env?.VITE_API_BASE_URL;

export const API_BASE = (
  VITE_API_BASE || "http://localhost:8000"
).replace(/\/$/, "");

export const MIN_REQUEST_CHARS = 12;
export const MAX_REQUEST_CHARS = 12000;
// Backend enforces a configurable total deadline (ANALYSIS_TIMEOUT_SECONDS, default 240s)
// inside this 260s window so error responses have headroom to propagate cleanly.
const ANALYZE_TIMEOUT_MS = 260_000;
// Render Free cold starts can take 30-60+ seconds to wake from sleep.
export const HEALTH_TIMEOUT_MS = 90_000;
const PDF_TIMEOUT_MS = 30_000;

export interface HealthStatus {
  status: string;
  service: string;
}

interface ValidationErrorDetail {
  msg?: string;
  loc?: Array<string | number>;
}

/**
 * Parse FastAPI error bodies safely, including HTTP 422 `detail` arrays.
 */
export function parseApiErrorDetail(
  data: unknown,
  fallback = "Analysis failed. Please try again."
): string {
  if (!data || typeof data !== "object") {
    return fallback;
  }

  const detail = (data as { detail?: unknown }).detail;

  if (typeof detail === "string" && detail.trim()) {
    return detail.trim();
  }

  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (typeof item === "string") return item.trim();
        if (item && typeof item === "object") {
          const entry = item as ValidationErrorDetail;
          if (typeof entry.msg === "string" && entry.msg.trim()) {
            return entry.msg.trim();
          }
        }
        return "";
      })
      .filter(Boolean);

    if (messages.length > 0) {
      return messages.join(" ");
    }
  }

  return fallback;
}

export async function checkHealth(
  externalSignal?: AbortSignal
): Promise<HealthStatus> {
  const controller = new AbortController();
  const onExternalAbort = () => controller.abort();

  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  const timer = window.setTimeout(() => controller.abort(), HEALTH_TIMEOUT_MS);

  try {
    const response = await fetch(`${API_BASE}/health`, {
      method: "GET",
      cache: "no-store",
      signal: controller.signal,
    });
    if (!response.ok) {
      throw new Error(`Health check returned HTTP ${response.status}.`);
    }
    return (await response.json()) as HealthStatus;
  } finally {
    window.clearTimeout(timer);
    externalSignal?.removeEventListener("abort", onExternalAbort);
  }
}

export async function analyseRequest(
  requestText: string
): Promise<AnalysisResponse> {
  const trimmed = requestText.trim();
  if (trimmed.length < MIN_REQUEST_CHARS) {
    throw new Error(
      `Please paste a project request with at least ${MIN_REQUEST_CHARS} characters.`
    );
  }
  if (trimmed.length > MAX_REQUEST_CHARS) {
    throw new Error(
      `Project request exceeds the ${MAX_REQUEST_CHARS.toLocaleString()} character limit.`
    );
  }

  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), ANALYZE_TIMEOUT_MS);

  try {
    const response = await fetch(`${API_BASE}/api/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ request_text: trimmed }),
      signal: controller.signal,
    });

    if (!response.ok) {
      let message =
        response.status >= 500
          ? "The analysis service encountered an error. Please retry."
          : `Request failed (HTTP ${response.status}).`;
      try {
        const data: unknown = await response.json();
        message = parseApiErrorDetail(data, message);
      } catch {
        // Keep friendly HTTP status message when response body is not JSON.
      }
      throw new Error(message);
    }

    return (await response.json()) as AnalysisResponse;
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error(
        "The analysis request timed out. Please retry in a moment."
      );
    }
    if (err instanceof TypeError) {
      throw new Error(
        `Cannot reach the BriefReady API at ${API_BASE}. Ensure the backend server is running.`
      );
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
  }
}

function fallbackPdfFilename(projectTitle: string): string {
  const slug = projectTitle
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
  return `briefready-${slug || "project"}-brief.pdf`;
}

function extractFilenameFromHeader(header: string | null): string | null {
  if (!header) return null;
  const match = header.match(/filename="?([^";]+)"?/i);
  return match?.[1]?.trim() || null;
}

export async function downloadBriefPdf(payload: ExportPdfRequest): Promise<void> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), PDF_TIMEOUT_MS);

  try {
    const response = await fetch(`${API_BASE}/api/export/pdf`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });

    if (!response.ok) {
      let message = `Could not generate PDF (HTTP ${response.status}).`;
      try {
        const data: unknown = await response.json();
        message = parseApiErrorDetail(data, message);
      } catch {
        // Keep fallback HTTP error message.
      }
      throw new Error(message);
    }

    const blob = await response.blob();
    const filename =
      extractFilenameFromHeader(response.headers.get("content-disposition")) ||
      fallbackPdfFilename(payload.brief.project_title);

    const url = window.URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("PDF export timed out. Please try again.");
    }
    if (err instanceof TypeError) {
      throw new Error(
        `Cannot reach the BriefReady API at ${API_BASE}. Ensure the backend server is running.`
      );
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
  }
}
