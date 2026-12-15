import pytest

from app.security.target_validation import (
    TargetValidationError,
    normalize_allowed_domain,
    normalize_allowed_domains,
    normalize_url_for_comparison,
    validate_target_url,
)


def test_blocks_disallowed_schemes() -> None:
    with pytest.raises(TargetValidationError):
        validate_target_url("file:///etc/passwd", allow_local=True)

    with pytest.raises(TargetValidationError):
        validate_target_url("javascript:alert(1)", allow_local=True)


def test_blocks_private_and_loopback_ips_by_default() -> None:
    for url in [
        "http://127.0.0.1:8000",
        "http://10.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.1/",
    ]:
        with pytest.raises(TargetValidationError):
            validate_target_url(url, allow_local=False)


def test_enforces_allowed_domains() -> None:
    with pytest.raises(TargetValidationError):
        validate_target_url(
            "https://evil.example.org/login",
            allowed_domains=["app.example.com"],
            allow_local=True,
        )

    valid = validate_target_url(
        "https://sub.example.com/dashboard",
        allowed_domains=["example.com"],
        allow_local=True,
    )
    assert valid == "https://sub.example.com/dashboard"


def test_allows_local_target_when_explicitly_enabled() -> None:
    url = validate_target_url(
        "http://127.0.0.1:9999/test",
        allowed_domains=["127.0.0.1"],
        allow_local=True,
    )
    assert url == "http://127.0.0.1:9999/test"


@pytest.mark.parametrize("url", ["https://[bad", "https://app.example.com:port", "https://a..b.example"])
def test_malformed_urls_raise_target_validation_error(url: str) -> None:
    with pytest.raises(TargetValidationError):
        validate_target_url(url)


@pytest.mark.parametrize(
    "entry",
    [
        "", "  ", None, 5, "https://example.com", "example.com/path", "example.com:443", "*.example.com",
        "user@example.com", "exa mple.com", "-bad.com", "a..b.com", "127.1", "2130706433", "0x7f.1",
        "com", "co.uk", "com.au", "github.io", "COM.",
        "localhost", "app.localhost", "db.internal", "127.0.0.1", "10.0.0.1", "169.254.169.254", "::1",
    ],
)
def test_rejects_unsafe_or_overly_broad_allowed_domains(entry: object) -> None:
    with pytest.raises(TargetValidationError):
        normalize_allowed_domain(entry)


def test_normalizes_allowed_domains() -> None:
    assert normalize_allowed_domains([" Example.COM. ", "example.com", "shop.example.co.uk"]) == [
        "example.com",
        "shop.example.co.uk",
    ]
    assert normalize_allowed_domain("team.github.io") == "team.github.io"
    assert normalize_allowed_domain("93.184.216.34") == "93.184.216.34"
    with pytest.raises(TargetValidationError):
        normalize_allowed_domains([])


def test_allow_local_permits_local_entries_but_not_broad_ones() -> None:
    for entry in ["localhost", "127.0.0.1", "::1", "db.internal"]:
        assert normalize_allowed_domain(entry, allow_local=True) == entry
    for entry in ["com", "local", "co.uk"]:
        with pytest.raises(TargetValidationError):
            normalize_allowed_domain(entry, allow_local=True)


def test_url_comparison_ignores_only_cosmetic_differences() -> None:
    norm = normalize_url_for_comparison
    assert norm("HTTPS://App.Example.com:443/") == norm("https://app.example.com")
    for other in [
        "http://app.example.com",
        "https://app.example.com:8443",
        "https://app.example.com/a",
        "https://app.example.com?x=1",
        "https://user:pw@app.example.com",
    ]:
        assert norm(other) != norm("https://app.example.com")
    assert norm("https://app.example.com/a/") != norm("https://app.example.com/a")
