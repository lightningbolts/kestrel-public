# 0264 Committees and seats for every jurisdiction

- Date: 2026-11-27
- Task: K-171

## Context

The People page colors each seat by the member's committees this session (`KIND_SQL` in `apps/web/lib/data/votePage.ts`): Rules, then fiscal, then policy. The committee filter and committee pages read the same `core.committee_members` rows. On 2026-11-27 production had seats only for Washington (458, from the WSLWS roster). Congress had 125 committees from BILLSTATUS and Oregon and Wyoming a few from their fast adapters, all with no members. Open States gives us no committees (`os.opencivicdata_membership` is empty). So every seat outside Washington showed "none".

Both bulk sources the spec already names (section 8) publish committees with members: openstates/people (`data/<state>/committees/*.yml`) and unitedstates/congress-legislators (`committees-current.yaml`, `committee-membership-current.yaml`). Each adapter also set `kind` with its own rule, so one name could get two kinds (Oregon stored Revenue as policy, Wyoming as fiscal).

## Decision

1. **Two importers, run by the normalizer.**
   - `backfill committees` reads every state's committee files, DC, and Puerto Rico from one archive of the openstates/people repository (`https://codeload.github.com/openstates/people/tar.gz/refs/heads/main`, about 5 MB). That is one request a day, not 52 GitHub API listings, which would go past the 60 an hour GitHub allows without a key on top of `people-all` (decision 0053). The archive is stored before parsing (rule 3). Washington is skipped, because its roster writes its committees and seats. The `us` directory is skipped, because Congress comes from congress-legislators.
   - `backfill congress-committees` reads the two congress-legislators files.
   - Each is one `ingest.runs` row with no jurisdiction, adapter `openstates-people-committees` or `congress-legislators-committees`. Neither writes events (rule 5).
2. **Keys.**
   - A state committee is keyed by its `ocd-organization/...` id, the key the Open States live runner uses.
   - When no row has that key yet, and one top-level committee of the same chamber from another adapter has the same name, that row is reused and only its seats are written, so a state is not listed twice. Names match after lower-casing, `&` read as `and`, punctuation, "and", and a "Committee on" prefix dropped.
   - A Congress committee is keyed `govinfo/<thomas id><subcommittee id or 00>`, the BILLSTATUS key. A row BILLSTATUS already stored keeps its name. A missing one is added with a BILLSTATUS-style name ("Agriculture Committee").
   - A file's `chamber: legislature` is Nebraska's or DC's one chamber, and a joint committee (no chamber) elsewhere.
3. **Members.**
   - A state member is matched by `ocd-person` id, and a member of Congress by bioguide id. An unmatched member is counted and left out.
   - Roles: a title with "chair" (chairman, co-chair, presidente) is `chair`. A "vice" chair title is `vice_chair`. A "ranking" title is `ranking`, or `assistant_ranking` for an assistant. Anything else (ex officio, alternate, secretary) is `member`.
4. **Sessions.** Seats go to the newest top-level session that has started, and to every later top-level session. The People page reads the newest top-level session, which in eleven states on 2026-11-27 had not started yet. Once a newer session starts, the older one is no longer written and keeps its seats.
5. **One writer of seats outside Washington.** For each jurisdiction and session written, the import makes `core.committee_members` exactly the listing: it removes seats that are gone and adds new ones. If any of a state's files failed to parse or write, or no member matched, it only adds. An unchanged listing writes nothing.
6. **One classifier** (`kestrel_ingest/committee_kinds`), from the committee name:
   - `rules`: a name with the word "Rules" ("Rules and Administration", "Calendar and Rules"), but not "Administrative Rules" or "Rules Review", which review agency regulations.
   - `fiscal`: Appropriations, Ways and Means, Finance, Budget, Revenue, Tax, Taxes, Taxation, Fiscal, or Estimates. Campaign Finance, School Finance, and finance authority oversight committees are not fiscal.
   - `other`: a task force, commission, council, caucus, board, or sister-state committee. DC's "Council Health" style names are not `other`.
   - `policy`: everything else.
   - `pipeline.normalize.normalize` applies it to every bill snapshot's committees, so an adapter that reads committees back from stored rows (New York's) hashes the same on its second run. `pipeline.commit.write_committees` applies it to every committee it stores, and both importers end with `reclassify_committees`, which brings stored rows in line and writes only the rows whose kind changes.
   - **Washington keeps its table** (`committee_kinds/wa.json`, by WSLWS acronym). Its cutoff calendar treats Transportation and Capital Budget as fiscal, which the name alone would not, so its kinds do not change.
7. **Subcommittees take their parent's kind.** The other choice was to leave them out of the seat color. We take the parent's kind because a member of an Appropriations subcommittee works on the budget, and because the seat query then needs no change. A subcommittee with no stored parent is classified by its own name.
8. **Schedule.** The worker runs `committees` at 9:23 UTC and `congress-committees` at 8:51 UTC, ten minutes after `people-all` and `legislators`. Each waits on that load's lock (`flock -w`), so it runs after the load ends and seats the people loaded just before. `job.sh committees-start` runs both now, under the people lock.

## Consequence

- Seat colors, the committee filter, and committee pages fill in for every state, DC, Puerto Rico, and Congress where openstates/people or congress-legislators lists members.
- A state's committee list follows openstates/people, which a volunteer project keeps current. A chamber whose committees are not listed there still shows "none".
- Some adapter-stored kinds change on the first run, for example Oregon's Revenue and Finance and Revenue become fiscal, and Appropriations subcommittees in Congress become fiscal.
- Joint committees count toward both chambers' members, as the seat query reads any of a person's seats.
