"""Fail on a GPL-family package outside infra/openstates/ (AGENTS.md rule 22).

Scans both dependency sets that Kestrel packages ship with:

* Python: every distribution installed in the uv workspace environment (from uv.lock).
* Node: every package in the pnpm workspace, from `pnpm licenses list --json`.

GPL, AGPL, and LGPL all fail (docs/decisions/0001-k01-local-database.md). An SPDX expression
with OR passes when at least one choice is not copyleft. A package may be allowed by name in
scripts/checks/license-allowlist.txt, one `name  # reason` per line.

It also fails on a lockfile it cannot scan (anything but uv.lock and pnpm-lock.yaml) outside
infra/openstates/, so a new package manager cannot slip past the scan, and on a tracked Python
file outside infra/openstates/ that imports Open States code (`openstates`, `scrapers`,
`spatula`; AGENTS.md rule 22). Kestrel's own `kestrel_ingest.openstates` reads `os` with SQL
and is not Open States code.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

COPYLEFT = re.compile(r"\b(?:A|L)?GPL|GNU (?:Affero |Lesser |Library )?General Public", re.I)
SCANNED_LOCKFILES = {"uv.lock", "pnpm-lock.yaml"}
OTHER_LOCKFILES = {
    "package-lock.json",
    "yarn.lock",
    "bun.lockb",
    "bun.lock",
    "poetry.lock",
    "Pipfile.lock",
    "pdm.lock",
    "requirements.txt",
}
GPL_ZONE = "infra/openstates/"
# Top-level modules of openstates-core and openstates-scrapers (GPL-3.0) and the scrapers'
# scraping framework. An absolute import of one of them is Open States code.
GPL_IMPORT = re.compile(r"^\s*(?:from|import)\s+(openstates|scrapers|spatula)\b", re.M)
ALLOWLIST = Path(__file__).with_name("license-allowlist.txt")


@dataclass(frozen=True)
class Package:
    ecosystem: str
    name: str
    version: str
    license: str


def is_copyleft(license_text: str) -> bool:
    """True when every alternative in the license expression is GPL-family."""
    if not license_text.strip():
        return False
    choices = re.split(r"\s+OR\s+|\s*\|\|\s*", license_text.strip("() "), flags=re.I)
    return all(COPYLEFT.search(choice) for choice in choices)


def python_license(dist: metadata.Distribution) -> str:
    meta = dist.metadata
    expression = meta.get("License-Expression")
    if expression:
        return str(expression)
    classifiers = [c for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    if classifiers:
        return " OR ".join(c.split("::")[-1].strip() for c in classifiers)
    raw = (meta.get("License") or "").strip()
    return raw.splitlines()[0] if raw else ""


def python_packages() -> list[Package]:
    return [
        Package("python", d.metadata["Name"], d.version, python_license(d))
        for d in metadata.distributions()
    ]


def node_packages_from_json(data: dict[str, list[dict[str, object]]]) -> list[Package]:
    packages = []
    for license_name, entries in data.items():
        for entry in entries:
            versions = entry.get("versions") or [entry.get("version", "?")]
            for version in versions if isinstance(versions, list) else [versions]:
                packages.append(Package("node", str(entry["name"]), str(version), license_name))
    return packages


def node_packages(repo: Path) -> list[Package]:
    out = subprocess.run(
        [*shlex.split(os.environ.get("PNPM", "pnpm")), "licenses", "list", "--json"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return node_packages_from_json(json.loads(out or "{}"))


def load_allowlist(path: Path) -> set[str]:
    if not path.exists():
        return set()
    names = set()
    for line in path.read_text().splitlines():
        name = line.split("#", 1)[0].strip()
        if name:
            names.add(name.lower())
    return names


def copyleft_packages(packages: Iterable[Package], allowed: set[str]) -> list[Package]:
    return [p for p in packages if is_copyleft(p.license) and p.name.lower() not in allowed]


def unscanned_lockfiles(paths: Iterable[str]) -> list[str]:
    return [
        p
        for p in paths
        if not p.startswith(GPL_ZONE)
        and Path(p).name in OTHER_LOCKFILES
        and Path(p).name not in SCANNED_LOCKFILES
    ]


def gpl_imports(repo: Path, paths: Iterable[str]) -> list[str]:
    """Tracked Python files outside the GPL zone that import Open States code."""
    found = []
    for p in paths:
        if p.startswith(GPL_ZONE) or not p.endswith(".py"):
            continue
        path = repo / p
        if path.is_file() and GPL_IMPORT.search(path.read_text(errors="replace")):
            found.append(p)
    return found


def tracked_files(repo: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z"], check=True, capture_output=True, text=True
    ).stdout
    return [p for p in out.split("\0") if p]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--node-json", type=Path, help="read pnpm licenses JSON from a file")
    parser.add_argument("--skip-node", action="store_true", help="scan Python only")
    args = parser.parse_args(argv)

    packages = python_packages()
    if args.node_json:
        packages += node_packages_from_json(json.loads(args.node_json.read_text()))
    elif not args.skip_node:
        packages += node_packages(args.repo)

    failures = 0
    for p in copyleft_packages(packages, load_allowlist(ALLOWLIST)):
        print(f"FAIL {p.ecosystem} package {p.name} {p.version} is {p.license}")
        failures += 1
    tracked = tracked_files(args.repo)
    for lockfile in unscanned_lockfiles(tracked):
        print(f"FAIL lockfile the license scan cannot read: {lockfile}")
        failures += 1
    for path in gpl_imports(args.repo, tracked):
        print(f"FAIL {path} imports Open States code outside {GPL_ZONE} (rule 22)")
        failures += 1
    unknown = sorted({f"{p.ecosystem}:{p.name}" for p in packages if not p.license.strip()})
    for name in unknown:
        print(f"warn no license metadata: {name}")
    if failures:
        return 1
    print(f"license scan passed ({len(packages)} packages, no GPL outside {GPL_ZONE})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
