"""sslmode in a database URL becomes pg8000's ssl_context (decision 0029)."""

from __future__ import annotations

import ssl
from pathlib import Path

import pytest
from kestrel_ingest.db import connect_kwargs, ssl_context

# A throwaway self-signed CA (no private key kept), only for loading as sslrootcert.
_TEST_CA = """\
-----BEGIN CERTIFICATE-----
MIIBaTCCARCgAwIBAgIUWzbR1FBXqA+FnUNx0v/OjnLf5dswCgYIKoZIzj0EAwIw
GjEYMBYGA1UEAwwPa2VzdHJlbC10ZXN0LWNhMCAXDTI2MTEyMTE4NDMyNFoYDzIx
MjYxMDI4MTg0MzI0WjAaMRgwFgYDVQQDDA9rZXN0cmVsLXRlc3QtY2EwWTATBgcq
hkjOPQIBBggqhkjOPQMBBwNCAAQ+zpStGTTpUOkFGgFcf3dYBv19Dn+IjfuIA14s
q2s31Kaq+u853MVY9FhrAtL9GjrLfkx/glshm1KdA4tuDcTuozIwMDAdBgNVHQ4E
FgQUNQVKqBGs0J3lxlsRAbgQ+2LGGXYwDwYDVR0TAQH/BAUwAwEB/zAKBggqhkjO
PQQDAgNHADBEAiBTdDXRSky4w8wldem5XKWwSxjFUBDQV7jk9KW1XaNWcgIgbquc
GADcHdD/J2kVOXsh+X9FsU4bSJNID1k0gBZle54=
-----END CERTIFICATE-----
"""

URL = "postgresql://postgres.ref:p%40ss%2Fword@pooler.example.test:5432/postgres"


def test_no_sslmode_keeps_pg8000s_default_for_the_local_database() -> None:
    kw = connect_kwargs("postgres://kestrel:kestrel@localhost:5432/kestrel")
    assert kw["ssl_context"] is None
    got = (kw["host"], kw["port"], kw["database"], kw["user"])
    assert got == ("localhost", 5432, "kestrel", "kestrel")


def test_require_encrypts_without_checking_the_certificate() -> None:
    kw = connect_kwargs(URL + "?sslmode=require")
    ctx = kw["ssl_context"]
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_NONE
    assert ctx.check_hostname is False
    assert kw["password"] == "p@ss/word"
    assert kw["database"] == "postgres"


def test_verify_full_checks_certificate_and_host() -> None:
    ctx = connect_kwargs(URL + "?sslmode=verify-full")["ssl_context"]
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def test_verify_ca_checks_certificate_only() -> None:
    ctx = ssl_context("verify-ca")
    assert ctx is not None
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is False


def test_disable_never_tries_tls() -> None:
    # pg8000 reads None as "try TLS first"; only False skips it.
    assert connect_kwargs(URL + "?sslmode=disable")["ssl_context"] is False


def test_rootcert_makes_require_check_the_certificate(tmp_path: Path) -> None:
    ca = tmp_path / "ca.pem"
    ca.write_text(_TEST_CA)
    ctx = connect_kwargs(f"{URL}?sslmode=require&sslrootcert={ca}")["ssl_context"]
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is False
    full = connect_kwargs(f"{URL}?sslmode=verify-full&sslrootcert={ca}")["ssl_context"]
    assert full.check_hostname is True


@pytest.mark.parametrize("mode", ["prefer", "allow", "bogus"])
def test_modes_pg8000_cannot_honor_are_refused(mode: str) -> None:
    with pytest.raises(ValueError, match="unsupported sslmode"):
        connect_kwargs(f"{URL}?sslmode={mode}")
