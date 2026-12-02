"""Printable assessment copies and unassigned continuation sheets."""
from dataclasses import dataclass
from io import BytesIO
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from xml.sax.saxutils import escape, quoteattr

import pypdfium2 as pdfium
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

from .pdf import BOLD_FONT, FONT, MATH_DELIMITERS, _formula_flowable, _inline_scalar, _paragraph, _register_fonts
from .repository import Assessment


PAGE_W, PAGE_H = A4
LEFT, BOTTOM = 42, 48
TOP = PAGE_H - 122
WIDTH = PAGE_W - 2 * LEFT
GRID = 5 * mm
SHORT_ROWS = 16
LONG_ROWS = math.ceil(PAGE_H / (2 * GRID))
QR_EDGE = 84
QR_PREFIX = "SN1:"


@dataclass(frozen=True)
class PaperPage:
    id: UUID
    copy_number: int | None
    variant_number: int | None
    number: int
    task_numbers: tuple[int, ...]

    @property
    def short_code(self):
        return self.id.hex[:10].upper()


def _render_header(canvas: Canvas, page: PaperPage, total: int):
    canvas.setFillColor(colors.black)
    canvas.setFont(BOLD_FONT, 12.5)
    line = ("Дополнительный лист" if page.copy_number is None else
            f"Вариант {page.variant_number}   ·   Лист {page.number} из {total}")
    canvas.drawString(LEFT, PAGE_H - 57, line)
    canvas.setFont(BOLD_FONT, 11)
    canvas.drawString(LEFT, PAGE_H - 91, "Код ученика")
    for index in range(4):
        canvas.rect(LEFT + 92 + index * 19, PAGE_H - 97, 17, 20)
    if page.copy_number is None:
        canvas.drawString(LEFT + 181, PAGE_H - 91, "Задание №")
        for index in range(2):
            canvas.rect(LEFT + 247 + index * 19, PAGE_H - 97, 17, 20)
        canvas.drawString(LEFT + 292, PAGE_H - 91, "Часть №")
        for index in range(2):
            canvas.rect(LEFT + 344 + index * 19, PAGE_H - 97, 17, 20)
    widget = QrCodeWidget(QR_PREFIX + page.id.hex, barLevel="Q", barBorder=4)
    x0, y0, x1, y1 = widget.getBounds()
    scale = QR_EDGE / (x1 - x0)
    drawing = Drawing(QR_EDGE, QR_EDGE, transform=[scale, 0, 0, scale, -x0 * scale, -y0 * scale])
    drawing.add(widget)
    x = PAGE_W - LEFT - QR_EDGE
    renderPDF.draw(drawing, canvas, x, PAGE_H - 107)
    canvas.setFont(FONT, 8.5)
    canvas.drawCentredString(x + QR_EDGE / 2, PAGE_H - 116, page.short_code)
    canvas.line(LEFT, TOP - 5, PAGE_W - LEFT, TOP - 5)


def _grid(canvas: Canvas, top: float, count: int):
    canvas.setStrokeColor(colors.HexColor("#aeaeae"))
    canvas.setLineWidth(0.45)
    columns = int(WIDTH // GRID)
    right = LEFT + columns * GRID
    for row in range(count + 1):
        y = top - row * GRID
        canvas.line(LEFT, y, right, y)
    for column in range(columns + 1):
        x = LEFT + column * GRID
        canvas.line(x, top, x, top - count * GRID)
    canvas.setStrokeColor(colors.black)
    canvas.setLineWidth(0.8)


def _footer(canvas: Canvas, page: PaperPage):
    canvas.setFont(FONT, 8.5)
    instruction = ("Если продолжение на одном листе, укажите часть 1." if page.copy_number is None else
                   "Если места мало, попросите дополнительный лист.")
    canvas.drawString(LEFT, 29, instruction)


def _inline_image(formula: Drawing, directory: Path) -> str:
    # A 432 DPI inline image works inside a wrapping paragraph. Larger formulas stay vector.
    content = BytesIO()
    canvas = Canvas(content, pagesize=(formula.width + 2, formula.height + 2))
    formula.drawOn(canvas, 1, 1)
    canvas.showPage()
    canvas.save()
    document = pdfium.PdfDocument(content.getvalue())
    try:
        page = document[0]
        try:
            bitmap = page.render(scale=6)
            try:
                path = directory / f"{uuid4().hex}.png"
                bitmap.to_pil().save(path)
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        document.close()
    return (f'<img src={quoteattr(path.as_posix())} width="{formula.width + 2:.2f}" '
            f'height="{formula.height + 2:.2f}" valign="middle"/>')


def _condition_blocks(number, text, style, directory):
    text = MATH_DELIMITERS.sub(_inline_scalar, text)
    elements = []
    prefix = f"{number}. "
    end = 0
    for match in MATH_DELIMITERS.finditer(text):
        lead = text[end:match.start()]
        prefix += escape(lead).replace("\n", "<br/>")
        latex = next(group for group in match.groups() if group is not None)
        formula = _formula_flowable(latex, style)
        end = match.end()
        trailing = text[end:].strip()
        inline = (not match[0].startswith(("$$", r"\[")) and isinstance(formula, Drawing)
                  and formula.width < 120 and formula.height < 18 and len(trailing) > 2)
        if inline:
            prefix += _inline_image(formula, directory)
        else:
            if prefix.strip():
                elements.append(Paragraph(prefix, style))
            punctuation = re.match(r"[.,:;](?=\s|$)", text[end:])
            if punctuation:
                formula = _formula_flowable(latex + punctuation[0], style)
                end += punctuation.end()
            elements.append(formula)
            prefix = ""
    prefix += escape(text[end:]).replace("\n", "<br/>")
    if prefix.strip():
        elements.append(Paragraph(prefix, style))
    return elements


def _sized_blocks(elements, space):
    for item in elements:
        _, height = item.wrap(WIDTH, space)
        if isinstance(item, Paragraph):
            while height > space - 4:
                part, item = item.split(WIDTH, space - 4)
                yield part, part.wrap(WIDTH, space)[1] + 4
                _, height = item.wrap(WIDTH, space)
        elif isinstance(item, Drawing) and height > space - 4:
            scale = (space - 4) / height
            item.scale(scale, scale)
            item.width *= scale
            item.height = height = space - 4
        yield item, height + 4


def _layout(tasks, directory):
    style = ParagraphStyle("PaperBody", fontName=FONT, fontSize=12, leading=16, splitLongWords=True)
    pages = [[]]
    space = TOP - 18 - BOTTOM
    remaining = space
    for number, task in enumerate(tasks, start=1):
        sized = list(_sized_blocks(_condition_blocks(number, task.condition, style, directory), space))
        condition_height = sum(height for _, height in sized)
        complex_task = len(task.condition) > 180 or bool(re.search(r"\\(?:int|iint|sqrt|begin|sum)\b", task.condition))
        rules = LONG_ROWS if complex_task else SHORT_ROWS
        minimum = GRID * rules + 14
        if pages[-1] and condition_height + minimum > remaining:
            pages.append([])
            remaining = space
        # A long condition can span pages. Every piece retains its task number in the manifest.
        used = []
        for item, height in sized:
            if used and remaining < height:
                pages[-1].append((number, used, 0))
                pages.append([])
                remaining = space
                used = []
            used.append((item, height))
            remaining -= height
        if remaining < minimum:
            pages[-1].append((number, used, 0))
            pages.append([])
            remaining = space
            label = _paragraph(f"Задание {number}. Место для решения", style)
            used = list(_sized_blocks([label], space))
            remaining -= used[0][1]
        pages[-1].append((number, used, rules))
        remaining -= minimum
    return pages


def render_papers(assessment: Assessment, copies: int, spares: int) -> tuple[bytes, bytes | None, list[PaperPage]]:
    _register_fonts()
    with TemporaryDirectory(prefix="smartnote-formulas-") as directory:
        return _render_papers(assessment, copies, spares, Path(directory))


def _render_papers(assessment, copies, spares, directory):
    output = BytesIO()
    canvas = Canvas(output, pagesize=A4, pageCompression=1)
    canvas.setTitle(assessment.plan.title)
    layouts = {variant.number: _layout(variant.tasks, directory) for variant in assessment.variants}
    manifest = []
    for copy_number in range(1, copies + 1):
        variant = assessment.variants[(copy_number - 1) % len(assessment.variants)]
        layout = layouts[variant.number]
        for number, blocks in enumerate(layout, start=1):
            page = PaperPage(uuid4(), copy_number, variant.number, number, tuple(dict.fromkeys(n for n, _, _ in blocks)))
            manifest.append(page)
            _render_header(canvas, page, len(layout))
            y = TOP - 18
            used = sum(sum(height for _, height in items) + (rules * GRID + 14 if rules else 0)
                       for _, items, rules in blocks)
            room = sum(bool(rules) for _, _, rules in blocks)
            extra, remainder = divmod(max(0, int((TOP - 18 - BOTTOM - used) // GRID)), max(room, 1))
            for _, items, rules in blocks:
                for item, height in items:
                    item.drawOn(canvas, LEFT, y - height + 4)
                    y -= height
                if rules:
                    rules += extra + (1 if remainder else 0)
                    remainder = max(0, remainder - 1)
                    _grid(canvas, y, rules)
                    y -= rules * GRID + 14
            _footer(canvas, page)
            canvas.showPage()
    canvas.save()
    spare_pdf, extra_pages = render_spares(spares) if spares else (None, [])
    manifest.extend(extra_pages)
    return output.getvalue(), spare_pdf, manifest


def render_spares(count: int, offset: int = 0):
    _register_fonts()
    extra = BytesIO()
    canvas = Canvas(extra, pagesize=A4, pageCompression=1)
    pages = []
    for number in range(offset + 1, offset + count + 1):
        page = PaperPage(uuid4(), None, None, number, ())
        pages.append(page)
        _render_header(canvas, page, count)
        _grid(canvas, TOP - 14, int((TOP - BOTTOM - 14) // GRID))
        _footer(canvas, page)
        canvas.showPage()
    canvas.save()
    return extra.getvalue(), pages
