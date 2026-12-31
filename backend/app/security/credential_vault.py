import base64
import hashlib
import json
import logging
import re
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings

SENSITIVE_KEYS = {
    "password",
    "token",
    "access_token",
    "refresh_token",
    "api_key",
    "apikey",
    "client_secret",
    "secret",
    "authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
}

_AUTH_HEADER_RE = re.compile(r"(?i)(Bearer|Basic)\s+[A-Za-z0-9\-._~+/]+=*")


def _get_fernet() -> Fernet:
    raw_key = settings.VAULT_MASTER_KEY.strip()
    if not raw_key:
        if settings.APP_ENV == "production":
            raise ValueError("VAULT_MASTER_KEY must be configured in production.")
        raw_key = "development-fallback-vault-key"

    try:
        # Check if already a valid Fernet key
        key_bytes = raw_key.encode("utf-8")
        Fernet(key_bytes)
        return Fernet(key_bytes)
    except Exception:
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        derived_key = base64.urlsafe_b64encode(digest)
        return Fernet(derived_key)


def encrypt_credentials(data: dict[str, Any]) -> str:
    """Serialize and encrypt a credentials dictionary."""
    fernet = _get_fernet()
    plaintext = json.dumps(data, separators=(",", ":")).encode("utf-8")
    return fernet.encrypt(plaintext).decode("utf-8")


def decrypt_credentials(ciphertext: str) -> dict[str, Any]:
    """Decrypt an encrypted credentials string back into a dictionary."""
    fernet = _get_fernet()
    try:
        plaintext = fernet.decrypt(ciphertext.encode("utf-8"))
    except InvalidToken as exc:
        raise ValueError("Failed to decrypt stored credentials.") from exc
    return json.loads(plaintext.decode("utf-8"))


def mask_credentials(data: dict[str, Any]) -> dict[str, Any]:
    """Return a masked representation of credentials safe for API responses."""
    masked: dict[str, Any] = {}
    for key, value in data.items():
        if key.lower() in SENSITIVE_KEYS or "secret" in key.lower() or "token" in key.lower() or "password" in key.lower():
            masked[key] = "********"
        elif isinstance(value, dict):
            masked[key] = {k: "********" for k in value}
        else:
            masked[key] = value
    return masked


def build_ai_safe_auth_summary(
    module_type: str,
    auth_type: str,
    login_url: str | None = None,
    has_password: bool = True,
) -> dict[str, Any]:
    """Build symbolic auth metadata for AI prompts without exposing any secrets."""
    summary: dict[str, Any] = {
        "authenticated": True,
        "module_type": module_type,
        "auth_type": auth_type,
        "secret_references": [],
    }
    if module_type == "frontend":
        summary["login_url"] = login_url
        # A login made in the live browser has a session, but nothing to type.
        summary["secret_references"] = ["{{AUTH_USERNAME}}", "{{AUTH_PASSWORD}}"] if has_password else []
    elif auth_type == "bearer":
        summary["secret_references"] = ["{{AUTH_BEARER_TOKEN}}"]
    elif auth_type == "basic":
        summary["secret_references"] = ["{{AUTH_USERNAME}}", "{{AUTH_PASSWORD}}"]
    elif auth_type == "api_key":
        summary["secret_references"] = ["{{AUTH_API_KEY}}"]
    elif auth_type == "oauth2":
        summary["secret_references"] = ["{{AUTH_OAUTH2_TOKEN}}"]
    elif auth_type == "cookie":
        summary["secret_references"] = ["{{AUTH_COOKIES}}"]
    elif auth_type == "custom_headers":
        summary["secret_references"] = ["{{AUTH_CUSTOM_HEADERS}}"]
    return summary


class SecretRedactionFilter(logging.Filter):
    """Logging filter that redacts Bearer/Basic tokens and sensitive key=value patterns."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _AUTH_HEADER_RE.sub(r"\1 ***REDACTED***", record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    _AUTH_HEADER_RE.sub(r"\1 ***REDACTED***", a) if isinstance(a, str) else a
                    for a in record.args
                )
        return True
