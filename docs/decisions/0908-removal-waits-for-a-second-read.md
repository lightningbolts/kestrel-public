# 0908: A row is removed only after two complete reads miss it

## Context

A state lobbying load (decisions 0861 and 0885) marked a stored row removed as soon as one read lacked
it. Cut files, empty pages and a year that lost more than a third are refused. A complete, consistent
list that is wrongly shorter by less than a third was believed at once: totals fell and bill links went
until the next full read. Colorado and Illinois rewrite their datasets daily, so this can happen.

## Decision

**Two reads, 20 hours apart.** A live row that a complete read lacks is noted with the time of that read.
It is removed when a complete read at least 20 hours later lacks it too (`REMOVE_AFTER` in
`lobbying/states/base.py`). The wait is in hours because a source's own version says nothing: the
Socrata portals restate their update time daily. It is counted between the two reads of that year, not
between the starts of the runs. Until then the row is a normal live row in every total, link and page.

- **A row that is back loses its note.** A later miss starts again.
- **A failed or refused read is no read.** It adds, confirms and clears nothing. A row held back by
  `Slice.keep` keeps its note, with its time.
- **An unchanged source is a read.** The same digest, or a 304, confirms the notes that are due, with no
  further request and nothing parsed. Otherwise a Texas file that drops a row and then stays the same
  would keep the row for ever. A year with no file (404), or one the loader did not ask about, also gives
  `None`, and confirms nothing.
- **`--allow-loss` still removes at once**, also rows that were only waiting.
- The guards against an empty year and one that lost more than a third are as before. They count noted
  rows as live, so a year that loses a little each day is refused as one that loses it all at once.

**An amended report is not a removal.** Some corrections change a row's key: a client's name or a start
date retyped, a firm's name that now matches another id. Both versions would be counted. So a missing row
goes at once when the same read adds or changes another row of its filing.

**A row is a filing of its own unless its state says otherwise.** `filing()` in `base.py` gives the whole
key, so a state that says nothing never loses a row before the second read. These say which rows are one
filing, with a method `filing(source_key)`:

| State | Key | Filing |
| --- | --- | --- |
| Colorado | `co:<year>:<lobbyist>:<month>:<client>` | year, lobbyist, month |
| Illinois | `il:<year>:<entity>:<client>` | year, entity |
| Texas | `tx:<year>:<lobbyist>:<client>:<start>` | year, lobbyist |
| California | `ca:<quarter>:<organization>:<firm or own>` | quarter, organization |
| Nevada, registrations | `nv:<year>:r:<lobbyist>:<client>` | year, lobbyist |
| Nevada, expenditures | `nv:<year>:x:<session>:<lobbyist>` | the row |
| Ohio | `oh:<year>:<month>:<employer>:<agent or own>` | the row: an employer's report and its agents' are separate |
| Maryland | `md:<year>:r:<form>`, `md:<year>:a:<employer>` | the row |

**A filing is written in one commit**, its changed rows and the removal of its replaced ones together.
Batches hold whole filings, about 500 rows, and a larger filing is one batch. A load stopped between two
commits so never leaves both versions of a report, nor half of a transfer between two of its rows.

**California's digest says whose each unread report is**, or that it is not known. That decides which stored
rows are protected, so a change of it alone is read as a change.

**The notes are in the slice's cursor entry**, as `missed` (and `held`, for rows `keep` held back at the last
read): `{time of the first read that missed: [keys]}`. No migration and no write to `core.lobby_reports`.

- They are saved with the slice's digest, in the run's last commit. A waiting note is not written again.
- `begin()`, the commit before a slice's first batch, keeps the notes of earlier finished runs, less those
  of rows this read gave. It never saves this run's own. So a stopped run can delay a removal and never
  cause one. It also runs when the only change is that a noted row is back, which costs one relink.
- Size: a key is 24 (California) to 50 bytes in the JSON. The most a year can hold is a third of its rows:
  about 7,000 keys and 200 kB for California, 10,000 keys and 500 kB for Colorado. For a year of 40,000 rows it is 13,333 keys and 640 kB, 297 kB as
  stored, saved in 7 ms. A usual day has a few: 40 keys are 2 kB.

**Run counts.** New: `reports_missed` (rows first noted by this run) and `reports_back` (notes cleared).
`reports_removed` keeps its name and meaning.

## What a new state must do

Nothing, to be safe: without any work no row of it is removed before the second read. Two things make it
better:

1. **A `filing` method, when several rows are one filing and a correction can change a key.** Without it
   such a correction counts twice for a day. It must give one filing and never more: a part of the key that
   many reports share would remove their missing rows at once.
2. **Saying that the source is unchanged.** A 304 to `Fetcher.get`, or a `Slice` with the last digest, does.
   A loader that finds out another way and returns `None` first sets `fetch.unchanged = True`, as California
   does, and only when the whole slice is unchanged. Without it a lost row stays until the source changes.

What the loaders still on their own branches need when they merge this:

- **North Carolina:** a `filing` that maps the principal's and the lobbyist's keys to `nc:<year>:<who>`.
- **New York:** a `filing` (client, reporting period and dataset), and `fetch.unchanged = True` on a matching
  dataset stamp.
- **Iowa:** its monthly keys stay a filing each. It must schedule another whole read while notes remain, also
  after a General Assembly has closed.
- **Tennessee:** the digest of all archives together must not confirm an archive that was not read again.
- **Nebraska and South Dakota:** nothing.

## What this leaves

- A correction that moves a report to another lobbyist id or period counts twice for a day. So does one that
  changes a key in a state that names no filing.
- Years read from one shared file (California) take their times as each is handed over, minutes after the
  file was read, so their wait can be that much short of 20 hours.
- A true removal shows a day later (a week in California, which is loaded weekly).
- A change Kestrel computes counts as a change to the filing too: a new `VERSION`, a new pay table in Texas,
  a firm's `passed_through` in Colorado, an organization's new name in California. A row of that filing
  wrongly missing from that same read goes at once, and comes back with the next right read.
- A list that is wrong for more than 20 hours is still believed.
