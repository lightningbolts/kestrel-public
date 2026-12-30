"""K-1132: a feed's cursor is sent only when this host's copy of it is not the stored one."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline import cursor_copy
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn, scratch_db  # noqa: F401

VALUE = {
    "bb": [1, 2.5, None, True, {"é": "naïve “quote”", "z": 'a\nb\t"\\'}],
    "a": {"longer": 1, "b": -3, "ab": []},
    "ü": {},
    "zz": "",
}


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("KESTREL_CURSOR_COPIES", str(tmp_path / "copies"))
    yield tmp_path / "copies"


class Watched:
    """The connection, keeping the last row each cursor was sent."""

    def __init__(self, real: Any) -> None:
        self.real, self.rows = real, []

    def commit(self) -> None:
        self.real.commit()

    def cursor(self) -> Any:
        cur, rows = self.real.cursor(), self.rows

        class C:
            def execute(self, *a: Any) -> None:
                cur.execute(*a)

            def fetchone(self) -> Any:
                rows.append(cur.fetchone())
                return rows[-1]

        return C()


def test_an_unchanged_cursor_is_not_sent(conn: Any) -> None:  # noqa: F811
    save_cursor(conn, "k1132", WA, Cursor(VALUE))
    db = Watched(conn)
    assert load_cursor(db, "k1132", WA).value == VALUE
    assert db.rows == [[None]] or db.rows == [(None,)]  # the text saved is the text Postgres prints


def test_a_cursor_another_host_saved_is_read(conn: Any, folder: Path) -> None:  # noqa: F811
    save_cursor(conn, "k1132", WA, Cursor(VALUE))
    cur = conn.cursor()
    cur.execute("""update ingest.cursors set cursor = '{"new": 1}' where adapter = 'k1132'""")
    conn.commit()
    assert load_cursor(conn, "k1132", WA).value == {"new": 1}
    db = Watched(conn)
    assert load_cursor(db, "k1132", WA).value == {"new": 1}
    assert db.rows[0][0] is None
    # A damaged copy is replaced, and a row that is not there is no cursor whatever the copy says.
    for path in folder.iterdir():
        path.write_bytes(b"\xff{")
    assert load_cursor(conn, "k1132", WA).value == {"new": 1}
    cursor_copy.write("k1132-none", WA, '{"old": 1}')
    assert load_cursor(conn, "k1132-none", WA).value == {}


def test_a_host_that_cannot_keep_a_copy_still_works(
    conn: Any,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("KESTREL_CURSOR_COPIES", str(tmp_path / "file"))
    save_cursor(conn, "k1132", WA, Cursor(VALUE))
    assert cursor_copy.read("k1132", WA) is None
    assert load_cursor(conn, "k1132", WA).value == VALUE
