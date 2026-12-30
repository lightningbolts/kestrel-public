"""Alembic environment for the core, ingest, and ml schemas.

Revisions are raw SQL files next to their Python stubs (see sqlfile.py). There is no
SQLAlchemy model metadata, so autogenerate is off: write each migration by hand, and update
packages/schema/schema.sql in the same pull request (AGENTS.md rule 23).
"""

import os
import ssl
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from alembic import context
from sqlalchemy import create_engine, pool


def ssl_context(sslmode: str, rootcert: str = "") -> ssl.SSLContext | bool | None:
    """pg8000's ssl_context for a libpq `sslmode` and optional `sslrootcert` (decision 0029).

    The rules match kestrel_ingest.db. None keeps pg8000's default (try TLS, fall back to plain
    text), and False never tries TLS.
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
    raise SystemExit(
        f"unsupported sslmode {sslmode!r}: use disable, require, verify-ca, or verify-full"
    )


def engine_args() -> tuple[str, dict[str, Any]]:
    """The SQLAlchemy URL and pg8000 connect arguments for DATABASE_URL."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set (see .env.example)")
    # pg8000 is the driver (BSD-3-Clause). psycopg is LGPL; decision 0001.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+pg8000://" + url[len(prefix) :]
            break
    parts = urlsplit(url)
    query = parse_qsl(parts.query)
    last = dict(query)
    rest = urlencode([(k, v) for k, v in query if k not in ("sslmode", "sslrootcert")])
    ctx = ssl_context(last.get("sslmode", ""), last.get("sslrootcert", ""))
    connect_args = {} if ctx is None else {"ssl_context": ctx}
    return urlunsplit(parts._replace(query=rest)), connect_args


def run() -> None:
    if context.is_offline_mode():
        raise SystemExit("Offline mode is not supported: the revisions are SQL files.")
    url, connect_args = engine_args()
    engine = create_engine(url, poolclass=pool.NullPool, connect_args=connect_args)
    with engine.connect() as connection:
        # Decision 0063: default migration lock/statement timeouts so DDL waits past
        # live ingest transactions instead of hitting Supabase's 2-minute role timeout.
        connection.exec_driver_sql("SET lock_timeout = '15min'")
        connection.exec_driver_sql("SET statement_timeout = '20min'")
        connection.commit()
        context.configure(connection=connection, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()


run()
