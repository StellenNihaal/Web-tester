# AGENTS.md — Permanent Project Development Instructions

This file defines the permanent engineering, architectural, security, and workflow rules for the **AI-Powered Website Testing Automation Platform** in `c:\xampp\htdocs\Web tester`.

---

## Core Development Rules

1. Always follow the approved [ARCHITECTURE.md](ARCHITECTURE.md).
2. Always follow the approved [DATABASE_DESIGN.md](DATABASE_DESIGN.md).
3. Always follow the approved [API_DESIGN.md](API_DESIGN.md).
4. Use **Python** and **FastAPI** for backend development.
5. Use **React** and **TypeScript** for frontend development.
6. Use **phpMyAdmin MySQL** as the primary database.
7. Use **Playwright Python** for browser and API automation.
8. Use structured JSON and **Pydantic** schemas for AI-generated test cases.
9. **Never** execute arbitrary AI-generated code.
10. **Never** execute unapproved test cases.
11. Keep frontend and backend testing modules independent.
12. Keep authentication credentials encrypted at rest.
13. **Never** expose tokens or passwords in logs, API responses, or AI prompts.
14. Write reusable services and avoid duplicated logic.
15. Write unit and integration tests for new functionality.
16. Run relevant tests after every implementation.
17. Do not break existing working functionality.
18. Do not change database schemas without appropriate Alembic migrations.
19. Update documentation whenever architecture or API behavior changes.
20. **Never** claim a feature is complete without testing it.

---

## Before Modifying Existing Code

- Inspect the relevant files.
- Understand existing dependencies.
- Identify affected modules.
- Explain significant changes before applying them.

---

## After Implementation

- List all files created and modified.
- Explain important changes.
- Show commands executed.
- Show observed test results.
- Mention any remaining limitations honestly.

---

## Architecture Conflict Policy

If a requirement conflicts with the approved architecture, explain the conflict and request clarification instead of silently changing the design.
