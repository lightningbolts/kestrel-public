"""Tests for K-1243: open-core hygiene checker and export manifest."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]


def _load_hygiene() -> Any:
    path = REPO / "scripts/checks/open_core_hygiene.py"
    spec = importlib.util.spec_from_file_location("open_core_hygiene", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_clean_open_core_tree_passes(tmp_path: Path) -> None:
    hygiene = _load_hygiene()
    slots = tmp_path / "apps/web/lib/workspace-slots"
    slots.mkdir(parents=True)
    (slots / "server.tsx").write_text('export * from "./defaults";\n', encoding="utf-8")
    (slots / "client.tsx").write_text(
        '"use client";\nexport * from "./defaults-client";\n', encoding="utf-8"
    )
    (tmp_path / "services/ingest/src/kestrel_ingest").mkdir(parents=True)
    (tmp_path / "services/ingest/src/kestrel_ingest/hooks.py").write_text(
        "class DefaultHooks: pass\n", encoding="utf-8"
    )
    assert hygiene.check_tree(tmp_path) == []
    assert hygiene.main(["--root", str(tmp_path)]) == 0


def test_hygiene_flags_private_paths_cloud_slots_and_hostnames(tmp_path: Path) -> None:
    hygiene = _load_hygiene()
    (tmp_path / "apps/web/app/w").mkdir(parents=True)
    (tmp_path / "packages/schema/drizzle").mkdir(parents=True)
    slots = tmp_path / "apps/web/lib/workspace-slots"
    slots.mkdir(parents=True)
    (slots / "server.tsx").write_text('export * from "./cloud";\n', encoding="utf-8")
    (slots / "client.tsx").write_text(
        '"use client";\nexport * from "./cloud-client";\n', encoding="utf-8"
    )
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / "scripts/leak.sh").write_text("ssh archbox-3\n", encoding="utf-8")

    violations = hygiene.check_tree(tmp_path)
    joined = "\n".join(violations)
    assert "apps/web/app/w" in joined
    assert "packages/schema/drizzle" in joined
    assert "./cloud" in joined
    assert "./cloud-client" in joined
    assert "private runner hostname" in joined
    assert hygiene.main(["--root", str(tmp_path)]) == 1


def test_export_script_exists() -> None:
    script = REPO / "scripts/open-core/export.sh"
    assert script.is_file()
    text = script.read_text(encoding="utf-8")
    assert "open_core_hygiene.py" in text
    assert "git -C" in text
