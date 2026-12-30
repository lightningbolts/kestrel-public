"""Verify an exported open-core repository tree contains no private workspace files or ops leaks.

Used by `scripts/open-core/export.sh` before publishing to the public `kestrel` upstream
repository (K-1243, decision 1007).

Usage: uv run python scripts/checks/open_core_hygiene.py --root <exported-dir>
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Paths that belong exclusively to the private downstream (`kestrel-cloud`) and must never
# appear in the public open-core repository.
PRIVATE_PATHS: tuple[str, ...] = (
    # Schema (app / Drizzle)
    "packages/schema/drizzle",
    "packages/schema/drizzle.config.ts",
    "packages/schema/src/app.ts",
    "packages/schema/src/ai.ts",
    # Ingest (workspace-only modules)
    "services/ingest/src/kestrel_ingest/alerts",
    "services/ingest/src/kestrel_ingest/insights",
    "services/ingest/src/kestrel_ingest/reports",
    "services/ingest/src/kestrel_ingest/positions.py",
    "services/ingest/src/kestrel_ingest/chat_retention.py",
    "services/ingest/src/kestrel_ingest/bot_retention.py",
    "services/ingest/src/kestrel_ingest/workspace_hooks.py",
    # Web routes (workspaces, accounts, auth, billing, AI, MCP, commercial pricing)
    "apps/web/app/w",
    "apps/web/app/account",
    "apps/web/app/auth",
    "apps/web/app/sign-in",
    "apps/web/app/sign-up",
    "apps/web/app/invite",
    "apps/web/app/oauth",
    "apps/web/app/mcp",
    "apps/web/app/assistant",
    "apps/web/app/unsubscribe",
    "apps/web/app/(public)/for-organizations",
    "apps/web/app/api/stripe",
    "apps/web/app/api/ai",
    "apps/web/app/api/assistant",
    "apps/web/app/api/inbox",
    "apps/web/app/api/share",
    "apps/web/app/api/calendar",
    "apps/web/app/api/unsubscribe",
    # Web private slot wiring & operational blocklist
    "apps/web/lib/workspace-slots/cloud.tsx",
    "apps/web/lib/workspace-slots/cloud-client.tsx",
    "apps/web/lib/blockedSites.ts",
    # Private infra & production deploy workflows
    "infra/archbox",
    "infra/cron",
    ".github/workflows/deploy.yml",
)

# Patterns that must never leak into exported open-core source files.
FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private runner hostname", re.compile(r"\barchbox-[0-9a-z-]+\b", re.IGNORECASE)),
    ("private Azure host", re.compile(r"\bkestrel-1\b", re.IGNORECASE)),
    ("Tailscale domain", re.compile(r"\b[a-z0-9-]+\.ts\.net\b", re.IGNORECASE)),
)

SCANNED_SUFFIXES = frozenset({".py", ".ts", ".tsx", ".js", ".mjs", ".sh", ".yml", ".yaml"})
SKIP_DIRS = frozenset({".git", "node_modules", ".venv", ".next", "__pycache__", "fixtures"})


def check_tree(root: Path) -> list[str]:
    violations: list[str] = []

    for rel in PRIVATE_PATHS:
        if (root / rel).exists():
            violations.append(f"private path present: {rel}")

    server_slot = root / "apps/web/lib/workspace-slots/server.tsx"
    if server_slot.is_file():
        content = server_slot.read_text(encoding="utf-8")
        if '"./cloud"' in content or "'./cloud'" in content:
            violations.append(
                "workspace-slots/server.tsx still exports ./cloud instead of ./defaults"
            )

    client_slot = root / "apps/web/lib/workspace-slots/client.tsx"
    if client_slot.is_file():
        content = client_slot.read_text(encoding="utf-8")
        if '"./cloud-client"' in content or "'./cloud-client'" in content:
            violations.append(
                "workspace-slots/client.tsx still exports ./cloud-client"
                " instead of ./defaults-client"
            )

    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.suffix not in SCANNED_SUFFIXES:
            continue
        # Don't flag this hygiene checker or its own unit test.
        rel_str = str(path.relative_to(root))
        if rel_str in {
            "scripts/checks/open_core_hygiene.py",
            "services/ingest/tests/test_k1243_open_core_export.py",
        }:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for label, pat in FORBIDDEN_PATTERNS:
            if pat.search(text):
                violations.append(f"{rel_str}: contains {label}")

    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="Exported open-core directory")
    parser.add_argument(
        "--print-private-paths",
        action="store_true",
        help="Print the newline-separated PRIVATE_PATHS manifest and exit",
    )
    args = parser.parse_args(argv)

    if args.print_private_paths:
        for rel in PRIVATE_PATHS:
            print(rel)
        return 0

    violations = check_tree(args.root.resolve())
    if violations:
        for v in violations:
            print(f"open-core hygiene FAIL: {v}", file=sys.stderr)
        return 1
    print(f"open-core hygiene passed ({args.root})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
