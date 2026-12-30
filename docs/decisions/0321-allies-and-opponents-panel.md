# 0321: Allies and opponents on the workspace dashboard

Task: K-244. Spec section 7 ("Workspace dashboard") and section 18 B3; design spec section 8 and the coalition map row; AGENTS.md rules 11, 15, 16, 25, and section 8; decisions 0143, 0147, 0318.

## Context

The owner's dashboard proposal adds a panel of the organizations that signed in on the workspace's tracked bills, split into those on the same side as the workspace's position and those on the other side. It is the summary of B3's coalition map (`/w/[ws]/coalitions`, K-64). K-64 is still its own task: it adds `ml.org_alignment`, pair agreement, and topics, and the ML service is deferred until after the pilot. The spec does not say how the summary is stored, what a side is for a graded position, or which sign-in counts when an organization signed in more than once.

## Decision

1. **Stored with the other panels.** The insights job writes an `allies` panel into `app.ws_panels`, one set of rows per holder (a client, or the bills with no client), so the page runs only key lookups (rule 25). The rows carry the row-level security every panel has, and a client guest's rows are cut to their client's bills (decision 0147). `ml.org_alignment` stays K-64's.
2. **Sides.** A support grade (strong support, support, support if amended) makes the holder's side pro; an oppose grade (oppose unless amended, oppose, strong oppose) makes it con. Neutral, concerns, and monitor take no side, and their bills are left out. A pro or con sign-in on a bill is on the same side or the other side; an "other" sign-in takes no side and is left out.
3. **One sign-in per organization and bill:** the latest hearing's. An organization merged into another counts as the one it was merged into (`core.orgs.merged_into`).
4. **Organizations only** (rule 11). Each row holds the organization's id and name, its bills on each side, and each bill's number. No person's name is read, and the people who sign in for themselves are not counted here.
5. **Merging clients.** The whole-workspace view joins each organization's rows across clients. A bill two clients hold on opposite sides counts on both sides, because it is both.
6. **The panel.** The 15 organizations with the most bills in common, then by name; the job keeps 40 per holder. Columns: organization, bills on the same side, bills on the other side, and agreement. Agreement is the share of bills on the same side, shown only with 20 or more bills behind the row; with fewer, the cell lists the bill numbers on each side (design spec, coalition map). Each count links to its bills. Same side and other side are plain text, never party or position colors.
7. **Source.** The panel's source is the adapter and finish time of the runs that read the sign-ins it uses (Washington's Committee Sign-In today).

## Consequence

Washington firms see their allies and opponents from the first run after deploy. Legislatures without sign-in data show the empty state until an adapter writes `core.testimony`. The full coalition map, with pair agreement across organizations, remains K-64. The labels are placeholders until Neon's words arrive.
