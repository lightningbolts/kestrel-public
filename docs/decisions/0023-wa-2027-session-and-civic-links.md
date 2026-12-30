# 0023 Washington 2027 session dates and civic links

- Date: 2026-11-20
- Tasks: K-05b (dated session), K-10 (civic links)

## Context

- Decision 0020 says the Washington live runner polls every 2 minutes only when a dated Washington `core.sessions` row covers today. The fast adapter writes an undated biennium row, which never counts. For the 2027 session, a dated row has to come "from the Open States backfill or a migration". The Open States dump of November 2026 has no 2027 session yet.
- Decision 0009 leaves `core.civic_links` empty for the owner to "enter by hand". AGENTS.md says nobody edits a database by hand, and only the normalizer writes `core`.

## Decision

1. **The dated session is reference data in code.** `kestrel_ingest/pipeline/reference.py` holds `WA_REGULAR_SESSIONS`, keyed by biennium. `ensure_wa`, which every Washington run already calls as the normalizer role, writes the dated child row with `on conflict do nothing`. This is the same pattern Congress uses (`backfill/seed.py`, `congress_dates`). It was chosen over a migration because a data row in a migration would land in every test database and in `schema.sql` comparisons.
2. **The row has the same shape as an Open States child session:**
   - identifier `2027` and name `2027 Regular Session`
   - kind `regular`, `bill_numbering = false`
   - `parent_id` points to the `2027-2028` biennium, so session lists (`parent_id is null`) do not show it
   - `start_date` 2027-01-11 and `end_date` 2027-04-25
3. **Dates** come from the Legislature's session page (https://leg.wa.gov/bills-meetings-and-session/session/), checked 2026-11-20: convenes January 11, sine die April 25 (day 105). The cutoff calendar is still a draft, so no `core.session_cutoffs` rows are added yet.
4. **Civic links are in code too** (`WA_CIVIC_LINKS`), written by the same `ensure_wa` call. A change to a link in code updates the row on the next run. Each link was opened on 2026-11-20:

   | Kind | URL |
   | --- | --- |
   | `comment_form` | `https://app.leg.wa.gov/pbc/bill/{bill}` |
   | `testimony_signup` | `https://app.leg.wa.gov/csi` |
   | `voter_registration` | `https://olvr.votewa.gov/OLVR2024/Landing.aspx` |
   | `ballot_lookup` | `https://voter.votewa.gov/portal2023/login.aspx` |
   | `election_office` | `https://www.sos.wa.gov/elections/voters/voter-registration/county-elections-offices` |

   The civic page fills patterns with no values, so only the comment form carries a placeholder.

## Consequence

- The first Washington run against production writes the 2027 row and the links. No hand edit is needed.
- **Add each later session the same way** (the 2028 short session, and special sessions) once the Legislature publishes its dates.
- **The comment form serves only the current biennium.** `/pbc/bill/1000` opened HB 1000 of 2025-26 on 2026-11-20. Once the 2027-28 biennium starts, a 2025-26 bill page would link to the new bill with the same number. Until the bill page shows the link only for the current biennium, old bills can show a wrong comment link. This needs a small web change.
- The VoteWA URLs carry version paths (`OLVR2024`, `portal2023`) and may move. `checked_on` records when each was last opened.
