"""SEO report as a file to send around: PDF to read, Excel to work through."""
import io
from typing import Any
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models.project import Project
from app.models.seo import SeoReport

SEVERITY_LABEL = {"high": "High", "medium": "Medium", "low": "Low"}
_SEVERITY_COLOR = {"high": "#B91C1C", "medium": "#B45309", "low": "#475569"}
_PDF_PAGES_PER_PROBLEM = 15

_TEXT = ParagraphStyle("text", fontName="Helvetica", fontSize=9, leading=12)
_SMALL = ParagraphStyle("small", parent=_TEXT, fontSize=8, leading=10, textColor=colors.HexColor("#475569"), leftIndent=8)
_TITLE = ParagraphStyle("title", parent=_TEXT, fontName="Helvetica-Bold", fontSize=16, leading=20)
_HEADING = ParagraphStyle("heading", parent=_TEXT, fontName="Helvetica-Bold", fontSize=12, leading=16, spaceBefore=10)
_PROBLEM = ParagraphStyle(
    "problem", parent=_TEXT, fontName="Helvetica-Bold", fontSize=10, leading=13, spaceBefore=8, keepWithNext=1
)


def _pdf_text(text: Any) -> str:
    """The fonts inside every PDF reader know western letters only; others become a question mark."""
    return escape(str(text).encode("cp1252", "replace").decode("cp1252"))


def export_pdf(project: Project, report: SeoReport) -> bytes:
    results = report.results
    story: list[Any] = [
        Paragraph(f"SEO report - {_pdf_text(project.name)}", _TITLE),
        Paragraph(_pdf_text(project.base_url), _TEXT),
        Paragraph(f"Checked on {report.created_at:%Y-%m-%d %H:%M} UTC", _TEXT),
        Spacer(1, 4 * mm),
    ]
    numbers = Table(
        [
            ["Score", "Pages checked", "High", "Medium", "Low"],
            [f"{report.score} / 100", report.pages_checked, report.high_count, report.medium_count, report.low_count],
        ],
        colWidths=[34 * mm] * 5,
    )
    numbers.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, 0), "Helvetica", 8),
                ("FONT", (0, 1), (-1, 1), "Helvetica-Bold", 13),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#475569")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 8),
            ]
        )
    )
    story.append(numbers)

    story.append(Paragraph("Problems", _HEADING))
    if not results["problems"]:
        story.append(Paragraph("No problems were found.", _TEXT))
    for problem in results["problems"]:
        color = _SEVERITY_COLOR[problem["severity"]]
        places = problem["pages"]
        story += [
            Paragraph(
                f'<font color="{color}">[{SEVERITY_LABEL[problem["severity"]]}]</font> {_pdf_text(problem["title"])}',
                _PROBLEM,
            ),
            Paragraph(f"{_pdf_text(problem['area'])}. {_pdf_text(problem['why'])}", _TEXT),
            Paragraph(f"<b>How to fix:</b> {_pdf_text(problem['fix'])}", _TEXT),
        ]
        for place in places[:_PDF_PAGES_PER_PROBLEM]:
            detail = f" - {_pdf_text(place['detail'])}" if place.get("detail") else ""
            story.append(Paragraph(f"{_pdf_text(place['url'])}{detail}", _SMALL))
        if len(places) > _PDF_PAGES_PER_PROBLEM:
            story.append(
                Paragraph(f"and {len(places) - _PDF_PAGES_PER_PROBLEM} more. The Excel file lists all of them.", _SMALL)
            )

    if results.get("suggestions"):
        story.append(Paragraph("Suggested by AI - read them before you use them", _HEADING))
        for item in results["suggestions"]:
            story += [
                Paragraph(_pdf_text(item["url"]), _PROBLEM),
                Paragraph(f"<b>Title:</b> {_pdf_text(item['title'])}", _TEXT),
                Paragraph(f"<b>Description:</b> {_pdf_text(item['description'])}", _TEXT),
            ]
    if results.get("notes"):
        story.append(Paragraph("Good to know", _HEADING))
        story += [Paragraph(_pdf_text(note), _TEXT) for note in results["notes"]]

    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer, pagesize=A4, title="SEO report", leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
        bottomMargin=16 * mm,
    ).build(story)
    return buffer.getvalue()


def _add_sheet(book: Workbook, name: str, widths: dict[str, int], rows: list[list[Any]]) -> None:
    sheet: Worksheet = book.create_sheet(name)
    sheet.append(list(widths))
    for row in rows:
        sheet.append([ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in row])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1E293B")
    for cells in sheet.iter_rows(min_row=2):
        for cell in cells:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if cell.data_type == "f":
                cell.data_type = "s"  # text of the website that starts with "=" must never run as a formula
    for column, width in zip(sheet.columns, widths.values()):
        sheet.column_dimensions[column[0].column_letter].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions


def export_excel(project: Project, report: SeoReport) -> bytes:
    results = report.results
    book = Workbook()
    book.remove(book.active)
    _add_sheet(
        book,
        "Problems",
        {"Severity": 11, "Area": 22, "Problem": 34, "Page": 50, "Details": 50, "Why it matters": 50, "How to fix": 50},
        [
            [SEVERITY_LABEL[p["severity"]], p["area"], p["title"], place["url"], place.get("detail", ""), p["why"], p["fix"]]
            for p in results["problems"]
            for place in p["pages"]
        ],
    )
    _add_sheet(
        book,
        "Pages",
        {"Page": 60, "Title": 50, "Score": 10, "Problems": 11, "Answer": 10, "Seconds to load": 17},
        [
            [
                p["url"], p["title"], p["score"], p["problem_count"], p["status"],
                round(p["load_ms"] / 1000, 1) if p["load_ms"] else None,
            ]
            for p in results["pages"]
        ],
    )
    if results.get("suggestions"):
        _add_sheet(
            book,
            "AI suggestions",
            {"Page": 60, "Suggested title": 50, "Suggested description": 80},
            [[s["url"], s["title"], s["description"]] for s in results["suggestions"]],
        )
    _add_sheet(
        book,
        "Summary",
        {"What": 24, "Value": 90},
        [
            ["Project", project.name],
            ["Website", project.base_url],
            ["Checked on (UTC)", f"{report.created_at:%Y-%m-%d %H:%M}"],
            ["Score (of 100)", report.score],
            ["Pages checked", report.pages_checked],
            *[["Good to know", note] for note in results.get("notes", [])],
        ],
    )
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
