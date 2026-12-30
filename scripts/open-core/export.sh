#!/usr/bin/env bash
# Exports a clean-history open-core copy of Kestrel (HEAD) into <dest-dir>, strips all private
# workspace paths, flips workspace-slots to open-core defaults, adds CLA/cutover docs, and runs
# scripts/checks/open_core_hygiene.py before initializing a fresh single-commit git repository.
#
# Never pushes anything to a remote; inspect <dest-dir> and push manually (decision 1007).
# Usage: scripts/open-core/export.sh <dest-dir>
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 <dest-dir>" >&2
  exit 2
fi

root="$(cd "$(dirname "$0")/../.." && pwd)"
dest="$1"

if [ -e "$dest" ] && [ -n "$(ls -A "$dest" 2>/dev/null || true)" ]; then
  echo "Destination directory $dest already exists and is not empty." >&2
  exit 1
fi

mkdir -p "$dest"
git -C "$root" archive HEAD | tar -x -C "$dest"

while IFS= read -r rel; do
  [ -n "$rel" ] && rm -rf "$dest/$rel"
done < <(uv run python "$root/scripts/checks/open_core_hygiene.py" --root "$dest" --print-private-paths)

cat > "$dest/apps/web/lib/workspace-slots/server.tsx" <<'EOF'
/**
 * Public-to-workspace server extension seam (K-1241, decision 1007).
 *
 * Open-core upstream exports pure-public no-op defaults.
 */
export * from "./defaults";
EOF

cat > "$dest/apps/web/lib/workspace-slots/client.tsx" <<'EOF'
"use client";

/**
 * Public-to-workspace client extension seam (K-1241, decision 1007).
 *
 * Open-core upstream exports pure-public no-op defaults.
 */
export * from "./defaults-client";
EOF

cp "$root/scripts/open-core/CLA.md" "$dest/CLA.md"

uv run python "$root/scripts/checks/open_core_hygiene.py" --root "$dest"

git -C "$dest" init -b main >/dev/null
git -C "$dest" add -A
git -C "$dest" commit -m "Initial open-core Kestrel release (AGPL-3.0)" >/dev/null

echo "Clean open-core export ready at $dest (not pushed). See scripts/open-core/CUTOVER.md for next steps."
