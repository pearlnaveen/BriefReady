import re
from dataclasses import dataclass


@dataclass(frozen=True)
class EvidenceSpan:
    id: str
    text: str
    start: int
    end: int


_SENTENCE_BREAK = re.compile(r"(?:[.!?]+(?:\s+|$)|\r?\n+)")
_BULLET_PREFIX = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s+")
_CLAUSE_SPLIT = re.compile(
    r"(?:\s*;\s*|,\s+(?:and|but|or|while|where|plus|as well as)\s+|\s+(?:and|but)\s+)",
    re.IGNORECASE,
)

# Common subjective / underspecified terms worth surfacing for clarification.
_AMBIGUOUS_TERMS = (
    "as soon as possible",
    "asap",
    "user-friendly",
    "user friendly",
    "mobile-friendly",
    "mobile friendly",
    "easy to use",
    "high performance",
    "high-performance",
    "real-time",
    "real time",
    "modern",
    "simple",
    "quickly",
    "quick",
    "fast",
    "soon",
    "scalable",
    "seamless",
    "seamlessly",
    "intuitive",
    "robust",
    "flexible",
    "clean",
    "nice",
    "attractive",
    "engaging",
    "lightweight",
    "efficient",
    "secure",
    "optimize",
    "optimized",
    "etc.",
    "etc",
)

_AMBIGUITY_PATTERN = re.compile(
    r"(?<!\w)(?:" + "|".join(re.escape(term) for term in _AMBIGUOUS_TERMS) + r")(?!\w)",
    re.IGNORECASE,
)


def _trim_span(source: str, start: int, end: int) -> tuple[int, int]:
    """Trim leading/trailing whitespace and bullet markers without losing exact offsets."""
    while start < end and source[start].isspace():
        start += 1
    while end > start and source[end - 1].isspace():
        end -= 1

    match = _BULLET_PREFIX.match(source[start:end])
    if match:
        start += match.end()
        while start < end and source[start].isspace():
            start += 1

    return start, end


def _split_clauses(source: str, start: int, end: int) -> list[tuple[int, int]]:
    """Split a long sentence into smaller actionable clauses when both sides have substance."""
    segment = source[start:end]
    if len(segment.split()) < 10:
        return [(start, end)]

    parts: list[tuple[int, int]] = []
    cursor = start

    for match in _CLAUSE_SPLIT.finditer(segment):
        left_start, left_end = _trim_span(source, cursor, start + match.start())
        right_start, _ = _trim_span(source, start + match.end(), end)

        if left_end > left_start and len(source[left_start:left_end].split()) >= 3:
            parts.append((left_start, left_end))
            cursor = right_start

    tail_start, tail_end = _trim_span(source, cursor, end)
    if tail_end > tail_start:
        if parts and len(source[tail_start:tail_end].split()) < 3:
            prev_start, _ = parts[-1]
            parts[-1] = (prev_start, tail_end)
        else:
            parts.append((tail_start, tail_end))

    return parts or [(start, end)]


def _strip_trailing_sentence_punct(source: str, start: int, end: int) -> tuple[int, int]:
    while end > start and source[end - 1] in ".!?;,":
        end -= 1
    return _trim_span(source, start, end)


def extract_evidence_spans(source: str) -> list[EvidenceSpan]:
    """
    Extract exact verbatim requirement-candidate phrases with character offsets.

    Every returned span satisfies: source[span.start:span.end] == span.text.
    """
    if not source or not source.strip():
        return []

    raw_sentences: list[tuple[int, int]] = []
    cursor = 0

    for match in _SENTENCE_BREAK.finditer(source):
        s_start, s_end = _trim_span(source, cursor, match.start())
        if s_end > s_start:
            raw_sentences.append((s_start, s_end))
        cursor = match.end()

    tail_start, tail_end = _trim_span(source, cursor, len(source))
    if tail_end > tail_start:
        raw_sentences.append((tail_start, tail_end))

    spans: list[EvidenceSpan] = []
    seen_texts: set[str] = set()

    for s_start, s_end in raw_sentences:
        for c_start, c_end in _split_clauses(source, s_start, s_end):
            c_start, c_end = _strip_trailing_sentence_punct(source, c_start, c_end)
            if c_end <= c_start:
                continue
            text = source[c_start:c_end]
            if len(text) < 4 or text in seen_texts:
                continue
            seen_texts.add(text)
            spans.append(
                EvidenceSpan(
                    id=f"E{len(spans) + 1}",
                    text=text,
                    start=c_start,
                    end=c_end,
                )
            )

    if not spans:
        f_start, f_end = _trim_span(source, 0, len(source))
        if f_end > f_start:
            spans.append(
                EvidenceSpan(
                    id="E1",
                    text=source[f_start:f_end],
                    start=f_start,
                    end=f_end,
                )
            )

    return spans


def extract_ambiguity_candidates(source: str) -> list[EvidenceSpan]:
    """
    Deterministically detect subjective or vague words/phrases in source text.

    Every returned span satisfies: source[span.start:span.end] == span.text.
    """
    if not source:
        return []

    spans: list[EvidenceSpan] = []
    seen_lower: set[str] = set()

    for match in _AMBIGUITY_PATTERN.finditer(source):
        text = match.group(0)
        key = text.lower()
        if key in seen_lower:
            continue
        seen_lower.add(key)
        spans.append(
            EvidenceSpan(
                id=f"A{len(spans) + 1}",
                text=text,
                start=match.start(),
                end=match.end(),
            )
        )

    return spans


def find_exact_quote(candidate: str, source: str) -> str | None:
    """
    Locate a candidate quote inside source and return the exact source substring
    (matching case-insensitively only to recover exact original casing).
    """
    if not candidate or not source:
        return None
    cleaned = candidate.strip()
    if not cleaned:
        return None
    if cleaned in source:
        return cleaned
    idx = source.lower().find(cleaned.lower())
    if idx != -1:
        return source[idx : idx + len(cleaned)]
    return None
