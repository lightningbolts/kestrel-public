# 0053 Legislators for every state, and casts loaded before them

## Context

Spec section 2 lists the openstates/people YAML as the source for state legislators, read daily. Until now only `backfill people --state wa` ran, so production held legislators for Washington and Congress only. Every other state had none.

The K-03 load (decision 0043) links each Open States vote cast to a person when it writes the cast, through `core.people.ocd_person_id`. A cast written before its legislator exists keeps `person_id` null. On 2026-11-22, about 844,000 casts in Alabama, Alaska, Arizona, Arkansas, California, DC, and Oregon had no person. Seat charts, member vote records, and party-line counts read `person_id`, so those states showed roll calls with no members behind them.

The normalizer can already fix this. When it reads a bill whose hash has not changed, it links any cast that has no person to the person its OCD id now names (`_relink_casts`). It writes nothing else, and no events (rules 4 and 5).

## Decision

1. **`backfill people-all`** runs the `people` import for every state, DC, and Puerto Rico, in postal-code order. Each state is its own `ingest.runs` row. A state that fails is reported and the rest go on, and the command exits 1 if any state failed. An empty or failed listing never ends anyone's role, because the importer ends roles only when it has a complete listing.
2. **Daily refresh.** Cron runs `people-all` at 9:13 UTC under `/tmp/kestrel-people.lock`. A pass makes one GitHub contents request per state (52, under the 60 an hour GitHub allows without a key) and one raw file per legislator at 1 per second, about two hours in all.
3. **`job.sh people-start`** starts the same command at once, detached and under the same lock, so the first load need not wait for the cron time. `people-status` shows whether it runs and its log tail. Both are options in the worker-job workflow.
4. **Relink.** `openstates.backfill --unlinked` limits a run to the states in the dump that have Open States casts with no person and legislators in core to link them to. `k03-backfill.sh --relink`, started by `job.sh k03-relink`, runs it only after `k03-done` exists. It starts staging, re-reads the restored month, and stops staging. It writes no report and no marker. Bills that have not changed only get their casts linked.
5. **Party at the vote.** A cast linked at write time through an OCD id, or linked later by a relink, takes `party_at_vote` and `district_at_vote` from the person's role in that chamber on the vote date (`fill_cast_roles`). A relink also fills linked casts that still have no party. The relink count includes these fills, so an unchanged bill commits them.
6. **Live states.** A bill the live runner owns is skipped by the dump backfill, and an unchanged bill writes nothing in the live run. So each live run also relinks: it reads this jurisdiction's casts that have no person or no party, reads their voters from `os.opencivicdata_personvote`, and links them in batches of 500 (`relink_live_casts`).
7. **One profile per seat.** The Washington roster can make a person before the people import knows their OCD id. When the import finds no person with an OCD id, it adopts the one person with no OCD or Bioguide id who holds an open role in the same chamber and district and has the same family name, and sets the OCD id on it (`people_adopted` in the run counts). Otherwise it makes a new person, as before.

## Consequence

- Run order on production: `people-start`, then `people-status` until it finishes, then `k03-relink` after the K-03 load is done. States that K-03 reaches after the people load finishes link at write time and need no relink.
- `vote_casts.source_member_id` stays empty for Open States casts. The relink reads the voter id from the `os` tables again, so a cast never needs it.
- The GitHub limit is per IP address. Anything else on the worker that calls api.github.com without a key shares the 60 requests.
