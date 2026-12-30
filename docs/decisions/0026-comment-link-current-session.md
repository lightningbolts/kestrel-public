# 0026: The comment form link only for bills of the current session

## Context

The Legislature's comment form (`https://app.leg.wa.gov/pbc/bill/{bill}`) takes a bill number with
no session. Washington numbers bills per biennium (rule 6), so HB 1234 of 2023-2024 and HB 1234 of
2025-2026 are different bills. On an old bill's page, the link sent readers to comment on whatever
bill holds that number now. The spec says to show the official comment link but does not say
which sessions it covers.

## Decision

The public bill page shows "Send to my legislators" only when the bill's session is the
jurisdiction's current top-level session (`currentSession`). A bill from an earlier session says
the Legislature takes comments only on bills of the current session. `currentSession` treats an
undated session whose identifier starts with a year (such as '2025-2026') as starting on 1 January
of that year, and breaks ties on `identifier desc`. The fast adapter loads bienniums with no start
date while the Open States backfill loads them dated, so ordering by start date alone could pick an
older dated biennium over the newer undated one.

## Consequence

Readers can no longer be sent to comment on the wrong bill. When a new biennium is loaded, every
bill of the previous one loses its comment button at once, which matches the Legislature's form.
