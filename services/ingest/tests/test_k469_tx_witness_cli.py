"""K-469: `python -m kestrel_ingest.adapters.tx_witness.live [--backfill <session>]` runs the file
as `__main__`, a second copy of the module. Like link_fill after the K-468 failure (PR 570), the
command line hands off to the imported module, so the classes it raises and catches are the ones
every other module uses."""

from __future__ import annotations

import runpy

import pytest
from kestrel_ingest.adapters.tx_witness import live


def test_the_command_line_runs_the_imported_module(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_main(argv: list[str]) -> int:
        seen.append(argv)
        return 0

    monkeypatch.setattr(live, "main", fake_main)
    monkeypatch.setattr("sys.argv", ["live", "--backfill", "89R"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module(live.MODULE, run_name="__main__")
    assert done.value.code == 0
    assert seen == [["--backfill", "89R"]]


def test_a_bad_argument_is_refused_before_any_connection() -> None:
    assert live.main(["--backfil", "89R"]) == 2
    assert live.main(["--backfill"]) == 2
