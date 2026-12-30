import json
from pathlib import Path

from scripts.checks import licenses

FIXTURES = Path(__file__).parent / "fixtures"


def test_gpl_family_is_copyleft() -> None:
    for text in ["GPL-3.0-only", "AGPL-3.0", "LGPL-2.1-or-later", "GNU General Public License v2"]:
        assert licenses.is_copyleft(text), text


def test_permissive_and_dual_pass() -> None:
    for text in ["MIT", "Apache-2.0", "BSD-3-Clause", "(MIT OR GPL-2.0)", "MIT OR GPL-3.0", ""]:
        assert not licenses.is_copyleft(text), text


def test_node_json_flags_gpl_and_lgpl() -> None:
    data = json.loads((FIXTURES / "pnpm_licenses.json").read_text())
    bad = licenses.copyleft_packages(licenses.node_packages_from_json(data), set())
    assert sorted(p.name for p in bad) == ["gpl-thing", "lgpl-thing"]


def test_allowlist_exempts_by_name() -> None:
    data = json.loads((FIXTURES / "pnpm_licenses.json").read_text())
    bad = licenses.copyleft_packages(licenses.node_packages_from_json(data), {"gpl-thing"})
    assert [p.name for p in bad] == ["lgpl-thing"]


def test_other_lockfiles_fail_outside_openstates() -> None:
    paths = [
        "uv.lock",
        "pnpm-lock.yaml",
        "apps/web/package-lock.json",
        "infra/openstates/poetry.lock",
    ]
    assert licenses.unscanned_lockfiles(paths) == ["apps/web/package-lock.json"]


def test_open_states_imports_fail_outside_openstates(tmp_path: Path) -> None:
    src = "services/ingest/src/kestrel_ingest"
    files = {
        f"{src}/bad.py": "import os\nfrom openstates.scrape import State\n",
        f"{src}/bad2.py": "import scrapers.wa\n",
        f"{src}/ok.py": (
            "from kestrel_ingest.openstates.source import SOURCE\n"
            "# import openstates in a comment\n"
        ),
        "infra/openstates/runner.py": "from openstates.cli.update import main\n",
        "docs/note.md": "import openstates\n",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    assert licenses.gpl_imports(tmp_path, files) == [
        "services/ingest/src/kestrel_ingest/bad.py",
        "services/ingest/src/kestrel_ingest/bad2.py",
    ]
