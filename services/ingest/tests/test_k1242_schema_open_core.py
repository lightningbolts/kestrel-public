"""Tests for K-1242: open-core schema checks and migration guards without drizzle/."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]


def _load_script(rel: str) -> Any:
    path = REPO / rel
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_drizzle_journal_skips_when_drizzle_dir_absent(tmp_path: Path) -> None:
    mod = _load_script("scripts/checks/drizzle_journal.py")
    assert mod.main(["drizzle_journal.py", str(tmp_path / "missing-drizzle")]) == 0


def test_drizzle_snapshot_skips_when_drizzle_dir_absent(tmp_path: Path) -> None:
    mod = _load_script("scripts/checks/drizzle_snapshot.py")
    assert mod.main(["--repo", str(tmp_path)]) == 0


def test_migrate_and_schema_test_guard_drizzle_presence() -> None:
    migrate = (REPO / "scripts/db/migrate.sh").read_text(encoding="utf-8")
    assert 'if [ -d "$root/packages/schema/drizzle" ]' in migrate

    schema_test = (REPO / "scripts/db/schema-test.sh").read_text(encoding="utf-8")
    assert 'if [ -d "$schema/drizzle" ]' in schema_test
    assert "schema_core_test.sql" in schema_test
    assert (REPO / "packages/schema/tests/schema_core_test.sql").is_file()
