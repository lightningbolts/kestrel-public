# Kansas Legislature API fixtures (K-123, decision 0166)

Recorded once from `https://kslegislature.gov/api/v1/` on 2026-11-26 (Central time; 2026-11-27
UTC). Tests read these files and never call the API (AGENTS.md rule 14).

```
KESTREL_BOT_DOMAIN=kestrel.joinclick.co SCRAPER_CONTACT_EMAIL=bot@kestrel.joinclick.co \
  uv run python -m kestrel_ingest.adapters.ks_kslegislature.record \
  services/ingest/tests/fixtures/ks_kslegislature SB430
```

- `robots.txt` answered 404 on the day (an HTML "not found" page), so no path is disallowed.
- Requests went one every 2.5 seconds (`parse.PACE`; the API's anonymous limit is 30 a minute),
  with the rule 13 User-Agent. No key was sent.
- Files are gzipped response bodies, unchanged:
  - `biennia.json.gz`: the biennium list (active: `b2025_26`).
  - `events-0.json.gz`: the newest 100 of the biennium's 15,321 actions.
  - `votes-<offset>.json.gz`: all 15 pages of roll calls, newest revision first.
  - `bills-<offset>.json.gz`: all 8 `bill_status/` pages (1,483 bills).
  - `bill-<BILLNO>.json.gz`: the detail of SB 430 and of the bills in the three newest events
    (HB 2760, HB 2762, HB 2767).
  - `vote-<chamber>-<file>.json.gz`: the detail of every roll call on those four bills. The six
    on the House bills were recorded in a second pass the same day, after the database tests
    showed the backfill reads them.
- The API keeps no history, so the "before" state of the change tests is cut from these files in
  `tests/fast/test_k123_ks_db.py`, not recorded.
- `vote-senate-vote_394_Line Item Veto Override 88(m) .json.gz` (K-264, decision 0343): recorded
  once on 2026-11-29 from the percent-encoded URL
  `votes/b2025_26/year2/senate/legislative_days/day054_20260410/vote_records/vote_394_Line%20Item%20Veto%20Override%2088%28m%29%20.odt/`,
  with the same User-Agent and pacing. It shows that the API answers an apn with spaces and
  parentheses once it is encoded.
