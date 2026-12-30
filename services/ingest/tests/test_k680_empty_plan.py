"""K-680: an empty plan neither marks removals nor lists an empty code.

On 2026-12-09 the New York and Indiana codes ran on a machine without their legislature keys:
each plan returned no units (rule 1 skips a keyed source), the walk counted as complete, and a
core.statute_codes row with 0 sections went live. A complete walk also marks every unseen
section removed, so the same run against a loaded state would have removed all of it.
"""

from __future__ import annotations

from typing import Any

import pytest
from kestrel_ingest.statutes import __main__ as cli
from kestrel_ingest.statutes import store
from test_k679_statute_connections import (
    _args,
    _Code,
    stand_ins,  # noqa: F401  (autouse fixture)
)


class _Empty(_Code):
    def plan(self, loader: Any) -> list[Any]:
        return []


def test_an_empty_plan_is_not_a_complete_walk(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []
    monkeypatch.setattr(cli, "registry", lambda: {"aa": _Empty("aa")})
    monkeypatch.setattr(cli, "_finish_state", lambda load: seen.append(load.complete))
    assert cli.cmd_states(_args(only="aa", fetch_only=False)) == 0
    assert seen == [False]


class _Cursor:
    def __init__(self, count: int) -> None:
        self.count = count
        self.sql: list[str] = []

    def execute(self, sql: str, params: Any = None) -> None:
        self.sql.append(sql)

    def fetchone(self) -> list[int]:
        return [self.count]


class _Conn:
    def __init__(self, count: int) -> None:
        self.cur = _Cursor(count)

    def cursor(self) -> _Cursor:
        return self.cur


@pytest.mark.parametrize(("count", "written"), [(0, False), (12, True)])
def test_a_code_with_no_sections_gets_no_row(count: int, written: bool) -> None:
    conn = _Conn(count)
    got = store.write_statute_code(
        conn,
        abbr="aa",
        jurisdiction_id="ocd-jurisdiction/country:us/state:aa/government",
        name="A Code",
        short="A.C.",
        prefix="A.C.",
        slug_prefix="AA",
        source="aa-code",
        time_zone="America/New_York",
        home_url="https://aa.example/",
    )
    assert got == count
    assert any("insert into core.statute_codes" in s for s in conn.cur.sql) is written
