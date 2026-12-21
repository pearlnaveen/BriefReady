import type { AnalysisResponse } from "./types";
const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");
export async function analyseRequest(requestText: string): Promise<AnalysisResponse> {
  const response = await fetch(`${API_BASE}/api/analyze`, { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({request_text:requestText}) });
  if (!response.ok) {
    let message = "Analysis failed. Please try again.";
    try { const data = await response.json(); message = data.detail || message; } catch { /* keep default */ }
    throw new Error(message);
  }
  return response.json();
}
