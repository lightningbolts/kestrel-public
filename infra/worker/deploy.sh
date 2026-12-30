#!/usr/bin/env bash
# Runs on the worker server from /srv/kestrel, after the deploy workflow has checked out the
# commit to deploy. Installs the Python services, builds the scraper image, and installs the cron
# table. Safe to run again.
# One-time host setup is described in decision 0007 (docs/decisions).
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
# One deploy at a time (K-439, decision 0497): the CI worker job and infra/worker/update.sh hold
# this lock and set KESTREL_DEPLOY_LOCKED; a deploy started by hand takes it here.
if [ -z "${KESTREL_DEPLOY_LOCKED:-}" ]; then
  exec 9>>"${KESTREL_DEPLOY_LOCK:-/tmp/kestrel-deploy.lock}"
  if ! flock -w 900 9; then
    echo "Another deploy held the lock for 15 minutes." >&2
    exit 1
  fi
  export KESTREL_DEPLOY_LOCKED=1
fi
uv sync --frozen --no-dev
if [ ! -w /var/log/kestrel ]; then
  echo "Create /var/log/kestrel, writable by $(id -un), once as root." >&2
  exit 1
fi
# The Open States scraper image (K-06, decision 0014). Cron starts each run; nothing stays up,
# so this builds the image and does not run `up -d`.
version="$(uv run --frozen --no-dev python -c 'import kestrel_ingest; print(kestrel_ingest.__version__)')"
KESTREL_VERSION="$version" docker compose -f infra/docker-compose.worker.yml build --pull openstates-scraper
if [ ! -w "${OPENSTATES_SCRAPE_DIR:-/var/lib/kestrel/openstates-scrape}" ]; then
  echo "Create /var/lib/kestrel/openstates-scrape, writable by $(id -un), once as root." >&2
  exit 1
fi
# The two-lane slot limiter every cron job but the slot-free pollers runs through (K-315,
# decision 0388). Its slot files and queue live in /var/lib/kestrel/slot; bootstrap.sh gives the
# deploy user /var/lib/kestrel.
slot_dir="${KC_SLOT_STATE:-/var/lib/kestrel/slot}"
mkdir -p "$slot_dir/queue-lanes" 2> /dev/null || true
if [ ! -w "$slot_dir" ]; then
  echo "Create $slot_dir, writable by $(id -un), once as root." >&2
  exit 1
fi
chmod 755 infra/worker/slot.sh
crontab infra/cron/crontab
echo "worker deployed at $(git rev-parse --short HEAD)"
