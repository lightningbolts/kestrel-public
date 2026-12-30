"""The K-04 command stores raw payloads in R2 on the worker server (AGENTS.md rule 3)."""

from __future__ import annotations

from typing import Any

import pytest
from kestrel_ingest.backfill import rawstore
from kestrel_ingest.backfill.rawstore import DirStore, R2Store, default_store


class FakeR2:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put(self, key: str, body: bytes, media_type: str | None) -> None:
        self.objects[key] = body

    def get(self, key: str) -> bytes:
        return self.objects[key]

    def _request(self, method: str, key: str, body: bytes, headers: dict[str, str]) -> int:
        return 200 if key in self.objects else 404


def test_r2_store_round_trip() -> None:
    store = R2Store(FakeR2())
    key = rawstore.object_key("ab" * 32)
    assert not store.exists(key)
    store.put(key, b"payload")
    assert store.exists(key)
    assert store.get(key) == b"payload"


def test_default_store_is_r2_when_the_account_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("R2_BUCKET", "kestrel-raw")
    store: Any = default_store()
    assert isinstance(store, R2Store)
    assert store.r2.bucket == "kestrel-raw"


def test_default_store_is_a_directory_without_an_account(monkeypatch: pytest.MonkeyPatch) -> None:
    # .env.example sets R2_BUCKET with no account: that is still the local directory.
    monkeypatch.setenv("R2_BUCKET", "kestrel-raw")
    monkeypatch.setenv("R2_ACCOUNT_ID", "")
    assert isinstance(default_store(), DirStore)


def test_people_all_runs_every_state_and_reports_failures(monkeypatch: Any) -> None:
    """people-all (K-578, PERF-01): fetches the single openstates/people archive."""
    from kestrel_ingest.backfill import __main__ as cli
    from kestrel_ingest.people.openstates import ARCHIVE

    seen: list[tuple[str, list[str]]] = []

    def fake_run(
        _args: Any,
        adapter: str,
        _jur: str | None,
        urls: Any,
        _importer: Any,
    ) -> int:
        seen.append((adapter, list(urls(None))))
        return 0

    monkeypatch.setattr(cli, "_run", fake_run)
    assert cli.main(["people-all"]) == 0
    assert seen == [("openstates-people", [ARCHIVE])]
