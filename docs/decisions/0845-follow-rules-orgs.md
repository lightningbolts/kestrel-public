# 0845 Following rules and organizations

- Date: 2026-12-22
- Task: K-944

## Context

Members could track bills and follow legislators. Agency rules (decisions 0839 and 0843) and lobbying records (decision 0840) had public pages, but nothing could be followed, listed, or alerted on. The rules loads run while this ships, and an organization's new filing or newly named bill had no event table.

## Decision

### What can be followed

A rulemaking, a WAC or CFR chapter, an agency, an organization, or a lobbyist. `app.rule_follows` holds a workspace's follows. `app.watchlist_rules` holds rulemakings on a list, with owner, position, and note; a list with a bill offers the rulemakings that cite it. A target is text: `jurisdiction|document number` for a rulemaking, `code|cite` for a chapter, the id for an agency or organization, and the lobbyist page's key for a lobbyist. The new tables have no foreign keys into `core.rule_*`, `core.agencies`, `core.lobby_*`, `core.orgs`, or `core.bills`, so neither the migrations nor a follow locks a row a load is writing.

The Follow link on a public page leads to `/account/follow`, which requires a session. The public pages stay the same for every reader and stay cached.

### Events

A filing and a rule hearing are read from `core.rule_events`. Everything else is written once to `core.follow_events` through `core.record_follow_event()`, which skips a repeat and every backfill run:

- Comment deadlines 7 days and 1 day away, and a rule taking effect: a job of their own records them on the day, in the jurisdiction's own time zone, and makes up a missed day (decision 0876). A deadline that a later filing replaced or withdrew records nothing.
- A new lobbying filing or a newly named bill: the PDC and LDA loaders record it as they store it. An organization and bill record once. Lobbyist follows get filings only.

### Alerts

Each follow has one `app.alert_rules` row per channel: in Kestrel, email, Slack. The member picks the alerts and whether they arrive as they happen or once a day at 7 AM Pacific. `ingest.follow_matches` marks an event matched, and `ingest.follow_checkpoints` keeps the id up to which every event is matched, so an event waits however long the matcher was stopped. The checkpoint passes only events an hour old, so a lower id that commits late is not skipped. How late a dated reminder may go is in decision 0876. `app.rule_deliveries` holds one row per user, event, and channel, with the kinds it is about. Removing a channel pauses its rule, and a queued message goes only while one of its kinds is still chosen. A daily row is due at the next 7 AM, so the sender's poll reads one index of due rows. A long Slack message is split between events, and each post marks only its own rows sent. A network failure is a retry in the shared email and Slack code, for bill alerts too. An event from before the follow sends nothing. A filing that changes without a new hearing row (a changed place only) sends nothing.

The daily digest here covers rule and organization alerts only. Bill digests are unchanged (decision 0018).

### Alert history

`/w/[ws]/alerts` lists rule and organization alerts beside bill alerts. `app.deliveries` and `app.rule_deliveries` each give their own newest page from a history index, and the two are merged by time, stream (bill, follow, rule), and event id, which is also the page cursor. A followed thing has one alert setting per channel, so the filter menu offers it once. A bill filter shows bill alerts only. A client guest sees only rule alerts about a rulemaking on their own client's open list, in the bell, history, email, and Slack; row-level security on `app.rule_deliveries` enforces it, and a removed member reads none.

Your alerts and a list show at most 200 followed things or rulemakings.

### Controls

The follow page, listed rulemakings, and the rule alert form use `MenuSelect` and `components/CheckBox.tsx`, not the browser's own dropdowns and check boxes (owner's rule). `CheckBox` is a real input that Kestrel draws, so it keeps its name, keyboard use, and form submit with scripts off. The design spec still says check boxes are native; other forms are unchanged here.

### Limits

On the Free plan, followed rules and organizations and listed rulemakings count against the same 25 as tracked bills. Restoring an archived list counts its rulemakings too. Email and Slack alerts and client lists stay paid. A client guest follows nothing; they see and are alerted on only the rulemakings on their own client's list.

### Tools

`find_rules`, `get_rule`, `get_organization`, and `get_agency` read public records, are free, give `source` and `as_of`, and count against the daily limits in place. The on-device assistant's tool set is unchanged.

## Consequence

- The migrations must be applied before the new ingest code runs: the loaders call `core.record_follow_event()`.
- No migration here touches a `core.rule_*`, `core.agencies`, or `core.lobby_*` table, and the rules loaders are unchanged.
- A new kind of followed thing needs a value in the `kind` check, a target format, and its events in `core.follow_events`.
