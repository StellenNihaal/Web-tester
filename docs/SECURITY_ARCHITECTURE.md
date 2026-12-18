# Security Architecture (`docs/SECURITY_ARCHITECTURE.md`)

## 1. Implemented Security Controls (`backend/app/security/`)

```mermaid
flowchart TD
    Req["Incoming Request"] --> Auth["access_control.py (wt_session HMAC cookie)"]
    Auth --> ProjAuth["verify_project_access (Owner or Admin)"]
    ProjAuth --> Policy["execution_policy.py (Approved-Only + Production Destructive Guard)"]
    ProjAuth --> SSRF["target_validation.py (HTTP/HTTPS Only, Domain Allowlist, Private/Metadata IP Block)"]
    Vault["credential_vault.py (Fernet AES-128-CBC+HMAC + SecretRedactionFilter)"] --> Logs["Redacted Logs, API Responses & AI Prompts"]
```

---

## 2. Control Summary & Audit Findings
- **Credential Encryption**: `AuthProfile.encrypted_credentials` is encrypted at rest with Fernet (`VAULT_MASTER_KEY`).
- **Secret Redaction**: `SecretRedactionFilter` on the root logger + `redact_sensitive_data()` in `report_generator.py` redact tokens, passwords, cookies, and API keys.
- **SSRF & Domain Guard**: `validate_target_url` blocks `127.0.0.1`, private subnets, and `169.254.169.254` unless `allow_local=True` is explicitly enabled in non-production testing.
- **Code Execution Prevention**: `test_validator.py` scans for `eval`, `exec`, `__import__`, `subprocess`, `os.system`, `<script>`, and `javascript:`; execution uses only `FRONTEND_ACTION_REGISTRY`.
- **Security Gaps Found**:
  1. Fixed: requests without a signed session cookie are refused (401) in every environment. The `X-User-Email` header and the local admin fallback are gone, and a blank `SECRET_KEY` gives a random secret per start.
  2. `frontend_tests.py` and `backend_tests.py` routes omit `verify_project_access`.
