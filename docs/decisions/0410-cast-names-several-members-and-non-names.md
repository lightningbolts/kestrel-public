# 0410 A cast printed for several members, a cast that names no one, and Michigan's Stone and Coleman

- Date: 2026-12-01
- Task: K-338. Builds on decisions 0267 and 0306 (the name matcher), 0333 (a held vote a
  catch-up leaves held), 0334 (a role whose start the source did not give), 0376 (Michigan's
  run-together Senate names, fixed in the scraper).

## Context

A read-only check of production on 2026-12-01 found Michigan casts with no person on live votes:

- **"Stone" and "Coleman"** on 582 House roll calls each, 2023-01-11 to 2023-11-09. They are
  Lori Stone and Kevin Coleman, who left the House in November 2023. In openstates/people
  (`data/mi/retired/`, unchanged since 2024-02-02 except for links) every role of theirs has an
  end date and no start date. Until K-256 (decision 0334, merged 2026-11-29 12:09 UTC) the people
  import left such a role out, so neither had a role and the matcher had nobody to seat. Each is
  the only House member with that family name in 2023, and the dump's casts carry their OCD ids.
  The weekly `retired-people` run (Sundays 09:43) last ran before K-256 was deployed, so
  production has not stored those roles yet. With today's code and the real files, both link,
  by OCD id and by name alone (`test_k338_mi_casts.py`). No matcher change is needed for them.
- **Several senators in one cast** on two Senate roll calls the November 2026 dump carried
  (2025-05-20 and 2026-06-23): "Brinks Camilleri Cavanagh Chang", "Santana Shink",
  "Anthony Bayer". Decision 0376 fixed the scraper, but these rows came from Open States'
  servers before that fix. Worse than unlinked: the matcher's first-initial rule fitted
  "Santana Shink" to Sue Shink, so production gave one senator's cast to another and lost
  Sylvia Santana's. Open States also set the vote's counts to the number of printed lines (8
  yes and 7 no for the journal's 23 yeas, 11 nays and 3 excused), so the counts carry the same
  error as the casts.
- **"7:56 a.m."**, a cast on the Senate roll call of 2024-12-20 (production's
  `ocd-vote/771d9ccc-...`, the dump's `ocd-vote/463f0493-...`). The dump also has "5:47" and
  "8:30" (absent) on another roll call. Open States counted the time as a 21st yes.

## Decision

1. **A cast that names no one is not a member** (`legislators.not_a_name`): a clock time
   ("7:56 a.m.", "5:47", "12.15 p.m.") or text with no letter. The Open States reader leaves it
   out of the vote, unless Open States gave it a voter id, and counts it in the run log
   (`os_casts_not_names`). The shared linker
   (`cast_names.link_cast_names`) deletes such a stored cast with no person, for every source.
   The vote's count check then compares the members' casts alone with the reported counts, so a
   time no longer makes a vote add up.
2. **A cast printed for several members becomes one cast per member**, for every jurisdiction's
   votes (`legislators.split_members`, applied in `link_cast_names`). Only when all of these
   hold:
   - the name is two or more plain words (letters, with a hyphen or apostrophe inside), with no
     title, suffix, comma, period, digit or parenthesis;
   - each word is the family name of exactly one member seated in the vote's chamber on its
     date (the matcher's own pool, `_MEMBERS`), and the members are all different;
   - no member fits the whole name: by a family name of all its words ("Van Hollen"), by a
     full name that ends with the printed words ("Lewis Young" for Karen Lewis Young, even when
     she is stored with the family name Young), by the family name then a first name ("Brownlee
     Paige"), or by a first name printed in full ("Sue Shink"). A first initial alone does not
     count;
   - none of the members is on the vote already, is named by another split cast, or is the one
     member another cast's name fits.

   The cast row takes the first member and that word as its printed name; a row with the same
   position is added for each other member. A cast already linked splits only when its person
   is one of the names, and keeps that person, so "Santana Shink" given to Sue Shink becomes
   Shink and Santana. A cast shaped this way that cannot be split is left unlinked, never
   matched whole by an initial. The source's counts do not decide whether to split: here they
   were counted from the same wrong lines.
3. **The count check runs again** on every vote a split or a drop changed
   (`commit.recount_votes`). A vote the writer has just written from the source's copy takes
   the result, as its own check would (`fresh`). A stored vote that a relink makes add up is
   released only when it announced no `vote.recorded` event; an announced one stays held for a
   person, as decision 0333 does. A vote that no longer adds up is set false. Both Senate roll
   calls in the dump stay `counts_match = false` after the split: their stored counts are the
   printed lines', not the journal's.
4. **Relation to decision 0376.** That decision splits rows in the scraper, on the members the
   journal itself lists that day, never on Kestrel's roster. This is the normalizer's backstop
   for rows already stored (the dump's rows, and any source's), and it uses the members
   Kestrel holds as seated in the chamber that day, under the stricter conditions above. The
   scraper fix stays the first line.

## Audit of the November 2026 dump

Every `opencivicdata_personvote` row of the 2026-11 dump, read on the archbox on 2026-12-01:

- **79 casts name no one**: Iowa 51 (2019-2020: "24", "2019", "995"), Oklahoma 19 (2024:
  "1"), Wyoming 8 (2017: "2018"), Michigan 1 ("7:56 a.m."). Each is a number or a time; none
  carries a voter id. All are dropped.
- **521,013 casts with no voter id have two or more plain words** (New York 104,162, New
  Hampshire 99,817, Pennsylvania 72,802, California 54,604 and so on). Nearly all are one
  member's full name ("Kim Thatcher"), a family name of two words ("Glowiak Hilton", "Carroll
  Foy", "Roybal Caballero"), "Last First" (Kansas's "Brownlee Paige"), or "Last Initial"
  ("Hill T"). None of those is split: a full name or a two-word family name fits one member
  whole, and a word that is no seated member's own family name ("Glowiak", "T") stops a split.
  This count is a ceiling of the names the rule looks at, not of the casts it splits; it needs
  each seated member's roster to know, which the dump does not hold.
- A wrong split needs every word to be another seated member's family name and every one of
  those members to be missing from the roll otherwise. On a complete roll each member has a
  cast of their own, so the split is refused.

## Consequence

- Production's rows are fixed by stored data alone, no crawl (rule 3), and with no events (rule
  5). The run order:
  1. `infra/worker/job.sh retired-people-start` (`python -m kestrel_ingest.backfill
     retired-people`): stores Stone's and Coleman's roles with `start_known = false` and relinks
     Michigan's casts from the beginning (decision 0334). It runs weekly anyway.
  2. `python -m kestrel_ingest.pipeline.cast_names --dry-run mi`, then without `--dry-run`:
     every stored Michigan vote with an unlinked cast, both sessions. Links, splits, and drops
     as above, committed in batches.
  3. Optional, for 2023-2024: the past-session backfill from the stored scrape, as
     `mi-normalize.sh` ran it (`openstates.live run --state mi --scrape-dir ... --session
     2023-2024 --backfill`). It rewrites only bills whose snapshot changed (the one with the
     time cast) and relinks the rest. 2025-2026 is still in session, so `--session` refuses it.
     Each live run's `relink_live_casts` reaches its stored votes anyway.
- Not fixed: a vote whose only bad cast is one already linked to one member ("Santana Shink"
  alone, with every other cast linked). The stored relink selects votes with an unlinked cast,
  so it is fixed only when that vote is written again. Neither Senate roll call here is such a
  vote. Nor are the dump's line-counted totals corrected: decision 0376's patched scraper writes
  the journal's totals for new scrapes.
- A name such as "Lee Chang", where both words are seated members' family names and no member
  is Lee Chang, would be split. A roll call lists members only, so such a name is two members.
