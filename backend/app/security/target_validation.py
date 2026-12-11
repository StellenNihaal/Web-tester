import ipaddress
import socket
from typing import Any
from urllib.parse import urlparse


class TargetValidationError(ValueError):
    """Raised when a target URL fails scheme, domain, or SSRF validation."""


ALLOWED_SCHEMES = {"http", "https"}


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


def extract_hostname(url: str) -> str:
    """Parse and return the normalized lowercase hostname of a URL."""
    parsed = urlparse(url.strip())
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
    parsed = urlparse(cleaned)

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
            except socket.gaierror as exc:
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
