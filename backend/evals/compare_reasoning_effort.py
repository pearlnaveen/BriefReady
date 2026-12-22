"""
Compare Groq reasoning_effort ('low' vs 'medium') across the fixed evaluation dataset.

Usage (from backend directory with GROQ_API_KEY configured in backend/.env):
    python -m evals.compare_reasoning_effort
    python -m evals.compare_reasoning_effort --efforts low medium --limit 5

Never prints API keys or raw client request text.
"""

import argparse
import json
import time
from pathlib import Path

from app.analyzer import (
    AnalyzerFailure,
    AnalyzerNotConfigured,
    _build_evidence_map,
    _run_hybrid_pipeline,
    validate_analysis_response,
)
from app.config import settings
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans
from app.providers import GroqProvider


DATASET_PATH = Path(__file__).parent / "eval_dataset.json"


def _run_effort(cases: list[dict], effort: str, seed: int | None) -> list[dict]:
    results: list[dict] = []
    for case in cases:
        case_id = case["id"]
        domain = case["domain"]
        text = case["request_text"]

        provider = GroqProvider(reasoning_effort=effort, seed=seed)
        spans = extract_evidence_spans(text)
        ambs = extract_ambiguity_candidates(text)
        evidence_map = _build_evidence_map(spans, ambs)

        t0 = time.perf_counter()
        try:
            resp = _run_hybrid_pipeline(text, provider)
            elapsed_ms = round((time.perf_counter() - t0) * 1000)
            issues = validate_analysis_response(resp, text, evidence_map)
            meta = provider.last_call_metadata
            rev_meta = provider.last_review_metadata
            results.append(
                {
                    "case_id": case_id,
                    "domain": domain,
                    "effort": effort,
                    "seed": seed,
                    "outcome": "pass" if not issues else "validation_error",
                    "latency_ms": elapsed_ms,
                    "confirmed": sum(1 for r in resp.requirements if r.status == "confirmed"),
                    "unclear": sum(1 for r in resp.requirements if r.status == "unclear"),
                    "missing": sum(1 for r in resp.requirements if r.status == "missing"),
                    "ambiguity_flags": len(resp.ambiguity_flags),
                    "unresolved_decisions": len(resp.unresolved_decisions),
                    "client_questions": len(resp.client_questions),
                    "prompt_tokens": (meta.get("prompt_tokens") or 0) + (rev_meta.get("prompt_tokens") or 0),
                    "completion_tokens": (meta.get("completion_tokens") or 0) + (rev_meta.get("completion_tokens") or 0),
                    "second_pass_ran": bool(rev_meta),
                    "fingerprint": meta.get("system_fingerprint"),
                }
            )
            r = results[-1]
            print(
                f"[{r['outcome'].upper()}] {case_id} ({effort}) | "
                f"{r['latency_ms']}ms | tok={r['prompt_tokens']}p/{r['completion_tokens']}c | "
                f"req={r['confirmed']}C/{r['unclear']}U/{r['missing']}M | "
                f"dec={r['unresolved_decisions']} q={r['client_questions']} "
                f"p2={r['second_pass_ran']} fp={r['fingerprint']}"
            )
        except (AnalyzerFailure, AnalyzerNotConfigured) as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000)
            results.append(
                {
                    "case_id": case_id,
                    "domain": domain,
                    "effort": effort,
                    "seed": seed,
                    "outcome": f"error: {type(exc).__name__}",
                    "latency_ms": elapsed_ms,
                }
            )
            print(f"[FAIL] {case_id} ({effort}) | {elapsed_ms}ms | {type(exc).__name__}: {exc}")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare Groq reasoning_effort levels.")
    parser.add_argument("--efforts", nargs="+", default=["low", "medium"])
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    if not settings.groq_api_key.strip():
        print("ERROR: GROQ_API_KEY is not configured in backend/.env.")
        return 1

    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))[: args.limit]
    print(
        f"Groq reasoning comparison | model={settings.groq_model} | "
        f"seed={settings.groq_seed} | cases={len(cases)}\n"
    )

    all_summaries: list[dict] = []
    for effort in args.efforts:
        print(f"--- effort={effort} ---")
        rows = _run_effort(cases, effort, settings.groq_seed)
        passed = [r for r in rows if r["outcome"] == "pass"]
        avg_ms = round(sum(r["latency_ms"] for r in passed) / len(passed)) if passed else 0
        avg_dec = round(sum(r["unresolved_decisions"] for r in passed) / len(passed), 2) if passed else 0
        avg_q = round(sum(r["client_questions"] for r in passed) / len(passed), 2) if passed else 0
        total_tok = sum(r.get("completion_tokens", 0) for r in passed)
        all_summaries.append(
            {
                "effort": effort,
                "passed": f"{len(passed)}/{len(rows)}",
                "avg_latency_ms": avg_ms,
                "avg_unresolved_decisions": avg_dec,
                "avg_client_questions": avg_q,
                "total_completion_tokens": total_tok,
            }
        )
        print()

    print("=== Summary ===")
    print(json.dumps(all_summaries, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
