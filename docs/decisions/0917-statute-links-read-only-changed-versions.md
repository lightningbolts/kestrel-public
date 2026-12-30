# 0917 Statute links read only the bill versions that changed

- Date: 2026-12-24
- Task: K-1050
- Builds on: decisions 0340 (transaction pooler), 0615 (per-batch commits), 0620 (sections read by
  version), 0686 (no fill in migrations), 0720 and 0736 (ancestors and part bills)

## Context

Supabase counts every byte the database sends to our jobs. The plan includes 250 GB a month; from
10 to 24 December we used 270 GB. The largest single reader was the daily
`python -m kestrel_ingest.statutes links`: for the U.S. Code and every state code it downloaded the
body of every live bill section (2.75 million sections, about 7.7 GB) to look for cites, although
few versions change in a day. PERF-09 in the 2026-12-05 audit named the missing cursor.

## Decision

- **A version's sections carry a revision.** `core.bill_versions.sections_rev integer not null
  default 0` (migration `k1050_link_reads`; a catalog-only change in Postgres 17, see
  "The migration's locks"). Three statement-level triggers on `core.bill_version_sections`
  (insert, update, delete; transition tables) add one to the revision of every version a statement
  touched. `set_versions_sections` replaces a split with one delete and one insert, so a rewrite
  moves it by two. A trigger and not the writer, so any writer, a test or a hand fix counts, and
  a reader never has to scan sections to learn they changed. The update is HOT (no index covers the
  column) and the `bill_versions_text_search_update` trigger does not list it. No index is added to
  `core.bill_version_sections`.
- **Each code records the versions its links were built from.** `ingest.statute_link_versions`
  (`jurisdiction_id`, `version_id`, the `bill_id`, `text_sha256` and `sections_rev` seen, the
  code's finder tag or a mark that it is still to be read, `read_at`), primary key on the first
  two, no foreign keys. It is bookkeeping of the job, like `ingest.bulk_text_files`.
- **The links pass asks the database which versions to read.** For the U.S. Code and every state
  code, `store._refresh_read_links`:
  1. on a code with no recorded version, adds a marked row for every live one and decides which
     its links already cover (below);
  2. in one statement, deletes the record rows and the links of versions that are no longer live
     (the old orphan delete, with a data-modifying CTE so both see one snapshot: a version cannot
     lose its links but keep its row);
  3. lists the live versions whose row is missing or whose bill, text hash, sections revision or
     finder tag differs (a marked row always differs). Only those versions' sections are read,
     in the same `_US_VERSIONS` walks and `_US_BATCH` keyset batches as before;
  4. records a version, with the values the list saw before any of its sections were read, in the
     transaction of the batch that read its last section. A rewrite after the list moves the
     revision, so that version is read again next time even though this pass may have read the new
     text. A run stopped part way leaves every finished version recorded with its committed links,
     and reads the rest next time.
  Washington's links are still built in SQL from `_WANTED` and send no bodies.
- **Why the result equals a full pass.** A code's links depend only on its live versions' sections
  (ids, bodies, change kinds, cites), each version's bill, and the finder. A rewritten section has
  a new id, so its old links go with it through the links' `on delete cascade`, and the revision
  makes its version listed. A removed version's links and row go in step 2; a version that comes
  back has no row and is read. A version moved to another bill (the carry-over merge deletes the
  copy, and its links with it) has a different `bill_id` and is read. Anything else is unchanged
  input, whose links a full pass would leave as they are. `refresh_link_ancestors` and
  `refresh_part_bills` still run set-based over the whole code at the end, as before.
- **A changed finder forces one full pass of its code.** `statutes/finders.py` holds the U.S. Code's
  finder version and each state's (default 1); the stored tag is `us:1`, `ca:1`. A finder is
  `us_links.links_in` or the adapter's `cites_in_text`, plus `store._us_wanted` or
  `store._state_wanted`. `tests/test_k1050_link_reads.py` pins each code's version with a SHA-256
  of its finder's source: the functions, the Kestrel functions and classes they reach by name, the
  source of the module-level statements that bind the constants and patterns they read, and the
  adapter attributes they read through `self`. Changing any of it fails the test until the version
  is bumped and the pin updated; the next pass then lists every version of that code. The source of
  a binding is hashed, not the built value, because Maryland builds a pattern from a set and its
  compiled text differs between processes.
- **An unread version is never recorded as read.** A row's `finder` holds the code's tag only once
  the version was read or shown to be covered; until then it holds a mark (`fill`, `read` or
  `full`, which no tag can equal). The first pass gives every live version a marked row before it
  reads anything, so the record of a code is never empty again and the fill never runs twice.
- **`--max-mb`** stops a run reading new walks once the bodies it read pass that many megabytes
  (across all codes of the run). The versions left keep their marks and the next run goes on.
- **`--full`** marks every live version of every code in one transaction, then runs as usual. While
  any marked version is left, another `--full` continues that pass and marks nothing, so capped runs
  reach the end of the last code with or without `--full`. When none is left, `--full` starts again.
- **Bytes per run.** `backfill.runs.Run` and `pipeline.runs` (`start_run`, `finish_run`) store
  `db_bytes_received` in the run's counts, from the socket's `TCP_INFO` counter, with no statement.
  It covers the run's own connection: two runs open on one connection both count what it received,
  a run's other connections are not counted, and a run whose connection was replaced has no count.
  `openstates.backfill`, a hand-run load, writes its own run row and has none. The `links` command
  has no run row and prints its count.

### The migration's locks

`alter table core.bill_versions` needs a brief ACCESS EXCLUSIVE lock, and every read of the table
queues behind it while it waits. The migration takes all its locks in one block at the end of the
file: `core.bill_version_sections` first, the three triggers, `core.bill_versions` last, each waited
for at most 2 s. A failed attempt (lock timeout or deadlock) rolls back its subtransaction, which
releases every lock, and sleeps 10 s holding none, up to 60 attempts. So a reader waits about 2 s at
most. `tests/test_k1050_migration_locks.py` reads the table while the migration waits for a writer.

### The first run after deploy

The record is empty after the migration. Filling it by reading every body once would cost the
7.7 GB this change saves, so `fill_link_versions` decides in SQL, once per code, which versions the
stored links already cover. It trusts only what the database shows; any other version is read.

- The **anchor** is the end of the code's last complete links pass: the newest
  `core.statute_activity.computed_at` of the jurisdiction, and for a state also its
  `core.statute_codes.loaded_at`. Before this change both were written only after `refresh_links`
  finished every batch for the code. The U.S. Code's `statute_codes` row is not used, as its loader
  builds no links. A code with no anchor is read in full.
- **When a row was last written** comes from its transaction id (`xmin`), which an insert or an
  update sets and which nothing else moves. The reference is the `xmin` of the newest
  `core.statute_activity` row, of any code, computed at least `FILL_MARGIN` (48 hours) before the
  anchor: every upsert of that table sets `computed_at`. `age(xmin)` compares the two.
- A version is **covered** when all its sections were last written before the reference, and either
  - its own row was too, so it was live, in the same bill, when the last pass read it; or
  - it still has a link of its own bill stored before the anchor (the time is in the link's
    version 7 id). A pass deletes a removed version's links all together, and a merge deletes a
    moved version's with the copy, so a link that is left shows that neither happened.
  A version with no sections has no links to lose and is covered.
- So a version restored, moved or merged since the last old pass is read: its row was written since
  and it has no old link. A version only half read by a pass that stopped is read too, as its links
  are newer than the anchor. The job has been paused since 24 December 2026; a longer pause only
  adds versions to read, and no manual step is needed before the deploy.
- A bill whose content hash did not change is not rewritten (`pipeline.commit._write` returns
  early), so an ordinary poll does not touch its versions.
- What is still assumed: a pass listed a code's versions less than 24 hours before its anchor, no
  transaction that wrote sections stayed open a further 24 hours, and the finders did not change
  between that pass and the fill (K-1050 changes none).
- **Timeouts.** The fill looks at 1,000 versions per statement, under its own 5 minute timeout, and
  commits each. A stopped run goes on at the next chunk. A chunk that times out is marked to be
  read instead, so no code can fail there every day.

**What the first run reads.** Production was not read for this decision, so this is an estimate. An
average version's bodies are 7.7 GB / 300,000 = 26 kB, so the run reads 26 MB for each 1,000
versions that (a) got new text since two days before the last pass, or (b) belong to a bill whose
content changed since then and hold no link. If 1% of versions (3,000) did in these quiet days,
that is about 80 MB; 5% would be 385 MB. The ceiling is 7.7 GB, if production's rows were all
rewritten or no anchor is stored. The read-only query in the pull request text gives the exact
figure; on the made-up database it gave the 3,000 versions and 11 MB the first run then read. The
run prints `versions_filled`, `versions_read` and `body_bytes` per code. The activity rollup's own
reads, which this change leaves as they were, come on top.

### Measured

On `kestrel_1050_big`, made-up data at production size in one code (worst case): 150,000 bills,
300,000 versions, 2,700,000 sections (1.6 GB with indexes), 600,000 links, every version recorded,
1% of versions with a moved revision. `EXPLAIN (ANALYZE, BUFFERS)`:

- The version list: 118 ms, 23,000 buffers, hash joins over `core.bills`, `core.bill_versions` and
  the record; it reads no section. It sent 2,977 rows, 201 kB, where the old pass sent every body.
- The orphan delete with the record cleanup: 1.8 s; the record CTE is 212 ms of it. The rest is the
  existing statement's scan of the sections (unchanged by this decision, and database work, not
  egress).
- The one-time first run, with 5% of versions touched since the last pass and 1% without their
  links: 48 s, of which the fill took 30 s in 300 chunks, the slowest 1.5 s. It covered 297,000
  versions and read the other 3,000. Real bodies are wider than the made-up 406 characters: a chunk
  visits about 9,000 section rows, so even at one cold 1 ms read each it takes about 9 s of its
  5 minutes. The next run took 4.0 s and read nothing. Marking a full pass took 4.0 s.

No new index on `core.bill_version_sections` is needed.

The other new queries of this change, at size: the listings comparison, 40,000 remembered URLs by
40,000 files, 1.2 s (an earlier form, an inequality inside an `exists` over the unnested listing,
compared every pair and passed a 20 s limit); the listing's folders 0.9 s; 1,000 remembered markers
62 ms; 60,000 stored hashes 0.5 s, with or without table statistics; New Jersey, 5,000 bills of
150,000, 72 ms; the committee checksum over 3,000 committees 18 ms; related-bill candidates at the
5,000 row cap 0.1 to 0.4 s. No other new query has an `or` or an inequality inside an `exists` over
an unnested list: the rest join on equality.

### The other large repeated reads (Part B)

Rows sent by each statement in `pg_stat_statements` from 9 to 24 December, and what changed. Each
change keeps the job's result: a test runs the old code (copied into the test) and the new code
on the same rows and compares, and counts the rows the new read sends.

- **Related-bill candidates** (`text/related.py`, 142 million rows in 1.0 million calls). The
  database already counted signature matches; it now also ranks the qualifying candidates with
  `row_number()` over the same order as the final `order by` (best score, then `same`, then
  `bill_id`, the table's primary key, so the order is total) and sends only the first `TOP` of each
  group and the first `MAX_NOTIFY` overall, which is all `related_bills` reads: at most 60 rows.
- **Committee lists** (`pipeline/committee_refs.py`, 81 million rows in 1.15 million calls). Since
  K-707 a run reads a list once inside `committee_scope`; `commit_meeting` and every read outside a
  scope still read the whole list each time. `load_committees_checked` keeps the last list read per
  (jurisdiction, session) in the process and asks for an md5 of the same query's rows (one row);
  only when it differs is the list read again. The checksum covers every column of every row, so
  the answer is what a fresh read gives at that moment (row order aside, which `resolve` does not
  use).
- **New Jersey bill numbers** (`adapters/nj_njleg/live.py`, 57 million rows). A run read every bill
  of each Legislature to check the bills its new roll calls name. It now asks about the (type,
  number) pairs of the roll calls it has not stored, per file, and asks nothing when there are none
  (most runs). The answer to each check is the same; it reflects the bills stored when the file is
  read instead of when the session began.
- **Rhode Island bill numbers** (`adapters/ri_rilegislature/live.py`, 14 million rows). Already read
  once per session per run; the redundant `left(bill_type, 1)` column is dropped (Python takes the
  first letter). Asking per number would cost a round trip per bill in a backfill, so the read
  stays whole.
- **Remembered bulk text files** (`text/listings.py`, 28 million rows in 1,276 calls). The listings
  job read every URL a state remembers. It now asks for the remembered folders, and for the
  remembered URLs whose listed file shows another marker, sending the listing's keys and markers;
  the folder and key are decoded in SQL only for URLs SQL decodes exactly as `urlsplit` and
  `unquote` do (printable ASCII, no query or fragment, no escape but `%20`); any other URL comes
  back whole and Python decodes it. `_changed` applies its old test to that superset. `_remember`
  writes only markers that differ, in the database.
- **Stored content hashes** (Kansas, Maine, South Dakota, 17 million rows). A run read every stored
  hash of its source or session once. It now sends the keys in hand with the hash it computed
  (`pipeline/stored_hashes.read_stored`) and gets back only the keys whose stored hash differs; a
  key is asked once a run, and a key with no hash in hand is not asked (it cannot be skipped).

## Consequence

- A day's run reads the bodies of the versions written that day, not of all 2.75 million sections.
  The list itself sends 16 bytes plus the signature per changed version, and the database does the
  comparison over `core.bills`, `core.bill_versions` and the record's primary key.
- The record holds one row per live U.S. or state version (about 300,000 rows, some 40 MB with its
  key). Writes add one HOT update of `core.bill_versions` per section-writing statement.
- `refresh_links` returns the same `links_added` and `links_deleted` as before; what it read
  (`versions_filled`, `versions_read`, `versions_left`, `body_bytes`) goes to the `stats` argument,
  which the `links` command prints with each code's counts.
- To check a code from scratch, run `links --full`, with `--max-mb` to spread it over days.
