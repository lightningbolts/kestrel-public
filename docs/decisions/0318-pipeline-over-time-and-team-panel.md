# 0318: Pipeline over time and the team panel on the workspace dashboard

Task: K-242. Spec section 7 ("Workspace dashboard"); design spec section 8; AGENTS.md rules 7, 15, 16, 25, and section 8.

## Context

The owner's dashboard proposal (items 7 and 11) adds two panels. The first is the pipeline over time: a trend of stage counts for the session, which needs history the job does not keep. The second is the team's last 7 days: per member, positions set, notes written, and contacts logged, plus the bills no one owns. The spec does not say how to store history, which day a snapshot is filed under in a national workspace, or how to keep the team panel from client guests.

## Decision

1. **History table.** `app.ws_pipeline_daily` holds one row per workspace, client (null for bills with no client), day, stage, and position, with the bill ids and their count. It has the same row-level security as `app.ws_panels` (`app.can_read(workspace_id, client_id)`). The web role may read it but not write it; only the insights job writes it.
2. **One snapshot a day, filed under Washington's date.** The job writes a day's rows on its first run after midnight Pacific, and never rewrites them that day. One zone keeps a national workspace's days aligned (decision 0114: Washington's zone when legislatures differ). Rows older than 730 days, two bienniums, are dropped.
3. **The trend.** The page reads the last 120 days as one grouped query: distinct bills a day by stage group, so a bill two clients hold counts once. The four groups are introduced or in committee; past committee but not both chambers; passed both chambers or with the executive; and enacted. Vetoed and dead bills leave the trend. The groups use the sequential scale (`--s1` to `--s4`), never party or position colors. A side filter shows all positions, support only, or oppose only. Past 31 days the chart shows one day a week, ending on the latest day.
4. **The 20-bill rule.** With fewer than 20 distinct bills behind the whole trend, the panel shows the daily table open and no chart. Otherwise it shows the chart and the latest day's counts as a linked legend, with the table folded under it. Every count links to that day's bills, read from the snapshot rows under the same filters.
5. **The stage-by-position table stays** as the drill-down under the trend, and the scoreboard stays off the page (K-238 had already removed it). The job still writes the scoreboard rows, so links already sent keep working.
6. **The team panel is members only.** The job writes it only on the workspace's own row (client null). A client guest cannot read that row under `app.can_read`, and a one-client view does not ask for it, so neither sees it. Rows list current members other than guests. Positions are counted from `app.positions` (`set_by`, `set_at`), notes only when visibility is the whole workspace (a private note stays private), and contacts from `app.lobby_activity.created_at`. A contact on no tracked bill counts as "with no tracked bill" and has no bills to link to. "No one assigned" lists tracked bills where no list item has an assignee.
7. **Narrow grants.** The job role gets column grants on `app.notes` (workspace, bill, author, visibility, created time) and `app.lobby_activity` (workspace, lobbyist, bill, created time). It never reads note text or log details.

## Consequence

The trend starts empty and fills one day at a time from the first run after deploy; the panel says so until then. A bill removed from every list drops out of the bills behind a past day's number, because the bills page lists only tracked bills, but it stays in that day's count. The labels are placeholders until Neon's words arrive.
