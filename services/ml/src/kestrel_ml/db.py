"""Database connections from a postgres:// URL, through pg8000 (decision 0001: no psycopg).

The sslmode handling matches kestrel_ingest.db (decision 0029); ml does not depend on ingest.
"""

from __future__ import annotations

import os
import ssl
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pg8000.dbapi


def ssl_context(sslmode: str, rootcert: str = "") -> ssl.SSLContext | bool | None:
    """pg8000's ssl_context for a libpq `sslmode` and optional `sslrootcert`.

    None keeps pg8000's default (try TLS, fall back to plain text), False never tries TLS.
    """
    if sslmode == "":
        return None
    if sslmode == "disable":
        return False
    if sslmode == "require" and not rootcert:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    if sslmode in ("require", "verify-ca", "verify-full"):
        # As in libpq, require with a root certificate checks the certificate like verify-ca.
        ctx = ssl.create_default_context(cafile=rootcert or None)
        ctx.check_hostname = sslmode == "verify-full"
        return ctx
    raise ValueError(
        f"unsupported sslmode {sslmode!r}: use disable, require, verify-ca, or verify-full"
    )


def connect(url: str) -> Any:
    parts = urlparse(url)
    query = parse_qs(parts.query)
    return pg8000.dbapi.connect(
        host=parts.hostname or "localhost",
        port=parts.port or 5432,
        database=parts.path.lstrip("/"),
        user=unquote(parts.username or ""),
        password=unquote(parts.password or ""),
        ssl_context=ssl_context(query.get("sslmode", [""])[-1], query.get("sslrootcert", [""])[-1]),
    )


def ml_url() -> str:
    """KESTREL_ML_DATABASE_URL, the kestrel_ml role: the only writer of `ml` (AGENTS.md rule 2).

    Without it, the local database and local role password (decision 0001).
    """
    url = os.environ.get("KESTREL_ML_DATABASE_URL")
    if url:
        return url
    db = os.environ.get("KESTREL_DB_NAME", "kestrel")
    host = os.environ.get("KESTREL_DB_HOST", "localhost")
    return f"postgres://kestrel_ml:kestrel_ml@{host}:5432/{db}"
