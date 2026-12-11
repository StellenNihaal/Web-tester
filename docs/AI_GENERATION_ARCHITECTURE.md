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
    Ground --> Save["Save TestCase (approval_status='pending', version=1)"]
```

---

## 2. Human Approval Gate (`test_review.py` & `execution_policy.py`)
- All AI-generated test cases start with `approval_status="pending"`.
- Editing a test case via `TestReviewService` increments `version` and resets approval status to `pending`.
- `enforce_test_execution_policy` refuses to execute unapproved, rejected, or non-owner test cases, or destructive tests against `production` without `confirm_destructive=true`.
