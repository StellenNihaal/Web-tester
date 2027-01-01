# AI Test Generation Architecture (`docs/AI_GENERATION_ARCHITECTURE.md`)

## 1. Grounded & Validated Generation Pipeline

Implemented in `backend/app/services/test_generator.py` (`GeminiClient`, `TestGeneratorService`), `backend/app/services/prompt_templates.py`, `backend/app/services/test_validator.py`, and `backend/app/schemas/test_generation.py`.

```mermaid
flowchart LR
    DBPages["DiscoveredPage / DiscoveredEndpoint"] --> Prompt["prompt_templates.py (Compact JSON + Focus Ranking)"]
    Prompt -->|"HTTPS (API Key in Config)"| Gemini["Gemini API (gemini-4-hydrogen)"]
    Gemini -->|"Raw Text"| Parse["test_validator.py (Fence Strip, Comma Repair, JSON Decode)"]
    Parse --> Scan["Code-Injection Scan (No eval/exec/script)"]
    Scan --> Pydantic["Pydantic Schema Validation (ALLOWED_FRONTEND_ACTIONS)"]
    Pydantic --> Ground["Grounding Check (Target route/endpoint must exist)"]
    Ground --> Save["Save TestCase (approval_status='approved', version=1)"]
```

A test whose only check is the address of the page it already was on is left out when others remain: it would also pass when the website does nothing. Tests of input that must be refused are kept, because there the page staying open is the proof. The built-in tests (login, page opens) that a project already has are used again, not written twice.

---

## 2. Approval and execution gate (`test_review.py` & `execution_policy.py`)
- All AI-generated test cases are saved with `approval_status="approved"` and an empty `approved_by`, once they passed validation. Nothing runs before it is started.
- Frontend tests are written as Playwright scripts, which are read and never executed as code (`automation/playwright_script.py`).
- Editing a test case via `TestReviewService` increments `version`, checks the new definition and approves it.
- `enforce_test_execution_policy` refuses to execute unapproved, rejected, or non-owner test cases, or destructive tests against `production` without `confirm_destructive=true`.
