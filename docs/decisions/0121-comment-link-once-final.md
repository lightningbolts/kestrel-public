# 0121. The comment link is hidden once a bill is final

## Context

The 2026-11-25 user test (F-13) found "Have your say / Open official comment form" on an enacted bill. The design spec (sections 9 and 11) says to show the Legislature's comment form, but not when to stop. AGENTS.md section 2 says to ask when the spec is silent. The owner decided: "Hide once final."

## Decision

The bill page shows the "Have your say" panel and its comment form link at every stage except when:

- the bill is enacted, vetoed, or dead (`lib/stages.ts` `FINAL_STAGES`), or
- its session has ended: the session's `end_date` is before today in the jurisdiction's own time zone.

In those cases the panel is left out. A bill from an earlier session that is not final keeps the existing note that the Legislature takes comments only on bills of the current session.

## Consequence

`commentFormUrl` takes the bill's stage, and the bill page's key carries `sessionEnded`. A session with no `end_date` (Washington's undated two-year session) counts as not ended. Its bills lose the link only when they become final or a new session becomes current.
