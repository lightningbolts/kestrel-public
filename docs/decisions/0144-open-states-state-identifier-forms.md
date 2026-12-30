# 0144: Open States identifier forms for Florida, Nebraska, Michigan, Missouri, Iowa, and DC

## Context

The K-03 load on 2026-11-26 ended `partial` for Iowa, Florida, Michigan, Missouri, and DC
because of identifiers and votes that decision 0004 rejects ("anything else is rejected and
counted"). A rerun cannot fix them: `--skip-done` loads a partial state again, and it fails the
same way. Nebraska had not loaded yet, and it would fail the same way. The rejected rows, read
from the 2026-11 dump:

- **Florida** letters its special sessions (`2026D`) and writes the letter after the bill number:
  `HB 1D` is HB 1 of session 2026D. In all 163 such bills in the dump, the letter is the
  session's own last letter, and no session also holds a plain bill with that number.
- **Nebraska** writes `LB 1001A` for the appropriation bill that goes with LB 1001. It is a
  separate bill, and all 393 A bills in the dump have a plain bill with the same number.
  `LR 10CA` is a constitutional amendment resolution. No session also has a plain `LR` with
  the same number.
- **Michigan** letters its joint resolutions: `HJR A` to `HJR Z`, then `HJR AA`, `HJR BB`, up to
  `HJR OO` in the dump. Michigan is the only state with letter-only identifiers.
- **Missouri** lists Senate substitutes as their own Open States bills: `SS SB 914`,
  `SS# 2 SB 1233`, `HCS SS# 2 SB 1233`, `SS SJR 87` (12 in the dump, all 2026). Each repeats
  the actions of the bill it names, and that bill is always in the same session. The plain
  `SS SB 914` form already passed the generic rule, so 8 of them are stored as their own
  bills with type `SSSB` or `SSSJR`.
- **Iowa** rows such as `5362DP`, `5544XD`, and `1291HH` (269 since 2024) are Legislative
  Services Bureau drafts. Their titles name the requester, they carry no bill type or chamber,
  and they have no actions or votes, only a draft text.
- **DC** files the Council's veto override votes under the Executive Office of the Mayor. The
  13 casts are the Council members', so the vote had no chamber.

## Decision

1. **Florida:** a trailing letter is dropped from the key when it is the last letter of the
   numbering session's identifier. The display keeps Florida's form (`HB 1D`). In any other
   session, the letter is still rejected.
2. **Nebraska:** the suffix joins the bill type (`LBA` 1001, `LRCA` 10), so LB 1001 and LB 1001A
   stay two bills. The display keeps the source form.
3. **Michigan:** a joint resolution's letters give its number. A single letter is 1 to 26, a
   doubled letter is 27 to 52 (`AA` is 27), and so on. Mixed letters (`AB`) are rejected, since
   Michigan only repeats a letter. The display keeps the letters (`HJR A`).
4. **Missouri:** a substitute is a version label, as Washington's prefixes are under rule 6.
   `SS`, `SS# n`, and an optional `HCS` or `SCS` before them key to the bill they name. The copies
   merge as the reader already merges one bill that appears in two Open States sessions, with
   one difference: the bill's own row names it and keeps the primary source key, and the
   substitutes become its other source keys.
5. **Iowa:** a draft raises `NotABill`. It is counted in the run's `os_not_bills` and is not an
   error. Drafts are not stored. If a later task wants prefiled drafts on a bill page, it needs
   its own table, not a fake chamber.
6. **DC (and any one-house jurisdiction):** a vote filed under an executive organization goes to
   the one house's chamber. In a two-house state, such a vote still has no chamber and is still
   an error.

## Consequence

- A read-only pass of the new reader over the 2026-11 dump, for sessions since 2024, gives zero
  read errors for FL, MI, MO, IA, DC, and NE. Iowa counts 269 drafts. Nebraska gets 182 `LBA`
  and 84 `LRCA` bills.
- The next `--skip-done` load picks up IA, FL, MI, MO, and DC again, since their runs were
  `partial`. CT, PA, and MD failed only on statement timeouts and need no change.
- **Missouri's stored `SSSB` and `SSSJR` bills must be deleted before Missouri loads again.**
  The `bill_source_ids` upsert never moves a source key to a different bill, so while those rows
  hold the substitutes' keys, a reload would fail to attach them to the bill they name. Deleting
  the 8 rows first (their source keys, actions, versions, and sponsors cascade) lets the reload
  attach each substitute's key to its plain bill. No votes, events, or app rows point at them.
  It is a production delete, so it needs the owner's approval (given 2026-11-26) and runs only
  after the current load ends and before the reload with this reader.
- Bulk add (`addBills`) matches a pasted identifier by its bill key first, then by the bill's
  own display identifier, so `HB 1D`, `LB 1001A`, and `HJR A` resolve to their own bills.
- Georgia's `HB 1EX` (2018 and 2020 special sessions) and Oklahoma's `SB 318X` (2021) are older
  than `--since 2024`, so they are still rejected. They are left until a load reaches back that
  far.
