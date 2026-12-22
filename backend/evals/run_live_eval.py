"""
Optional live Ollama evaluation script (separate from deterministic unit tests).

Usage (from backend directory with Ollama running):
    python -m evals.run_live_eval
    python -m evals.run_live_eval --debug   # prints detailed diagnostics for EVAL-01

Evaluates objective structural properties (evidence validity, null quotes for missing,
confirmed_scope purity, checklist traceability, question priority ordering).
Does NOT treat LLM output as ground truth.
"""

import argparse
import json
import logging
from pathlib import Path

from app.analyzer import (
    AnalyzerFailure,
    AnalyzerNotConfigured,
    _build_evidence_map,
    analyze_request,
    validate_analysis_response,
)
from app.config import settings
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans


DATASET_PATH = Path(__file__).parent / "eval_dataset.json"


def _enable_debug_logging() -> list[tuple[logging.Logger, logging.Handler]]:
    attached: list[tuple[logging.Logger, logging.Handler]] = []
    for name in ("briefready.analyzer", "briefready.providers"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.DEBUG)
        handler = logging.StreamHandler()
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(logging.Formatter(f"[DEBUG:{name}] %(message)s"))
        logger.addHandler(handler)
        attached.append((logger, handler))
    return attached


def _disable_debug_logging(
    attached: list[tuple[logging.Logger, logging.Handler]],
) -> None:
    for logger, handler in attached:
        logger.removeHandler(handler)
        logger.setLevel(logging.INFO)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run live BriefReady Ollama evaluation.")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Emit raw prompt, JSON schema, model output, and evidence_id diagnostics for the first case.",
    )
    args = parser.parse_args()

    provider_name = settings.llm_provider.strip().lower()
    active_model = (
        settings.groq_model if provider_name == "groq" else settings.ollama_model
    )
    print(f"Live evaluation | provider={provider_name} | model={active_model}\n")

    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    passed = 0
    failed = 0

    for idx, case in enumerate(cases):
        case_id = case["id"]
        domain = case["domain"]
        text = case["request_text"]

        spans = extract_evidence_spans(text)
        ambs = extract_ambiguity_candidates(text)
        evidence_map = _build_evidence_map(spans, ambs)

        debug_handler: list[tuple[logging.Logger, logging.Handler]] | None = None
        if args.debug and idx == 0:
            print(f"\n=== DEBUG TRACE FOR {case_id} ({domain}) ===")
            debug_handler = _enable_debug_logging()

        try:
            result = analyze_request(text)
            issues = validate_analysis_response(result, text, evidence_map)
            if issues:
                failed += 1
                print(f"[FAIL] {case_id} ({domain}): validation issues -> {issues}")
                continue

            confirmed = sum(1 for r in result.requirements if r.status == "confirmed")
            unclear = sum(1 for r in result.requirements if r.status == "unclear")
            missing = sum(1 for r in result.requirements if r.status == "missing")
            passed += 1
            print(
                f"[PASS] {case_id} ({domain}) | "
                f"spans={len(spans)} ambs={len(ambs)} | "
                f"req={confirmed}C/{unclear}U/{missing}M | "
                f"flags={len(result.ambiguity_flags)} | "
                f"chk={len(result.deliverables_checklist)} | "
                f"qs={len(result.client_questions)}"
            )
        except (AnalyzerFailure, AnalyzerNotConfigured) as exc:
            failed += 1
            print(f"[FAIL] {case_id} ({domain}): {exc}")
        finally:
            if debug_handler is not None:
                _disable_debug_logging(debug_handler)
                print(f"=== END DEBUG TRACE FOR {case_id} ===\n")

    print(
        f"\nLive evaluation summary: {passed} passed, {failed} failed / {len(cases)} total"
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
