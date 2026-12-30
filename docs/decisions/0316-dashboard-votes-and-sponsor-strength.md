# 0316 Dashboard: recorded votes and sponsor strength panels

## Context

The owner's dashboard proposal (approved 2026-11-28, build step 2) adds two panels to the workspace dashboard after K-238 and K-239: the roll calls on tracked bills in the last week, and how strong the sponsors of the bills a holder supports are. The spec does not say how "went our way", "close", a party split, or a majority-party sponsor is read from `core`. Workspaces can be national, so neither panel may assume Washington.

## Decision

Both panels are rows of `app.ws_panels` (`votes` and `sponsors`), written by the insights job every 10 minutes per holder (client, or null for the workspace's own bills), like the other panels (rule 25). The Drizzle migration `0021` widens `ws_panels_panel_check`.

**Votes** (`services/ingest/src/kestrel_ingest/insights/votes.py`):

- Only roll calls (`record_kind = 'roll_call'`, not removed) on tracked bills, voted in the last 7 days by the legislature's own date (rule 7), the same window the attention panel's vote count uses. A committee report's signatures are not Ayes or Nays (rule 9), so committee reports and voice votes are not listed.
- The tally is the stored casts: Ayes are `aye`, Nays are `nay`. Paired, excused, and absent casts count for neither side. The margin is the difference; a vote decided by 3 or fewer is close.
- Went our way: a support grade wants the bill moved forward, an oppose grade wants it stopped. Forward is a pass when an Aye moves the bill forward (`direction = 1`), or a fail when an Aye stops it (`direction = -1`). With no direction from the source, a passage, committee, concurrence, or override motion counts as Aye-forward. Any other motion with no direction (an amendment, a procedural motion) is unknown and is neither for nor against. A monitor or neutral grade has no side.
- A split is a member whose Aye or Nay differs from their party's majority on that vote (a party tied on the vote has no majority). The party is `party_at_vote` as the source printed it, else the member's role in that chamber on the vote date. The row keeps the count and up to 8 names. Legislators are public officials; no testimony record is read (rule 11).

**Sponsors** (`services/ingest/src/kestrel_ingest/insights/sponsors.py`):

- Open bills (introduced through in the second chamber) the holder supports (the three support grades).
- Each chamber's majority party is `control.<chamber>.majority` in the public dashboard's `makeup` panel (`ml.dashboard_panels.facts`). It is not recounted per workspace. A chamber with no party above half, or a legislature the public job has not counted, has no majority, and its sponsors' standing is "not known".
- A sponsor's party is their role on the legislature's current date. A bill is "only minority-party sponsors" when every linked primary sponsor or cosponsor with a known standing sits in the minority.
- The prime sponsor's record is their bills as primary sponsor in the bill's session, and how many passed their origin chamber (the same stages the public `sponsor_success` panel counts). The public panel keeps only each chamber's top members, so the job counts the tracked bills' prime sponsors itself, with one grouped query.

**Web**: the whole-workspace view keeps one row per vote and position (or bill and position), so a vote one client supports and another opposes shows on both sides. The summary counts link to `/w/[ws]/insights/bills?panel=votes|sponsors&group=...`; each vote links to its roll call page, each member to their public page. Whether a vote went your way is said in words, never in party colors or navy and amber (AGENTS.md section 8). Both panels are tables, so the 20-bill chart rule does not apply. Labels are placeholders until Neon's words arrive.

## Consequence

A legislature with no `makeup` panel (not yet counted publicly) shows sponsors with no majority standing and never flags a bill as minority-only. A vote whose source gives no direction on an amendment is never called a win or a loss. A workspace sees at most a week of roll calls, so the panel stays small.
