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
  cd backend; ..\.venv\Scripts\fastapi.exe dev app/main.py
  ```
- **Run Celery Worker (Windows)**:
  ```powershell
  cd backend; ..\.venv\Scripts\celery.exe -A app.workers.celery_app worker --pool=solo -l info
  ```
- **Run React Dashboard**:
  ```powershell
  cd frontend\dashboard; npm run dev
  ```

---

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

1. **Authentication Header**: Project-level access control currently resolves users via `X-User-Email` (with local dev fallback when `APP_ENV != "production"`). Full JWT/session login for platform users should be layered on top before multi-tenant public exposure.
2. **CAPTCHA / MFA**: Automated discovery and login intentionally stop when CAPTCHA, OTP, or third-party MFA challenges are detected.
3. **Windows Celery Pool**: Local Windows development requires `--pool=solo` for Celery; Linux Docker containers use standard concurrency pools.
4. **External Gemini API**: Requires a valid `GEMINI_API_KEY` in `.env` for live LLM test generation and AI bug explanations (deterministic fallback is used for explanations when unset).
