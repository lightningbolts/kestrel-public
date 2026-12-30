"""K-468 (decision 0521): `python -m kestrel_ingest.fiscal.link_fill <adapter>` runs this file as
`__main__`, a second copy of the module. On 2026-12-04 every production fill failed at once on
`assert isinstance(found, Reader)`: the adapters' readers are instances of the imported module's
Reader, not `__main__`'s. The command line now hands off to the imported module."""

from __future__ import annotations

import runpy

import pytest
from kestrel_ingest.fiscal import link_fill


def test_every_reader_loads_from_a_second_copy_of_the_module() -> None:
    copy = runpy.run_module(link_fill.MODULE, run_name="link_fill_copy", alter_sys=True)
    for source in link_fill.READERS:
        assert copy["reader"](source).source == source


def test_the_command_line_runs_the_imported_module(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake_main(argv: list[str]) -> int:
        for source in link_fill.READERS:
            seen.append(link_fill.reader(source).source)
        return 0

    monkeypatch.setattr(link_fill, "main", fake_main)
    monkeypatch.setattr("sys.argv", ["link_fill", "pa-palegis", "--dry-run"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module(link_fill.MODULE, run_name="__main__")
    assert done.value.code == 0
    assert seen == list(link_fill.READERS)
