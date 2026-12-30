import pytest

from app.core.ssrf import UnsafeUrlError, validate_public_url


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/file",
        "https://localhost/admin",
        "https://app.localhost/admin",
        "http://127.0.0.1/health",
        "http://10.0.0.5/health",
        "http://172.16.0.9/health",
        "http://192.168.1.10/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/health",
        "https://user:pass@example.com/health",
        "https://example.com@127.0.0.1/health",
    ],
)
def test_blocked_urls(url) -> None:
    with pytest.raises(UnsafeUrlError):
        validate_public_url(url, resolver=lambda host: ["93.184.216.34"])


def test_hostname_resolving_to_private_ip_blocked() -> None:
    with pytest.raises(UnsafeUrlError):
        validate_public_url(
            "https://sneaky.example.com/health", resolver=lambda host: ["10.1.2.3"]
        )


def test_mixed_resolution_blocked() -> None:
    with pytest.raises(UnsafeUrlError):
        validate_public_url(
            "https://mixed.example.com/health",
            resolver=lambda host: ["93.184.216.34", "192.168.0.1"],
        )


def test_unresolvable_host_blocked() -> None:
    def boom(host):
        raise OSError("no dns")

    with pytest.raises(UnsafeUrlError):
        validate_public_url("https://missing.example.com/health", resolver=boom)


def test_public_url_allowed() -> None:
    url = "https://example.onrender.com/health"
    assert validate_public_url(url, resolver=lambda host: ["93.184.216.34"]) == url
    assert validate_public_url("https://93.184.216.34/health") == "https://93.184.216.34/health"
