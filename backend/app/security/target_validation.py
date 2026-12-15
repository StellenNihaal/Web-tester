import ipaddress
import re
import socket
from typing import Any
from urllib.parse import ParseResult, urlparse


class TargetValidationError(ValueError):
    """Raised when a target URL fails scheme, domain, or SSRF validation."""


ALLOWED_SCHEMES = {"http", "https"}

_DEFAULT_PORTS = {"http": 80, "https": 443}
_DNS_LABEL_RE = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
_NUMERIC_LABEL_RE = re.compile(r"(?:[0-9]+|0x[0-9a-f]*)")
_LOCAL_ONLY_SUFFIXES = ("localhost", "local", "internal", "home.arpa")

# Curated (not the full Public Suffix List): entries here would authorize unrelated third-party sites.
_CC_SECOND_LEVEL_LABELS = {"ac", "co", "com", "edu", "gob", "gov", "mil", "net", "org"}
_SHARED_SUFFIXES = {
    "go.id", "go.jp", "go.kr", "go.th", "in.th", "ltd.uk", "me.uk", "ne.jp", "ne.kr", "nhs.uk",
    "or.at", "or.id", "or.jp", "or.kr", "or.th", "plc.uk", "sch.uk", "web.id",
    "amazonaws.com", "s3.amazonaws.com", "appspot.com", "azurewebsites.net", "blogspot.com",
    "cloudfront.net", "firebaseapp.com", "fly.dev", "github.io", "gitlab.io", "herokuapp.com",
    "netlify.app", "ngrok-free.app", "ngrok.io", "onrender.com", "pages.dev", "run.app",
    "surge.sh", "vercel.app", "web.app", "workers.dev",
}


def _is_disallowed_ip(ip_str: str) -> bool:
    ip_obj = ipaddress.ip_address(ip_str)
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _parse_url(url: str) -> ParseResult:
    """Parse a URL, reporting malformed hosts and ports as TargetValidationError."""
    try:
        parsed = urlparse(url.strip())
        _ = parsed.port
    except ValueError as exc:
        raise TargetValidationError("Invalid URL (malformed host or port).") from exc
    return parsed


def normalize_url_for_comparison(url: str) -> str:
    """Return a canonical form used only to decide whether two URLs are effectively the same."""
    parsed = _parse_url(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().strip(".")
    if ":" in host:
        host = f"[{host}]"
    userinfo, has_userinfo, _ = parsed.netloc.rpartition("@")
    port = "" if parsed.port in (None, _DEFAULT_PORTS.get(scheme)) else f":{parsed.port}"
    return parsed._replace(
        scheme=scheme,
        netloc=f"{userinfo}{has_userinfo}{host}{port}",
        path="" if parsed.path == "/" else parsed.path,
    ).geturl()


def normalize_allowed_domain(entry: Any, *, allow_local: bool = False) -> str:
    """Validate one allowed-domain entry and return its canonical hostname or IP literal.

    Entries also authorize their subdomains, so bare TLDs and shared public suffixes are rejected.
    """
    if not isinstance(entry, str) or not entry.strip():
        raise TargetValidationError("Allowed domain entries must be non-empty hostnames.")
    domain = entry.strip().lower().removesuffix(".")

    try:
        ip_obj = ipaddress.ip_address(domain)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if not allow_local and _is_disallowed_ip(domain):
            raise TargetValidationError(f"Allowed domain '{domain}' is a restricted IP address.")
        return str(ip_obj)

    labels = domain.split(".")
    if (
        len(domain) > 253
        or not all(_DNS_LABEL_RE.fullmatch(label) for label in labels)
        or _NUMERIC_LABEL_RE.fullmatch(labels[-1])
    ):
        raise TargetValidationError(
            f"Invalid allowed domain '{entry}'. Use a plain hostname without scheme, port, path, or wildcard."
        )

    if any(domain == suffix or domain.endswith(f".{suffix}") for suffix in _LOCAL_ONLY_SUFFIXES):
        if not allow_local:
            raise TargetValidationError(f"Allowed domain '{domain}' is a local or internal hostname.")
        if domain == "localhost" or len(labels) > 1:
            return domain

    is_cc_suffix = len(labels) == 2 and len(labels[1]) == 2 and labels[0] in _CC_SECOND_LEVEL_LABELS
    if len(labels) == 1 or is_cc_suffix or domain in _SHARED_SUFFIXES:
        raise TargetValidationError(
            f"Allowed domain '{domain}' is too broad. Specify a registrable domain or hostname."
        )
    return domain


def normalize_allowed_domains(entries: list[Any], *, allow_local: bool = False) -> list[str]:
    """Validate and canonicalize allowed-domain entries, dropping duplicates but keeping order."""
    if not entries:
        raise TargetValidationError("At least one allowed domain is required.")
    return list(
        dict.fromkeys(normalize_allowed_domain(entry, allow_local=allow_local) for entry in entries)
    )


def extract_hostname(url: str) -> str:
    """Parse and return the normalized lowercase hostname of a URL."""
    parsed = _parse_url(url)
    if not parsed.hostname:
        raise TargetValidationError(f"Invalid URL (missing hostname): {url}")
    host = parsed.hostname.lower().strip(".")
    if not host:
        raise TargetValidationError(f"Invalid URL (empty hostname): {url}")
    return host


def is_domain_allowed(
    hostname: str,
    allowed_domains: list[str],
    allowed_tenant_subdomains: list[str] | None = None,
) -> bool:
    """Check whether hostname matches any allowed domain (exact or authorized tenant subdomain)."""
    normalized_host = hostname.lower().strip(".")
    if not normalized_host:
        return False

    normalized_tenants: set[str] | None = None
    if allowed_tenant_subdomains is not None:
        normalized_tenants = {
            t.lower().strip(".") for t in allowed_tenant_subdomains if t and t.strip(".")
        }

    for domain in allowed_domains:
        d = domain.lower().strip(".")
        if not d:
            continue
        if normalized_host == d:
            return True
        if normalized_host.endswith(f".{d}"):
            if normalized_tenants is None:
                return True
            prefix = normalized_host[: -(len(d) + 1)]
            first_label = prefix.split(".")[0] if prefix else ""
            if (
                normalized_host in normalized_tenants
                or prefix in normalized_tenants
                or (first_label and first_label in normalized_tenants)
            ):
                return True
    return False


def extract_tenant_redirect_info(
    original_url: str,
    final_url: str,
    *,
    allowed_domains: list[str] | None = None,
    allowed_tenant_subdomains: list[str] | None = None,
    redirect_chain: list[str] | None = None,
) -> dict[str, Any]:
    """Extract root_domain, tenant_id, and redirect metadata from original and final URLs."""
    orig_host = extract_hostname(original_url)
    final_host = extract_hostname(final_url)

    root_domain = final_host
    if allowed_domains:
        matching_roots = [
            d.lower().strip(".")
            for d in allowed_domains
            if d and d.strip(".")
            and (
                final_host == d.lower().strip(".")
                or final_host.endswith(f".{d.lower().strip('.')}")
            )
        ]
        if matching_roots:
            # Prefer the shortest matching root domain (e.g. qwaiting.com over acme.qwaiting.com)
            root_domain = min(matching_roots, key=len)
    elif final_host.endswith(f".{orig_host}"):
        root_domain = orig_host
    elif orig_host.endswith(f".{final_host}"):
        root_domain = final_host

    tenant_id: str | None = None
    if final_host != root_domain and final_host.endswith(f".{root_domain}"):
        prefix = final_host[: -(len(root_domain) + 1)]
        explicit_tenants = {
            t.lower().strip(".") for t in (allowed_tenant_subdomains or []) if t and t.strip(".")
        }
        if prefix and (prefix != "www" or prefix in explicit_tenants or final_host in explicit_tenants):
            tenant_id = prefix

    chain = list(redirect_chain) if redirect_chain else [original_url.strip()]
    if not chain or chain[-1] != final_url.strip():
        chain.append(final_url.strip())

    return {
        "original_url": original_url.strip(),
        "final_url": final_url.strip(),
        "root_domain": root_domain,
        "tenant_id": tenant_id,
        "redirect_chain": chain,
    }


def validate_target_url(
    url: str,
    allowed_domains: list[str] | None = None,
    *,
    allow_local: bool = False,
    allowed_tenant_subdomains: list[str] | None = None,
) -> str:
    """
    Validate a target URL for scheme, domain allowlist, tenant policy, and SSRF protection.

    Raises TargetValidationError if the URL is invalid or disallowed.
    """
    cleaned = url.strip()
    parsed = _parse_url(cleaned)

    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise TargetValidationError(
            f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are allowed."
        )

    if not parsed.hostname:
        raise TargetValidationError(f"Invalid URL (missing hostname): {cleaned}")

    hostname = parsed.hostname.lower().strip(".")
    if not hostname:
        raise TargetValidationError(f"Invalid URL (empty hostname): {cleaned}")

    if allowed_domains is not None and not is_domain_allowed(
        hostname, allowed_domains, allowed_tenant_subdomains=allowed_tenant_subdomains
    ):
        raise TargetValidationError(
            f"Domain '{hostname}' is not in the project's allowed domains."
        )

    if not allow_local:
        # Check literal IP first
        try:
            if _is_disallowed_ip(hostname):
                raise TargetValidationError(
                    f"Target host '{hostname}' resolves to a restricted IP range."
                )
        except ValueError:
            # Not a literal IP; resolve via DNS
            try:
                addr_infos = socket.getaddrinfo(hostname, parsed.port or 80, type=socket.SOCK_STREAM)
            except (socket.gaierror, UnicodeError) as exc:
                raise TargetValidationError(
                    f"Unable to resolve target hostname '{hostname}'."
                ) from exc

            for info in addr_infos:
                resolved_ip = info[4][0]
                if _is_disallowed_ip(resolved_ip):
                    raise TargetValidationError(
                        f"Target host '{hostname}' resolved to restricted IP '{resolved_ip}'."
                    )

    return cleaned
