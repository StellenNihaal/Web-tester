# Project Requirements — AI-Powered Website Testing Automation Platform

## 1. Project Objective

Build an AI-powered website testing automation platform where a user provides a target website URL (and optional API/authentication details), and the platform:

1. Automatically inspects the target website and discovers internal routes, UI elements, and API endpoints.
2. Generates structured, schema-validated test cases using an LLM.
3. Presents generated test cases to the user for review, editing, and explicit approval.
4. Executes only approved test cases via Playwright (browser and `APIRequestContext`).
5. Collects execution evidence (screenshots, videos, traces, console/network logs, HTTP snapshots) and produces actionable bug reports.

The platform consists of **two independent testing modules** that can operate separately or together:
- **Frontend Testing Module** (UI, DOM, navigation, console/network health, responsiveness, frontend auth flows)
- **Backend/API Testing Module** (REST/OpenAPI endpoints, auth/authz, input validation, schemas, status codes, negative & security checks, response times)

---

## 2. Technology Stack

| Layer | Technology |
|---|---|
| Frontend | React, TypeScript, Vite, modern responsive UI |
| Backend | Python 3.14+, FastAPI, Pydantic, SQLAlchemy, Alembic |
| Automation | Playwright Python, Pytest, Playwright `APIRequestContext` |
| Database | MySQL 8.0+ |
| Background Processing | Redis, Celery |
| AI Integration | LLM API with structured JSON output + Pydantic validation |
| Infrastructure | Docker, Docker Compose, Nginx |
| Development OS | Windows (PowerShell-compatible local dev + Dockerized services) |

---

## 3. Functional Requirements

### 3.1 Frontend Testing Module
- **User Inputs**: Website URL, optional Login URL, username/email, password, browser selection (`chromium`, `firefox`, `webkit`), viewport selection (desktop/tablet/mobile presets or custom dimensions), and optional authentication instructions.
- **Discovery**:
  - Launch isolated Playwright browser contexts.
  - Crawl internal routes within the authorized domain.
  - Inspect DOM elements: buttons, links, forms, input fields, navigation menus.
  - Detect navigation behavior and identify authenticated vs. public pages.
- **Monitoring during Execution**:
  - Broken navigation / 404s / unexpected redirects
  - Missing or non-interactive UI elements
  - Form validation behavior
  - JavaScript console errors & uncaught page errors
  - Failed network requests (4xx/5xx/aborted)
  - Responsive layout issues across selected viewports
  - Authentication behavior (login success, session persistence, protected route access)
- **Failure Report Fields**:
  - Test ID, Description, Route & URL, Expected result, Actual result, Screenshot, Video recording, Playwright trace, Console errors, Network errors, Severity.

### 3.2 Backend/API Testing Module
- **User Configuration**:
  - Base API URL, Swagger/OpenAPI URL
  - Authentication profiles: Bearer token, Basic auth, API key, OAuth2, Cookie auth, custom headers, request body templates
- **API Discovery Sources**:
  - OpenAPI / Swagger specifications
  - Browser network traffic captured during frontend discovery
  - Manual endpoint import
  - Postman collection import
- **Test Case Coverage**:
  - HTTP methods: `GET`, `POST`, `PUT`, `PATCH`, `DELETE`
  - Authentication & authorization checks
  - Input validation & boundary/negative testing
  - Response schema & HTTP status code validation
  - Response time / performance thresholds
  - Common API security checks (missing auth, invalid tokens, injection payloads, method/verb checks — within safe non-destructive boundaries)
- **Failure Report Fields**:
  - Test ID, HTTP method, Endpoint, Request headers (redacted), Request body, Expected response, Actual response, Status code, Response time, Error description, Severity.

### 3.3 AI Test Generation
- Output **must** be structured JSON conforming to strict Pydantic schemas.
- **Zero arbitrary code execution**: AI must never generate or execute raw Python or JavaScript code.
- Components:
  - Frontend Test Generator
  - Backend Test Generator
  - Structured Test Schemas
  - Test Validation Engine (validates actions against a Controlled Action Registry)
  - Controlled Action Registry (whitelisted Playwright UI actions & HTTP assertions)

### 3.4 Approval Workflow
Mandatory pipeline:
`Website Discovery → API Discovery → AI Test Generation → Test Case Review → User Approval → Test Execution → Result Collection → Bug Reporting`

User capabilities:
- Review generated test cases with full step/assertion visibility.
- Edit test case parameters, steps, or expected results.
- Approve or reject individual test cases, or batch-approve selected tests.
- **Invalidation rule**: Modifying an approved test case automatically invalidates its approval (`invalidated` / `pending`), requiring re-approval before execution.
- Unapproved test cases **must never** be executed.

### 3.5 Authentication Security
- Encrypt stored credentials at rest; never log passwords, API keys, or bearer tokens.
- Keep raw credentials out of AI prompts (AI receives only auth capability metadata, e.g., `"requires_auth": true`).
- Support multiple authentication profiles per project, separated between Frontend and Backend modules.
- Protect Playwright `storage_state` files and session cookies inside secure storage.

---

## 4. Non-Functional & Operational Requirements

- **Architecture**: Modular monolith initially, with clean boundaries between discovery, AI generation, validation, execution, workers, evidence, and reporting.
- **Security**: Authorized target verification, SSRF protection (blocking private/loopback/link-local IPs), redirect validation, domain restrictions, execution timeouts, rate limiting, destructive API protection (explicit approval + test environment flag required), and no bypassing of CAPTCHA, OTP, or third-party MFA.
- **Development Discipline**: Milestone-by-milestone delivery, unit & integration tests per milestone, no mock-as-production code, no TODO placeholders for core logic, documentation kept current after each milestone.
