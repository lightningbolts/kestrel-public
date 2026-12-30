"""K-261 (decision 0340): the transaction pooler, opt-in with KESTREL_POOL_MODE=transaction."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from kestrel_ingest.db import (
    POOL_MODE_VAR,
    SESSION_PORT,
    TRANSACTION_PORT,
    connect_kwargs,
    pooled_port,
)

POOLER = "postgres://kestrel_normalizer.ref:pw@aws-0-us-east-2.pooler.supabase.com:5432/postgres"
SRC = Path(__file__).resolve().parents[1] / "src" / "kestrel_ingest"


def test_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(POOL_MODE_VAR, raising=False)
    assert connect_kwargs(POOLER)["port"] == SESSION_PORT


def test_transaction_mode_moves_the_session_pooler(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(POOL_MODE_VAR, "transaction")
    kw = connect_kwargs(POOLER)
    assert kw["port"] == TRANSACTION_PORT
    assert kw["host"] == "aws-0-us-east-2.pooler.supabase.com"
    assert kw["user"] == "kestrel_normalizer.ref"


def test_session_callers_keep_the_session_pooler(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(POOL_MODE_VAR, "transaction")
    assert connect_kwargs(POOLER, session=True)["port"] == SESSION_PORT


@pytest.mark.parametrize(
    ("host", "port"),
    [
        ("localhost", 5432),  # the local database
        ("db.ref.supabase.co", 5432),  # the direct connection has no transaction mode
        ("aws-0-us-east-2.pooler.supabase.com", 6543),  # already the transaction pooler
        ("aws-0-us-east-2.pooler.supabase.com", 15432),  # some other port
    ],
)
def test_other_hosts_and_ports_unchanged(
    monkeypatch: pytest.MonkeyPatch, host: str, port: int
) -> None:
    monkeypatch.setenv(POOL_MODE_VAR, "transaction")
    assert pooled_port(host, port) == port


def test_other_values_mean_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(POOL_MODE_VAR, "session")
    assert connect_kwargs(POOLER)["port"] == SESSION_PORT


# A session-level SET (not SET LOCAL or SET TRANSACTION) or a temporary table outlives the
# transaction, so on the transaction pooler it would stay on a server connection that other
# clients then use.
_SESSION_STATE = re.compile(
    r"""execute\(\s*["'](set\s+(?!local\b|transaction\b)\w+|create\s+temp(orary)?\s+table)""",
    re.IGNORECASE,
)


def test_every_module_with_session_state_keeps_the_session_pooler() -> None:
    missing = []
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text()
        if not _SESSION_STATE.search(text):
            continue
        if "session=True" not in text and "needs_session = True" not in text:
            missing.append(str(path.relative_to(SRC)))
    assert missing == [], f"connect with session=True (decision 0340): {missing}"
