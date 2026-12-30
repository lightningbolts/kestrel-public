"""Database connection for the importers.

The importers write `core` and `ingest`, so they connect as the normalizer role (AGENTS.md
rule 2). KESTREL_NORMALIZER_DATABASE_URL overrides the local default, which uses the local
password from docs/decisions/0001-k01-local-database.md and the checkout's KESTREL_DB_NAME.
"""

from __future__ import annotations

import os
from typing import Any

from kestrel_ingest import db


def normalizer_url() -> str:
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if url:
        return url
    host = os.environ.get("KESTREL_DB_HOST", "localhost")
    db = os.environ.get("KESTREL_DB_NAME", "kestrel")
    return f"postgres://kestrel_normalizer:kestrel_normalizer@{host}:5432/{db}"


def connect(url: str | None = None, *, session: bool = False) -> Any:
    return db.connect(url or normalizer_url(), session=session)
