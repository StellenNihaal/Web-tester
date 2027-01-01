"""SEO report as a file to send around: PDF to read, Excel to work through."""
import io
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet
from reportlab.platypus import Paragraph, Spacer

from app.models.project import Project
from app.models.seo import SeoReport
from app.services import pdf_kit as kit

SEVERITY_LABEL = {"high": "High", "medium": "Medium", "low": "Low"}
_SEVERITY_COLOR = {"high": kit.RED, "medium": kit.AMBER, "low": kit.GREY}
_PDF_PAGES_PER_PROBLEM = 15


def export_pdf(project: Project, report: SeoReport) -> bytes:
    results = report.results
    score_color = kit.GREEN if report.score >= 80 else kit.AMBER if report.score >= 50 else kit.RED
    found = report.high_count + report.medium_count + report.low_count
    story: list[Any] = [
        *kit.title_block("SEO report", project.name, project.base_url),
        kit.figures([
            ("Score of 100", report.score, score_color), ("Pages checked", report.pages_checked, kit.INK), ("High", report.high_count, kit.RED if report.high_count else kit.INK),
            ("Medium", report.medium_count, kit.AMBER if report.medium_count else kit.INK), ("Low", report.low_count, kit.INK),
        ]),
        Spacer(1, 10),
    ]
    if found:
        story.append(kit.Bar([("High", report.high_count, kit.RED), ("Medium", report.medium_count, kit.AMBER), ("Low", report.low_count, kit.GREY)], kit.WIDTH))
    story += kit.heading("Problems", "" if results["problems"] else "No problems were found.")
    for number, problem in enumerate(results["problems"], start=1):
        places = problem["pages"]
        badge = kit.Badge(SEVERITY_LABEL[problem["severity"]], _SEVERITY_COLOR[problem["severity"]])
        story.append(kit.together([
            *kit.item_head([badge], f"{number}. {problem['title']}", [problem["area"], kit.count(len(places), "page") if places else ""]),
            Paragraph(kit.safe(problem["why"]), kit.BODY), *kit.fix_box(problem["fix"], label="HOW TO FIX"), Spacer(1, 6),
        ]))
        for place in places[:_PDF_PAGES_PER_PROBLEM]:
            detail = f" - {kit.safe(place['detail'])}" if place.get("detail") else ""
            story.append(Paragraph(f'<font color="#3B3B37">{kit.safe(place["url"])}</font>{detail}', kit.SMALL))
        if len(places) > _PDF_PAGES_PER_PROBLEM:
            story.append(Paragraph(f"and {len(places) - _PDF_PAGES_PER_PROBLEM} more. The Excel file lists all of them.", kit.SMALL))

    if results.get("suggestions"):
        story += kit.heading("Suggested by AI", "Read them before you use them.")
        for item in results["suggestions"]:
            story.append(kit.together([
                Paragraph(kit.safe(item["url"]), kit.STRONG), Paragraph(f"<b>Title:</b> {kit.safe(item['title'])}", kit.BODY),
                Paragraph(f"<b>Description:</b> {kit.safe(item['description'])}", kit.BODY), Spacer(1, 8),
            ]))
    if results.get("notes"):
        story += [*kit.heading("Good to know"), *(Paragraph(kit.safe(note), kit.BODY) for note in results["notes"])]
    return kit.build(story, title="SEO report", footer=f"{project.name}  ·  checked {kit.when(report.created_at)}")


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
