# 0772 Backfill throttling, early floor-vote matching, and TX/AZ/MT pollers

- Date: 2026-12-15
- Task: K-862
- Builds on: decisions 0152 (Senate press gallery hints), 0500 (2s web statement timeout), 0726 (sub-minute pollers), 0765 (policy embeddings)

## Context

Two production issues appeared after K-857 (policy embeddings) and K-762 (sub-minute pollers):

1. **Late Congress vote alerts on default rules.** Default bill and watchlist alert rules watch `vote.recorded` without `action.added` (`apps/web/lib/billAlertKinds.ts`). Early floor-vote hints from the Senate Periodical Press Gallery (`us-senate-press`, polled every 15 seconds) and the House Clerk floor summary (`us-house-floor`) are stored as `action.added` events (decision 0152). Subscribers with default rules therefore missed the minutes-after-the-vote gallery hints and waited up to two hours for Senate LIS to publish `vote_menu_119_2.xml`.
2. **Site slowness and failed alert loads during heavy backfills.** Every web transaction enforces `statement_timeout = '2s'` against the primary Postgres instance (decision 0500). Meanwhile, `kestrel_ingest.text.embeddings` ran in the live slot lane (`KC_CATCHUP_RE` omitted it), processed up to 2,000 bills per 10-minute slice with zero pause, ran unbounded `hnsw.iterative_scan = strict_order` scans (default 20,000 tuples per lateral branch), and fanned out up to 20 `policy_recheck` jobs per backfilled bill. In addition, `loadInboxAction()` opened two parallel database connections (`inbox` and `unreadCount`).
3. **Three more states ready for sub-minute polling.** Texas (`tx_tlo.live`), Arizona (`az_legservice.live`), and Montana (`mt_legmt.live`) were left on 5-to-10-minute cron in K-762 only because `SourceProbe` is HTTP-GET-only, even though each has a cheap change check (FTP MDTM, SOAP `BillsUpdated`, and POST change-list page 0 respecting `Crawl-delay: 10`).

## Decision

1. **Match early floor-vote hints and corrections on `vote.recorded` rules.** In `alerts/match.py`, an `action.added` event whose payload carries `(early_action_id, family)` or `corrects` matches rules watching either `action.added` or `vote.recorded`. `event_people` remains empty for `action.added`, so `people`-scoped (followed legislator) rules still fire only on official `vote.recorded` roll calls with individual casts. Users with both event types still receive one delivery per channel via `(user_id, event_id, channel)` uniqueness.
2. **Throttle `text.embeddings` and move it to the catch-up lane.**
   - Add `embeddings` to `KC_CATCHUP_RE` in `infra/worker/slot.sh`.
   - Set `set local hnsw.max_scan_tuples = 2000` in `_MATCH`.
   - Skip `policy_recheck` neighbor fan-out for backfill-priority jobs (`priority >= 8`); live updates (`priority < 8`) keep neighbor rechecks.
   - Add `--pause` (default `0.15` seconds between jobs) and lower the crontab slice to `--limit 400 --pause 0.15`.
3. **Combine alert bell reads into one transaction.** `inboxWithUnread(userId)` in `apps/web/lib/data/inbox.ts` reads both the inbox rows and unread count in one `asUser(..., { readOnly: true })` transaction instead of opening two parallel connections.
4. **Convert TX, AZ, and MT to sub-minute (`--hours 1`) pollers.** Add `HistoryProbe` (`tx_tlo`), `UpdatedProbe` (`az_legservice`), and `ChangesProbe` (`mt_legmt`), move all three to `* * * * * flock -n ... run.sh python -m ... --hours 1` in `infra/cron/crontab`, and add them to `KC_FREE_RE` in `infra/worker/slot.sh`.

## Consequence

- Subscribers with default bill/watchlist rules receive Senate Periodical Press Gallery and House Clerk floor-vote results within seconds of posting, followed by official roll-call casts once LIS/Clerk XML publishes.
- Policy embedding backfills stay in the catch-up lane with bounded HNSW scan tuples, no 20x recheck storms, and per-job pacing, protecting the 2s web statement timeout.
- Texas, Arizona, and Montana join the 15-second poller fleet (while Montana's `PoliteClient` continues to honor `api.legmt.gov`'s 10-second `Crawl-delay`).
