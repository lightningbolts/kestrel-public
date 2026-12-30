#!/usr/bin/env bash
# Cap the connections each Hyperdrive config may open (decision 0833). Supabase's pooler allows 40
# per login role; past that it refuses the connection and the page fails. Under the cap, Hyperdrive
# makes the next request wait for a free connection. The limit is soft, so it stays well below 40.
set -euo pipefail
cd "$(dirname "$0")/../.."

wrangler() { npx --yes pnpm@9.15.0 --filter @kestrel/web exec wrangler "$@"; }

# id, limit: kestrel-web (HYPERDRIVE_WEB), then kestrel-billing (HYPERDRIVE_BILLING)
while read -r id limit; do
  wrangler hyperdrive update "$id" --origin-connection-limit "$limit" --caching-disabled > /dev/null
  now="$(wrangler hyperdrive get "$id")"
  grep -q "\"origin_connection_limit\": $limit\b" <<< "$now" || { echo "limit not applied to $id" >&2; exit 1; }
  grep -q '"disabled": true' <<< "$now" || { echo "query caching is not off for $id" >&2; exit 1; }
  echo "$id: at most $limit connections, caching off"
done <<'CONFIGS'
d36b812f91e94af3a1459146b1dd9830 30
394f687ad91c46849ff7e465d216b543 5
CONFIGS
