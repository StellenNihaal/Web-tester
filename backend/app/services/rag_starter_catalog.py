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
            "- Treat HTTP 409 or explicit duplicate messages as duplicate-resource rejection; treat 5xx errors as server/inconclusive failures.\n"
            "- Base every request on an endpoint that was discovered: its method, path, parameters and an example body of the right shape.\n"
            "- For each important endpoint write one valid request first, then the most likely negative ones (missing field, no token)."
        ),
    },
    {
        "title": "API Status Codes: What Each Response Means for a Test",
        "category": "expected_outcomes",
        "source_name": "WebTester QA Knowledge Base",
        "source_ref": "WT-KB-API-02",
        "version": "1.0",
        "applicable_scope": "backend",
        "trust_level": "curated_official",
        "tags": ["api", "status_codes", "expected_status_codes", "200", "201", "204", "400", "401", "403", "404", "405", "409", "422", "429", "500"],
        "content": (
            "# Choosing expected_status_codes\n"
            "- GET of an existing resource or list: 200. A list that is empty is still 200 with an empty array, not 404.\n"
            "- POST that creates something: 201 (some APIs answer 200). List both [200, 201] unless the API documents one.\n"
            "- DELETE or an update without a body in the answer: 204 or 200. PUT/PATCH that returns the record: 200.\n"
            "- Malformed JSON, missing required fields or wrong types: 400 or 422. List both when the framework is unknown.\n"
            "- No token, expired token or wrong token: 401. Signed in but not allowed: 403. Some APIs hide forbidden records with 404.\n"
            "- Unknown id in the path: 404. Wrong HTTP method on a known path: 405.\n"
            "- Duplicate unique value (email, code, name): 409, or 400/422 with a message naming the duplicate.\n"
            "- Too many requests: 429 with a Retry-After header. Do not send bursts to provoke it.\n"
            "- Any 5xx on a valid or invalid request is a server problem: an API should answer bad input with 4xx, never 500.\n"
            "- A 3xx redirect to a login page on an API call usually means the session was not sent; it is not a pass."
        ),
    },
    {
        "title": "API Response Checks: Body, Schema, Headers and Speed",
        "category": "testing_techniques",
        "source_name": "WebTester QA Knowledge Base",
        "source_ref": "WT-KB-API-03",
        "version": "1.0",
        "applicable_scope": "backend",
        "trust_level": "curated_official",
        "tags": ["api", "json", "schema", "required_json_keys", "json_schema", "expected_json", "content_type", "headers", "response_time"],
        "content": (
            "# Checking more than the status code\n"
            "- A 200 with the wrong body is still a bug: check required_json_keys for the fields a client needs (id, name, status, created_at).\n"
            "- Use json_schema to check types: ids are integers or strings, dates are strings, lists are arrays, money is a number.\n"
            "- Use expected_json only for values the request decides (the name just sent, the id in the path, a status filter).\n"
            "  Never expect values that change by themselves: timestamps, generated ids, counts of live data, tokens.\n"
            "- JSON endpoints should answer Content-Type application/json. HTML in an API answer often means an error page or a login redirect.\n"
            "- Paginated lists: check page size limits, that page 2 differs from page 1, and the total/next fields.\n"
            "- Error answers should carry a readable message or error field, and never a stack trace, SQL text, file paths or secrets.\n"
            "- Response time: simple reads usually under 1000 ms, searches and reports under 3000 ms. Use max_response_time_ms for slow-endpoint checks.\n"
            "- Security headers worth checking on API answers: X-Content-Type-Options: nosniff, and no Server header version details."
        ),
    },
    {
        "title": "API Input Validation and Negative Test Ideas",
        "category": "edge_cases",
        "source_name": "WebTester QA Knowledge Base",
        "source_ref": "WT-KB-API-04",
        "version": "1.0",
        "applicable_scope": "backend",
        "trust_level": "curated_official",
        "tags": ["api", "negative", "validation", "boundaries", "400", "422", "empty", "null", "types", "length"],
        "content": (
            "# Negative and boundary requests\n"
            "- One wrong thing per test, so a failure points at one field.\n"
            "- Missing required field; field sent as null; empty string; only spaces.\n"
            "- Wrong type: text where a number is expected, a number where text is expected, an object where a list is expected.\n"
            "- Lengths: exactly the maximum, one over the maximum, very long text (a few thousand characters).\n"
            "- Numbers: 0, negative, decimal where whole numbers are expected, very large values.\n"
            "- Dates: invalid date (2026-02-30), wrong format, end before start, far past and far future.\n"
            "- Email and phone fields: missing @, spaces, invalid country code.\n"
            "- Enumerations (status, role, type): a value that is not in the allowed list, and different letter case.\n"
            "- Unknown extra fields should be ignored or rejected, never stored or allowed to change protected fields (role, is_admin, owner_id).\n"
            "- Query parameters: page=0, page=-1, limit=100000, sort by an unknown field, search text with quotes and special characters.\n"
            "- Expected: 400 or 422 with a message naming the field, and nothing saved. A 500 or a 200 that saves bad data is a bug."
        ),
    },
    {
        "title": "API Authentication and Access Control Checks (Safe)",
        "category": "owasp_wstg",
        "source_name": "WebTester Curated OWASP API Security Summary",
        "source_ref": "OWASP-API-Security-Top-10-2023 API1-API5 (Original QA Summary)",
        "version": "1.0",
        "applicable_scope": "backend",
        "trust_level": "curated_official",
        "tags": ["api", "security", "authentication", "authorization", "bola", "idor", "401", "403", "token", "mass_assignment"],
        "content": (
            "# Access checks that use only the tester's own authorised account\n"
            "- Each protected endpoint without any token or cookie: expect 401 (or 403), and no data in the body.\n"
            "- With an obviously invalid token (random text): expect 401, never 200 and never 500.\n"
            "- Object access: ask for an id that does not exist (very large number) and expect 404, not a 500 or someone's data.\n"
            "- Do not guess or walk through other users' ids, and do not try to break or bypass login, CAPTCHA, OTP or MFA.\n"
            "- Mass assignment: on create or update, send an extra protected field (role, is_admin, balance) and check it is not applied.\n"
            "- Answers must never contain passwords, password hashes, tokens, secret keys or other users' personal data.\n"
            "- Login endpoint: wrong password and unknown user should give the same message, so users cannot be discovered.\n"
            "- A public endpoint that returns private data without a token is a critical finding."
        ),
    },
    {
        "title": "API Workflow, Side Effects and Destructive Requests",
        "category": "testing_fundamentals",
        "source_name": "WebTester QA Knowledge Base",
        "source_ref": "WT-KB-API-05",
        "version": "1.0",
        "applicable_scope": "backend",
        "trust_level": "curated_official",
        "tags": ["api", "crud", "destructive", "is_destructive", "idempotency", "delete", "post", "put", "patch", "priority"],
        "content": (
            "# Which API tests change data, and what to test first\n"
            "- GET, HEAD and OPTIONS read only. POST, PUT, PATCH and DELETE change data: mark them is_destructive true,\n"
            "  except POST calls that only read (search, filter, login, validate, calculate, preview).\n"
            "- Destructive tests run only after approval and never against production; prefer test data the team created for testing.\n"
            "- Idempotency: the same PUT twice gives the same result; a second DELETE of the same id gives 404 or 204, never 500.\n"
            "- A create followed by a read should return what was sent; an update should change only the fields sent.\n"
            "- Highest priority first: sign in, listing and reading the main business records (bookings, orders, queues, customers),\n"
            "  access without a token, validation of the main create endpoints, then reports, settings and rarely used endpoints.\n"
            "- Endpoints that send email, SMS or payments are critical and destructive; never call them with real customer details."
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
