#!/usr/bin/env bash
# K-14 Done-when check: the nightly app dump, restored to a scratch database, passes the
# row-level security tests. Steps: scripts/db/restore_test.py. Local only; never real R2.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
. "$root/scripts/db/cluster-lock.sh"  # owner_setup.sql creates a cluster role
cd "$root"
exec ${UV:-uv} run python scripts/db/restore_test.py
