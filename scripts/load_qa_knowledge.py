"""Load QA knowledge into the RAG store (MySQL + Qdrant). Safe to run again: known documents are skipped.

Without options: the built-in QA knowledge. With --sheet: the manual test cases of an Excel file, as examples of how
test cases are written for every project. Add --site to use them only for projects on that website (its subdomains
included). A changed file replaces its earlier version.

Run from `backend` with the app's settings loaded, Qdrant running and GEMINI_API_KEY set:
    ..\\.venv\\Scripts\\python.exe ..\\scripts\\load_qa_knowledge.py
    ..\\.venv\\Scripts\\python.exe ..\\scripts\\load_qa_knowledge.py --sheet "C:\\path\\tests.xlsx"
"""
import argparse
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.database.session import SessionLocal  # noqa: E402
from app.services.rag_ingestion import RAGIngestionService  # noqa: E402
from app.services.rag_qdrant import QdrantStore  # noqa: E402
from app.services.rag_starter_catalog import ingest_starter_catalog  # noqa: E402
from app.services.rag_test_sheets import read_test_sheets, site_tag  # noqa: E402
from app.services.test_generator import GeminiAPIError  # noqa: E402


def ingest(service: RAGIngestionService, **document) -> dict:
    """Ingest one document, waiting when the AI's limit per minute is reached."""
    for attempt in range(4):
        try:
            return service.ingest_document(**document)
        except GeminiAPIError as exc:
            if attempt == 3 or "per minute" not in str(exc):
                raise
            print("The AI's limit per minute is reached; continuing in a minute...")
            time.sleep(65)
    raise AssertionError("unreachable")


def load_sheet(service: RAGIngestionService, path: Path, site: str | None) -> list[dict]:
    results = []
    for document in read_test_sheets(path):
        result = ingest(
            service,
            title=document.title,
            category="functional_patterns",
            source_name=path.name[:150],
            source_ref=f"{path.name} / {document.title}"[:512],
            version="1.0",
            content=document.content,
            applicable_scope="frontend",
            trust_level="internal_approved",
            tags=[site_tag(site)] if site else ["example test cases"],
        )
        print(f"{document.title}: {document.case_count} test case(s), {result['status']}")
        if document.skipped:
            print(f"  Left out by the safety check: {'; '.join(document.skipped)}")
        results.append(result)
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Load QA knowledge into the RAG store.")
    parser.add_argument("--sheet", type=Path, help="Excel file with manual test cases")
    parser.add_argument("--site", help="use the sheet only for this website, e.g. example.com")
    args = parser.parse_args()
    if args.site and not args.sheet:
        parser.error("--site needs --sheet")
    store = QdrantStore()
    if not store.health_check():
        print(f"Qdrant does not answer at {store.url}. Start it, then run this again.")
        return 1
    db = SessionLocal()
    try:
        # Each test case is complete in itself, so chunks need no overlap.
        service = RAGIngestionService(db, qdrant_store=store, overlap_tokens=0 if args.sheet else 40)
        results = load_sheet(service, args.sheet, args.site) if args.sheet else ingest_starter_catalog(service)
    finally:
        db.close()
    for status, count in Counter(str(r.get("status")) for r in results).items():
        print(f"{count} document(s): {status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
