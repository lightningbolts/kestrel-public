"""K-698: a statute load ends each read's transaction instead of holding it for hours.

On 2026-12-09 statute fetch and load processes sat "idle in transaction" for 4 to 12 hours after
an offline read of `ingest.raw_objects`. The open snapshots held back vacuum and made a deploy's
migration wait out its statement timeout. No database: the connection is a stand-in that counts
open transactions.
"""

from __future__ import annotations

from typing import Any

from kestrel_ingest.statutes import __main__ as cli
from kestrel_ingest.statutes.states import FetchUnit


class _Conn:
    def __init__(self) -> None:
        self.open = False

    def cursor(self) -> Any:
        conn = self

        class _Cursor:
            def execute(self, sql: str, params: tuple[Any, ...]) -> None:
                conn.open = True

            def fetchone(self) -> tuple[int, bytes, str]:
                return (1, b"\x00" * 32, "key/a")

        return _Cursor()

    def commit(self) -> None:
        self.open = False


class _Store:
    def exists(self, key: str) -> bool:
        return True

    def get(self, key: str) -> bytes:
        return b"page"


class _Run:
    errors: list[Any] = []
    counts: dict[str, int] = {"reused": 0}


def test_an_offline_read_leaves_no_transaction_open() -> None:
    conn = _Conn()
    loader = cli.StatuteLoader(conn, _Store(), _Run(), "wi-stats", None)  # type: ignore[arg-type]
    raw = loader.fetch_unit(FetchUnit(url="https://example.gov/ch1.pdf", kind="chapter"))
    assert raw is not None and raw.payload == b"page"
    assert conn.open is False
