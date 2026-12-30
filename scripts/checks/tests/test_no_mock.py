from pathlib import Path

from scripts.checks import no_mock


def test_flags_mock_source() -> None:
    source = 'const a = 1;\nreturn { bills, source: "mock" };\nconst b = { "source": \'mock\' };\n'
    found = no_mock.scan_text("apps/web/lib/x.ts", source)
    assert [v.line for v in found] == [2, 3]


def test_allows_real_sources() -> None:
    assert no_mock.scan_text("apps/web/lib/x.ts", "const s = { source: 'wa-leg' };") == []


def test_skips_tests_and_other_packages() -> None:
    assert no_mock.wanted("apps/web/lib/data/bills.ts")
    assert not no_mock.wanted("apps/web/test/fixtures.ts")
    assert not no_mock.wanted("apps/web/lib/data/bills.test.ts")
    assert not no_mock.wanted("services/ingest/x.py")


def test_repo_has_no_mock_data() -> None:
    repo = Path(__file__).resolve().parents[3]
    assert no_mock.scan_repo(repo) == []
