# Client bills and position owners

**Context.** A client folder was only its lists. In the December 6, 2026 UI/UX audit (W1), Test client A showed "0 bills" although the workspace held a support position for it on HB 391 and an amendment draft for it on HB 4703. The sidebar count agreed with the wrong zero. The same audit (W2) found the Dashboard listing HB 391 under bills "you support" in All clients mode; the support belonged to Test client A, but the panel named no owner, so it read as the workspace's own position.

**Decision.** A client's bill is any bill on one of its lists, any bill it holds a position on, or any bill an amendment draft belongs to. The client page and the client's sidebar count use that distinct union, and the page shows "Bill positions" and "Amendment drafts" when either has rows. Every dashboard position outside the bill page names its holder when the holder is a client ("Support, for Test client A"). The bill page keeps its existing per-holder position blocks.

**Consequence.** Work done for a client is visible on the client's page and in its count even when no list carries it. A dashboard row can no longer present a client's position as the workspace's own. The insights job's rows already carry a client id, so the reader attaches the name without another query per panel; a workspace with many clients still runs one query for their names.

## Workspace pages (K-600, same audit)

- **One update time per page (W12).** The Dashboard prints "Updated <time>" once in the page head, in one time zone, and each panel keeps only its source line. The page head is the panel's as-of time for every panel on that page.
- **Destructive buttons keep the danger style.** The audit asked for a quiet text Delete on Reports (W18) and a quiet Remove on members (W22). The shared `ConfirmButton` danger style (K-452) is a recorded rule, so both keep it; they are set apart from Run now and still ask before acting.
- **Clients and billing have their own settings tabs (W22).** `/w/<ws>/clients` now redirects to `/w/<ws>/settings/clients`, behind the same plan gate.
- **Followed legislators feed (W20).** Rows group by day with the shared `feedDays`, then merge the same bill and action kind within each day.
