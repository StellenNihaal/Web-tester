# Deployment & Operations Guide

## 1. Environment Configuration

1. Copy `.env.example` to `.env` and populate production secrets:
   - `APP_ENV=production`
   - `DEBUG=false`
   - `ALLOW_LOCAL_TARGETS=false` (prevents SSRF against localhost/private networks)
   - `VAULT_MASTER_KEY` — generate with:
     ```powershell
     .\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
     ```
   - `SECRET_KEY` — strong random 64-character secret
   - `GEMINI_API_KEY` — Google Gemini API key
   - `OPENROUTER_API_KEY` (optional) — second AI service, asked only when Gemini fails or its limit is reached. `OPENROUTER_MODEL` chooses the model, or several separated by commas: OpenRouter then tries the next when one is busy or down (useful for `:free` models, which work with a zero balance, about 50 requests a day). The same prompts (addresses, titles and forms of the crawled pages, never passwords) then go to OpenRouter; models that end in `:free` may keep them for training, and are asked without thinking time (Nemotron otherwise spent its whole answer thinking and wrote no tests). An answer cut off for length is asked again for fewer tests at a time (15, 7, then 4). Knowledge search (RAG) always needs the Gemini key
   - `OPENAI_API_KEY` (optional) — OpenAI, from https://platform.openai.com/api-keys; it needs a balance there. `OPENAI_MODELS` lists the models a project can choose, separated by commas; in "Automatic" the first one is asked last, after Gemini and OpenRouter failed, which then costs money. `ANTHROPIC_API_KEY` and `ANTHROPIC_MODELS` do the same for Claude (key from https://platform.claude.com), which is asked after OpenAI; the package `anthropic` must be installed (`pip install -r backend/requirements.txt`). `GEMINI_MORE_MODELS` lists further Gemini models to choose. Restart the API and the workers after a change, and run `alembic upgrade head` once for the column `projects.ai_model`
   - `DATABASE_URL` — MySQL connection string (`mysql+pymysql://user:pass@host:3306/web_tester`)

---

## 2. HTTPS / TLS Certificates (Nginx)

`docker/nginx.conf` terminates TLS on port `443`, redirects HTTP (`80`) to HTTPS (`443`), and sets HSTS, `X-Frame-Options: DENY`, and `X-Content-Type-Options: nosniff`.

Place your TLS certificate and private key in `docker/certs/`:
- `docker/certs/server.crt`
- `docker/certs/server.key`

For local HTTPS testing with OpenSSL on Windows:
```powershell
New-Item -ItemType Directory -Path docker\certs -Force
openssl req -x509 -nodes -days 365 -newkey rsa:2048 -keyout docker\certs\server.key -out docker\certs\server.crt -subj "/CN=localhost"
```

---

## 3. Docker Compose Production Deployment

`docker-compose.yml` isolates `mysql`, `redis`, `frontend-worker`, and `backend-worker` on an internal bridge network (`internal_net`), exposing only Nginx (`80`/`443`) on `public_net`.

```powershell
docker compose up -d --build
docker compose exec backend alembic upgrade head
```

---

## 4. Windows Local Development Commands

- **Run Alembic Migrations**:
  ```powershell
  cd backend; ..\.venv\Scripts\alembic.exe upgrade head
  ```
- **Run FastAPI Backend**:
  ```powershell
  cd backend; ..\.venv\Scripts\python.exe ..\scripts\dev_reload.py api --port 8000
  ```
- **Run Celery Worker (Windows)**:
  ```powershell
  cd backend; ..\.venv\Scripts\python.exe ..\scripts\dev_reload.py worker
  ```
  `dev_reload.py` restarts the API or worker by itself when code in `backend/app` changes. It first checks that the new
  code loads (otherwise the old version keeps running) and waits for running jobs and requests to finish. Changed
  settings, new packages and new migrations still need a manual step.
- **Run React Dashboard**:
  ```powershell
  cd frontend\dashboard; npm run dev
  ```
- **Open the Dashboard to the Local Network (by IP)**:
  ```powershell
  cd frontend\dashboard; npx vite --host 0.0.0.0 --port 4173 --strictPort
  ```
  This is the development server: changes appear in open browsers without a rebuild.
  Other devices open `http://<this-pc-ip>:4173`. Only the dashboard port is exposed: it forwards `/api` to the API on
  `127.0.0.1:8000` (override with `API_PROXY_TARGET`), so keep the API, MySQL and Redis private. Traffic is plain HTTP
  and registration is open, so use this only on a trusted network; use the Nginx/TLS setup in sections 2-3 for anything public.

### Running the backend tests

```powershell
cd backend; . "$env:USERPROFILE\webtester\Use-WebTester.ps1" test; ..\.venv\Scripts\python.exe -m pytest
```
The tests can only use the database `web_tester_test`. `tests/db_guard.py` checks every MySQL connection and statement, also
in the programs that tests start, and the suite does not start when it is configured for another database. Do not run pytest
with `--noconftest`: that is the one option that leaves the guard out. One test runs Alembic commands against
`web_tester_test`; leave it out with `--deselect` if the schema must not be touched:
`tests/test_auto_signup_batch_service.py::test_migration_downgrade_refuses_history_deletion_and_legacy_null_compatibility`.

### Testing the job pipeline

`tests/test_chunk11_9_celery_redis_integration.py` starts its own Redis (on a free port), API and Celery worker as separate
processes and runs jobs through them against a local website. It needs `web_tester_test` and a `redis-server` program (found on
`PATH`, under `~/webtester/redis`, or through `WEBTESTER_REDIS_SERVER`); without one it is skipped. A running app is not touched.
```powershell
cd backend; . "$env:USERPROFILE\webtester\Use-WebTester.ps1" test; ..\.venv\Scripts\python.exe -m pytest tests\test_chunk11_9_celery_redis_integration.py
```

---

## 4b. Free setup on Oracle Cloud (Always Free)

One Always Free Ampere server (Ubuntu 24.04, `VM.Standard.A1.Flex`, up to 4 OCPU and 24 GB) runs the whole Docker Compose setup above. All images and Playwright Chromium work on its ARM processor.

1. In the subnet's Security List, allow TCP 80 and 443 from `0.0.0.0/0`. Oracle's Ubuntu image also blocks them inside the server:
   ```bash
   sudo iptables -I INPUT 6 -p tcp -m multiport --dports 80,443 -m state --state NEW -j ACCEPT
   sudo netfilter-persistent save
   ```
2. Install Docker: `curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker $USER`, then log in again.
3. `git clone` the repository and create `.env` from `.env.example`: `APP_ENV=production`, new `SECRET_KEY`, `VAULT_MASTER_KEY`, `MYSQL_PASSWORD` and `MYSQL_ROOT_PASSWORD`, the AI keys, `ALLOW_LOCAL_TARGETS=false`, `CORS_ORIGINS=["https://<address>"]`.
4. HTTPS without buying a domain: `<address>` is the public IP with dashes plus `.sslip.io` (for example `129-1-2-3.sslip.io`).
   ```bash
   sudo apt install -y certbot
   sudo certbot certonly --standalone -d <address>
   mkdir -p docker/certs
   sudo cp /etc/letsencrypt/live/<address>/fullchain.pem docker/certs/server.crt
   sudo cp /etc/letsencrypt/live/<address>/privkey.pem docker/certs/server.key
   ```
   The certificate lasts 90 days. To renew: `docker compose stop frontend`, `sudo certbot renew`, copy the two files again, `docker compose start frontend`.
5. `docker compose up -d --build`. The API brings the database tables up to date on every start.
6. Open `https://<address>`, create the accounts you need, then set `SIGNUP_OPEN=false` in `.env` and run `docker compose up -d`.

Oracle may take back an Always Free server that stays almost idle for 7 days. Upgrading the account to Pay As You Go stops that and still costs nothing within the free limits.

## 4c. Hostinger VPS

Shared and cloud web hosting do not fit: Docker needs root access. Take a VPS with Ubuntu 24.04 (KVM 4 with 4 vCPU and 16 GB is recommended, KVM 2 with 8 GB is the estimated minimum).

1. In the firewall of the VPS allow TCP 22, 80 and 443 only. Point a domain, such as `tester.example.com`, to the address of the server.
2. Follow steps 2 to 6 of section 4b with that domain as `<address>`. Hostinger needs none of the `iptables` commands of step 1.
3. Jobs at a time: two by default, one in each worker. With 8 GB or less set `BACKEND_WORKER_REPLICAS=0` in `.env`; then one runs at a time. `WORKER_CONCURRENCY` raises the number for each worker; every job may open a browser.
4. Start only one `backend` container: the live login keeps its browser there.

## 5. Database Backup & Restore Strategy

Run the PowerShell backup script (retains 14 days of timestamped SQL dumps):
```powershell
.\scripts\backup_mysql.ps1 -DbHost 127.0.0.1 -DbUser root -DbName web_tester
```
Restore from a backup:
```powershell
Get-Content .\backups\web_tester_YYYYMMDD_HHMMSS.sql | C:\xampp\mysql\bin\mysql.exe -h 127.0.0.1 -u root web_tester
```

---

## 6. Known Limitations

1. **Accounts**: Every request needs a session from `POST /api/v1/auth/login`, in every `APP_ENV`. Anyone who can reach the dashboard can still create an account, which sees only its own projects. Set `SECRET_KEY`; without it, everyone is signed out when the API restarts.
2. **CAPTCHA / MFA**: Automated discovery and login intentionally stop when CAPTCHA, OTP, or third-party MFA challenges are detected. On a local installation with a screen, use **Log in by hand** next to the saved login.
3. **Windows Celery Pool**: Local Windows development requires `--pool=solo` for Celery; Linux Docker containers use standard concurrency pools. The solo pool runs one job at a time and does not enforce Celery's time limits (`MAX_EXECUTION_DURATION_S`).
4. **External Gemini API**: Requires a valid `GEMINI_API_KEY` in `.env` for live LLM test generation and AI bug explanations (deterministic fallback is used for explanations when unset).

## QA knowledge (RAG)

With `RAG_ENABLED=True`, test generation looks up QA knowledge for each group of pages. It needs Qdrant at `QDRANT_URL` and knowledge to find; without them tests are still generated, without knowledge. Load it from `backend`, with the app's settings in the environment:

- Built-in QA knowledge: `python ../scripts/load_qa_knowledge.py`
- A tester's Excel sheet: `python ../scripts/load_qa_knowledge.py --sheet "C:/path/tests.xlsx"`. Each sheet needs a header row with a title column (Feature, Scenario, Test Case...) and an Expected Result column. Its cases show the AI, for every project, how test cases are written. Add `--site example.com` to use them only for projects on that domain and its subdomains. Load a changed file again under the same name to replace the earlier version.
