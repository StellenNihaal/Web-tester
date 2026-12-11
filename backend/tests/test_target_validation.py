import pytest

from app.security.target_validation import TargetValidationError, validate_target_url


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
