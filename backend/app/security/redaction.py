import json
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

SENSITIVE_KEY_PATTERN = re.compile(
    r"(access_key|api_key|apikey|token|authorization|password|passwd|secret|client_secret|cookie|session|credential|private_key)",
    re.IGNORECASE,
)

_SENSITIVE_KV_STRING_PATTERN = re.compile(
    r"(\b(?:access_key|api_key|apikey|token|authorization|password|passwd|secret|client_secret|cookie|session)\b\s*[:=]\s*(?:(?:Bearer|Basic)\s+)?(?:'[^']*'|\"[^\"]*\"|[^\s&;,\"']+)"
    r"|(?:Bearer|Basic)\s+[A-Za-z0-9\-._~+/]+=*)",
    re.IGNORECASE,
)

SECRET_REFERENCE_PATTERN = re.compile(
    r"(?:(?:Bearer|Basic)\s+)?(?:\{\{[A-Z0-9_]+\}\}|vault:[A-Za-z0-9_.:-]+)"
)

_URL_PATTERN = re.compile(r"(https?://[^\s\"'<>()]+?)(:\d+:\d+)?(?=[)\s\"'<>]|$)", re.IGNORECASE)


def redact_url(url: str) -> str:
    """Redact sensitive query parameter values in an HTTP/HTTPS URL while preserving path & non-sensitive params."""
    if not url or "?" not in url:
        return url
    try:
        parsed = urlparse(url)
        if not parsed.query:
            return url
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        changed = False
        redacted_pairs: list[tuple[str, str]] = []
        for k, v in pairs:
            if SENSITIVE_KEY_PATTERN.search(k):
                redacted_pairs.append((k, "[REDACTED]"))
                changed = True
            else:
                redacted_pairs.append((k, v))
        if not changed:
            return url
        new_query = urlencode(redacted_pairs, doseq=True)
        return urlunparse(
            (parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment)
        )
    except Exception:
        return url


def _redact_form_encoded(text: str) -> str | None:
    """Redact sensitive keys in application/x-www-form-urlencoded bodies if applicable."""
    stripped = text.strip()
    if not stripped or " " in stripped or "://" in stripped or "=" not in stripped:
        return None
    if not ("&" in stripped or SENSITIVE_KEY_PATTERN.search(stripped.split("=", 1)[0])):
        return None
    try:
        pairs = parse_qsl(stripped, keep_blank_values=True)
        if not pairs:
            return None
        changed = False
        out_pairs: list[tuple[str, str]] = []
        for k, v in pairs:
            if SENSITIVE_KEY_PATTERN.search(k):
                out_pairs.append((k, "[REDACTED]"))
                changed = True
            else:
                out_pairs.append((k, v))
        return urlencode(out_pairs, doseq=True) if changed else None
    except Exception:
        return None


def _redact_string(text: str) -> str:
    if not text:
        return text

    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        try:
            parsed_json = json.loads(text)
            if isinstance(parsed_json, (dict, list)):
                return json.dumps(redact_sensitive_data(parsed_json), ensure_ascii=False)
        except (ValueError, TypeError):
            pass

    form_redacted = _redact_form_encoded(text)
    if form_redacted is not None:
        return form_redacted

    out = _URL_PATTERN.sub(lambda m: f"{redact_url(m.group(1))}{m.group(2) or ''}", text)

    def _replace_kv(match: re.Match[str]) -> str:
        raw = match.group(0)
        low = raw.lower()
        if low.startswith("bearer "):
            return "Bearer [REDACTED]"
        if low.startswith("basic "):
            return "Basic [REDACTED]"
        if "=" in raw:
            key = raw.split("=", 1)[0]
            return f"{key}=[REDACTED]"
        if ":" in raw:
            key = raw.split(":", 1)[0]
            return f"{key}: [REDACTED]"
        return "[REDACTED]"

    return _SENSITIVE_KV_STRING_PATTERN.sub(_replace_kv, out)


def redact_sensitive_data(value: Any) -> Any:
    """Recursively redact sensitive keys, JSON strings, form bodies, URL params, headers, and secrets."""
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for k, v in value.items():
            if SENSITIVE_KEY_PATTERN.search(str(k)):
                redacted[k] = "[REDACTED]"
            else:
                redacted[k] = redact_sensitive_data(v)
        return redacted
    if isinstance(value, list):
        return [redact_sensitive_data(item) for item in value]
    if isinstance(value, str):
        return _redact_string(value)
    return value


# JSON-schema keywords that hold values; everything else in a schema is structure.
_SCHEMA_VALUE_KEYWORDS = {"const", "enum", "default", "example", "examples"}


def redact_request_definition(value: Any, *, _sensitive: bool = False) -> Any:
    """Redact a saved request or assertion so that it can still be executed.

    Unlike redact_sensitive_data, this keeps what holds no secret: {{NAME}} and vault: references, empty
    values, and the structure of a JSON schema that describes a sensitive field.
    """
    if isinstance(value, dict):
        return {
            k: _redact_schema(v)
            if k == "json_schema"
            else redact_request_definition(v, _sensitive=_sensitive or bool(SENSITIVE_KEY_PATTERN.search(str(k))))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_request_definition(v, _sensitive=_sensitive) for v in value]
    if value is None or isinstance(value, bool) or value in ("", "*"):
        return value
    if isinstance(value, str) and SECRET_REFERENCE_PATTERN.fullmatch(value.strip()):
        return value
    if _sensitive:
        return "[REDACTED]"
    return _redact_request_text(value) if isinstance(value, str) else value


def _redact_schema(node: Any, sensitive: bool = False) -> Any:
    if isinstance(node, dict):
        return {
            k: "[REDACTED]"
            if sensitive and k in _SCHEMA_VALUE_KEYWORDS
            else _redact_schema(v, sensitive or bool(SENSITIVE_KEY_PATTERN.search(str(k))))
            for k, v in node.items()
        }
    return [_redact_schema(v, sensitive) for v in node] if isinstance(node, list) else node


def _redact_request_text(text: str) -> str:
    """Redact free text, a JSON or form body, or a path with a query, leaving `name=<reference>` intact."""
    if text.lstrip().startswith(("{", "[")):
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, (dict, list)):
            cleaned = redact_request_definition(parsed)
            return text if cleaned == parsed else json.dumps(cleaned, ensure_ascii=False)
    head, mark, query = text.rpartition("?")
    if " " in text or "=" not in query or not (text.startswith("/") or SECRET_REFERENCE_PATTERN.search(text)):
        return _redact_string(text)
    parts = []
    for pair in query.split("&"):
        name, _, given = pair.partition("=")
        secret = SENSITIVE_KEY_PATTERN.search(name) and given and not SECRET_REFERENCE_PATTERN.fullmatch(given)
        parts.append(f"{name}=[REDACTED]" if secret else pair)
    return f"{head}{mark}{'&'.join(parts)}"
