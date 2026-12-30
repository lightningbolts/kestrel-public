# 0320: The firm roll-up and "Mark filed" for the lobbying log

Task: K-243. Spec section 18 B2; design spec section 11; AGENTS.md rules 7, 15, 16, 19, and section 8; decisions 0247, 0317.

## Context

The owner's lobbying-log proposal asks for one page where a firm's owners and admins see every lobbyist's month: the entries, the suggested lines not yet reviewed, the totals by L-2 section, the due date, and a way to record that the report was filed. Kestrel never files with the Public Disclosure Commission (decision 0247). The spec does not say where a "filed" record lives, who may set it, or what "not reviewed" counts.

## Decision

1. **A filing record, not a filing.** `app.lobby_filings` holds one row per workspace, lobbyist, and month (`period` is the month's first day), with the day the member says it was filed (`filed_on`), who marked it, and when. Marking again replaces the day; Unmark deletes the row. Both are written to `app.audit_log` (`lobby_filing.marked`, `lobby_filing.unmarked`) with the period and the day before and after.
2. **Who may mark.** Owners and admins mark anyone's month; an editor marks only their own. Row-level security says the same (`app.can_manage`, or `app.can_edit` and `lobbyist_id = app.current_user_id()`), and every member but a client guest may read the rows. The app also requires the Firm plan, like the rest of the lobbying helper.
3. **The day.** The filed day is a Washington date (rule 7). It cannot fall before the month began or after today. The form appears once the month has ended.
4. **Status.** A month is filed when it has a row; overdue when it has none and today is past the 15th of the next month; not filed when the month has ended but the 15th has not passed; and in progress while the month runs.
5. **The roll-up page** is `/w/[ws]/lobbying/firm?period=YYYY-MM`, for owners and admins on the Firm plan. One row per member who is not a client guest: entries in the month, suggested lines not yet reviewed, the amount in each L-2 section that has entries, and the filing status with Mark filed or Unmark. Each count links to that lobbyist's log for the month. The page runs four batched queries, whatever the firm's size.
6. **"Not reviewed" counts positions and notes only.** It counts the lobbyist's own positions set and notes written on tracked bills in the month, on days with no log entry on that bill (the same rule as the log's suggestions, decision 0317). Hearings are left out: a hearing belongs to the firm's bills, not to one person's work, so it would add the same lines to every row.
7. **The lobbyist's own log** shows the month's status under "Report for", with Mark filed or Unmark for those allowed, and a "Firm roll-up" link for owners and admins.

## Consequence

A firm can see at a glance who has not filed. The record is only as true as the member's mark: Kestrel does not check the PDC's site, and PDC reconciliation is a separate, later task. The labels are placeholders until Neon's words arrive.
