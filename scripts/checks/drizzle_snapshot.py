"""Fail when the Drizzle models, the latest drizzle-kit snapshot, and the database disagree.

Two checks, both needed before the next `drizzle-kit generate` can be trusted (decision 0006):

1. Models against snapshot: `drizzle-kit generate` into a scratch copy of packages/schema/drizzle
   must write no migration. Otherwise someone changed packages/schema/src/app.ts without a
   migration, or the snapshot was edited by hand.
2. Snapshot against database: `drizzle-kit pull` from the migrated local database must describe
   the same tables, columns, keys, checks, and indexes as the latest snapshot. Otherwise a
   hand-written migration changed a table without the models and snapshot following.

Row-level security and policies are left out on purpose: they are hand-written SQL, checked by
scripts/checks/rls.py and the drift check. Three fields are also left out because drizzle-kit
0.31 pull reads them wrong: index operator classes, identity sequence options, and
`nulls not distinct` on unique constraints.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SCHEMA_DIR = Path("packages/schema")


def normalize(snapshot: dict[str, Any]) -> dict[str, Any]:
    tables = {}
    for name, table in snapshot.get("tables", {}).items():
        t = json.loads(json.dumps(table))
        t.pop("policies", None)
        t.pop("isRLSEnabled", None)
        for ix in t.get("indexes", {}).values():
            for col in ix.get("columns", []):
                col.pop("opclass", None)
        for col in t.get("columns", {}).values():
            if "identity" in col:
                col["identity"] = {"type": col["identity"].get("type")}
        for uq in t.get("uniqueConstraints", {}).values():
            uq.pop("nullsNotDistinct", None)
        tables[name] = t
    return tables


def differences(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    """Describe each table part that differs, as `table.part.name`."""
    a, b = normalize(expected), normalize(actual)
    found = []
    for table in sorted(set(a) | set(b)):
        ta, tb = a.get(table), b.get(table)
        if ta is None or tb is None:
            found.append(f"{table}: only in the {'database' if ta is None else 'snapshot'}")
            continue
        for part in sorted(set(ta) | set(tb)):
            pa, pb = ta.get(part), tb.get(part)
            if pa == pb:
                continue
            if isinstance(pa, dict) and isinstance(pb, dict):
                for key in sorted(set(pa) | set(pb)):
                    if pa.get(key) != pb.get(key):
                        found.append(
                            f"{table}.{part}.{key}\n    snapshot: {pa.get(key)}\n"
                            f"    database: {pb.get(key)}"
                        )
            else:
                found.append(f"{table}.{part}\n    snapshot: {pa}\n    database: {pb}")
    return found


def latest_snapshot(drizzle_dir: Path) -> Path:
    snaps = sorted((drizzle_dir / "meta").glob("*_snapshot.json"))
    if not snaps:
        raise SystemExit(f"no snapshot in {drizzle_dir / 'meta'}")
    return snaps[-1]


def drizzle_kit(schema_dir: Path, config: str, *args: str, url: str) -> str:
    pnpm = os.environ.get("PNPM", "npx --yes pnpm@9.15.0").split()
    cmd = [*pnpm, "exec", "drizzle-kit", *args, "--config", config]
    env = {**os.environ, "DATABASE_URL": url}
    result = subprocess.run(cmd, cwd=schema_dir, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"drizzle-kit {args[0]} failed")
    return result.stdout + result.stderr


def scratch_config(schema_dir: Path, out: str, url: str) -> str:
    """Write a config next to drizzle.config.ts. drizzle-kit 0.31 generate prefixes `./` to the
    out path, so out must be relative to schema_dir."""
    name = f".drizzle-check-{os.getpid()}.config.ts"
    (schema_dir / name).write_text(
        'import { defineConfig } from "drizzle-kit";\n'
        "export default defineConfig({\n"
        f'  dialect: "postgresql", schema: "./src/app.ts", out: {json.dumps(out)},\n'
        f'  dbCredentials: {{ url: {json.dumps(url)} }}, schemaFilter: ["app"],\n'
        "});\n"
    )
    return name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)

    db = os.environ.get("KESTREL_DB_NAME", "kestrel")
    host = os.environ.get("KESTREL_DB_HOST", "localhost")
    url = f"postgres://kestrel:kestrel@{host}:5432/{db}"
    schema_dir = args.repo / SCHEMA_DIR
    drizzle_dir = schema_dir / "drizzle"
    if not drizzle_dir.exists():
        print(f"drizzle snapshot check skipped (open-core mode: no {drizzle_dir})")
        return 0
    snapshot = json.loads(latest_snapshot(drizzle_dir).read_text())
    failed = False

    scratch = schema_dir / f".drizzle-check-{os.getpid()}"
    try:
        work = scratch / "drizzle"
        shutil.copytree(drizzle_dir, work)
        before = set(work.glob("*.sql"))
        config = scratch_config(schema_dir, str(work.relative_to(schema_dir)), url)
        try:
            output = drizzle_kit(schema_dir, config, "generate", url=url)
        finally:
            (schema_dir / config).unlink()
        new = sorted(set(work.glob("*.sql")) - before)
        if new:
            failed = True
            print("FAIL the models in packages/schema/src/app.ts differ from the latest snapshot.")
            print("drizzle-kit would generate:\n" + new[0].read_text())
        elif "No schema changes" not in output:
            failed = True
            print("FAIL drizzle-kit generate did not confirm the models match:\n" + output)

        pulled = scratch / "pulled"
        config = scratch_config(schema_dir, str(pulled.relative_to(schema_dir)), url)
        try:
            drizzle_kit(schema_dir, config, "pull", url=url)
        finally:
            (schema_dir / config).unlink()
        diffs = differences(snapshot, json.loads(latest_snapshot(pulled).read_text()))
        if diffs:
            failed = True
            print(f"FAIL the latest snapshot differs from the {db} database:")
            for d in diffs:
                print("  " + d)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    if failed:
        return 1
    print(f"drizzle snapshot check passed: models, snapshot, and {db} agree")
    return 0


if __name__ == "__main__":
    sys.exit(main())
