
import re
from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class EvidenceUnit:
    id: str
    text: str
    start: int
    end: int


def extract_evidence_units(source: str) -> list[dict]:
    """
    Split a project request into evidence units.

    Preserve exact source wording, including punctuation,
    and record original character positions.
    """

    if not source or not source.strip():
        return []

    pattern = re.compile(
        r"\S.*?(?:[.!?](?=\s|$)|(?=\n|$)|$)",
        re.DOTALL
    )

    units = []

    for match in pattern.finditer(source):
        raw_text = match.group(0)

        left_trim = len(raw_text) - len(raw_text.lstrip())
        text = raw_text.strip()

        if not text:
            continue

        start = match.start() + left_trim
        end = start + len(text)

        units.append(
            EvidenceUnit(
                id=f"EV-{len(units) + 1:03d}",
                text=text,
                start=start,
                end=end
            )
        )

    return [asdict(unit) for unit in units]


def verify_evidence_unit(
    source: str,
    unit: dict
) -> bool:
    """Verify exact source text and character positions."""

    start = unit.get("start")
    end = unit.get("end")
    text = unit.get("text")

    if not isinstance(start, int) or not isinstance(end, int):
        return False

    if start < 0 or end > len(source) or start >= end:
        return False

    return source[start:end] == text
