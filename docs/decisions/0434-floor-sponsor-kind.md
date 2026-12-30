# 0434 Floor sponsors are their own sponsor kind

- Date: 2026-12-01
- Task: K-364. Builds on decisions 0102 (sponsors and their people), 0245 (the Idaho status list),
  0167 (the Utah fast adapter), 0352 (Idaho page digests), 0377 (a migration that cleans stored
  sponsor rows).

## Context

A floor sponsor is the member who carries a bill on a chamber's floor. Two legislatures print one:

- **Idaho** prints "Floor Sponsor – Monks" (or "Floor Sponsors – A, B") under the row of a
  chamber's vote. The Idaho parser dropped the line (decision 0245), so the member was lost. The
  stored pages print it on most measures that reached a floor vote: 10 of the 15 recorded bill
  pages (H 500: Mathias in the House, Ricks in the Senate).
- **Utah** gives one `floorSponsor` a bill, the member who carries it in the second chamber. The
  Utah parser stored it as a `cosponsor`. A floor sponsor did not sign on to the bill, so that was
  wrong, and it made Utah's cosponsor counts (the completeness audit, the member counts) count
  floor sponsors.

`core.bill_sponsors.kind` allowed `primary`, `cosponsor` and `requester`. The owner approved
storing floor sponsors on 2026-12-01.

## Decision

1. **A fourth kind, `floor`**, in the existing check (rule 27; migration `k364_floor_sponsor_kind`,
   `schema.sql`, and `SponsorSnap.kind`).
2. **Idaho.** Each name on a "Floor Sponsor(s)" line is a sponsor of kind `floor` in the chamber of
   its row (the parser's running chamber, before a "to Senate" on the same row moves it). Names are
   kept as printed ("Tanner(14)"), as the roll call names are, and the one legislator matcher
   links them with that chamber. A member listed again in the same chamber is stored once; the
   same member carrying the bill in both chambers cannot happen, and two members are two rows.
   Floor sponsors follow the bill's own sponsors in order. The line stays out of the action's
   description, as before.
3. **Utah.** `floorSponsor` is stored as kind `floor`, with its member id and chamber as before.
4. **Utah's stored rows are re-kinded in place** by the migration: every `cosponsor` row of a Utah
   bill the Utah adapter has written (a `ut-legislature` row in `core.bill_source_ids`). Utah has
   no cosponsors (le.utah.gov names a prime sponsor and a floor sponsor and nothing else), so each
   such row is a floor sponsor. Left as `cosponsor`, the adapter's next read of each bill would
   record a removed cosponsor and an added floor sponsor: two false alerts a bill. With the rows
   re-kinded, the next read matches them and writes no sponsor event. It moves the bill's
   `changed_at` once, because the snapshot's hash changes (rule 4). A Utah bill only Open States
   has written keeps its rows, because its next Open States read writes them as cosponsors again
   (the Open States dump carries only a primary flag); the Utah adapter replaces them when it
   adopts the bill. Like decision 0377, this is a migration that writes core rows and no event
   (rule 5).
5. **Who counts a floor sponsor.** Every reader of `kind` names the kinds it counts, so a floor
   sponsor is counted as neither a prime sponsor nor a cosponsor: the member counts and the bill
   list's sponsor menu (`primary`, `cosponsor`), scoring, maps and metrics, the completeness
   audit's cosponsor count, and the bipartisan measures. Three readers changed:
   - The bill's sponsor list (`billSponsors`: the bill page, the compare page, the panel) lists
     floor sponsors, as Utah's were listed before, with the legislature's term: ", floor sponsor".
     "Who could offer it" on a draft lists them as "Floor sponsor", each member once.
   - The workspace people feed says "Added as floor sponsor".
   - A floor sponsor is never part of a bill's introduction: the `bill.introduced` alert names
     the bill's other sponsors only, and a floor sponsor's own `sponsor.changed` addition is news
     of its own (`alerts.match`, and `atIntroduction` in `apps/web/lib/data/follows.ts`).
6. **A floor sponsor named on a live run is a `sponsor.changed` event**, as every added sponsor is,
   and as Utah's floor sponsor was when it was stored as a cosponsor. On Idaho this adds one event
   when a chamber's vote names who carried the bill. The tests that list a live run's exact
   events were updated for it.
7. **Idaho's page digest version is not bumped** (decision 0352). Bumping it would make the live
   runner commit every stored measure again on its next rotation, and alert on each floor sponsor
   printed months ago as if newly added. Unchanged pages stay unread, so a stored 2026 Idaho
   measure gets its floor sponsors the next time its page changes or a backfill reads it.

## Reparse

No command reparses Idaho or Utah sponsors from stored raw payloads (rule 3). The Washington
replay (`adapters.wa_wslws.replay`) is Washington's alone; `pipeline.sponsors` relinks stored rows
and reads no payload; `pipeline.restage` touches stages only. This task builds none.

- Utah needs none: the migration re-kinds its stored rows.
- Idaho's stored 2026 measures have no floor sponsor rows until their page is read again. The
  2026 session ended on April 3 and Idaho numbers each session afresh, so few of those pages
  change. A page that changes in a live run writes its floor sponsors with a `sponsor.changed`
  event each, including any printed before this change. The one existing way to fill them all
  silently is a fresh Idaho backfill (the runner backfills when it has no cursor): a new crawl of
  each measure at 1 request a second, as a backfill run, so no events and no deliveries. That is
  the owner's call, and it is not part of this task.

## Consequence

- Utah's cosponsor counts drop to zero, which is right: Utah has none.
- A followed Idaho or Utah member who carries a bill on the floor shows in the people feed and
  alerts as "Added as floor sponsor".
- A member who is both a prime sponsor and the floor sponsor of an Idaho bill has two rows and is
  listed twice on the bill page, once with each role.
