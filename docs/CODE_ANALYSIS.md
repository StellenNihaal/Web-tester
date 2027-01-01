# Code Analysis and Suggested Fixes

How the tool gets from source code to tests, bug reports and fixes.

```text
ZIP or folder -> code_source   text files only, secrets masked
              -> code_routes   API endpoints and pages
              -> code_rules    likely bugs, by fixed rules
              -> AI review     optional; each problem must quote code that exists
              -> code_analyses row + codebase endpoints + masked code in storage/code/
              -> backend_test_generation -> click or auto-run -> run -> bug_reports with suggested_fix
```

## Using it

1. Open the project and then **Testing Tools > Code Analysis**, choose the ZIP file of the project (without `node_modules` and `vendor`), and click **Analyse Code**.
2. Look at the likely bugs and addresses. With an AI key, API tests are written next and appear under Backend Testing.
3. Run the tests. With "Run new tests by themselves" switched on for the project, the critical ones start alone.
4. Open a bug report: **Suggested fix** shows the steps and the place in the code. **AI Explanation** adds a possible change.

On a development computer, `CODE_FOLDERS=["C:/xampp/htdocs"]` in `.env` allows reading a folder instead of a ZIP file. Restart the API and the worker after changing it.

## What is recognised

| Kind | Supported |
|---|---|
| API endpoints | FastAPI, Flask, Express-like servers, NestJS, Next.js, Laravel (`routes/api.php`), plain PHP files that answer with JSON, Django (`path()`, only as `GET`) |
| Pages | Laravel (`routes/web.php`), React Router, Vue Router, Next.js, Django, plain PHP |
| Bug rules | Python, JavaScript/TypeScript, Vue, Svelte, PHP; see `RULES` in `code_rules.py` |

## Limits

- A finding is a place worth looking at, not a proven bug. Only a test that ran shows what the website really does.
- Addresses that a program builds while running, and login checks in a global middleware, cannot be seen.
- At most 4000 files, 30 MB of code and 400 KB per file; at most 150 endpoints go to the test writer.
- The AI reads about 60,000 characters of the most important files, in one request.
- The project's AI model reads the code. In "Automatic", when Gemini does not answer, the request goes to OpenRouter, then
  OpenAI, then Claude, as far as there are keys. Providers of `:free` models mostly keep what
  they get. The page then warns about it and leaves "Let the AI read the code" off until it is ticked.
- Another language or framework needs a new parser in `code_routes.py` or new rules in `code_rules.py`.
