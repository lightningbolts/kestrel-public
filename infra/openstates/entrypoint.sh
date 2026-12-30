#!/usr/bin/env bash
# One state's scrape and import into the os schema, as kestrel_scraper (K-06).
#   entrypoint.sh <state abbr> [scraper ...]     for example: entrypoint.sh or bills votes
# The scrapers default to bills.
# DATABASE_URL is kestrel_scraper's URL. PGOPTIONS keeps every openstates-core table in os
# (openstates-core replaces the URL's options, so the search path is set here).
# The JSON output stays in /var/lib/kestrel/openstates/_data/<abbr> for the normalizer, which
# stores it as the run's raw payload before it reads os (AGENTS.md rule 3).
set -euo pipefail
abbr="${1:?usage: entrypoint.sh <state abbr> [scraper ...]}"
shift
scrapers=("$@")
if [ "${#scrapers[@]}" -eq 0 ]; then
  scrapers=(bills)
fi
: "${DATABASE_URL:?set DATABASE_URL to the kestrel_scraper URL}"
export PGOPTIONS="${PGOPTIONS:--c search_path=os}"
home=/var/lib/kestrel/openstates

# Creates or migrates the os tables and loads jurisdictions from bundled metadata. No network.
os-initdb

python /opt/kestrel/kestrel_os_update.py "$abbr" "${scrapers[@]}" --scrape --import \
  --datadir "$home/_data" --cachedir "$home/_cache"

# kestrel_scraper owns the tables it created; the normalizer reads them (AGENTS.md rule 2).
python - <<'PY'
import os

import psycopg2

with psycopg2.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
    cur.execute("grant select on all tables in schema os to kestrel_normalizer")
    cur.execute("alter default privileges in schema os grant select on tables to kestrel_normalizer")
PY
echo "kestrel: openstates $abbr scrape and import done"
