# 0779 State early floor-action hint feeds (TX, DE, KY, WV)

K-873, 2026-12-17

## Context

Official roll-call XML and bulk bill-history dumps lag floor action by 60 minutes to 2 hours or
more (for example, Texas FTP `history_periodic.xml` is hourly). Kestrel's early-action hint pipeline
(`core.early_actions`, decisions 0152, 0153, 0225, 0246) already emits real-time `action.added`
alerts for Congress, Pennsylvania, and Vermont, then confirms or corrects them when the official
bill-history commit arrives so subscribers never receive duplicate alerts.

## Decision

Generalize `pipeline.early.VT_CHAMBERS` to `PASSAGE_CHAMBERS` and add four official, key-free,
`robots.txt`-allowed state floor feeds under `kestrel_ingest.early_feeds`:

- **Texas (`tx-tlo-passed`):** `https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=todaysbillspassed`
- **Delaware (`de-legis-passed`):** `https://legis.delaware.gov/RSSFeeds/HousePassedLegislation` and `SenatePassedLegislation`
- **Kentucky (`ky-lrc-passed`):** `https://apps.legislature.ky.gov/record/{yy}rs/passed_both_houses.html`
- **West Virginia (`wv-wvlegis-floor`):** `https://www.wvlegislature.gov/Bill_Status/floor_activity.cfm?year={year}&sessiontype=RS&btype=bill&orig=&step=` (Received and Concurrence rows)

Each feed runs politely (`PoliteClient`, >=1 req/s per host), skips unchanged SHA-256 bodies (rule 4),
archives changed payloads to R2 + `ingest.raw_objects` before parsing (rule 3), runs its first pass
as a silent backfill (rule 5), and settles automatically when each state's primary adapter commits
the official passage or concurrence action.

## Consequence

`infra/cron/crontab` runs `python -m kestrel_ingest.early_feeds` every minute under `flock` inside
`slot.sh` (live lane). Quiet runs take ~4 seconds across all four hosts and emit zero database writes
beyond the run log.
