# Playwright Test Execution & Action Engine (`docs/PLAYWRIGHT_ACTION_ENGINE.md`)

## 1. Overview
The frontend execution engine (`backend/app/automation/frontend_executor.py`, `backend/app/automation/playwright_services.py`, `backend/app/schemas/test_generation.py`) executes validated structured JSON test cases strictly through predefined Playwright handlers without ever executing arbitrary AI-generated code.

---

## 2. Controlled Actions & Assertions (`ALLOWED_FRONTEND_ACTIONS`)

Every step is validated against `FrontendActionStep` and dispatched through `FRONTEND_ACTION_REGISTRY`:

- **Navigation & Timing**: `navigate`, `wait_for_selector`, `wait_for_element`, `wait_for_url`, `wait_for_text`, `scroll`, `switch_frame`
- **Interactions & Forms**: `click`, `double_click`, `fill`, `type`, `clear`, `select`, `select_option`, `check`, `uncheck`, `hover`, `focus`, `press`, `upload_file`, `download_file`, `screenshot`, `check_responsive`
- **Browser Events**: `handle_dialog` (pre-registers `page.once("dialog", ...)`), `handle_popup` (`page.expect_popup(...)`)
- **Assertions**: `assert_visible`, `assert_hidden`, `assert_text`, `assert_url`, `assert_title`, `assert_enabled`, `assert_disabled`, `assert_checked`, `assert_value`, `assert_attribute`, `assert_element_count`, `assert_http_response`

---

## 2.1 Saved Scenario Contract (`backend/app/automation/browser_scenario.py`)

`compile_browser_scenario()` turns `TestCase.structured_definition` into the exact steps to run. It is the only reader of saved browser steps.

| Meaning | Canonical field (`FrontendActionStep`) | Functional scenario field (`TestStep`) |
|---|---|---|
| Route | `url` on `navigate` | `target` |
| Element | `selector` (or `role`, `label`, ...) | `target` |
| Input | `value` | `input_data.value`, a lone `input_data` entry, or a single `secret_refs` entry |
| Expected text / URL | `expected_text` / `expected_pattern` | same names in `input_data` or `assertions` |
| Expected result | an `assert_*` step | `expected_results[].assertions`, `.expected_url_pattern`, `.expected_status_codes` |

- **Saving**: new functional rows keep every original field and add the canonical ones. `steps` is authoritative, because people edit it. When there is a `script`, the steps are read from it.
- **Older rows**: translated when they run; approved rows are never rewritten.
- **No guessing**: a missing route, selector, value or expectation, an unsupported action or field, a redacted value or an unavailable `{{SECRET}}` gives an inconclusive result (`status = error`, `error_code = test_definition_error`). The rest of the run continues.
- **Passing**: every step and assertion must run and succeed, and there must be at least one assertion. A case without one is inconclusive.
- **Routes**: a 4xx/5xx page or an unexpected redirect to the homepage is inconclusive. When a scenario declares `expected_status_codes`, that assertion decides instead.
- **Redirects while a page loads**: every redirect of the page itself must stay inside the project's `allowed_domains`. Redirects of the assets it loads (scripts, stylesheets, iframes) may go to any public host, because CDNs redirect to pinned versions, but never to a private or local address unless `ALLOW_LOCAL_TARGETS` is on.
- **Video**: recorded unless the run uses real credentials (an auth profile, a saved session or an `{{AUTH_*}}` placeholder) or fills a secret, token or API-key field. A made-up password typed into a signup form does not turn video off, because password fields are masked on the page. `DISABLE_VIDEO_FOR_SENSITIVE_SESSIONS=false` records every test, also signed-in ones: password, token and key fields stay masked, but other data on the pages (names, e-mail addresses) is visible in the video.
- **Video speed**: videos play in real time. A recorded test stands still for `VIDEO_STEP_PAUSE_MS` (default 1000) before each action and half as long after it, so that a person can follow it; `0` runs at full speed. There is no pause before a check, because a short message could be gone by then. The pauses do not count towards `TEST_TIMEOUT_S`, but they do make the run longer (`MAX_EXECUTION_DURATION_S`). Tests without a video do not pause.
- **Generated cases**: a case the executor would refuse (for example `assert_title` without `expected_text`) is discarded and logged during generation. If no case is left, generation fails with the reasons.
- **Self-healing** is disabled for assertions and for functional scenarios.
- **Evidence**: `response_snapshot.step_results` lists each step's source, status, error and screenshot label; `final_url` is the page where the case ended; `scenario_notes` lists preconditions the browser cannot verify.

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

## Saving and checking a setting

`toggle`, `assert_value` and `restore_value` (`app/automation/setting_fields.py`) let a test prove that a setting is saved:

1. Change the field (`toggle` for checkboxes and radio buttons, which always results in a real change; otherwise `fill` or `select`).
2. Click Save. The runner waits until the requests started by the click are answered.
3. Open the page again and use `assert_value`: the field must still have the new value.
4. Use `restore_value`, click Save, open the page again and use `assert_value`: the old value must be back.

If such a test stops after step 2, the runner puts the old value back itself. `response_snapshot.settings_put_back` says whether that worked.

`app/services/setting_tests.py` completes generated tests that change a setting without saving or checking it. It does so only when the project is not `production`, the page is a settings or edit page with exactly one Save button, and neither page nor field concerns payments, messages, connections, passwords, staff or roles. These tests are always `is_destructive`, so they need the destructive confirmation.

Generated tests are discarded when they click a button without a name and only guess what it does, and, for a `production` project, when they change data.

## Styled controls and waiting

- Websites often draw their own lists (Select2 and similar) and switches over a hidden `<select>` or `<input>`. `app/automation/styled_controls.py` recognises these and uses the visible part, as a user would. Anything else that lies over an element, such as a pop-up, still blocks the test.
- After every click, and after pressing Enter, the runner waits until the requests that it started are answered (at most 10 seconds), so that leaving the page does not cancel a save.
- `assert_text` and `assert_url` wait up to 5 seconds for the page to catch up.
- Messages that the website shows after a click are kept in `step_results[].page_messages` and used in the explanation of a failure.
- A field whose label ends in a star counts as required in the AI prompt. A generated "create" test that forgets a required list gets its first option.

## Signed in or not

`structured_definition.session` says whether a test starts signed in (`authenticated`) or as a visitor (`anonymous`). Tests written before the project had a login do not say it. For them the newest exploration decides: a page marked `public`, or found before the login was saved, opens without the login, because pages such as "Forgot password" send a signed-in browser on to the dashboard. Otherwise the login of the run is used.

## Deciding what to click

`app/automation/click_choice.py` compares the element that the selector leads to with the words of the approved step (`target_description`) before each click:

- The names fit: it is clicked.
- They do not fit, or the element is gone, hidden or not unique: the only element with the wanted name is clicked instead. With none or several, nothing is guessed.
- The element would delete, pay or sign out although the approved words do not say so: it is not clicked and the test is blocked.
- Names that cannot be compared, for example in another language: the approved element is clicked.

A welcome or cookie pop-up that lies over the target is closed with a button that plainly closes ("Close", "No thanks"). Pop-ups that the test opened, that contain fields or a CAPTCHA, or that only offer to agree stay, and the test is blocked.

The rules are fixed, no AI takes part, and only the target of an approved step is replaced, by one with the approved name. Each decision is kept in `step_results[].notes` and shown in the report (`step_notes`). `allow_self_heal: false` turns the search off for a step.
