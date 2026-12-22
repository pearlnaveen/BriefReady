from datetime import datetime, timezone
from io import BytesIO
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .schemas import ExportPdfRequest


# BriefReady visual palette
_PRIMARY = colors.HexColor("#315FDB")
_NAVY = colors.HexColor("#172541")
_TEXT = colors.HexColor("#253451")
_MUTED = colors.HexColor("#64738F")
_BORDER = colors.HexColor("#DCE4F3")
_SURFACE = colors.HexColor("#F5F7FB")
_PRIMARY_SOFT = colors.HexColor("#EDF2FF")

_CONFIRMED_BG = colors.HexColor("#E8F6EF")
_CONFIRMED_FG = colors.HexColor("#157C5B")
_UNCLEAR_BG = colors.HexColor("#FFF4DF")
_UNCLEAR_FG = colors.HexColor("#9B640B")
_MISSING_BG = colors.HexColor("#FFEDF0")
_MISSING_FG = colors.HexColor("#A83F4C")
_LOW_BG = colors.HexColor("#EDF2FF")
_LOW_FG = colors.HexColor("#315FDB")

_PAGE_WIDTH, _PAGE_HEIGHT = A4
_MARGIN_X = 16 * mm
_MARGIN_TOP = 16 * mm
_MARGIN_BOTTOM = 18 * mm
_CONTENT_WIDTH = _PAGE_WIDTH - (2 * _MARGIN_X)

_WINANSI_REPLACEMENTS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "--",
        "\u2026": "...",
        "\u2022": "-",
        "\u00a0": " ",
        "\u2192": "->",
        "\u2197": "",
        "\u2610": "[ ]",
        "\u2611": "[x]",
        "\u2713": "x",
        "\u2714": "x",
    }
)


def _hex(color: colors.Color) -> str:
    """Format a ReportLab color as standard #RRGGBB for XML font tags."""
    raw = color.hexval()
    return f"#{raw[2:]}" if raw.startswith("0x") else raw


def _safe_text(value: str | None) -> str:
    """Escape XML entities and replace glyphs unavailable in standard Helvetica."""
    if not value:
        return ""
    cleaned = value.translate(_WINANSI_REPLACEMENTS)
    # Replace remaining non-latin-1 characters so standard PDF fonts never render boxes.
    cleaned = cleaned.encode("latin-1", errors="replace").decode("latin-1")
    return escape(cleaned).replace("\r\n", "\n").replace("\n", "<br/>")


def build_pdf_filename(project_title: str) -> str:
    """Generate a clean, header-safe PDF filename from the project title."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (project_title or "").strip().lower()).strip("-")
    if not slug:
        slug = "project"
    slug = slug[:60].strip("-") or "project"
    return f"briefready-{slug}-brief.pdf"


class _NumberedCanvas(Canvas):
    """Two-pass canvas adding crisp running footer with Page X of Y numbering."""

    def __init__(self, *args, footer_note: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict] = []
        self._footer_note = footer_note

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_footer(total_pages)
            super().showPage()
        super().save()

    def _draw_footer(self, total_pages: int):
        self.saveState()
        self.setStrokeColor(_BORDER)
        self.setLineWidth(0.6)
        y_line = 12.5 * mm
        self.line(_MARGIN_X, y_line, _PAGE_WIDTH - _MARGIN_X, y_line)

        self.setFont("Helvetica", 7.5)
        self.setFillColor(_MUTED)
        note = (self._footer_note or "BriefReady · Evidence-backed project brief").translate(
            _WINANSI_REPLACEMENTS
        )
        note = note.encode("latin-1", errors="replace").decode("latin-1")
        if len(note) > 95:
            note = note[:92] + "..."
        self.drawString(_MARGIN_X, 8.5 * mm, note)
        self.drawRightString(
            _PAGE_WIDTH - _MARGIN_X,
            8.5 * mm,
            f"Page {self._pageNumber} of {total_pages}",
        )
        self.restoreState()


def _styles() -> dict[str, ParagraphStyle]:
    return {
        "brand": ParagraphStyle(
            "brand",
            fontName="Helvetica-Bold",
            fontSize=9,
            textColor=colors.HexColor("#BFD0FF"),
            leading=12,
        ),
        "title": ParagraphStyle(
            "title",
            fontName="Helvetica-Bold",
            fontSize=19,
            textColor=colors.white,
            leading=23,
            spaceBefore=3,
        ),
        "subtitle": ParagraphStyle(
            "subtitle",
            fontName="Helvetica",
            fontSize=8.5,
            textColor=colors.HexColor("#DCE6FF"),
            leading=12,
            spaceBefore=4,
        ),
        "section": ParagraphStyle(
            "section",
            fontName="Helvetica-Bold",
            fontSize=11.5,
            textColor=_NAVY,
            leading=15,
            spaceBefore=9,
            spaceAfter=3,
            keepWithNext=True,
        ),
        "label": ParagraphStyle(
            "label",
            fontName="Helvetica-Bold",
            fontSize=8.3,
            textColor=_MUTED,
            leading=11,
            spaceBefore=4,
            spaceAfter=2,
            keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "body",
            fontName="Helvetica",
            fontSize=9.2,
            textColor=_TEXT,
            leading=13.5,
        ),
        "body_bold": ParagraphStyle(
            "body_bold",
            fontName="Helvetica-Bold",
            fontSize=9.4,
            textColor=_NAVY,
            leading=13,
        ),
        "small": ParagraphStyle(
            "small",
            fontName="Helvetica",
            fontSize=8.2,
            textColor=_MUTED,
            leading=11.5,
        ),
        "quote": ParagraphStyle(
            "quote",
            fontName="Helvetica-Oblique",
            fontSize=8.5,
            textColor=colors.HexColor("#3D4F6D"),
            leading=12,
        ),
        "stat_num": ParagraphStyle(
            "stat_num",
            fontName="Helvetica-Bold",
            fontSize=15,
            textColor=_NAVY,
            leading=18,
            alignment=1,
        ),
        "stat_lbl": ParagraphStyle(
            "stat_lbl",
            fontName="Helvetica-Bold",
            fontSize=7.2,
            textColor=_MUTED,
            leading=9,
            alignment=1,
        ),
        "badge": ParagraphStyle(
            "badge",
            fontName="Helvetica-Bold",
            fontSize=7.2,
            textColor=_NAVY,
            leading=9,
            alignment=1,
        ),
        "th": ParagraphStyle(
            "th",
            fontName="Helvetica-Bold",
            fontSize=8,
            textColor=_NAVY,
            leading=10,
        ),
    }


def _status_colors(status: str) -> tuple[colors.Color, colors.Color]:
    s = status.lower()
    if s in ("confirmed", "ready", "low"):
        return (_CONFIRMED_BG, _CONFIRMED_FG) if s != "low" else (_LOW_BG, _LOW_FG)
    if s in ("unclear", "to_confirm", "medium"):
        return _UNCLEAR_BG, _UNCLEAR_FG
    return _MISSING_BG, _MISSING_FG


def _checklist_spec_label(status: str) -> str:
    """Human-readable specification clarity label (keeps wire values backward-compatible)."""
    return "Confirmed scope" if status.lower() == "ready" else "Needs confirmation"


def _checklist_completion_label(is_done: bool) -> str:
    """Human-readable delivery completion label independent of requirement clarity."""
    return "Completed" if is_done else "Not started"


def _section_heading(title: str, styles: dict[str, ParagraphStyle]) -> list:
    return [
        Paragraph(_safe_text(title), styles["section"]),
        HRFlowable(
            width="100%",
            thickness=0.8,
            color=_BORDER,
            spaceBefore=0,
            spaceAfter=5,
        ),
    ]


def _format_updated_at(value: str | None) -> str:
    """Format an ISO-8601 timestamp into a readable UTC string for the PDF."""
    if not value or not value.strip():
        return ""
    raw = value.strip()
    try:
        normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc)
            return parsed.strftime("%Y-%m-%d %H:%M UTC")
        return parsed.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return raw


def _chunk_long_text(text: str, max_chars: int = 900) -> list[str]:
    """
    Split oversized client answers on paragraph/word boundaries so a single
    table cell never exceeds one PDF page height and triggers a LayoutError.
    """
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while len(remaining) > max_chars:
        split_at = remaining.rfind("\n\n", 0, max_chars)
        if split_at == -1:
            split_at = remaining.rfind("\n", 0, max_chars)
        if split_at == -1:
            split_at = remaining.rfind(" ", 0, max_chars)
        if split_at <= 0:
            split_at = max_chars
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


def _append_section_with_table(
    story: list,
    title: str,
    rows: list[list],
    col_widths: list[float],
    base_style: list[tuple],
    row_bg_overrides: dict[int, tuple[int, colors.Color]] | None,
    styles: dict[str, ParagraphStyle],
    max_keep_together_rows: int = 6,
    intro: Paragraph | None = None,
) -> None:
    """
    Append a section heading + table while guaranteeing the heading is NEVER
    orphaned at the bottom of a page without its header and at least its first row.
    """
    heading = _section_heading(title, styles)
    lead = [*heading, intro, Spacer(1, 4)] if intro is not None else heading
    data_count = len(rows) - 1  # Exclude header row.

    def _build_styled_table(tbl_rows: list[list], row_offset: int = 0) -> Table:
        tbl = Table(tbl_rows, colWidths=col_widths, repeatRows=1, splitByRow=1)
        cmds = list(base_style)
        if row_bg_overrides:
            for orig_row_idx, (col_idx, bg_color) in row_bg_overrides.items():
                if row_offset == 0 and orig_row_idx < len(tbl_rows):
                    cmds.append(("BACKGROUND", (col_idx, orig_row_idx), (col_idx, orig_row_idx), bg_color))
                elif row_offset > 0 and orig_row_idx > row_offset:
                    shifted = orig_row_idx - row_offset
                    if 1 <= shifted < len(tbl_rows):
                        cmds.append(("BACKGROUND", (col_idx, shifted), (col_idx, shifted), bg_color))
        tbl.setStyle(TableStyle(cmds))
        return tbl

    if data_count <= max_keep_together_rows:
        story.append(KeepTogether([*lead, _build_styled_table(rows, row_offset=0)]))
        return

    # Keep heading + column header + first data row together, then let remaining rows flow.
    first_chunk = _build_styled_table(rows[:2], row_offset=0)
    rest_rows = [rows[0], *rows[2:]]
    rest_chunk = _build_styled_table(rest_rows, row_offset=1)
    story.append(KeepTogether([*lead, first_chunk]))
    story.append(Spacer(1, 2))
    story.append(rest_chunk)


def _bullet_table(
    items: list[str],
    styles: dict[str, ParagraphStyle],
    empty_text: str,
    bg: colors.Color = _SURFACE,
    accent: colors.Color = _PRIMARY,
) -> Table:
    if not items:
        tbl = Table([[Paragraph(_safe_text(empty_text), styles["small"])]], colWidths=[_CONTENT_WIDTH])
        tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), bg),
                    ("BOX", (0, 0), (-1, -1), 0.5, _BORDER),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        return tbl

    rows = [
        [
            Paragraph(f"<b>&bull;</b>", styles["body"]),
            Paragraph(_safe_text(item), styles["body"]),
        ]
        for item in items
    ]
    tbl = Table(rows, colWidths=[6 * mm, _CONTENT_WIDTH - 6 * mm])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), bg),
                ("LINEBEFORE", (0, 0), (0, -1), 2.5, accent),
                ("BOX", (0, 0), (-1, -1), 0.5, _BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (0, -1), 7),
                ("RIGHTPADDING", (0, 0), (0, -1), 2),
                ("LEFTPADDING", (1, 0), (1, -1), 2),
                ("RIGHTPADDING", (1, 0), (1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return tbl


def generate_brief_pdf(payload: ExportPdfRequest) -> bytes:
    """Render an evidence-backed BriefReady project brief into a polished PDF."""
    buffer = BytesIO()
    styles = _styles()
    completed_set = set(payload.completed_checklist_ids)

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=_MARGIN_X,
        rightMargin=_MARGIN_X,
        topMargin=_MARGIN_TOP,
        bottomMargin=_MARGIN_BOTTOM,
        title=f"BriefReady - {payload.brief.project_title or 'Project Brief'}",
        author="BriefReady",
        subject="Evidence-Backed Project Brief",
    )

    story: list = []
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    status_label = (
        "AI-generated draft (edited by user)"
        if payload.edited
        else "AI-generated draft (unedited)"
    )

    # 1. Header Banner
    banner = Table(
        [
            [
                Paragraph("BRIEFREADY  |  EVIDENCE-BACKED PROJECT BRIEF", styles["brand"]),
            ],
            [
                Paragraph(
                    _safe_text(payload.brief.project_title or "Untitled Project Brief"),
                    styles["title"],
                )
            ],
            [
                Paragraph(
                    _safe_text(f"{status_label}   ·   Exported {timestamp}"),
                    styles["subtitle"],
                )
            ],
        ],
        colWidths=[_CONTENT_WIDTH],
    )
    banner.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _NAVY),
                ("LEFTPADDING", (0, 0), (-1, -1), 16),
                ("RIGHTPADDING", (0, 0), (-1, -1), 16),
                ("TOPPADDING", (0, 0), (0, 0), 14),
                ("BOTTOMPADDING", (0, 0), (0, 0), 1),
                ("TOPPADDING", (0, 1), (0, 1), 2),
                ("BOTTOMPADDING", (0, 1), (0, 1), 2),
                ("TOPPADDING", (0, 2), (0, 2), 2),
                ("BOTTOMPADDING", (0, 2), (0, 2), 14),
                ("ROUNDEDCORNERS", [6, 6, 6, 6]),
            ]
        )
    )
    story.append(banner)
    story.append(Spacer(1, 10))

    # 2. Summary Metric Strip
    confirmed_n = sum(1 for r in payload.requirements if r.status == "confirmed")
    unclear_n = sum(1 for r in payload.requirements if r.status == "unclear")
    missing_n = sum(1 for r in payload.requirements if r.status == "missing")
    done_n = sum(1 for c in payload.deliverables_checklist if c.id in completed_set)
    checklist_total = len(payload.deliverables_checklist)
    questions_n = len(payload.client_questions)

    stat_cells = [
        (str(confirmed_n), "CONFIRMED", _CONFIRMED_FG),
        (str(unclear_n), "UNCLEAR", _UNCLEAR_FG),
        (str(missing_n), "MISSING", _MISSING_FG),
        (f"{done_n}/{checklist_total}", "CHECKLIST DONE", _PRIMARY),
        (str(questions_n), "CLIENT QUESTIONS", _NAVY),
    ]
    col_w = _CONTENT_WIDTH / len(stat_cells)
    stats_tbl = Table(
        [
            [
                Paragraph(
                    f'<font color="{_hex(fg)}">{val}</font>',
                    styles["stat_num"],
                )
                for val, _, fg in stat_cells
            ],
            [Paragraph(lbl, styles["stat_lbl"]) for _, lbl, _ in stat_cells],
        ],
        colWidths=[col_w] * len(stat_cells),
    )
    stats_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _SURFACE),
                ("BOX", (0, 0), (-1, -1), 0.6, _BORDER),
                ("LINEBEFORE", (1, 0), (-1, -1), 0.5, _BORDER),
                ("TOPPADDING", (0, 0), (-1, 0), 8),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 1),
                ("TOPPADDING", (0, 1), (-1, 1), 0),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 8),
                ("ROUNDEDCORNERS", [4, 4, 4, 4]),
            ]
        )
    )
    story.append(stats_tbl)

    # 3. Original Request Callout
    orig_tbl = Table(
        [[Paragraph(_safe_text(payload.original_request), styles["quote"])]],
        colWidths=[_CONTENT_WIDTH],
    )
    orig_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _PRIMARY_SOFT),
                ("LINEBEFORE", (0, 0), (0, -1), 3, _PRIMARY),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.append(KeepTogether([*_section_heading("Original Request (Preserved)", styles), orig_tbl]))

    # 4. Project Brief
    story.append(
        KeepTogether(
            [
                *_section_heading("Project Brief", styles),
                Paragraph("OBJECTIVE", styles["label"]),
                Paragraph(
                    _safe_text(payload.brief.objective or "Not specified."),
                    styles["body"],
                ),
                Spacer(1, 4),
                Paragraph("SCOPE SUMMARY", styles["label"]),
                Paragraph(
                    _safe_text(payload.brief.scope_summary or "Not specified."),
                    styles["body"],
                ),
            ]
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        KeepTogether(
            [
                Paragraph("CONFIRMED SCOPE", styles["label"]),
                _bullet_table(
                    payload.brief.confirmed_scope,
                    styles,
                    "No confirmed scope items recorded.",
                    bg=_CONFIRMED_BG,
                    accent=_CONFIRMED_FG,
                ),
            ]
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        KeepTogether(
            [
                Paragraph("TO BE CONFIRMED", styles["label"]),
                _bullet_table(
                    payload.brief.unresolved_fields,
                    styles,
                    "No unresolved fields remaining.",
                    bg=_UNCLEAR_BG,
                    accent=_UNCLEAR_FG,
                ),
            ]
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        KeepTogether(
            [
                Paragraph("ASSUMPTIONS", styles["label"]),
                _bullet_table(
                    payload.brief.assumptions,
                    styles,
                    "No assumptions recorded.",
                    bg=_SURFACE,
                    accent=_MUTED,
                ),
            ]
        )
    )

    # 5. Requirements Review (keep heading glued to first card)
    req_heading = _section_heading("Requirement Review & Evidence", styles)
    if payload.requirements:
        for req_idx, req in enumerate(payload.requirements):
            bg, fg = _status_colors(req.status)
            badge_para = Paragraph(
                f'<font color="{_hex(fg)}">{req.status.upper()}</font>',
                styles["badge"],
            )
            header_text = Paragraph(
                f"<b>{_safe_text(req.id)}</b>  ·  "
                f'<font color="{_hex(_MUTED)}">{_safe_text(req.category.upper())}</font>',
                styles["small"],
            )
            card_rows = [
                [header_text, badge_para],
                [Paragraph(_safe_text(req.statement), styles["body_bold"]), ""],
                [Paragraph(_safe_text(req.explanation), styles["small"]), ""],
            ]
            if req.evidence_quote:
                card_rows.append(
                    [
                        Paragraph(
                            f'Evidence: "{_safe_text(req.evidence_quote)}"',
                            styles["quote"],
                        ),
                        "",
                    ]
                )
            else:
                card_rows.append(
                    [
                        Paragraph(
                            "No source quote -- unspecified in the original request.",
                            styles["small"],
                        ),
                        "",
                    ]
                )
            if req.client_question:
                card_rows.append(
                    [
                        Paragraph(
                            f'<font color="{_hex(_UNCLEAR_FG)}"><b>Question:</b> '
                            f"{_safe_text(req.client_question)}</font>",
                            styles["small"],
                        ),
                        "",
                    ]
                )

            card = Table(
                card_rows,
                colWidths=[_CONTENT_WIDTH - 24 * mm, 24 * mm],
            )
            style_cmds = [
                ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                ("BOX", (0, 0), (-1, -1), 0.6, _BORDER),
                ("LINEBEFORE", (0, 0), (0, -1), 3, fg),
                ("BACKGROUND", (1, 0), (1, 0), bg),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, 0), 4),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 2),
                ("TOPPADDING", (0, 1), (-1, -1), 2),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 5),
            ]
            for row_idx in range(1, len(card_rows)):
                style_cmds.append(("SPAN", (0, row_idx), (1, row_idx)))
            card.setStyle(TableStyle(style_cmds))
            if req_idx == 0:
                story.append(KeepTogether([*req_heading, card, Spacer(1, 4)]))
            else:
                story.append(KeepTogether([card, Spacer(1, 4)]))
    else:
        story.append(KeepTogether([*req_heading, Paragraph("No requirements recorded.", styles["small"])]))

    _table_base_style = [
        ("BACKGROUND", (0, 0), (-1, 0), _PRIMARY_SOFT),
        ("BOX", (0, 0), (-1, -1), 0.6, _BORDER),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, _BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]

    # 6. Ambiguity Flags
    if payload.ambiguity_flags:
        rows = [
            [
                Paragraph("Term", styles["th"]),
                Paragraph("Source Quote", styles["th"]),
                Paragraph("Why Unclear / Clarification Needed", styles["th"]),
            ]
        ]
        for flag in payload.ambiguity_flags:
            rows.append(
                [
                    Paragraph(f'<b>"{_safe_text(flag.term)}"</b>', styles["body"]),
                    Paragraph(f'"{_safe_text(flag.evidence_quote)}"', styles["quote"]),
                    Paragraph(
                        f"{_safe_text(flag.why_unclear)}<br/>"
                        f'<font color="{_hex(_UNCLEAR_FG)}"><b>Ask:</b> '
                        f"{_safe_text(flag.clarification_needed)}</font>",
                        styles["small"],
                    ),
                ]
            )
        _append_section_with_table(
            story,
            "Vague Wording & Ambiguity Flags",
            rows,
            [28 * mm, 48 * mm, _CONTENT_WIDTH - 76 * mm],
            _table_base_style,
            None,
            styles,
        )

    # 7. Unresolved Decisions
    if payload.unresolved_decisions:
        rows = [
            [
                Paragraph("Priority", styles["th"]),
                Paragraph("Decision", styles["th"]),
                Paragraph("Impact & Suggested Question", styles["th"]),
            ]
        ]
        dec_overrides: dict[int, tuple[int, colors.Color]] = {}
        for idx, dec in enumerate(payload.unresolved_decisions, start=1):
            bg, fg = _status_colors(dec.priority)
            dec_overrides[idx] = (0, bg)
            rows.append(
                [
                    Paragraph(
                        f'<font color="{_hex(fg)}"><b>{dec.priority.upper()}</b></font>',
                        styles["badge"],
                    ),
                    Paragraph(f"<b>{_safe_text(dec.decision)}</b>", styles["body"]),
                    Paragraph(
                        f"{_safe_text(dec.why_it_matters)}<br/>"
                        f'<font color="{_hex(_PRIMARY)}"><b>Ask:</b> '
                        f"{_safe_text(dec.suggested_question)}</font>",
                        styles["small"],
                    ),
                ]
            )
        _append_section_with_table(
            story,
            "Unresolved Decisions",
            rows,
            [20 * mm, 48 * mm, _CONTENT_WIDTH - 68 * mm],
            _table_base_style,
            dec_overrides,
            styles,
        )

    # 8. Deliverables Checklist (heading guaranteed to stay with header + first entry)
    status_legend = Paragraph(
        _safe_text(
            "Status guide: Requirement status indicates how clearly the client specified "
            "the scope. Checklist progress indicates whether the deliverable has been "
            "completed. Project readiness indicates whether enough information is "
            "available to proceed confidently."
        ),
        styles["small"],
    )
    if payload.deliverables_checklist:
        rows = [
            [
                Paragraph("Progress", styles["th"]),
                Paragraph("ID / Spec Status", styles["th"]),
                Paragraph("Deliverable & Detail", styles["th"]),
            ]
        ]
        chk_overrides: dict[int, tuple[int, colors.Color]] = {}
        for idx, item in enumerate(payload.deliverables_checklist, start=1):
            is_done = item.id in completed_set
            mark = "[x]" if is_done else "[ ]"
            progress_text = _checklist_completion_label(is_done)
            mark_color = _CONFIRMED_FG if is_done else _MUTED
            st_bg, st_fg = _status_colors(item.status)
            status_text = _checklist_spec_label(item.status)
            ref = f" · {_safe_text(item.source_requirement_id)}" if item.source_requirement_id else ""
            chk_overrides[idx] = (1, st_bg)
            rows.append(
                [
                    Paragraph(
                        f'<font color="{_hex(mark_color)}"><b>{mark}</b><br/>'
                        f"{_safe_text(progress_text)}</font>",
                        styles["badge"],
                    ),
                    Paragraph(
                        f"<b>{_safe_text(item.id)}</b>{ref}<br/>"
                        f'<font color="{_hex(st_fg)}"><b>{_safe_text(status_text)}</b></font>',
                        styles["small"],
                    ),
                    Paragraph(
                        f"<b>{_safe_text(item.item)}</b><br/>{_safe_text(item.detail)}",
                        styles["small"],
                    ),
                ]
            )
        _append_section_with_table(
            story,
            "Deliverables Checklist",
            rows,
            [22 * mm, 42 * mm, _CONTENT_WIDTH - 64 * mm],
            _table_base_style,
            chk_overrides,
            styles,
            intro=status_legend,
        )
    else:
        story.append(
            KeepTogether(
                [
                    *_section_heading("Deliverables Checklist", styles),
                    status_legend,
                    Spacer(1, 4),
                    Paragraph("No checklist items generated.", styles["small"]),
                ]
            )
        )

    # 9. Client Clarification Questions
    if payload.client_questions:
        rows = [
            [
                Paragraph("Priority", styles["th"]),
                Paragraph("ID", styles["th"]),
                Paragraph("Question & Reason", styles["th"]),
            ]
        ]
        q_overrides: dict[int, tuple[int, colors.Color]] = {}
        for idx, q in enumerate(payload.client_questions, start=1):
            bg, fg = _status_colors(q.priority)
            q_overrides[idx] = (0, bg)
            rows.append(
                [
                    Paragraph(
                        f'<font color="{_hex(fg)}"><b>{q.priority.upper()}</b></font>',
                        styles["badge"],
                    ),
                    Paragraph(f"<b>{_safe_text(q.id)}</b>", styles["small"]),
                    Paragraph(
                        f"<b>{_safe_text(q.question)}</b><br/>"
                        f'<font color="{_hex(_MUTED)}">{_safe_text(q.reason)}</font>',
                        styles["small"],
                    ),
                ]
            )
        _append_section_with_table(
            story,
            "Client Clarification Questions",
            rows,
            [20 * mm, 16 * mm, _CONTENT_WIDTH - 36 * mm],
            _table_base_style,
            q_overrides,
            styles,
        )
    else:
        story.append(
            KeepTogether(
                [
                    *_section_heading("Client Clarification Questions", styles),
                    Paragraph("No clarification questions generated.", styles["small"]),
                ]
            )
        )

    # 9b. Acceptance Criteria (optional two-tier section; omitted when empty)
    explicit_ac = [ac for ac in payload.acceptance_criteria if ac.basis == "explicit"]
    suggested_ac = [ac for ac in payload.acceptance_criteria if ac.basis == "suggested"]
    if explicit_ac:
        rows = [
            [
                Paragraph("ID / Basis", styles["th"]),
                Paragraph("Criterion & Evidence Quote", styles["th"]),
            ]
        ]
        ac_overrides: dict[int, tuple[int, colors.Color]] = {}
        row_idx = 1
        for ac in explicit_ac:
            ref = f" · {_safe_text(ac.source_requirement_id)}" if ac.source_requirement_id else ""
            chunks = _chunk_long_text(ac.criterion)
            for part_idx, chunk in enumerate(chunks):
                ac_overrides[row_idx] = (0, _CONFIRMED_BG)
                if part_idx == 0:
                    quote_html = (
                        f'<br/><font color="{_hex(_MUTED)}"><i>Evidence: '
                        f'"{_safe_text(ac.evidence_quote)}"</i></font>'
                        if ac.evidence_quote
                        else ""
                    )
                    rows.append(
                        [
                            Paragraph(
                                f"<b>{_safe_text(ac.id)}</b>{ref}<br/>"
                                f'<font color="{_hex(_CONFIRMED_FG)}"><b>Explicit</b></font>',
                                styles["small"],
                            ),
                            Paragraph(f"<b>{_safe_text(chunk)}</b>{quote_html}", styles["small"]),
                        ]
                    )
                else:
                    rows.append(
                        [
                            Paragraph(
                                f'<font color="{_hex(_MUTED)}">{_safe_text(ac.id)} (cont.)</font>',
                                styles["small"],
                            ),
                            Paragraph(_safe_text(chunk), styles["small"]),
                        ]
                    )
                row_idx += 1
        _append_section_with_table(
            story,
            "Evidence-Supported Acceptance Criteria",
            rows,
            [38 * mm, _CONTENT_WIDTH - 38 * mm],
            _table_base_style,
            ac_overrides,
            styles,
        )

    if suggested_ac:
        suggested_intro = Paragraph(
            _safe_text(
                "Suggested proposals only. These criteria require client confirmation "
                "and are not approved commitments or confirmed scope."
            ),
            styles["small"],
        )
        rows = [
            [
                Paragraph("ID / Status", styles["th"]),
                Paragraph("Proposed Criterion (Needs Confirmation)", styles["th"]),
            ]
        ]
        sug_overrides: dict[int, tuple[int, colors.Color]] = {}
        row_idx = 1
        for ac in suggested_ac:
            chunks = _chunk_long_text(ac.criterion)
            for part_idx, chunk in enumerate(chunks):
                sug_overrides[row_idx] = (0, _SURFACE)
                if part_idx == 0:
                    rows.append(
                        [
                            Paragraph(
                                f"<b>{_safe_text(ac.id)}</b><br/>"
                                f'<font color="{_hex(_MUTED)}"><b>Needs confirmation</b></font>',
                                styles["small"],
                            ),
                            Paragraph(_safe_text(chunk), styles["small"]),
                        ]
                    )
                else:
                    rows.append(
                        [
                            Paragraph(
                                f'<font color="{_hex(_MUTED)}">{_safe_text(ac.id)} (cont.)</font>',
                                styles["small"],
                            ),
                            Paragraph(_safe_text(chunk), styles["small"]),
                        ]
                    )
                row_idx += 1
        _append_section_with_table(
            story,
            "Suggested Acceptance Criteria (Requires Client Confirmation)",
            rows,
            [40 * mm, _CONTENT_WIDTH - 40 * mm],
            _table_base_style,
            sug_overrides,
            styles,
            intro=suggested_intro,
        )

    # 10. Client Clarification Responses (optional; omitted when empty)
    if payload.clarification_responses:
        clarification_intro = Paragraph(
            _safe_text(
                "Client-provided responses recorded independently from the original "
                "AI analysis. These answers are not AI-verified evidence and do not "
                "alter original requirements, evidence quotes, or ambiguity flags."
            ),
            styles["small"],
        )
        rows = [
            [
                Paragraph("Status", styles["th"]),
                Paragraph("Decision ID", styles["th"]),
                Paragraph("Question & Client-Provided Answer", styles["th"]),
            ]
        ]
        clr_overrides: dict[int, tuple[int, colors.Color]] = {}
        row_idx = 1
        for item in payload.clarification_responses:
            answer_raw = (item.answer or "").strip()
            # Never display RESOLVED without a recorded client answer.
            is_resolved = item.status == "resolved" and bool(answer_raw)
            status_label = "RESOLVED" if is_resolved else "PENDING"
            bg, fg = (
                (_CONFIRMED_BG, _CONFIRMED_FG)
                if is_resolved
                else (_UNCLEAR_BG, _UNCLEAR_FG)
            )
            updated_label = _format_updated_at(item.updated_at)
            id_html = f"<b>{_safe_text(item.decision_id)}</b>"
            if updated_label:
                id_html += (
                    f'<br/><font color="{_hex(_MUTED)}">'
                    f"Updated: {_safe_text(updated_label)}</font>"
                )

            answer_chunks = (
                _chunk_long_text(answer_raw)
                if answer_raw
                else ["No client answer recorded yet."]
            )
            for part_idx, chunk in enumerate(answer_chunks):
                clr_overrides[row_idx] = (0, bg)
                if part_idx == 0:
                    answer_html = (
                        f"<b>{_safe_text(item.question)}</b><br/>"
                        f'<font color="{_hex(_MUTED)}"><b>Client answer:</b></font> '
                        f"{_safe_text(chunk)}"
                    )
                    rows.append(
                        [
                            Paragraph(
                                f'<font color="{_hex(fg)}"><b>{status_label}</b></font>',
                                styles["badge"],
                            ),
                            Paragraph(id_html, styles["small"]),
                            Paragraph(answer_html, styles["small"]),
                        ]
                    )
                else:
                    rows.append(
                        [
                            Paragraph(
                                f'<font color="{_hex(_MUTED)}">cont.</font>',
                                styles["badge"],
                            ),
                            Paragraph(
                                f'<font color="{_hex(_MUTED)}">{_safe_text(item.decision_id)}</font>',
                                styles["small"],
                            ),
                            Paragraph(_safe_text(chunk), styles["small"]),
                        ]
                    )
                row_idx += 1

        _append_section_with_table(
            story,
            "Client Clarification Responses",
            rows,
            [21 * mm, 33 * mm, _CONTENT_WIDTH - 54 * mm],
            _table_base_style,
            clr_overrides,
            styles,
            intro=clarification_intro,
        )

    # 11. Disclaimer box
    story.append(Spacer(1, 10))
    disclaimer = Table(
        [[Paragraph(_safe_text(payload.analysis_note), styles["small"])]],
        colWidths=[_CONTENT_WIDTH],
    )
    disclaimer.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _SURFACE),
                ("BOX", (0, 0), (-1, -1), 0.5, _BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(disclaimer)

    footer_note = payload.analysis_note
    doc.build(
        story,
        canvasmaker=lambda *args, **kwargs: _NumberedCanvas(
            *args, footer_note=footer_note, **kwargs
        ),
    )
    return buffer.getvalue()
