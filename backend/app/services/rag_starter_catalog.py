from typing import Any

from app.services.rag_ingestion import RAGIngestionService

# Original, non-copyrighted QA testing knowledge summaries with explicit source attribution.
STARTER_QA_KNOWLEDGE_CATALOG: list[dict[str, Any]] = [
    {
        "title": "ISTQB Equivalence Partitioning and Boundary Value Analysis",
        "category": "istqb",
        "source_name": "WebTester Curated ISTQB Summary",
        "source_ref": "ISTQB-CTFL-v4.0-4.2 (Original QA Summary, Public Concepts)",
        "version": "1.0",
        "applicable_scope": "both",
        "trust_level": "curated_official",
        "tags": ["istqb", "bva", "equivalence_partitioning", "boundaries", "minlength", "maxlength"],
        "content": (
            "# Equivalence Partitioning & Boundary Value Analysis\n"
            "- Divide input domains into valid and invalid equivalence partitions so each partition is tested with representative values.\n"
            "- For numeric or length constraints (min, max, minlength, maxlength), test exact boundary values: min-1, min, max, and max+1.\n"
            "- Isolate one invalid condition per negative test case so validation failures can be attributed to a single field."
        ),
    },
    {
        "title": "OWASP WSTG Authentication & Input Validation Verification",
        "category": "owasp_wstg",
        "source_name": "WebTester Curated OWASP WSTG Summary",
        "source_ref": "OWASP-WSTG-v4.2-ATHN-INPV (Original QA Summary, CC-BY-SA Attribution)",
        "version": "1.0",
        "applicable_scope": "both",
        "trust_level": "curated_official",
        "tags": ["owasp", "authentication", "validation", "error_handling", "rate_limit", "401", "403"],
        "content": (
            "# Safe Authentication & Input Validation Checks\n"
            "- Verify unauthenticated requests to protected endpoints return HTTP 401 or 403 rather than leaking resource data.\n"
            "- Verify validation errors reject malformed inputs cleanly without returning stack traces, SQL errors, or raw credentials.\n"
            "- Never automate CAPTCHA or OTP bypasses; mark gated workflows as requiring authorized test integrations or manual intervention."
        ),
    },
    {
        "title": "WCAG Form Accessibility & ARIA Validation Patterns",
        "category": "accessibility",
        "source_name": "WebTester Curated WCAG 2.2 Summary",
        "source_ref": "W3C-WCAG-2.2-Labels-Errors (Original QA Summary)",
        "version": "1.0",
        "applicable_scope": "frontend",
        "trust_level": "curated_official",
        "tags": ["wcag", "accessibility", "aria", "combobox", "labels", "errors"],
        "content": (
            "# Accessible Form Controls & Error Announcements\n"
            "- Form controls should expose accessible names via label[for], wrapping label, aria-label, or aria-labelledby.\n"
            "- Custom dropdowns using role=combobox and role=listbox must expose selectable role=option elements.\n"
            "- Validation errors should be announced via role=alert, aria-live, or clear field-associated feedback."
        ),
    },
    {
        "title": "Signup & Multi-Step Form Testing Patterns",
        "category": "testing_techniques",
        "source_name": "WebTester QA Knowledge Base",
        "source_ref": "WT-KB-SIGNUP-01",
        "version": "1.0",
        "applicable_scope": "auto_signup",
        "trust_level": "curated_official",
        "tags": ["signup", "multistep", "password_mismatch", "terms", "duplicate_account", "409"],
        "content": (
            "# Signup & Multi-Step Form Verification\n"
            "- Positive signup tests should use unique synthetic identities on reserved non-routable test domains and verify explicit confirmation.\n"
            "- Negative signup tests should cover invalid email structure, empty required fields, weak passwords, confirm-password mismatch, and unchecked terms.\n"
            "- Multi-step wizards must advance through Next/Continue steps without losing earlier step state or triggering premature submission."
        ),
    },
    {
        "title": "Frontend Functional UI Testing Patterns",
        "category": "functional_patterns",
        "source_name": "WebTester QA Knowledge Base",
        "source_ref": "WT-KB-FUNC-UI-01",
        "version": "1.0",
        "applicable_scope": "frontend",
        "trust_level": "curated_official",
        "tags": ["navigation", "forms", "responsive", "dropdown", "checkbox", "radio"],
        "content": (
            "# Functional UI & Navigation Verification\n"
            "- Prefer resilient semantic locators (role, label, placeholder, test_id) over brittle generated CSS selectors.\n"
            "- Verify interactive readiness before assertions; account for dynamic conditional fields revealed after select/radio/checkbox changes.\n"
            "- Keep positive and negative assertions grounded strictly in observed routes and DOM elements."
        ),
    },
    {
        "title": "REST API Functional & Negative Testing Patterns",
        "category": "testing_fundamentals",
        "source_name": "WebTester QA Knowledge Base",
        "source_ref": "WT-KB-API-01",
        "version": "1.0",
        "applicable_scope": "backend",
        "trust_level": "curated_official",
        "tags": ["api", "rest", "status_codes", "schema", "400", "422", "409", "idempotency"],
        "content": (
            "# API Contract & Negative Testing\n"
            "- Verify expected 2xx status codes, Content-Type headers, and required JSON response keys on valid requests.\n"
            "- Test missing required fields, invalid types, and constraint violations expecting 400 or 422 validation responses.\n"
            "- Treat HTTP 409 or explicit duplicate messages as duplicate-resource rejection; treat 5xx errors as server/inconclusive failures."
        ),
    },
    {
        "title": "Edge Cases & Expected Outcome Classification",
        "category": "edge_cases",
        "source_name": "WebTester QA Knowledge Base",
        "source_ref": "WT-KB-EDGE-01",
        "version": "1.0",
        "applicable_scope": "both",
        "trust_level": "curated_official",
        "tags": ["unicode", "whitespace", "outcome", "duplicate", "inconclusive"],
        "content": (
            "# Edge Cases & Outcome Classification\n"
            "- Test Unicode characters (e.g., accented Latin names), leading/trailing whitespace, and optional fields omitted.\n"
            "- Never classify an HTTP 200 alone as confirmed account creation without explicit confirmation text or post-signup redirect.\n"
            "- Never classify generic 500 errors or timeouts as duplicate-account rejection or confirmed application bugs without evidence."
        ),
    },
]


def ingest_starter_catalog(ingestion_service: RAGIngestionService) -> list[dict[str, Any]]:
    """Idempotently ingest all curated starter QA knowledge documents."""
    results: list[dict[str, Any]] = []
    for entry in STARTER_QA_KNOWLEDGE_CATALOG:
        res = ingestion_service.ingest_document(
            title=entry["title"],
            category=entry["category"],
            source_name=entry["source_name"],
            source_ref=entry["source_ref"],
            version=entry["version"],
            content=entry["content"],
            applicable_scope=entry["applicable_scope"],
            trust_level=entry["trust_level"],
            tags=entry["tags"],
        )
        results.append(res)
    return results
