# 0544 Fiscal Impact Statements for the Virginia bills Open States holds

- Date: 2026-12-04
- Task: K-494 (follow-up to decision 0541)

## Context

Decision 0541 left Virginia and the special sessions out of the page fill. In production (read-only, 2026-12-04) the 2026-2027 term holds 3,198 bills; va-lis holds 489 of them, every one keyed `20271/...`: since July the runner reads the 2027 session, so it holds only the bills carried over into 2027. The 2026 bills Open States holds and va-lis does not are HB 1,275, SB 663, HJ 305 and SJ 295 (2,538), plus 312 bills in Open States' `2026S1` (HB 30, HJ 4001, SB 4001 to 4003, SJ 4001, and 306 simple resolutions).

Three things were found by recording LIS answers (the fixtures, rule 14):

1. **A bill's statements come only under its own session code.** HB 247's history read under 20271 lists its 40 events and none of its 3 Fiscal Impact Statements; read under 20261 it names all 3. HB 201 is the same. So each 2026 bill's history must be fetched again, under 20261.
2. **The LegislationIDs are already in the raw store.** The runner's 2027 backfill walk asked for every id from 98,400 to 102,565 under 20271 and stored each answer (4,127 answered 200, 75 MB). An answer under a code lists the bill's events of that session and every earlier one, each row with its `SessionCode`, `LegislationNumber` and `LegislationID` (HB 201, a 2026 bill, answers under 20271 with its 36 rows of 20261). A later bill asked under an earlier code answers 400 (SB 842 of 2027 under 20262). So the map from (session code, number) to id needs no request.
3. **Open States' `2026S1` is LIS code 20262**, special session I. LIS numbers it HR 2001 and up, SR 2001 and up, and SB 4001 to 4003 and SJ 4001 (ids 102,484 to 102,487), the numbers Open States has.

## Decision

1. **`OpenStatesBills.sessions`.** A reader may name several sessions at once (in place of `session`); `key` is called with each bill's own session. A reader that declares neither behaves as before.
2. **Virginia's sessions**: the latest two-year term with bills (`2026-2027`) and the special sessions of its years that have bills (`2026S1`). The term has no start date, so `current_session` (which orders by start date) would pick the `2027` year row, which holds one simple resolution.
3. **Session codes** (`va_lis.fiscal.lis_code`): a term `YYYY-YYYY+1` maps to `YYYY1`, a regular session `YYYY` to `YYYY1`, and a special session `YYYYSn` to `YYYY` and `n+1`. The key is `<code>/<type><number>` (`20261/HB201`, `20262/SB4001`), the form the adapter and its reader use. In the term, a bill only Open States holds is a first-year bill: the second year's new bills are numbered past the first year's last (decision 0389) and the adapter reads them itself as they are filed (the hub). Every Open States-only bill of the term in production was introduced between 2025-11-17 and 2026-03-14.
4. **Types**: HB, SB, HJ, SJ. In a sample of 11 HB and SB histories of 2026, every one named statements (2 to 44 references). Joint resolutions are mostly commending resolutions (3 of 3 sampled named none), but a constitutional amendment can carry a statement, and all 600 cost about 10 minutes. Simple resolutions (HR, SR) get none and cost nothing.
5. **The page list** (`va_lis.fiscal.pages(conn, store)`): each covered bill whose id the stored answers give, with the history URL under its own code. `page_fill` passes the raw store to a module that sets `PAGES_FROM_STORE`. A bill no stored answer names gets no page and costs no request. The adapter's own bills are listed too; their pages are the runner's, already stored, so they cost nothing.
6. **`page_error`**: a 200 answer that is not JSON or has no history rows. A missing id is not a 200 (LIS answers 400 `ResourceNotFound`).
7. **The reader is unchanged**: it reads every stored history and keys each by the session code in its URL and the bill's first event of that session, so the pages the fill stores under 20261 and 20262 are read as `20261/HB201` and `20262/SB4001`, and the walk's answers for 2026 bills, read under 20271, name no bill of 2027 and are skipped.
8. **`page_fill`** counts a reader's error once when the reader names the page by its URL rather than the bill's key (Virginia's reader does).

## Gaps left, and why

- **HB 30 in `2026S1`.** Open States puts the 2026 budget bill (introduced 2025-12-17) in the special session; LIS lists it under 20261. Its key `20262/HB30` has no id in the stored answers, so it gets no page. The Department of Planning and Budget writes no Fiscal Impact Statement on the budget bill.
- **The 2024-2025 term and 2024S1** (5,816 and 290 bills, all Open States'). Their ids are below the walk's start; the bills are dead or law. A later task can walk their ids if those notes are wanted.
- **A second-year bill that only Open States holds** would be keyed under the first year's code and find no id, so it gets no page until the adapter reads it (its live read writes the statements).

## Consequence

- Production: about 2,543 history requests at one a second to `lis.virginia.gov` (no robots.txt disallows the API), about 45 minutes, plus reading the 4,127 stored answers and each listed page from R2 once a run (about 10 minutes; a dry run reads about 4,600 objects and makes no request). A second run fetches nothing.
- The statements are link-only (decision 0301), on the bill Open States wrote, and as backfill (rule 5): no events, no deliveries.
