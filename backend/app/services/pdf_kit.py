"""The look that all PDF files of the app share: colors, text styles, page frame and the building blocks."""
import io
import logging
import re
import unicodedata
from datetime import datetime
from typing import Any, Iterable
from xml.sax.saxutils import escape

from PIL import Image as Picture
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import BaseDocTemplate, CondPageBreak, Flowable, Frame, Image, KeepTogether, PageTemplate, Paragraph, Spacer, Table

from app.services.evidence_files import stored_file

logger = logging.getLogger(__name__)

BRAND = "WebTester AI"
MARGIN = 18 * mm
WIDTH = A4[0] - 2 * MARGIN

INK, TEXT, MUTED = colors.HexColor("#1B1B1A"), colors.HexColor("#3B3B37"), colors.HexColor("#6B6B65")
LINE, PAPER, TEAL = colors.HexColor("#E4E4DF"), colors.HexColor("#F8F8F5"), colors.HexColor("#1F6B68")
GREEN, RED, AMBER = colors.HexColor("#15803D"), colors.HexColor("#B91C1C"), colors.HexColor("#B45309")
VIOLET, BLUE, GREY = colors.HexColor("#7E22CE"), colors.HexColor("#1D4ED8"), colors.HexColor("#64748B")
OLIVE, STONE = colors.HexColor("#65A30D"), colors.HexColor("#C4C4BC")
# The background behind a word in that color.
_TINT = {
    GREEN: "#DCFCE7", RED: "#FEE2E2", AMBER: "#FEF3C7", VIOLET: "#F3E8FF", BLUE: "#DBEAFE", GREY: "#F1F5F9", OLIVE: "#ECFCCB",
    TEAL: "#DBECEA",
}

BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=13, textColor=TEXT)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=8, leading=11, textColor=MUTED)
LABEL = ParagraphStyle("label", parent=BODY, fontName="Helvetica-Bold", fontSize=7.5, leading=11, textColor=MUTED)
STRONG = ParagraphStyle("strong", parent=BODY, fontName="Helvetica-Bold", textColor=INK)
ITEM = ParagraphStyle("item", parent=STRONG, fontSize=11, leading=14.5)
CODE = ParagraphStyle("code", parent=BODY, fontName="Courier", fontSize=7.5, leading=10.5, textColor=MUTED)
TITLE = ParagraphStyle("title", parent=BODY, fontName="Times-Roman", fontSize=27, leading=32, textColor=INK)
LEAD = ParagraphStyle("lead", parent=TITLE, fontSize=17, leading=22)
HEADING = ParagraphStyle("heading", parent=TITLE, fontSize=17, leading=22, spaceBefore=18, spaceAfter=7)


def western(text: str) -> str:
    """The fonts inside every PDF reader know western letters only. Words in other letters, such as Arabic, are named as such."""

    def known(char: str) -> str:
        try:
            char.encode("cp1252")
            return char
        except UnicodeEncodeError:
            kind = unicodedata.category(char)
            if kind[0] in "LM":
                return "\0"
            return str(unicodedata.digit(char)) if kind == "Nd" else " " if kind == "Zs" else ""

    shown = "".join(known(char) for char in text.replace("→", "->").replace("\0", ""))
    return re.sub(r"\0(?:[^\w<>(]*\0)*", "(text in another alphabet)", shown)


def safe(text: Any, limit: int = 0) -> str:
    """Ready for a Paragraph."""
    words = western(str("" if text is None else text))
    if limit and len(words) > limit:
        words = words[:limit].rstrip() + "…"
    return escape(words)


def plain_title(title: str) -> str:
    """Without the codes in front, such as "[ui_assertion_failure] [FE-001]"."""
    return re.sub(r"^(?:\s*\[[A-Za-z_]+(?:-\d+)?\])+\s*", "", title) or title


def when(moment: datetime | None) -> str:
    return f"{moment.day} {moment:%B %Y, %H:%M} UTC" if moment else "Not recorded"


def how_long(ms: int | None) -> str:
    if ms is None:
        return "-"
    if ms < 1000:
        return f"{ms} ms"
    seconds = ms / 1000
    if seconds < 59.95:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min {rest} s"


def count(number: int, one: str, many: str | None = None) -> str:
    return f"{number} {one if number == 1 else many or one + 's'}"


class Badge(Flowable):
    """A short word on a tinted pill."""

    def __init__(self, word: str, color: Any) -> None:
        super().__init__()
        self.word, self.color = word, color
        self.width, self.height = stringWidth(word, "Helvetica-Bold", 7.5) + 12, 13

    def wrap(self, *_: Any) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        self.canv.setFillColor(colors.HexColor(_TINT[self.color]))
        self.canv.roundRect(0, 0, self.width, self.height, 4, stroke=0, fill=1)
        self.canv.setFillColor(self.color)
        self.canv.setFont("Helvetica-Bold", 7.5)
        self.canv.drawString(6, 3.9, self.word)


class Sign(Flowable):
    """A small tick or cross."""

    def __init__(self, good: bool) -> None:
        super().__init__()
        self.good, self.width, self.height = good, 8, 11

    def wrap(self, *_: Any) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        self.canv.setStrokeColor(GREEN if self.good else RED)
        self.canv.setLineWidth(1.4)
        self.canv.setLineCap(1)
        self.canv.lines([(0.5, 4, 2.7, 1.7), (2.7, 1.7, 7, 6.7)] if self.good else [(1, 1.5, 6, 6.5), (1, 6.5, 6, 1.5)])


class Bar(Flowable):
    """Parts of a whole in one line, and below it what each color stands for."""

    def __init__(self, parts: Iterable[tuple[str, int, Any]], width: float) -> None:
        super().__init__()
        self.parts, self.width = [p for p in parts if p[1] > 0], width
        self.rows: list[list[tuple[str, str, Any, float]]] = [[]]
        x = 0.0
        for name, number, color in self.parts:
            needed = 12 + stringWidth(f"{number} ", "Helvetica-Bold", 8.5) + stringWidth(name, "Helvetica", 8.5) + 14
            if x + needed > width and self.rows[-1]:
                self.rows.append([])
                x = 0
            self.rows[-1].append((name, str(number), color, x))
            x += needed
        self.height = 20 + 13 * len(self.rows)

    def wrap(self, *_: Any) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        c, top = self.canv, self.height - 9
        c.saveState()
        outline = c.beginPath()
        outline.roundRect(0, top, self.width, 9, 4.5)
        c.clipPath(outline, stroke=0)
        c.setFillColor(LINE)
        c.rect(0, top, self.width, 9, stroke=0, fill=1)
        x, total = 0.0, sum(number for _, number, _ in self.parts)
        for place, (_, number, color) in enumerate(self.parts):
            share = self.width * number / total
            c.setFillColor(color)
            c.rect(x, top, share - (1.5 if place < len(self.parts) - 1 else 0), 9, stroke=0, fill=1)
            x += share
        c.restoreState()
        for line, row in enumerate(self.rows):
            y = top - 17 - 13 * line
            for name, number, color, x in row:
                c.setFillColor(color)
                c.circle(x + 3, y + 3, 3, stroke=0, fill=1)
                c.setFillColor(INK)
                c.setFont("Helvetica-Bold", 8.5)
                c.drawString(x + 11, y, number)
                c.setFillColor(MUTED)
                c.setFont("Helvetica", 8.5)
                c.drawString(x + 11 + stringWidth(f"{number} ", "Helvetica-Bold", 8.5), y, name)


def heading(text: str, note: str = "") -> list[Flowable]:
    """It never stands alone at the end of a page."""
    return [CondPageBreak(45 * mm), Paragraph(safe(text), HEADING), *([Paragraph(safe(note), BODY), Spacer(1, 6)] if note else [])]


def card(content: list[Any], *, width: float = WIDTH, background: Any = PAPER, edge: Any = LINE, pad: float = 12) -> Table:
    return Table([[content]], colWidths=[width], style=[
        ("BACKGROUND", (0, 0), (-1, -1), background), ("BOX", (0, 0), (-1, -1), 0.6, edge), ("ROUNDEDCORNERS", [6] * 4),
        ("LEFTPADDING", (0, 0), (-1, -1), pad), ("RIGHTPADDING", (0, 0), (-1, -1), pad),
        ("TOPPADDING", (0, 0), (-1, -1), pad - 2), ("BOTTOMPADDING", (0, 0), (-1, -1), pad),
    ])


def figures(numbers: list[tuple[str, Any, Any]], width: float = WIDTH) -> Table:
    """Key numbers next to each other: what it is, the number, its color."""
    value = ParagraphStyle("value", parent=LEAD, fontSize=19, leading=23)
    cells = [[Paragraph(safe(number), ParagraphStyle("v", parent=value, textColor=color)), Paragraph(safe(name), SMALL)] for name, number, color in numbers]
    return Table([cells], colWidths=[width / len(cells)] * len(cells), style=[
        ("BOX", (0, 0), (-1, -1), 0.6, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.6, LINE), ("ROUNDEDCORNERS", [6] * 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 11), ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 9), ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ])


def facts(pairs: list[tuple[str, Any]], width: float = WIDTH) -> Table:
    """Names and values in two columns."""
    cells = [[Paragraph(safe(name), SMALL), Paragraph(safe(value), BODY)] for name, value in pairs]
    if len(cells) % 2:
        cells.append(["", ""])
    rows = [cells[i] + cells[i + 1] for i in range(0, len(cells), 2)]
    return Table(rows, colWidths=[width * part for part in (0.14, 0.38, 0.14, 0.34)], style=[
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ])


def listing(head: list[str], rows: list[list[Any]], widths: list[float]) -> Table:
    """A table whose head is repeated on every page."""
    total = sum(widths)
    return Table(
        [[Paragraph(safe(name), LABEL) for name in head], *rows], colWidths=[WIDTH * w / total for w in widths], repeatRows=1,
        style=[
            ("LINEBELOW", (0, 0), (-1, 0), 0.9, INK), ("LINEBELOW", (0, 1), (-1, -1), 0.5, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ],
    )


def item_head(badges: list[Badge], title: str, about: list[str]) -> list[Flowable]:
    """The begin of one problem: a thin line, its badges, its name and where it is."""
    row = Table([badges], colWidths=[b.width + 5 for b in badges], hAlign="LEFT", style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])
    line = Table([[""]], colWidths=[WIDTH], rowHeights=[10], style=[("LINEABOVE", (0, 0), (-1, 0), 0.6, LINE)])
    return [Spacer(1, 12), line, row, Paragraph(safe(title, 300), ITEM), Paragraph("  ·  ".join(safe(a, 200) for a in about if a), SMALL), Spacer(1, 5)]


def compared(expected: Any, actual: Any, limit: int = 400) -> Table:
    """What should have happened next to what did."""
    half = WIDTH / 2
    return Table(
        [[[Paragraph("EXPECTED", LABEL), Paragraph(safe(expected or "Not described", limit), BODY)], [Paragraph("WHAT HAPPENED INSTEAD", LABEL), Paragraph(safe(actual or "Not recorded", limit), BODY)]]],
        colWidths=[half, half], style=[
            ("BACKGROUND", (0, 0), (-1, -1), PAPER), ("BOX", (0, 0), (-1, -1), 0.6, LINE), ("LINEAFTER", (0, 0), (0, 0), 0.6, LINE), ("ROUNDEDCORNERS", [6] * 4),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ],
    )


def fix_box(fix: str | None, places: str | None = None, *, label: str = "SUGGESTED FIX") -> list[Flowable]:
    if not fix and not places:
        return []
    text = safe(fix, 1500)
    if " 1. " in text and " 2. " in text:  # numbered steps: each on a line of its own
        text = re.sub(r" (?=\d\. )", "<br/>", text)
    lines = [Paragraph(label, ParagraphStyle("fix", parent=LABEL, textColor=TEAL)), Paragraph(text, BODY)]
    if places:
        lines.append(Paragraph(f"In the code: {safe(places, 400)}", CODE))
    return [Spacer(1, 6), card(lines, background=colors.HexColor("#EEF6F5"), edge=colors.HexColor("#B9D9D6"), pad=10)]


def screenshot(path: str, width: float, *, tallest: float = 0.52) -> Flowable | None:
    """A saved picture, small enough to send around. Of a long page only the top. None when it cannot be read."""
    file = stored_file(path)
    if file is None:
        return None
    try:
        with Picture.open(file) as opened:
            shown = opened.crop((0, 0, opened.width, min(opened.height, int(opened.width * tallest)))).convert("RGB")
        shown.thumbnail((1100, 1100))
        small = io.BytesIO()
        shown.save(small, "JPEG", quality=78, optimize=True)
    except Exception as exc:  # noqa: BLE001 - a broken picture is no reason to have no report
        logger.warning("A screenshot was left out of a PDF: %s", type(exc).__name__)
        return None
    small.seek(0)
    picture = Image(small, width=width - 2, height=(width - 2) * shown.height / shown.width)
    return Table([[picture]], colWidths=[width], style=[("BOX", (0, 0), (-1, -1), 0.6, LINE), *((side, (0, 0), (-1, -1), 1) for side in ("LEFTPADDING", "RIGHTPADDING", "TOPPADDING", "BOTTOMPADDING"))])


def title_block(kind: str, name: str, address: str) -> list[Flowable]:
    return [Paragraph(safe(kind.upper()), ParagraphStyle("kind", parent=LABEL, textColor=TEAL)), Paragraph(safe(name, 120), TITLE), Paragraph(safe(address, 200), ParagraphStyle("address", parent=BODY, fontSize=10, textColor=MUTED)), Spacer(1, 12)]


def _mark(c: Canvas, x: float, y: float, size: float) -> None:
    """The sign of the app: a shield with a tick."""
    c.saveState()
    c.translate(x, y)
    c.scale(size / 24, size / 24)
    c.setFillColor(TEAL)
    c.roundRect(0, 0, 24, 24, 6, stroke=0, fill=1)
    c.setStrokeColor(colors.white)
    c.setLineWidth(1.6)
    c.setLineJoin(1)
    c.setLineCap(1)
    shield = c.beginPath()
    shield.moveTo(12, 19)
    shield.lineTo(17.5, 17)
    shield.lineTo(17.5, 11.5)
    shield.curveTo(17.5, 8, 15, 6, 12, 4.8)
    shield.curveTo(9, 6, 6.5, 8, 6.5, 11.5)
    shield.lineTo(6.5, 17)
    shield.close()
    c.drawPath(shield)
    c.lines([(9.7, 11.9, 11.4, 10.2), (11.4, 10.2, 14.4, 13.4)])
    c.restoreState()


def build(story: list[Any], *, title: str, footer: str) -> bytes:
    """The finished file, with the sign of the app on top of each page and "Page 1 of 5" below."""

    class Pages(Canvas):
        """Keeps the pages until the end, when their number is known."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.kept: list[dict[str, Any]] = []

        def showPage(self) -> None:  # noqa: N802 - the name is given
            self.kept.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            for number, page in enumerate(self.kept, start=1):
                self.__dict__.update(page)
                top = A4[1] - 15 * mm
                _mark(self, MARGIN, top - 3, 15)
                self.setFillColor(INK)
                self.setFont("Helvetica-Bold", 9.5)
                self.drawString(MARGIN + 21, top + 1.5, BRAND)
                self.setFillColor(MUTED)
                self.setFont("Helvetica", 8)
                self.drawRightString(A4[0] - MARGIN, top + 1.5, _plain(title, 90))
                self.setStrokeColor(LINE)
                self.setLineWidth(0.6)
                self.line(MARGIN, 14 * mm, A4[0] - MARGIN, 14 * mm)
                self.drawString(MARGIN, 9.5 * mm, _plain(footer, 110))
                self.drawRightString(A4[0] - MARGIN, 9.5 * mm, f"Page {number} of {len(self.kept)}")
                super().showPage()
            super().save()

    buffer = io.BytesIO()
    document = BaseDocTemplate(buffer, pagesize=A4, title=title, author=BRAND)
    frame = Frame(MARGIN, 19 * mm, WIDTH, A4[1] - 44 * mm, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    document.addPageTemplates(PageTemplate(frames=[frame]))
    document.build(story, canvasmaker=Pages)
    return buffer.getvalue()


def _plain(text: str, limit: int) -> str:
    text = western(text)
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


together = KeepTogether
