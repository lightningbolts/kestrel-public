# 0387: The older Open States identifier forms, and Nevada's and Wyoming's drafts

- Task: K-314
- Date: 2026-11-30
- Builds on: decisions 0004 (K-03 backfill), 0144 (the first state identifier forms), 0167 (Utah), 0172 (Wyoming), 0184 (Nevada), 0257 (Colorado), 0309 (Georgia), 0098 (Vermont roll calls)

## Context

`parse_openstates_identifier` rejected these rows of the 2026-11 Open States dump (all sessions,
counted again on 2026-11-30 from the dump's `opencivicdata_bill` and
`opencivicdata_legislativesession` tables):

| State | Rejected | Forms |
| --- | --- | --- |
| CO | 6,599 | Every Colorado bill to 2025: `HB 17-1186` (2017A), `HB 20B-1009` (2020B), `SJM 18-007` |
| UT | 3,408 | 2017 to 2020: `H.B. 8`, `S.J.R. 3`, `H.B. 3001` (2020S3), `S.R. 2001` (2018S2) |
| VT | 1,818 | 2017-2018 and 2018ss1: `H. 241`, `S. 3`, `J.R.H. 4`, `J.R.S. 7`, `H.C.R. 5` |
| NV | 511 | Session 84: 452 `BDR 7-589`, `BDR S -47`. Sessions 81 to 83: 59 `AB 74-82`, `AB 65-2021`, `AJR 1-2020SPECIAL32` |
| WY | 126 | Session 2027: `27LSO-0123` |
| GA | 27 | 2018_ss and 2020_ss: `HB 5EX`, `SR 1EX` |
| OK | 2 | `SB 318X` (2021), `SB 0` (2023) |
| GU, VI | 693 | Not loaded: neither is in `openstates/jurisdictions.py` |

The task's table missed one form: Nevada's session 84 also has **127 `BDR 72`-style rows** (no
chapter before the number). The generic rule accepted them, so a load would have stored them as
bills of type `BDR`. All 579 Nevada `BDR` rows and all 126 Wyoming `LSO` rows carry the
classification `proposed bill`, no actions but "Filed", and no votes.

Each fast adapter's own key, read from its code:

- `co_leg.parse.parse_bill_id`: `HB26-1116` is HB 1116 of session `2026A`; `SB25B-001` is
  SB 1 of `2025B`. The two-digit year and the letter are the session, and the display is
  `HB 1116`.
- `ut_legislature`: `HB0008` of `2019GS` is HB 8 of session `2019`; `2020S3` stays. Open States
  writes `HB 8` from 2021 on.
- `vt_legislature.parse.parse_bill`: `J.R.S.56` is JRS 56. Open States writes `JRS 56` from
  2019-2020 on.
- `ga_legis`: library `2026EX` is session `2026_ss`, and a roll call's `SR 1EX` is SR 1 of that
  session (K-296). The display is `SR 1`.

## Decision

1. **Colorado:** `TYPE YY[L]-NNN` is read when the two-digit year and the letter (none means
   A) are the numbering session's (`2017A`, `2020B`). It keys to the type and the number, as
   `co_leg` does, and the display is `HB 1186`. A year or letter that is not the session's is
   still rejected.
2. **Utah and Vermont:** the periods in the bill type drop out (`H.B. 8` is HB 8, `J.R.H. 4` is
   JRH 4), the form Open States and the fast adapters use for later sessions. The display is
   the same form (`HB 8`, `H 241`).
3. **Georgia:** `EX` after the number is dropped only in a `_ss` session, as `ga_legis` does.
   The display is the fast adapter's (`HB 5`). In a regular session it is still rejected.
4. **Nevada's bill draft requests (`BDR` in every form) and Wyoming's Legislative Service Office
   drafts (`27LSO-0123`) are not bills.** They raise `NotABill` and are counted in the run's
   `os_not_bills`, as Iowa's drafts are (decision 0144). A draft that becomes a bill comes back
   from Open States under its bill number.
5. **Still rejected, and counted as read errors:**
   - **Nevada `AB 74-82` (session 83), `AB 65-2021` (82), `AJR 1-2020SPECIAL32` (81), 59 rows.**
     These are an earlier session's vetoed bills and joint resolutions taken up again in the
     next session ("Bill read. No further consideration."). Each one that the dump also holds
     under its own session has the same title there (`AB 74` of session 82). Their identity is
     the earlier session's bill (rule 6, decision 0184 section 7), but the reader keys every row
     to the group's own numbering session. Merging them into the earlier session's bill needs a
     reader change (`openstates/source.py`), which is outside this task.
   - **Oklahoma `SB 318X` (2021):** the session is the regular one, the row has no actions, and
     its title ("On-line businesses ...") is not the title of the session's `SB 318`. The
     source does not say what X means here.
   - **Oklahoma `SB 0` (2023):** no actions, and no bill 0 exists.
6. Every form decision 0144 reads is unchanged.

## Consequence

- A read of the whole 2026-11 dump with the new reader gives zero rejected rows for CO, UT, VT,
  WY, and GA; NV 59 and OK 2 remain (the forms in item 5). Not-bills: IA 394, NV 579, WY 126.
  No two rows of one session give the same key.
- **Nevada session 84 `BDR` rows already stored as bills must be deleted before Nevada loads
  again.** If a load or live poll stored the 127 `BDR 72`-style rows (type `BDR`), the new
  reader no longer writes them, and they stay until removed. It is a production delete, so it
  needs the owner's approval, and it runs from the Mac session after the deploy, before the
  reload.
- Colorado, Utah, Vermont, Nevada, Wyoming, and Georgia need a reload to pick up the rows; the
  production reload runs after the deploy, from the Mac session.
- Also seen in the dump and not changed here: Massachusetts `HD` and `SD` dockets (12,034),
  Montana `LC` drafts (4,978), and Iowa `HSB` and `SSB` study bills (2,009) carry the
  classification `proposed bill`, and the generic rule stores them as bills. Whether each is a
  bill is its own question for a later task.
