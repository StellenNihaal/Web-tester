# Playwright Test Execution & Action Engine (`docs/PLAYWRIGHT_ACTION_ENGINE.md`)

## 1. Overview
The frontend execution engine (`backend/app/automation/frontend_executor.py`, `backend/app/automation/playwright_services.py`, `backend/app/schemas/test_generation.py`) executes validated structured JSON test cases strictly through predefined Playwright handlers without ever executing arbitrary AI-generated code.

---

## 2. Controlled Actions & Assertions (`ALLOWED_FRONTEND_ACTIONS`)

Every step is validated against `FrontendActionStep` and dispatched through `FRONTEND_ACTION_REGISTRY`:

- **Navigation & Timing**: `navigate`, `wait_for_selector`, `wait_for_element`, `wait_for_url`, `wait_for_text`, `scroll`, `switch_frame`
- **Interactions & Forms**: `click`, `double_click`, `fill`, `type`, `clear`, `select`, `select_option`, `check`, `uncheck`, `hover`, `focus`, `press`, `upload_file`, `download_file`, `screenshot`, `check_responsive`
- **Browser Events**: `handle_dialog` (pre-registers `page.once("dialog", ...)`), `handle_popup` (`page.expect_popup(...)`)
- **Assertions**: `assert_visible`, `assert_hidden`, `assert_text`, `assert_url`, `assert_title`, `assert_enabled`, `assert_disabled`, `assert_checked`, `assert_attribute`, `assert_element_count`, `assert_http_response`

---

## 3. Locator Strategy & Safe Self-Healing (`LocatorService`)

1. **Resolution Order**:
   1. Accessible `role` + `name` / `accessible_name`
   2. `label`
   3. `placeholder`
   4. Stable `test_id`
   5. Exact `text`
   6. Verified CSS `selector`
   7. `xpath` (only when explicitly provided)
2. **Strict Uniqueness & Pre-Action Checks**:
   - `_select_unique_match` rejects ambiguous duplicate visible controls (`BlockedTestError: Ambiguous locator ...`) rather than blindly clicking `.first`.
   - `prepare_actionable_locator` verifies `attached -> visible -> enabled` (when required) and detects desktop-hidden mobile selectors.
3. **Self-Healing (`attempt_self_heal`)**:
   - Inspects visible semantic candidates (`button`, `a`, `input`, `select`, `textarea`, `[role]`, `[data-testid]`) and compares tokens against `target_description` / labels / attributes.
   - Applies a replacement locator **only** when confidence `>= 0.75`, the semantic kind matches, and the healed locator uniquely matches (`count() == 1`), logging `{original_locator, healed_locator, confidence}` in `response_snapshot.self_healing`.
   - If no safe match exists, marks the step `BLOCKED` without clicking an unrelated control.

---

## 4. Verification
Covered in `backend/tests/test_playwright_action_engine.py`:
- Valid/invalid login, disabled/enabled form validation, multi-step forms, dynamic dropdowns, modals, responsive checks, self-healing + broken selector rejection, duplicate visible selector rejection, iframe switching, alert dialogs, popups, file downloads, delayed text, SPA `pushState` navigation, and isolated multi-test execution.
