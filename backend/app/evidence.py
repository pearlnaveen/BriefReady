import re
from dataclasses import dataclass


@dataclass(frozen=True)
class EvidenceSpan:
    id: str
    text: str
    start: int
    end: int


_LINE_BREAK = re.compile(r"[^\r\n]+")
_SENTENCE_BREAK = re.compile(r"[.!?]+(?:\s+|$)")
_BULLET_PREFIX = re.compile(r"^\s*(?:[-*•–—]+|\d+[.)])\s+")
_SECTION_HEADER = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 &/'-]{1,40}):\s*$")
_CLAUSE_SPLIT = re.compile(
    r"(?:\s*;\s*|,\s+(?:and|but|or|while|where|plus|as well as)\s+|\s+(?:and|but)\s+)",
    re.IGNORECASE,
)

# Linguistic markers used to distinguish independent action/subject clauses from
# coordinated noun phrases (e.g., "with an About page and a Projects gallery").
_FINITE_AUX_VERBS = frozenset(
    {
        "can",
        "could",
        "will",
        "would",
        "shall",
        "should",
        "may",
        "might",
        "must",
        "is",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
        "do",
        "does",
        "did",
    }
)
_DETERMINER_STARTS = frozenset(
    {
        "a",
        "an",
        "the",
        "my",
        "our",
        "your",
        "its",
        "their",
        "his",
        "her",
        "this",
        "that",
        "these",
        "those",
        "some",
        "any",
        "each",
        "every",
        "all",
        "both",
        "multiple",
        "various",
        "other",
        "another",
        "new",
        "custom",
    }
)
_IMPERATIVE_ACTION_VERBS = frozenset(
    {
        "accept",
        "add",
        "allow",
        "archive",
        "assign",
        "authenticate",
        "automate",
        "build",
        "calculate",
        "cancel",
        "capture",
        "check",
        "collect",
        "configure",
        "connect",
        "create",
        "delete",
        "deliver",
        "deploy",
        "display",
        "download",
        "edit",
        "enable",
        "enforce",
        "ensure",
        "export",
        "fetch",
        "filter",
        "generate",
        "handle",
        "host",
        "import",
        "include",
        "integrate",
        "invite",
        "keep",
        "launch",
        "let",
        "list",
        "log",
        "maintain",
        "make",
        "manage",
        "notify",
        "offer",
        "optimize",
        "organize",
        "post",
        "print",
        "process",
        "provide",
        "publish",
        "receive",
        "record",
        "remove",
        "render",
        "report",
        "require",
        "reset",
        "restrict",
        "review",
        "run",
        "save",
        "schedule",
        "search",
        "send",
        "set",
        "share",
        "show",
        "sign",
        "sort",
        "store",
        "submit",
        "support",
        "sync",
        "track",
        "trigger",
        "update",
        "upload",
        "use",
        "validate",
        "verify",
        "view",
        "write",
    }
)
_SUBORDINATING_CLAUSE_BREAK = re.compile(r"^\s*(?:;|,\s+(?:while|where)\b)", re.IGNORECASE)

# Common subjective / underspecified terms worth surfacing for contextual LLM review.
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
    """Trim leading/trailing whitespace and bullet/number prefixes preserving offsets."""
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


def _tokenize_words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text.lower())


def _is_independent_clause(right_text: str, is_comma_list_tail: bool) -> bool:
    """
    Conservatively determine whether the text following a coordinating
    conjunction expresses an independent action/subject clause rather than a
    coordinated noun phrase (e.g., "a Projects gallery", "user management").
    """
    words = _tokenize_words(right_text)
    if len(words) < 3:
        return False

    # A finite modal/auxiliary/copula verb signals a full independent clause
    # (e.g., "clinics can manage schedules", "admins should receive alerts").
    if any(word in _FINITE_AUX_VERBS for word in words):
        return True

    # Comma-separated list tails without a finite verb belong to the same NP list
    # (e.g., "billing, analytics, reporting, and user management").
    if is_comma_list_tail:
        return False

    first = words[0]
    if first in _DETERMINER_STARTS:
        return False

    # Imperative/base verb coordination (e.g., "search their contents",
    # "add payment processing").
    if first in _IMPERATIVE_ACTION_VERBS:
        return True

    return False


def _split_clauses(source: str, start: int, end: int) -> list[tuple[int, int]]:
    """
    Split a compound sentence into independent actionable clauses while
    preserving coordinated noun phrases and exact character offsets.
    """
    segment = source[start:end]
    parts: list[tuple[int, int]] = []
    cursor = start

    for match in _CLAUSE_SPLIT.finditer(segment):
        token = match.group(0)
        left_start, left_end = _trim_span(source, cursor, start + match.start())
        right_start, right_end = _trim_span(source, start + match.end(), end)
        if left_end <= left_start or right_end <= right_start:
            continue

        left_text = source[left_start:left_end]
        right_text = source[right_start:right_end]
        left_words = _tokenize_words(left_text)

        if _SUBORDINATING_CLAUSE_BREAK.match(token):
            if len(left_words) >= 3:
                parts.append((left_start, left_end))
                cursor = right_start
            continue

        # Look only up to the next clause delimiter for judging the current right clause.
        next_match = _CLAUSE_SPLIT.search(source, right_start, end)
        next_end = right_start + (next_match.start() - right_start) if next_match else end
        clause_right_text = source[right_start:next_end]
        is_comma_list_tail = token.lstrip().startswith(",") and "," in left_text

        if not _is_independent_clause(clause_right_text, is_comma_list_tail):
            continue

        # Allow 2-word imperative left clauses when paired with an independent
        # imperative right clause (e.g., "Include authentication and add payment processing").
        left_starts_imperative = bool(left_words) and left_words[0] in _IMPERATIVE_ACTION_VERBS
        min_left_words = 2 if left_starts_imperative else 3
        if len(left_words) < min_left_words:
            continue

        parts.append((left_start, left_end))
        cursor = right_start

    tail_start, tail_end = _trim_span(source, cursor, end)
    if tail_end > tail_start:
        if parts and len(_tokenize_words(source[tail_start:tail_end])) < 3:
            prev_start, _ = parts[-1]
            parts[-1] = (prev_start, tail_end)
        else:
            parts.append((tail_start, tail_end))

    return parts or [(start, end)]


def _strip_trailing_sentence_punct(source: str, start: int, end: int) -> tuple[int, int]:
    while end > start and source[end - 1] in ".!?;,":
        end -= 1
    return _trim_span(source, start, end)


def _normalize_for_dedupe(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).lower()


def verify_evidence_span(source: str, span: EvidenceSpan) -> bool:
    """Verify exact source text and character offsets for an EvidenceSpan."""
    if not isinstance(span.start, int) or not isinstance(span.end, int):
        return False
    if span.start < 0 or span.end > len(source) or span.start >= span.end:
        return False
    return source[span.start : span.end] == span.text


def extract_evidence_spans(source: str) -> list[EvidenceSpan]:
    """
    Extract exact verbatim requirement-candidate phrases with character offsets.

    Every returned span satisfies: source[span.start:span.end] == span.text.
    Identical repeated text in the same section context is deduplicated, while
    identical instructions appearing under different section headers are preserved.
    """
    if not source or not source.strip():
        return []

    raw_sentences: list[tuple[int, int, str]] = []
    current_context = ""

    for line_match in _LINE_BREAK.finditer(source):
        l_start, l_end = _trim_span(source, line_match.start(), line_match.end())
        if l_end <= l_start:
            continue

        raw_line = source[l_start:l_end]
        header_match = _SECTION_HEADER.match(raw_line)
        if header_match:
            current_context = header_match.group(1).strip().lower()
            continue

        cursor = l_start
        for sent_match in _SENTENCE_BREAK.finditer(source, l_start, l_end):
            s_start, s_end = _trim_span(source, cursor, sent_match.start())
            if s_end > s_start:
                raw_sentences.append((s_start, s_end, current_context))
            cursor = sent_match.end()

        tail_start, tail_end = _trim_span(source, cursor, l_end)
        if tail_end > tail_start:
            raw_sentences.append((tail_start, tail_end, current_context))

    spans: list[EvidenceSpan] = []
    seen_keys: set[tuple[str, str]] = set()

    for s_start, s_end, ctx in raw_sentences:
        for c_start, c_end in _split_clauses(source, s_start, s_end):
            c_start, c_end = _strip_trailing_sentence_punct(source, c_start, c_end)
            if c_end <= c_start:
                continue
            text = source[c_start:c_end]
            if len(text) < 4:
                continue
            dedupe_key = (ctx, _normalize_for_dedupe(text))
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)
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
    Deduplicated case-insensitively to avoid duplicate flags for the same term.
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
