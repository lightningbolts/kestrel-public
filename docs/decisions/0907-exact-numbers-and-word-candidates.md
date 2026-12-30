# 0907. Exact bill numbers by session, a number with words, and newest word candidates

- Date: 2026-12-23
- Task: K-1037. Builds on decisions 0284 (count, then sort or walk), 0784 and 0897 (global search),
  0866 (Best match and search marks) and 0904 (stored topic counts). Works with decision 0910
  (K-1040), merged into this branch first.

## Context

Seen on the live site on 2026-12-23:

1. `/bills?q=hb+1217` in Best match, and global search, put Texas HB 1217 of session 90R first. That
   session begins 2027-01-12: a prefiled bill, newest by action. Global search ordered exact matches
   by the newest session start, and decision 0910 orders Best match's number matches by newest
   action only. Both put a session not begun ahead of every legislature's current one.
2. In global search a bill title is one line above 900 px, cut with an ellipsis. A match past the
   cut, or only in the description or subjects, showed no reason for matching.
5. `/api/search?q=hr 1 one big beautiful` found nothing: the query is neither a bill number nor
   words that H.R. 1's search text holds (its short title is not in `bills.search`).
6. Global search's word candidates were `limit 400` with no order: whichever 400 matches the search
   index gave first, so a broad word could miss its newest and best bills.

Decision 0910 (K-1040) does the bill list's part of 2, problem 3 (the Sort by label) and problem 4
(housing is not house). This branch merges it and leaves those parts to it.

## Decision

1. **One rule for exact numbers** (`apps/web/lib/data/billPlace.ts`). A session is current when it
   has begun (its start date is today or earlier in its legislature's time zone, or it has none)
   and no later non-special session of the same legislature has begun. An exact match's place is
   1 + 2 x tier + Congress, with tier 2 for a current session, 1 for one not begun and 0 for an
   older one, and Congress adding 1 within its tier. From high to low: Congress's current session
   (6), every other current session (5), Congress not begun (4), other sessions not begun (3),
   Congress's older sessions (2), other older sessions (1). Within a place the newest action
   decides. (The first round's weights, current 4, Congress 2, begun 1, put a Congress not begun at
   7, above every state's current session; the review round fixed that.) `exactPlaceSql(alias)` gives the place in SQL, by
   primary-key probes of the session and legislature and a look at that legislature's sessions.
   - **Best match.** `bestKeys`'s `num` key becomes the place (1 to 6) for a bill matching by number
     and 0 for any other, so one key orders number matches and puts them ahead of text matches.
     Decision 0910's `hit` false and `rank` 0 for number matches stay, so within a place the latest
     action then the id decide. The cursor row computes the same expression, and every key still
     runs high to low before the id, so a page neither repeats nor skips a bill (tested by paging six
     matches two at a time).
   - **Global search.** `billsByNumber` reads the place with each row and orders by the reader's
     state, the place, then newest action before its limit of 60; `orderExactBills` sorts the same
     way. A caller's own rows without a place take it from the rows: the newest begun session among
     a legislature's rows stands for its current one.
2. **The matched part of a title, in global search.** When a bill title's first match ends past
   `DIALOG_TITLE_CHARS` (48) characters, the dialog also renders the title from two words before the
   match, after "… ". CSS shows that excerpt above 900 px, where the title is one line, and the
   whole title below, where it wraps; only one is displayed, so a screen reader meets one. The
   marks keep `.hit`. For word matches whose title holds none of the words, one `searchMarks` read
   of the shown bills by id (at most six, with the dialog's own prefix query) gives the field and a
   short marked excerpt, shown under the title as "Full title:", "Description:" or "Subjects:", the
   existing labels, clamped to two lines. Nothing moves: the line arrives with its row.
3. **A bill number with words** (`apps/web/lib/data/numberWords.ts`, read by global search and the
   bill list). When the query is not a bill number but starts or ends with one ("hr 1 one big
   beautiful", "one big beautiful HR 1", "H.R.1 …") of a known bill type, and other words remain,
   a bill with the number matches only when it also holds the other words: by stem in its search
   text or its short title (which `bills.search` leaves out), and, for a word that stems into
   another, as written (global search's `unstemmedWords`; decision 0910's rule in the bill list).
   The other words' matches follow. "property tax 2025" stays words: "TAX" is not a bill type.
   - **Global search** puts those number matches first, in the order of item 1.
   - **The bill list** (`billListWhere`, so its count, its rows and lookup tools agree) adds the
     number arm (the key's indexes, and the words tested on those rows only) and matches its text
     arm on the other words, so "See all bill results" lists what the dialog found. It keeps
     decision 0866's arms on the whole query too, as K-1040's tests pin. Best match ranks the text
     keys by the other words and the number match by the number's keys. A query without a number
     and words sends the same statement and parameters as before.
4. **Word candidates.** One statement: the search index's first 401 matches tell a rare word (400 or
   fewer: every match is a candidate) from a common one. A common word's candidates are its newest
   400 among the newest 2,000 bills, read in `bills_list_latest`'s order. When those hold fewer than
   the group's rows (a word between rare and common, or one of older years), the newest 400 of its
   first 5,000 index matches are taken instead: exact for any word with up to 5,000 matches. A
   bill whose shown title is the query (as typed, lower, upper, sentence or title case) is read
   through `bills_list_title` and always ranks first. Each step runs only when the one before needs
   it (one-time filters), and the ranking after it is unchanged.
   - **A word as written.** A word that stems into another ("housing", "house") is tested as written
     inside each stage: on a rare word's matches, on the newest 2,000 bills' matches before their
     400 are kept, and on the 5,000-match window before its newest 400 are kept. Stem-mates never
     fill a stage, and each stage still reads at most its own rows. When a word as written is still
     short of a group, a last stage reads titles holding it through `bills_title_trgm` together with
     `bills_search` (a bitmap of both, at most 400 rows). The test reads the title, short title,
     description and subjects.

No index was added: `bills_list_latest`, `bills_search`, `bills_list_title`, `bills_title_trgm`,
`bills_base_number` and the sessions' unique key serve every read. No migration.

## Measurements

### First round (2026-12-23)

Local Postgres 17, scratch database `kestrel_1037_perf`: 200,050 made-up bills in 20 states and
Congress, three sessions each (begun 2023, begun 2025, beginning 2027-01-12), "tax" in about a third
of titles and a third of descriptions, "zymurgy" in 20 bills, "quarry" in 1,000 bills acting before
June 2024, HB 1217 in each state's sessions, and H.R. 1 known by its short title. Analyzed. Every
bill statement each path sends was captured from the real code (old: this branch's merge base with
K-1040 in; new: this branch) and run with `EXPLAIN (ANALYZE, BUFFERS)` twice in one transaction;
the warm second run is shown. Blocks are shared hit plus read of the top node. The full plans are in
the pull request's notes.

| Query | Path | Old: statements, ms, blocks | New: statements, ms, blocks |
| --- | --- | --- | --- |
| tax (common) | global search | 1, 8.6 ms, 64 | 2, 9.2 ms, 2,543 |
| tax | Best match list | 2, 2.4 ms, 473 | 2, 1.1 ms, 409 |
| zymurgy (rare) | global search | 1, 0.1 ms, 65 | 2, 0.4 ms, 211 |
| zymurgy | Best match list | 2, 0.4 ms, 133 | 2, 0.3 ms, 172 |
| quarry (1,000, older) | global search | 1, 0.7 ms, 38 | 2, 3.0 ms, 3,714 |
| quarry | Best match list | 2, 5.4 ms, 262 | 2, 5.4 ms, 262 |
| HB 1217 (number) | global search | 1, 0.2 ms, 73 | 1, 1.0 ms, 293 |
| HB 1217 | Best match list | 2, 1.0 ms, 498 | 2, 1.4 ms, 718 |
| hr 1 one big beautiful | global search | 1, 5.7 ms, 602 | 2, 0.2 ms, 42 (see below) |
| hr 1 one big beautiful | Best match list | 2, 0.1 ms, 42 | 2, 0.1 ms, 42 |
| qqqnomatch (none) | global search | 1, 0.0 ms, 5 | 1, 0.1 ms, 7 |
| qqqnomatch | Best match list | 2, 0.1 ms, 13 | 2, 0.1 ms, 12 |

What reads more, and why:

- **Global search for a common or mid word (problem 6).** The old read stopped at any 400 matches,
  which is the bug. The newest 2,000 bills cost about 2,500 blocks; the 5,000-match window adds up
  to about 5,000 more for a mid word (3,714 here for 1,000 matches). Both are capped by row counts,
  not by the table's size, so production's 1.4 million bills read about the same. Cold, a few
  thousand random reads take a few hundred milliseconds, inside the 3 s ceiling.
- **The second statement in global search** is the matched-field read (problem 2): at most six
  bills by primary key, 24 blocks for "zymurgy". A number alone sends none.
- **A rare word's own statement** reads 187 blocks against 65: its matches are joined back to
  `core.bills` by primary key after the probe, and the exact title probe reads `bills_list_title`
  five times.
- **Exact numbers (problem 1)** probe each match's session and legislature: 220 more blocks for 60
  HB 1217 matches in Best match (380 to 600 for the rows), 220 more in global search.

In this round the seed's short title missed H.R. 1 (the seeded H.R. 1 was in the older Congress),
so the "hr 1 one big beautiful" row measured an H.R. 1 without the words; the first round kept the
first number match when none held the words, which the review round removed. The review round
seeds H.R. 1 of the current Congress with the short title. The table is the scratch database's;
production's numbers will differ.

### Review round (2026-12-24)

The same scratch database, plus H.R. 1 of the current Congress known by its short title,
"quarrying" in 5 of the 1,000 "quarry" bills, and "taxing" in 5 old bills (about 120,000 bills match
"tax" by stem). Every bill statement each path sends, captured from the code before the review (head
`51da74802`) and after it, each run with `EXPLAIN (ANALYZE, BUFFERS)` once to warm and three more
times in one transaction; the fastest is shown. "Same statements" means the SQL and parameters are
byte for byte the same, so the difference is between runs of one statement on a shared machine.

| Query | Path | Before review: statements, ms, blocks, bills shown | After: statements, ms, blocks, bills shown |
| --- | --- | --- | --- |
| tax | global search | 2, 9.2 ms, 2,544, 6 | 2, 9.0 ms, 2,544, 6 |
| tax | Best match list | 2, 0.7 ms, 402, 51 | 2, 0.6 ms, 409, 51 (same statements) |
| zymurgy | global search | 2, 0.3 ms, 212, 6 | 2, 0.3 ms, 212, 6 |
| zymurgy | Best match list | 2, 0.3 ms, 174, 20 | 2, 0.3 ms, 174, 20 |
| quarry | global search | 2, 2.8 ms, 3,718, 6 | 2, 2.8 ms, 3,718, 6 |
| quarry | Best match list | 2, 5.8 ms, 266, 51 | 2, 5.1 ms, 266, 51 |
| quarrying | global search | 2, 2.7 ms, 3,701, 1 | 2, 3.3 ms, 2,155, 5 |
| quarrying | Best match list | 2, 5.0 ms, 266, 51 | 2, 5.3 ms, 266, 51 |
| housing | global search | 2, 7.6 ms, 3,964, 6 | 2, 8.2 ms, 3,608, 6 |
| housing | Best match list | 2, 27.2 ms, 3,150, 51 | 2, 27.9 ms, 3,148, 51 (same statements) |
| taxing | global search | 1, 9.4 ms, 2,467, 0 | 2, 34.5 ms, 2,497, 5 |
| taxing | Best match list | 2, 3.1 ms, 609, 51 | 2, 0.6 ms, 409, 51 (same statements) |
| HB 1217 | global search | 1, 0.5 ms, 293, 6 | 1, 0.5 ms, 293, 6 |
| HB 1217 | Best match list | 2, 1.0 ms, 720, 51 | 2, 1.0 ms, 720, 51 |
| HB 1217 housing | global search | 3, 8.2 ms, 4,248, 6 | 3, 8.9 ms, 3,901, 6 |
| HB 1217 housing | Best match list | 2, 0.9 ms, 154, 0 | 2, 28.1 ms, 2,966, 51 |
| hr 1 one big beautiful | global search | 2, 0.2 ms, 51, 1 | 2, 0.1 ms, 51, 1 |
| hr 1 one big beautiful | Best match list | 2, 0.1 ms, 44, 0 | 2, 0.3 ms, 90, 1 |
| qqqnomatch | global search | 1, 0.1 ms, 8, 0 | 1, 0.1 ms, 8, 0 |
| qqqnomatch | Best match list | 2, 0.1 ms, 14, 0 | 2, 0.0 ms, 14, 0 |

What changed, and why:

- **A word as written (finding 1).** "quarrying" found 1 of its 5 bills and "taxing" none: their
  stages filled with stem-mates, and the literal test then dropped them all. Both find 5 now.
  "taxing" reads the newest 2,000 bills (none), the 5,000-match window (none; 17 ms, most of the
  statement) and the title stage (5 bills, 50 blocks, 6.6 ms in the plan checked, a BitmapAnd of `bills_search` and
  `bills_title_trgm`). Each stage stays capped by its rows.
- **A number with words in the bill list (finding 5).** "hr 1 one big beautiful" lists H.R. 1 now,
  as global search shows it. "HB 1217 housing" listed nothing before and now lists the housing bills
  and any HB 1217 holding the word: 28 ms and 2,966 blocks, the cost of decision 0910's housing
  rule on the word "housing" itself (28 ms for "housing" alone).
- **Words with nothing to test as written** ("tax", "zymurgy", "quarry") send the same reads as
  before the review: without such a word the stages read no text columns and add no join.
- **Exact numbers (finding 4)** cost the same: the place is one expression either way.

## Relation to decision 0910

- Decision 0910's item 1 ordered number matches by latest action alone. This decision keeps its
  `hit` and `rank` for number matches and puts the place in `num`, ahead of the latest action, so
  a session not begun no longer leads.
- Decision 0910's items 2 to 4 are unchanged here. Its housing/house rule covers the bill list and
  other bill searches; global search keeps its own `unstemmedWords` check in `lib/data/search.ts`,
  as 0910 says, and the candidate change above sits under it.
- `searchMarks` gains an optional to_tsquery text for global search's prefix query; called without
  it, its SQL and parameters are 0910's.

## Consequence

- A legislature's special session that numbers its own bills and began after the regular one does
  not make the regular one older; any later non-special session does.
- A session with no start date counts as begun and current unless a later one has begun.
- On 2027-01-12 Texas 90R begins, and its bills become current with no change.
- `DIALOG_TITLE_CHARS` is a character count, not a measure of each row. At 1440 px the line beside
  a bill number held 72 characters of a plain title in the screenshot; 48 leaves room for wide
  letters, and a title whose match ends between 48 and 72 shows the excerpt where the whole title
  would have fit. The screenshot run (`K1037_SHOTS=1`) checked that every bold match was inside its
  box at 320, 375, 768 and 1440 px, light and dark; the shots are in `~/kestrel-runs/k1037-shots/`.
- The bill list reads a number with words by the same rule as global search (item 3).
- A number typed with words that no bill of that number holds lists no number match, only the
  words' matches: the reader asked for both.

## Review round (2026-12-24)

An independent review of this branch reported five findings, each checked against the code and
fixed with a failing test first (`apps/web/test/k1037-search-ranking.test.tsx`, "review findings"):

1. Global search's literal test ran after its candidates were chosen, so "housing" could show no
   bill when the newest 400 stem matches said only "house". It now runs inside each stage (item 4).
2. The number-with-words path matched words by stem only, so "HB 1217 housing" took a bill saying
   only "House" for a word match. It now tests such a word as written (item 3).
3. The literal test left out the short title, so "Housing Act" dropped the bill whose short title
   is exactly that, after the exact title probe had found it. The test reads the short title now.
4. The place weights put a Congress not begun above a state's current session. The tiers above now
   keep every current session first (item 1).
5. "See all bill results" sent "hr 1 one big beautiful" to /bills, which found nothing. The bill
   list now reads a number with words through the shared rule (item 3).
