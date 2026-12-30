from pathlib import Path

from scripts.checks import set_config

FIXTURES = Path(__file__).parent / "fixtures"


def scan(name: str) -> list[set_config.Violation]:
    return set_config.scan_text(name, (FIXTURES / name).read_text())


def test_bad_typescript_fails() -> None:
    found = scan("set_config_bad.ts")
    assert [v.line for v in found] == [2, 3, 4]


def test_bad_sql_fails() -> None:
    found = scan("set_config_bad.sql")
    assert sorted(v.line for v in found) == [2, 3, 4]


def test_good_sql_passes() -> None:
    assert scan("set_config_good.sql") == []


def test_fixtures_are_skipped_in_repo_scan() -> None:
    repo = Path(__file__).resolve().parents[3]
    assert set_config.scan_repo(repo, ["scripts/checks/tests/fixtures/set_config_bad.ts"]) == []
