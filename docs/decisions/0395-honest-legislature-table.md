# 0395 The Every legislature table says what each empty or odd figure means

## Context

A review of https://kestrel.joinclick.co/dashboards on 2026-11-30 (K-322) found the national table
printing a bare "None" where the dashboard job had stored a reason (decision 0270), a bipartisan
share of "100% of 1", "Not loaded yet" for Congress's residents per seat, a caption that called
every figure the listed session's while two count every session, "Actions a week" mixing 553.8
with 12, a per-seat legend mixing "9.60" with "20.8", lowercase "independents", "1 unshaded
states", a governor note on the Congress and D.C. dashboards, an executive order link on every
dashboard though only Congress and Washington load orders, "52 state legislatures" on the home
page, and "To the governor" for Congress bills where a page read `STAGE_LABELS` directly.

## Decision

1. **Empty cells say why (copy C-8).** The bipartisan share reads "Nonpartisan legislature" when
   no member of any chamber has a party, "Sponsors not yet matched" for `sponsors_unlinked`, and
   "Prime sponsors only" for `prime_only`. The dashboard job stores no nonpartisan reason for a
   state (metrics.summary_reasons), so the table reads it from the seats it already has, with the
   job's own test (`LABELLED_PARTY` in maps.py): every seat's party is empty or "Nonpartisan".
   It needs no query (rule 25).
2. **A zero is a count.** `no_cosponsored_bills` (bipartisan share) and `no_passed_bills` (median
   days) read "0 bills" (C-8 d). A zero has no bills to link to, so the words carry `data-label`,
   as a session name does, and the every-number-is-a-link check skips them.
3. **Other gaps read "Not loaded yet" (C-8 f).** Any measure the job writes no reason for
   (introduced, enacted, rates, acted on, pace, topic) keeps C-8 f.
4. **Fewer than 20 bills: a count, no percentage.** With fewer than 20 bills with two or more
   sponsors, the bipartisan share cell shows "{n} bills", linked to those bills (AGENTS.md section
   8). The enactment rate keeps its percentage: the K-51 table test requires every stored summary
   figure to appear as a link, and the Bills and Enacted counts sit beside it. A change there is
   a separate task.
5. **Congress's residents per seat** read "State districts only" (C-8 e).
6. **The caption is true (C-9).** "Acted on, last 7 days" and "Actions a week" stay
   legislature-wide (the live signal); the caption names them.
7. **Actions a week** print whole at 10 and above and with one decimal below. A map legend writes
   every edge to one precision: per seat, the most places any edge needs; pace, one decimal when
   any edge under 10 has a fraction, else whole numbers.
8. **Words.** "Independent"/"Independents" are capitalized; a count's words follow the value as
   shown ("1 action", "1 unshaded state"); `COPY.idle` takes the whole plural phrase.
9. **Makeup note by scope (C-7).** Congress names the President; D.C., which has one chamber,
   names the Mayor and "unified control". The panels take the dashboard's scope.
10. **Executive orders.** A dashboard links its orders only when one is on file (`hasOrders`, one
    indexed lookup, cached with the page's other reads); else it reads C-12.
11. **Home count (C-6).** All 50 states, D.C., Puerto Rico, and Congress read "53 legislatures (50
    states, D.C., Puerto Rico, and Congress)"; any other set keeps the shorter line.
12. **Stage words.** Every page calls `stageLabel(stage, abbr)`; a grep test fails on any other
    `STAGE_LABELS[` read. The figure page draws each bill's stage as a `StageBar`, with the dead
    bill's last live stage read as `lib/data/bills.ts` reads it. Workspace insights rows without a
    legislature use the filter in force, or the workspace's only legislature.

## Consequence

No cell on the national table prints "None". When the dashboard job learns more reasons (a
nonpartisan reason, or reasons for other measures), add them to `readStateReasons` and the cell's
switch in `NationalMap.tsx`; until then the cell reads "Not loaded yet".
