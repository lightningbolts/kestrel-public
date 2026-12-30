#!/usr/bin/env bash
# Open the main public pages once after a deploy (K-980). The data cache files its entries under
# the build's id, so a new build starts with none and the first reader of each page would wait for
# every query on it. One page at a time, as that reader would ask for them. A slow or failed page
# is reported and never fails the deploy.
#
#   scripts/deploy/warm-pages.sh https://kestrel.joinclick.co
set -uo pipefail
site="${1:?usage: warm-pages.sh <site>}"
pages=(
  / /for-organizations /bills /people /votes /hearings /dashboards /connections
  /dashboards/topics "/dashboards/topics?q=abortion"  # the search fills a lookup every topic shares
  /lobbying "/lobbying?j=us" "/lobbying?j=wa" /rules "/rules?j=us" "/rules?j=wa"
)
# The bill list's topics (BILL_TOPICS in apps/web/lib/bill-filters.ts; test_warm.py compares them).
topics=(
  agriculture behavioral-health budget business children civil-rights crime education elections
  energy environment firearms health housing immigration insurance labor taxes technology
  transportation tribal veterans
)
for topic in "${topics[@]}"; do pages+=("/bills?topic=$topic"); done
for page in "${pages[@]}"; do
  # The deploy step is stopped, and fails, at five minutes; a page here takes at most 20 seconds.
  if [ "$SECONDS" -ge 240 ]; then
    echo "::warning::stopped before $page: the pages before it took $SECONDS s"
    break
  fi
  if out=$(curl -sS -o /dev/null --max-time 20 -A "Kestrel-deploy-warm" -w '%{http_code} %{time_total}' "$site$page" 2>&1); then
    echo "$page $out"
    case "$out" in 200*) ;; *) echo "::warning::$page answered $out after the deploy" ;; esac
  else
    echo "::warning::$page did not answer after the deploy: $out"
  fi
done
exit 0
