# Conversations and Schedules

How one conversation leads from a website's address to explained test results.

```text
address -> draft project -> user creates it -> (test account) -> website_crawl, with a live picture
        -> frontend_test_generation -> user ticks and runs -> frontend/backend_execution
        -> failure_triage: website wrong, test wrong, something in the way, or not certain
```

## Using it

1. Open **New Project**, paste the address and say what matters most.
2. Check the proposed project. If the address does not say it, choose whether it is the live site. Then click **Create Project**.
3. Watch the exploration. The Exploration tab then explains what was found. When the plan is ready, untick what you do not want and click **Run**.
   While tests run, the Run tab shows the browser of the running test and its steps. When a test ends, it says so and goes on to the next test by itself. Click another test to stay with that one; **Back to Live** follows the run again. **Page map** shows the page each test is at.
   When the run has ended, the Run tab opens on its tests, failed and blocked ones first; **Page map** is still there. A test shows its plan on the left (click a line to change it; the next run uses it) and on the right its recording with a timeline of the steps, the script that runs, earlier results, the analysis, run log, requests and console. **Find the Cause** and **Find a Fix** ask the agent. **Create Bug Ticket** opens the bug report, copies a ticket or fills in a GitHub issue, which you send yourself.
4. Click **Look at the Failures**. Copy the fix prompt for a coding assistant, open the bug report, or let a wrong test be written again.
5. Go on in the same conversation, in your own words or with `/setup`, `/plan`, `/run`, `/rerun`, `/failures`, `/explore`.

With **+** in the message field you attach requirements (`.txt`, `.md`, `.docx`) or the code, from a public GitHub repository or as a ZIP file. Both belong to the project, so every later test knows them.

Say **log in and then run the tests** and the agent logs in with the saved login, says whether that worked and gets the tests ready. Without a login, or when it does not work, the login form is in the answer, and the agent goes on once it is filled in. Whatever else you have to open or enter, such as a schedule, the screen size or the test plan, is in the answer too.

## The page of a project

The right side has the steps **Setup**, **Exploration**, **Plan** and **Run**. The **+** beside them opens more tabs, which can be closed again:

| Tab | Shows |
|---|---|
| Sources | Code, documents, files for upload tests and what came out so far |
| Test Cases | Every test, grouped by use case, with its latest result |
| Test Runs | Past runs. Open one to see its results or run its tests again |
| Insights | What to do next, the results over time and the tests that cause trouble |
| Bugs | Every bug report of website and API tests. Open one for its evidence, status and suggested fix |
| Website | Explore again with other limits, saved logins, the pages found, and tests for the pages you tick |
| API | Import OpenAPI or Postman, or let the browser find the API; API logins; tests for the endpoints you tick |
| SEO Check | Checks the public pages, with a score and a report to download |
| Code Analysis | Likely bugs in the connected code and what has no test |

A test opens as its own tab to edit it, and a run has a full report with PDF and CSV. The sidebar opens the same tabs: **Testing Tools** holds Website, API, SEO Check and Code Analysis. **Settings** opens these as tabs next to the conversation:

| Setting | Holds |
|---|---|
| General | Name, extra instructions for the AI, delete the project |
| Environment | The addresses of the website, such as staging and live. Tests run on the default one; each has its own logins |
| Run Behavior | One login per run or one per test, the browser size, whether important new tests run by themselves, schedules, and the rules that always hold |
| Test Files | Files that upload tests may use, each with a note that says what it is |
| GitHub Action | A key and the workflow file for your repository. On a pull request the result is written as a comment |

Below them are the schedules, code analysis, SEO and the app settings. Drag the line between the conversation and the tabs to change their width; a double click sets the usual width.

GitHub's own machines can only start tests when they can reach this app. On a local address, use a self-hosted runner in the same network. **Share** gives another user of this installation access.

## Who does what

| Part | Does |
|---|---|
| `chat_agent.py` | The fixed order of steps. Starts jobs with the same functions as the pages, so the same checks apply |
| AI (`ChatDecision`) | Turns a free message into answer, log in, add tests, explore, run, rerun failed or explain failures. Without an AI key, simple rules do that |
| `chat_screens.py` | The fixed list of forms and screens that an answer can hold. Corrects an AI that describes the way to one or only talks about a login |
| `job_has_ended` in the worker | Starts the next step, also when no page is open. Opening the conversation catches up if that was missed |
| `failure_triage.py` | Fixed rules first, then the AI judges what is left |
| `test_schedules.py` | Starts due schedules from the Celery worker; two workers cannot start the same one |

## Rules that always hold

- Nothing is created, opened or run before the user agrees. A message that asks for a run is answered with **Ready to run**, and the tests start with a click on Run or a "yes".
- New and changed tests are approved by themselves. Unticking a test leaves it out of this run only; `/run`, schedules and GitHub Actions use every test that is not rejected or deleted.
- The AI writes tests as Playwright scripts. They are read line by line against a fixed list of commands, never executed as code.
- A message, a schedule or a GitHub Action never runs a test that changes data. That takes the tick and the confirmation in the plan, and it never happens on a production project.
- Suggested code changes are shown, never applied.
- A test whose checks were true before it did anything is not reported as a clean pass.

## Limits

- The test writer knows the fields and buttons of a page, not its texts and prices. A check of a calculated amount may therefore be missing; the comparison above is there to notice that.
- Code can only be fetched from public GitHub repositories.
- PDF documents cannot be read. Save them as `.docx` or text.
- The first 20,000 characters of a document are used.
- Schedules run only while the worker runs. Times missed meanwhile are not made up one by one.
- The live login needs a single API process, because its browser lives there.
- In results from before the step times were recorded, the places on the timeline are approximate.
- Tests run one after another.
- There are no notifications by email or chat and no command line tool yet.
