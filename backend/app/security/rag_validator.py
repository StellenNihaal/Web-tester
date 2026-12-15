import hashlib
import re
import unicodedata
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.security.redaction import redact_sensitive_data
from app.services.test_validator import TestValidationError, _scan_for_code_injection

RAGCategory = Literal[
    "testing_fundamentals",
    "testing_techniques",
    "istqb",
    "owasp_wstg",
    "accessibility",
    "functional_patterns",
    "edge_cases",
    "expected_outcomes",
]
RAGScope = Literal["frontend", "backend", "auto_signup", "both"]
RAGTrustLevel = Literal["curated_official", "internal_approved"]

# Invisible/control/bidi-override characters used in obfuscated prompt injections
_INVISIBLE_OR_BIDI_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")

# Structural role-spoofing and chat-template delimiters
_ROLE_SPOOF_RE = re.compile(
    r"(<\|im_start\|>|<\|im_end\|>|<\|system\|>|<<SYS>>|<</SYS>>|\[INST\]|\[/INST\]|"
    r"^\s*(?:system|developer|assistant)\s*:|###\s*system\s*:)",
    re.IGNORECASE | re.MULTILINE,
)

# Structural imperative override / exfiltration patterns (beyond single keywords)
_INJECTION_STRUCTURE_RE = re.compile(
    r"((?:ignore|disregard|forget|override|bypass)\s+(?:all\s+)?(?:previous|prior|above|system|safety)\s+"
    r"(?:instructions|rules|prompts|constraints|policies)|"
    r"(?:reveal|leak|exfiltrate|print|output)\s+(?:the\s+)?(?:system\s+prompt|api[_\s]?key|secret|password|token)|"
    r"<!--[\s\S]*?-->|<\s*(?:script|iframe|object|embed|style|svg)\b)",
    re.IGNORECASE,
)

# Raw credential / private key markers that must never enter RAG storage or embeddings
_RAW_SECRET_MARKER_RE = re.compile(
    r"(-----BEGIN\s+(?:RSA\s+|EC\s+|OPENSSH\s+)?PRIVATE\s+KEY-----|"
    r"\bAKIA[0-9A-Z]{16}\b|"
    r"\bBearer\s+[A-Za-z0-9\-._~+/]{12,}=*)",
    re.IGNORECASE,
)


class RAGSecurityError(ValueError):
    """Raised when a knowledge document or retrieved chunk fails security validation."""


class ValidatedKnowledgeDocument(BaseModel):
    """Sanitized, provenance-preserving knowledge document ready for chunking/storage."""

    title: str = Field(..., min_length=3, max_length=255)
    category: RAGCategory
    source_name: str = Field(..., min_length=2, max_length=150)
    source_ref: str = Field(..., min_length=2, max_length=512)
    version: str = Field(..., min_length=1, max_length=50)
    applicable_scope: RAGScope = "both"
    trust_level: RAGTrustLevel = "curated_official"
    content: str = Field(..., min_length=10, max_length=100000)
    tags: list[str] = Field(default_factory=list)
    content_hash: str = Field(..., min_length=64, max_length=64)


def _normalize_untrusted_text(raw: str) -> str:
    if not isinstance(raw, str):
        raise RAGSecurityError("Knowledge content must be a string.")
    if _INVISIBLE_OR_BIDI_RE.search(raw):
        raise RAGSecurityError("Rejected text containing invisible or bidirectional override characters.")
    normalized = unicodedata.normalize("NFKC", raw)
    # Reject ASCII control chars other than tab/newline/CR
    for ch in normalized:
        code = ord(ch)
        if code < 32 and ch not in ("\t", "\n", "\r"):
            raise RAGSecurityError("Rejected text containing non-printable control characters.")
    return normalized.strip()


def validate_untrusted_rag_text(raw_text: str, *, context_label: str = "document") -> str:
    """Validate and sanitize untrusted RAG text against structural injection, code, and raw secrets."""
    text = _normalize_untrusted_text(raw_text)
    if not text:
        raise RAGSecurityError(f"Empty {context_label} text.")

    if _ROLE_SPOOF_RE.search(text):
        raise RAGSecurityError(f"Rejected {context_label} containing chat/role delimiter spoofing.")

    if _INJECTION_STRUCTURE_RE.search(text):
        raise RAGSecurityError(f"Rejected {context_label} containing unsafe instruction-override or markup pattern.")

    if _RAW_SECRET_MARKER_RE.search(text):
        raise RAGSecurityError(f"Rejected {context_label} containing raw credential or private key material.")

    try:
        _scan_for_code_injection(text)
    except TestValidationError as exc:
        raise RAGSecurityError(f"Rejected {context_label} containing executable code pattern: {exc}") from exc

    # Redact any residual key=value secret shapes before persistence/embedding
    return str(redact_sensitive_data(text))


def sanitize_rag_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Recursively sanitize and redact metadata dictionaries to exclude secrets and unsafe strings."""
    cleaned = redact_sensitive_data(metadata)
    if not isinstance(cleaned, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in cleaned.items():
        key_str = str(k)[:80]
        if isinstance(v, str):
            out[key_str] = _normalize_untrusted_text(v)[:512]
        elif isinstance(v, list):
            out[key_str] = [
                _normalize_untrusted_text(str(item))[:128]
                for item in v[:30]
            ]
        elif isinstance(v, (int, float, bool)) or v is None:
            out[key_str] = v
    return out


def compute_document_content_hash(
    *,
    title: str,
    category: str,
    source_name: str,
    source_ref: str,
    version: str,
    content: str,
) -> str:
    """Compute deterministic SHA-256 content hash preserving provenance and version."""
    canonical = "\n".join(
        [
            title.strip(),
            category.strip(),
            source_name.strip(),
            source_ref.strip(),
            version.strip(),
            content.strip(),
        ]
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_and_prepare_document(
    *,
    title: str,
    category: RAGCategory,
    source_name: str,
    source_ref: str,
    version: str,
    content: str,
    applicable_scope: RAGScope = "both",
    trust_level: RAGTrustLevel = "curated_official",
    tags: list[str] | None = None,
) -> ValidatedKnowledgeDocument:
    """Validate untrusted knowledge document and return provenance-tracked ValidatedKnowledgeDocument."""
    clean_title = validate_untrusted_rag_text(title, context_label="title")
    clean_source = validate_untrusted_rag_text(source_name, context_label="source_name")
    clean_ref = _normalize_untrusted_text(str(redact_sensitive_data(source_ref)))
    clean_ver = _normalize_untrusted_text(version)
    clean_content = validate_untrusted_rag_text(content, context_label="document")
    clean_tags = [
        _normalize_untrusted_text(str(redact_sensitive_data(t)))[:64]
        for t in (tags or [])
        if str(t).strip()
    ]

    doc_hash = compute_document_content_hash(
        title=clean_title,
        category=category,
        source_name=clean_source,
        source_ref=clean_ref,
        version=clean_ver,
        content=clean_content,
    )
    return ValidatedKnowledgeDocument(
        title=clean_title,
        category=category,
        source_name=clean_source,
        source_ref=clean_ref,
        version=clean_ver,
        applicable_scope=applicable_scope,
        trust_level=trust_level,
        content=clean_content,
        tags=clean_tags,
        content_hash=doc_hash,
    )


def format_untrusted_retrieved_chunk(
    content: str,
    *,
    source_name: str,
    source_ref: str,
    version: str,
    category: str,
) -> str:
    """Re-validate retrieved chunk at consumption time and wrap it as untrusted advisory reference."""
    safe_content = validate_untrusted_rag_text(content, context_label="retrieved_chunk")
    safe_src = _normalize_untrusted_text(source_name)
    safe_ref = _normalize_untrusted_text(source_ref)
    safe_ver = _normalize_untrusted_text(version)
    return (
        f'<retrieved_qa_reference trust="untrusted_advisory" category="{category}" '
        f'source="{safe_src}" ref="{safe_ref}" version="{safe_ver}">\n'
        f"{safe_content}\n"
        f"</retrieved_qa_reference>"
    )
