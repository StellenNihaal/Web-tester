# WebTester AI

**WebTester AI explores it, writes tests, runs them in a real browser while you watch, and explains what is broken and how to fix it.**

You work with it in a chat, in your own words. It runs on your own computer or server.

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-149ECA?logo=react&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-2EAD33?logo=playwright&logoColor=white)
![MySQL 8](https://img.shields.io/badge/MySQL-8-4479A1?logo=mysql&logoColor=white)

![A test run with the live browser next to the conversation](docs/images/live-run.png)

## Contents

- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Getting started](#getting-started)
- [Settings](#settings)
- [Running with Docker](#running-with-docker)
- [Running the tests](#running-the-tests)
- [Project structure](#project-structure)
- [Security](#security)
- [Limits](#limits)
- [Documentation](#documentation)

## What it does

| | |
|---|---|
| **Website tests** | Explores the pages, writes tests for forms, logins and navigation, and runs them in Chromium |
| **Live view** | Shows the browser of the running test and moves on to the next test by itself |
| **API tests** | Imports OpenAPI or Postman files, or finds the API by watching the browser |
| **Failure analysis** | Says in plain words whether the website or the test is probably wrong, and suggests a fix |
| **Evidence** | Video, a screenshot of each step, requests and console messages |
| **SEO check** | Checks the public pages and gives a score with a list of problems |
| **Code analysis** | Reads a ZIP file or a public GitHub repository, looks for likely bugs and links failures to lines of code |
| **Reports** | PDF, CSV, Excel, Markdown and JSON, depending on the report |
| **Automation** | Schedules, and a GitHub Action that comments on pull requests |

![The results of a run with an explained failure](docs/images/results.png)

## How it works

```mermaid
flowchart LR
    A[Website address] --> B[Explore the pages]
    B --> C[AI writes the tests]
    C --> D[You choose what runs]
    D --> E[Run in a real browser]
    E --> F[Explain failures]
    F --> G[Report and fixes]
```

The AI writes the tests, but its code is never executed. Each script is read and turned into steps from a fixed list of allowed actions, and only those steps run.

| Part | Technology |
|---|---|
| Dashboard | React 19, TypeScript, Vite, Tailwind CSS 4 |
| API | Python 3.12, FastAPI, SQLAlchemy, Alembic |
| Background jobs | Celery with Redis |
| Browser | Playwright with Chromium |
| Database | MySQL 8 |
| AI | Google Gemini; optionally OpenRouter, OpenAI or Claude |
| Knowledge search (optional) | Qdrant |

## Getting started

You need:

- Python 3.12
- Node.js 22 or newer
- MySQL 8
- Redis
- A [Gemini API key](https://aistudio.google.com/apikey), or a key for one of the other AI services

### 1. Get the code and install it

**Windows (PowerShell)**

```powershell
git clone https://github.com/StellenNihaal/Web-tester.git
cd Web-tester
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
cd frontend\dashboard; npm install; cd ..\..
Copy-Item .env.example .env
```

**Linux or macOS**

```bash
git clone https://github.com/StellenNihaal/Web-tester.git
cd Web-tester
python3.12 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
.venv/bin/python -m playwright install chromium    # on Linux add --with-deps
(cd frontend/dashboard && npm install)
cp .env.example .env
```

### 2. Create the database

```sql
CREATE DATABASE web_tester CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

### 3. Fill in `.env`

At least these:

| Setting | Value |
|---|---|
| `DATABASE_URL` | `mysql+pymysql://USER:PASSWORD@127.0.0.1:3306/web_tester` |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` |
| `SECRET_KEY` | A long random text |
| `VAULT_MASTER_KEY` | The key that encrypts saved logins. Create it with the command below |
| `GEMINI_API_KEY` | Your key |

```powershell
.\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep `VAULT_MASTER_KEY` safe. Without it, saved logins cannot be read again.

### 4. Start it

Create the tables once, and again after every update:

```powershell
cd backend
..\.venv\Scripts\alembic.exe upgrade head
```

Then use three terminals, each starting in the project folder.

**Windows**

```powershell
# 1: API
cd backend; ..\.venv\Scripts\python.exe ..\scripts\dev_reload.py api --port 8000
# 2: worker
cd backend; ..\.venv\Scripts\python.exe ..\scripts\dev_reload.py worker
# 3: dashboard
cd frontend\dashboard; npm run dev
```

**Linux or macOS**

```bash
# once, and after updates
(cd backend && ../.venv/bin/alembic upgrade head)
# 1: API
cd backend && ../.venv/bin/uvicorn app.main:app --port 8000 --reload
# 2: worker
cd backend && ../.venv/bin/celery -A app.workers.celery_app worker -Q celery --concurrency=1 -l info
# 3: dashboard
cd frontend/dashboard && npm run dev
```

Open <http://localhost:5173>, create an account and paste the address of a website. The API describes itself at <http://localhost:8000/docs>.

> [!IMPORTANT]
> Only test websites that you own or may test. Tests fill in and send forms.

## Settings

All settings are in `.env`; [.env.example](.env.example) explains them. These matter most:

| Setting | What it does |
|---|---|
| `ALLOW_LOCAL_TARGETS` | `true` lets you test websites on your own computer or network. Keep it `false` on a server |
| `SIGNUP_OPEN` | `false` stops new accounts. Set it on a public server once your accounts exist |
| `AI_RESULT_REVIEW` | `true` lets the AI judge each browser test afterwards, with one request per test |
| `OPENROUTER_API_KEY` | A second AI service, used when Gemini fails or its limit is reached |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | Add models that each project can choose |
| `CODE_FOLDERS` | Folders on this computer whose code may be analysed. Leave it empty on a shared server |

Restart the API and the worker after a change.

## Running with Docker

1. Create `.env` as above, with `APP_ENV=production`, `DEBUG=false`, and your own `MYSQL_PASSWORD` and `MYSQL_ROOT_PASSWORD`.
2. Put a TLS certificate in `docker/certs/` as `server.crt` and `server.key`.
3. Start everything:

   ```bash
   docker compose up -d --build
   ```

The dashboard is then at `https://<your-address>`. The database tables are created by themselves. With 8 GB of memory or less, set `BACKEND_WORKER_REPLICAS=0` so that only one job runs at a time.

[DEPLOYMENT.md](DEPLOYMENT.md) has the full guide, including certificates, a VPS and backups.

## Running the tests

**Dashboard**

```bash
cd frontend/dashboard
npm test
```

**API and worker.** These tests need a database of their own. They refuse to run on any database that is not called `web_tester_test`.

```sql
CREATE DATABASE web_tester_test CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

```powershell
cd backend
$env:DATABASE_URL = "mysql+pymysql://USER:PASSWORD@127.0.0.1:3306/web_tester_test"
$env:GEMINI_API_KEY = " "    # the space switches the real AI off
..\.venv\Scripts\alembic.exe upgrade head
..\.venv\Scripts\python.exe -m pytest
```

The full run takes a while, because many tests open a real browser.

## Project structure

```text
backend/
  app/
    api/            HTTP endpoints
    automation/     Browser and API test runners
    services/       AI, exploration, reports, SEO, code analysis
    workers/        Background jobs
    models/         Database tables
    schemas/        Checked formats of requests and AI answers
    security/       Access, encryption, hiding of secrets
    database/       Connection and migrations
  tests/
frontend/dashboard/ The React dashboard
docker/             Dockerfiles and nginx
scripts/            Development, backup and knowledge import
docs/               Detailed documentation
```

## Security

- AI answers are checked against fixed formats, and AI code is never executed.
- Tests that change data ask for your confirmation first and never run on a website marked as production.
- Saved logins are encrypted. Passwords and tokens are kept out of logs, API answers and AI prompts.
- Local and private network addresses are blocked unless you allow them.
- Each project is open only to its owner and the people it is shared with.

The names, addresses and forms of explored pages are sent to the AI service you choose. Videos, screenshots and PDF reports can show pages behind a login, so look at them before you share them.

Found a security problem? Please report it privately to the owner of this repository, not in a public issue.

## Limits

- Tests of one run are executed one after another.
- Some bugs need a person to decide. Such results are marked as "possible bug" or "not clear".
- Code can be read from public GitHub repositories or a ZIP file, not from private repositories.
- PDF reports show western letters only.
- Free AI plans have daily limits, which large websites can reach.

## Documentation

| Document | About |
|---|---|
| [Conversations and schedules](docs/CHAT_WORKFLOW.md) | Using the chat, every tab and setting |
| [Architecture](ARCHITECTURE.md) | The parts and how they work together |
| [API design](API_DESIGN.md) | All endpoints |
| [Database design](DATABASE_DESIGN.md) | Tables and relations |
| [Deployment](DEPLOYMENT.md) | Servers, HTTPS and backups |
| [Security requirements](SECURITY_REQUIREMENTS.md) | The rules the app must follow |
| [Development rules](AGENTS.md) | Read this before you change code |

More detailed documents are in [docs/](docs/).

## License

There is no license yet. Until one is added, all rights are reserved.
