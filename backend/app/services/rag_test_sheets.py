"""Turns a tester's Excel sheet of manual test cases into QA knowledge for one website.

Only what a test is about is kept. Logins, email addresses, phone numbers and links are left out: the text goes
to the AI and to the vector store.
"""
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.security.rag_validator import RAGSecurityError, validate_untrusted_rag_text

SITE_TAG_PREFIX = "site:"

_COLUMNS: dict[str, tuple[str, ...]] = {
    "module": ("module", "section", "category"),
    "title": ("feature", "test case title", "test scenario", "scenario / condition", "scenario", "test case"),
    "precondition": ("precondition", "preconditions"),
    "steps": ("test steps", "steps"),
    "data": ("test data",),
    "expected": ("expected result", "expected results"),
    "status": ("status (pass/fail)", "status"),
}
_URL_RE = re.compile(r"(https?://|www\.)\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_PHONE_RE = re.compile(r"\+?\d[\d\s()-]{6,}\d")
_PASSWORD_LIKE_RE = re.compile(r"(?<!\S)(?=\S*[A-Za-z])(?=\S*\d)(?=\S*[@#$!%^&*])\S{6,}")
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\x00-\x08\x0b-\x1f]")


@dataclass
class SheetKnowledge:
    title: str
    content: str
    case_count: int
    skipped: list[str] = field(default_factory=list)  # cases the safety check refused, by title


def site_tag(domain: str) -> str:
    return f"{SITE_TAG_PREFIX}{domain.strip().lower().lstrip('.')}"


def _clean(value: Any) -> str:
    text = _INVISIBLE_RE.sub("", str(value)) if value is not None else ""
    text = _URL_RE.sub("", text)
    text = _EMAIL_RE.sub("an email address", text)
    text = _PASSWORD_LIKE_RE.sub("a password", text)
    text = _PHONE_RE.sub("a phone number", text)
    lines = (re.sub(r"\s+", " ", line).strip(" -\u2022") for line in text.splitlines())
    return "; ".join(line for line in lines if line)


def _find_header(rows: list[tuple[Any, ...]]) -> tuple[int, dict[str, int]] | None:
    """The first row that names a title and an expected result, and where each known column is."""
    for index, row in enumerate(rows[:10]):
        names = [re.sub(r"\s+", " ", str(cell or "")).strip().lower() for cell in row]
        found: dict[str, int] = {}
        for key, options in _COLUMNS.items():
            position = next((names.index(option) for option in options if option in names), None)
            if position is not None:
                found[key] = position
        if "title" in found and "expected" in found:
            return index, found
    return None


def _cases(rows: list[tuple[Any, ...]], columns: dict[str, int]) -> Iterator[tuple[str, str, str]]:
    """(module, title, text) of each test case."""
    module = ""
    for row in rows:
        cell = {key: _clean(row[i]) if i < len(row) else "" for key, i in columns.items()}
        module = cell.get("module") or module  # merged cells are empty below the first row
        title = cell["title"]
        if title and cell.get("module") and not (cell.get("steps") or cell["expected"]):
            title = f"{cell['module']} - {title}"  # a short row: what is pressed, and what then happens
        elif not title or not (cell.get("steps") or cell["expected"]):
            continue
        parts = [f"Test: {title}"]
        for label, key in (("Before", "precondition"), ("Steps", "steps"), ("Data", "data"), ("Expected", "expected")):
            if cell.get(key):
                parts.append(f"{label}: {cell[key]}")
        if cell.get("status", "").lower().startswith("fail"):
            parts.append("This failed when a person tested it.")
        yield module, title, "\n".join(parts)


def read_test_sheets(path: Path) -> list[SheetKnowledge]:
    """One knowledge document per sheet that holds test cases."""
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    documents: list[SheetKnowledge] = []
    try:
        for sheet in workbook.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            header = _find_header(rows)
            if header is None:
                continue
            name = " ".join(sheet.title.split())
            document = SheetKnowledge(title=f"{name} - manual test cases", content="", case_count=0)
            blocks: list[str] = []
            heading = None
            for module, title, text in _cases(rows[header[0] + 1 :], header[1]):
                try:
                    validate_untrusted_rag_text(text, context_label="test case")
                except RAGSecurityError:
                    document.skipped.append(title)
                    continue
                wanted = f"{name}: {module}" if module and module.lower() != name.lower() else name
                if wanted != heading:
                    heading = wanted
                    blocks.append(f"# {heading}")
                blocks.append(text)
                document.case_count += 1
            if document.case_count:
                document.content = "\n\n".join(blocks)
                documents.append(document)
    finally:
        workbook.close()
    return documents
