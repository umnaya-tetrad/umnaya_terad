from __future__ import annotations

import logging
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from xml.sax.saxutils import escape

import ziamath
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
)
from svglib.svglib import svg2rlg

if TYPE_CHECKING:
    from .repository import Assessment


PdfDocument = Literal["student", "key"]
MARGIN = 18 * mm
FONT = "AssessmentRegular"
BOLD_FONT = "AssessmentBold"
MATH_DELIMITERS = re.compile(
    r"\$\$(.+?)\$\$|\$(.+?)\$|\\\((.+?)\\\)|\\\[(.+?)\\\]",
    re.DOTALL,
)
EQUATION_ONLY = re.compile(r"Решите уравнение\s+\$([^$]+)\$\.?")
FORMULA_ONLY = re.compile(r"\$([^$]+)\$\.?")
logger = logging.getLogger(__name__)

# SVG 1 uses references understood by our vector PDF converter.
ziamath.config.svg2 = False


@lru_cache(maxsize=1)
def _register_fonts() -> None:
    font_candidates = (
        (Path("/usr/share/fonts/truetype/dejavu"), "DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
        (Path("C:/Windows/Fonts"), "arial.ttf", "arialbd.ttf"),
        (Path("/System/Library/Fonts/Supplemental"), "Arial.ttf", "Arial Bold.ttf"),
    )
    for folder, regular, bold in font_candidates:
        if (folder / regular).is_file() and (folder / bold).is_file():
            pdfmetrics.registerFont(TTFont(FONT, str(folder / regular)))
            pdfmetrics.registerFont(TTFont(BOLD_FONT, str(folder / bold)))
            return
    raise RuntimeError("The PDF renderer needs the Cyrillic DejaVu Sans or Arial fonts.")


def _paragraph(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(text).replace("\n", "<br/>"), style)


def _formula_flowable(latex: str, style: ParagraphStyle):
    try:
        svg = ziamath.Latex(latex, size=style.fontSize + 2).svg()
        drawing = svg2rlg(BytesIO(svg.encode("utf-8")))
    except Exception as error:
        # The LaTeX parser raises distinct exceptions for incomplete commands.
        logger.info("Assessment PDF used formula text fallback (%s)", type(error).__name__)
        drawing = None
    if drawing is None:
        return _paragraph(latex, style)
    max_width = A4[0] - 2 * MARGIN - 36
    scale = min(1.0, max_width / max(drawing.width, 1))
    if scale < 1:
        drawing.scale(scale, scale)
        drawing.width *= scale
        drawing.height *= scale
    drawing.hAlign = "LEFT"
    return drawing


def _inline_scalar(match: re.Match[str]) -> str:
    value = next(group for group in match.groups() if group is not None).strip()
    if re.fullmatch(r"[+\-−]?\d+(?:[.,]\d+)?", value):
        return value.replace("-", "−")
    return match[0]


def _task_flowables(number: int, text: str, style: ParagraphStyle) -> list:
    text = MATH_DELIMITERS.sub(_inline_scalar, text)
    items = []
    prefix = f"{number}. "
    end = 0
    for match in MATH_DELIMITERS.finditer(text):
        lead = (prefix + text[end:match.start()]).strip()
        if lead:
            items.append(_paragraph(lead, style))
        prefix = ""
        latex = next(group for group in match.groups() if group is not None)
        end = match.end()
        punctuation = re.match(r"\s*([.,:;])(?=\s|$)", text[end:])
        if punctuation:
            latex += punctuation[1]
            end += punctuation.end()
        items.append(_formula_flowable(latex, style))
    tail = (prefix + text[end:]).strip()
    if tail:
        items.append(_paragraph(tail, style))
    items.append(Spacer(1, 8))
    return items


def _compact_row(number: int, latex: str, style: ParagraphStyle) -> Table:
    return Table(
        [[_paragraph(f"{number}.", style), _formula_flowable(latex, style)]],
        colWidths=[26, A4[0] - 2 * MARGIN - 40],
        hAlign="LEFT",
        style=[
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ],
    )


def render_pdf(assessment: Assessment, document: PdfDocument) -> bytes:
    _register_fonts()
    output = BytesIO()
    pdf = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
        title=assessment.plan.title,
        author="Умная тетрадь",
        pageCompression=1,
    )
    title = ParagraphStyle("assessment-title", fontName=BOLD_FONT, fontSize=20, leading=24, spaceAfter=12)
    subtitle = ParagraphStyle("assessment-subtitle", fontName=FONT, fontSize=11, leading=15, spaceAfter=16)
    heading = ParagraphStyle("assessment-variant", fontName=BOLD_FONT, fontSize=15, leading=19, spaceAfter=10)
    body = ParagraphStyle("assessment-task", fontName=FONT, fontSize=13, leading=18, spaceAfter=3)
    key_body = ParagraphStyle("assessment-answer", parent=body, fontSize=11, leading=15)
    compact_body = ParagraphStyle("assessment-compact", parent=body, fontSize=12, leading=15)
    story = []
    if document == "key":
        story.append(_paragraph(f"Ответы · {assessment.plan.title}", title))
    for variant in assessment.variants:
        key_group = []
        compact_formulas = None
        compact_style = key_body
        if document == "student":
            if story:
                story.append(PageBreak())
            story.extend([
                _paragraph(assessment.plan.title, title),
                _paragraph(
                    f"{assessment.plan.request.grade} класс · {assessment.plan.request.duration_minutes} мин",
                    subtitle,
                ),
            ])
            if len(variant.tasks) >= 16:
                matches = [EQUATION_ONLY.fullmatch(task.condition.strip()) for task in variant.tasks]
                if all(matches):
                    compact_formulas = [match[1] for match in matches]
                    compact_style = compact_body
        else:
            matches = [FORMULA_ONLY.fullmatch(task.answer.strip()) for task in variant.tasks]
            if all(matches):
                compact_formulas = [match[1] for match in matches]
        for number, task in enumerate(variant.tasks, start=1):
            if compact_formulas is None:
                group = _task_flowables(
                    number,
                    task.condition if document == "student" else task.answer,
                    body if document == "student" else key_body,
                )
            else:
                group = [_compact_row(number, compact_formulas[number - 1], compact_style)]
                if number == 1 and document == "student":
                    group.insert(0, _paragraph("Решите уравнения", body))
            if number == 1:
                group.insert(0, _paragraph(f"Вариант {variant.number}", heading))
            if document == "key":
                key_group.extend(group)
            else:
                story.append(KeepTogether(group))
        if document == "key":
            story.append(KeepTogether([*key_group, Spacer(1, 8)]))

    def page_footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(FONT, 9)
        canvas.setFillColor(colors.HexColor("#444444"))
        canvas.drawRightString(A4[0] - MARGIN, 10 * mm, str(doc.page))
        canvas.restoreState()

    pdf.build(story, onFirstPage=page_footer, onLaterPages=page_footer)
    return output.getvalue()
