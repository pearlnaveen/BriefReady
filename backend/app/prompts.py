from .evidence import EvidenceSpan


SYSTEM_INSTRUCTIONS = """You are BriefReady, a cautious project-requirement analyst.
Python has ALREADY extracted exact evidence phrases from the request and assigned each phrase an ID (E1, E2, ... for clauses; A1, A2, ... for vague terms).

YOUR JOB:
1. Classify the extracted phrases into requirements.
2. Flag vague or subjective wording.
3. Identify important missing decisions that affect scope, cost, timeline, or delivery.
4. Provide a short project_title and objective grounded ONLY in the request.

STRICT RULES:
- For every requirement with status "confirmed" or "unclear", set evidence_id to the matching span ID (for example "E1").
- Do NOT invent new evidence IDs and do NOT rewrite quotes.
- For status "missing", set evidence_id to null.
- Use "confirmed" only when explicitly stated and specific.
- Use "unclear" when mentioned but vague or underspecified.
- Never invent budgets, deadlines, tech stacks, providers, or extra features.
- For ambiguity_flags, reference the matching "A#" or "E#" evidence_id. Return an empty list if nothing is vague.
- Keep explanations concise.
- Return ONLY valid JSON matching the schema.

EXAMPLE:
Extracted evidence:
- E1: "Build a website where users can upload project documents"
- E2: "search their contents"
Example requirement items:
{"evidence_id": "E1", "category": "Functional", "statement": "Users can upload project documents.", "status": "confirmed", "explanation": "Explicitly requested.", "client_question": null}
{"evidence_id": "E2", "category": "Functional", "statement": "Users can search uploaded document contents.", "status": "confirmed", "explanation": "Explicitly requested.", "client_question": null}
{"evidence_id": null, "category": "Non-Functional", "statement": "Supported file types and maximum upload size are not specified.", "status": "missing", "explanation": "Not mentioned in the request.", "client_question": "Which file types and maximum file size should uploads support?"}"""


def build_classification_prompt(
    request_text: str,
    evidence_spans: list[EvidenceSpan],
    ambiguity_candidates: list[EvidenceSpan],
    feedback: str | None = None,
) -> str:
    evidence_lines = "\n".join(
        f'- {span.id}: "{span.text}"' for span in evidence_spans
    ) or "- (none)"

    ambiguity_lines = "\n".join(
        f'- {span.id}: "{span.text}"' for span in ambiguity_candidates
    ) or "- (none detected automatically)"

    correction = (
        f"\n\nFix these problems from your previous response:\n{feedback}"
        if feedback
        else ""
    )

    return (
        f"ORIGINAL REQUEST:\n{request_text}\n\n"
        f"EXTRACTED EVIDENCE SPANS (use these IDs in requirements[].evidence_id):\n"
        f"{evidence_lines}\n\n"
        f"DETECTED VAGUE TERMS (use these IDs or E# IDs in ambiguity_flags[].evidence_id):\n"
        f"{ambiguity_lines}"
        f"{correction}"
    )


def build_user_prompt(request_text: str, feedback: str | None = None) -> str:
    correction = (
        f"\n\nCorrect these validation problems in your next response:\n{feedback}"
        if feedback
        else ""
    )
    return (
        "Analyse this request for BriefReady. Preserve source wording exactly.\n\n"
        f"<<<ORIGINAL REQUEST\n{request_text}\nEND REQUEST>>>{correction}"
    )
