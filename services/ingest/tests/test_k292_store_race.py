"""K-292: two writers storing one key at once both succeed (identical texts share a key)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.pipeline.raw_store import LocalRawStore

KEY = "raw/text/58/5847e7aca02e167464af02f92501041ab2da91dab82d89dbec03d94ced3d4ab8.txt"


def _race(put: Any, rounds: int = 200, writers: int = 8) -> list[BaseException]:
    errors: list[BaseException] = []
    for i in range(rounds):
        start = threading.Barrier(writers)

        def write(n: int = i, start: threading.Barrier = start) -> None:
            start.wait()
            try:
                put(KEY.replace("5847", f"{n:04d}"), b"the same text")
            except BaseException as e:  # noqa: BLE001 - collected for the assertion
                errors.append(e)

        threads = [threading.Thread(target=write) for _ in range(writers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    return errors


@pytest.mark.parametrize("kind", ["local", "dir"])
def test_concurrent_puts_of_one_key_all_succeed(tmp_path: Path, kind: str) -> None:
    if kind == "local":
        store: Any = LocalRawStore(tmp_path)
        errors = _race(lambda k, b: store.put(k, b, "text/plain"))
    else:
        store = DirStore(tmp_path)
        errors = _race(store.put)
    assert errors == []
    assert store.get(KEY.replace("5847", "0000")) == b"the same text"
    assert list(tmp_path.rglob("*.tmp")) == []
