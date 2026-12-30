# 0315 Workspace dashboard: needs attention, cutoff risk, this week by day, and the district map

- Date: 2026-11-28
- Tasks: K-238, K-239

## Context

The owner approved the dashboard proposal (step 1), asked for a MapLibre GL map of districts on it, and asked that national customers be considered (2026-11-28). Spec section 7 names the workspace panels but not these. Section 18 has cutoff warnings, but it does not say which bills a cutoff still binds. `core.session_cutoffs` stores the dates without bill lists. `core.bills` has no "current committee" column. Several rules apply:

- Rule 25 (precomputed tables).
- Rule 15 and decision 0021 (`app.can_read`).
- Rule 11 (individuals are counts).
- Section 8 (colors, the 20-bill rule, every number links to its bills).
- Decision 0145 (the state map).

## Decision

### Cutoffs (`services/ingest/src/kestrel_ingest/insights/cutoffs.py`)

- **Binding.** An `*_origin` cutoff binds a bill that started in the cutoff's chamber. An `*_opposite` cutoff binds a bill that started in the other chamber. Either kind binds every bill when the cutoff names no chamber. A closed bill (enacted, vetoed, or dead) is bound by nothing.
- **Clearing.** Each kind clears when the bill reaches a stage:

  | Cutoff kind | Clears at |
  | --- | --- |
  | `policy_committee_origin` | `passed_committee` |
  | `fiscal_committee_origin` | `passed_origin` |
  | `floor_origin` | `passed_origin` |
  | `policy_committee_opposite`, `fiscal_committee_opposite`, `floor_opposite`, `concurrence`, `sine_die` | `passed_both` |

  - A policy cutoff also clears once a committee in that chamber passed the bill. That is an action classified `committee-passage` or `committee-passage-favorable`. An unfavorable report does not count.
  - A bill referred to a fiscal committee in that chamber is not bound by the policy cutoff. Washington's policy cutoff exempts the fiscal committees (House fiscal committees, Senate Ways & Means and Transportation, all `kind = 'fiscal'`), whose own cutoff comes later.
  - A fiscal cutoff also clears once a fiscal committee there passed the bill. A bill that passed committee there and was never referred to a fiscal committee there is not bound at all.
  - An `other` cutoff binds nothing. It is listed as a date only.
- **Panels.**
  - `cutoffs` lists every cutoff in the next 14 days, by the legislature's own date (rule 7). Each one lists its bound bills, split three ways: support grades ("would die"), oppose grades ("still alive"), and the rest. Days left are shown in `--warn` at 3 or fewer.
  - The `cutoffs` panel also lists each open tracked bill bound by a cutoff that has passed, under its latest such cutoff, as "likely dead". The exemption note is shown muted, because budget and other exempt bills survive cutoffs.
  - A bill listed as likely dead is not listed again under a later upcoming cutoff, and it is not counted in `cutoff_risk`.
  - The cutoff rows leave `this_week`.

### Needs attention

- The `attention` panel is one row per count, each with its bill ids:
  - `cutoff_risk`: support-graded bills bound by a cutoff in the next 14 days.
  - `hearings`: tracked bills on a hearing in the next 7 days.
  - `votes`: tracked bills with a roll call in the last 7 days.
  - `review`: positions due for review, when a newer live version exists than the one the position was taken on, as `lib/data/positions.ts` reads it.
  - `no_position`: tracked bills whose holder has no position.
- `attention` replaces the scoreboard section. The `scoreboard` rows are still written until a later task drops them.
- `movers` is hidden while it has no rows.

### This week

- Hearing rows carry:
  - the legislature
  - the day in the legislature's time zone, so a hearing at 11:30 PM Pacific is on its Pacific day
  - the room and the agenda link
- Where `core.testimony` covers the item, the row carries the organizations by position and the individual counts from `core.testimony_counts`. It never carries a name (rule 11).
- Sign-in close times are not stored, so none are shown.

### District map (K-239)

- **Table.** The figures go to a new table, `app.ws_district_figures`, not into the panel's jsonb. A national workspace can touch every House district and thousands of state districts, and one jsonb value per client would be megabytes.
  - Each row is one client (null for the workspace's own holder), map layer (`congress`, `upper`, or `lower`, the tile layers), district, and current member, written only where a figure is nonzero. It has six `uuid[]` columns of bill ids: `sponsored`, `prime`, `gatekeeper`, `chair`, `with_us`, `against_us`.
  - It uses the same row-level security as `ws_panels` (`app.can_read`). The insights job (`kestrel_ingest`) writes it, and the web role reads it only.
  - The rows are bounded by tracked bills times their sponsors, committee seats, and roll-call members.
  - The web reads one layer and one legislature at a time.
- **Index panel.** A small `districts` panel row per client is the index. For each layer it holds the tracked bills it covers, the legislatures with figures, the member count, the box to fit the map to, and the count of casts with no linked person.
- **Measures.**
  - `sponsored`: tracked bills the member sponsors or cosponsors. `prime` marks the primary sponsor.
  - `gatekeeper`: tracked open bills now held by a committee the member sits on now. `chair` marks a chair or vice chair. The holding committee is the latest `referral-committee` action's committee, unless that committee has passed the bill since.
    - "Sits on now" means a seat in the committee's newest session with members, as the person and committee pages read it, with no end date or one still ahead. Committee ids last across bienniums, and the Washington roster writes a row per session with no end date.
    - Current seats, roles, and districts are read on the legislature's own date (rule 7).
  - Each layer covers only its own legislature's bills. A figure is written only when the bill's legislature matches the map: Congress's bills on the `congress` layer, the state's own on its chamber maps. A former state legislator now in the U.S. House is not plotted there for state bills.
  - `with_us` and `against_us` use each member's latest Aye or Nay (paired votes included) on a roll call on a passage, committee, concurrence, or override motion where an Aye moves the bill forward.
    - An Aye on a support grade, or a Nay on an oppose grade, counts as with. The reverse counts as against.
    - Neutral, concerns, and monitor are left out.
    - Casts with no linked person are left out. Each index row keeps them by bill, for the graded bills that map covers (`unlinked_by_bill`), so the web cuts them to a guest's bills and a legislature like every other figure.
  - U.S. senators have no district, so they are not on the map.
- **Shading and size.**
  - A district's figure is the distinct bills across its members. It is shaded on `--s1` to `--s4` as in decision 0145. Party colors and navy or amber are never used.
  - The 20-bill rule applies per layer to the tracked bills that layer covers. Congress's bills are on the congress layer, and states' bills are on the state layers.

### National workspaces

- A legislature filter (`?j=<abbr>`) narrows every panel to one legislature's tracked bills. It is offered when the workspace tracks more than one. A row with no bills to cut, such as a date-only cutoff, shows only under its own legislature.
- The state map (decision 0145) shows only when more than one legislature is tracked.
- The district map shows one legislature at a time. It opens on the one with the most figures, with a switch to the others.
- The fiscal panel is Washington's, so it shows with no filter or with Washington's.
- This week shows 60 rows and links to the rest.

### Landing

- For Team and Firm workspaces, the folder tree lists "Dashboard" first, and the workspace menu and sign-in redirects open `/w/<ws>/insights`.
- `/w/<ws>` stays the "All tracked bills" list, so its links keep working.
- Free workspaces are unchanged.

## Consequence

- A lobbyist opens the workspace and sees, in one place:
  - what needs them
  - which bills a cutoff is about to kill or spare
  - the week's hearings with who signed in
  - where their bills' sponsors, gatekeepers, and votes sit
- Everything is read from precomputed rows under row-level security.
- The cutoff rules are an approximation where a legislature's own rules are finer. Exempt bills are an example, and that is why the exemption note is shown. A legislature-specific rule would replace a row of the table above, not the model.
