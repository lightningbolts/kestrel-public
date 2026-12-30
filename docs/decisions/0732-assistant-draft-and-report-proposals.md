# 0732 The assistant's draft and report proposals

Date: 2026-12-11

Task: K-740. Builds on decisions 0157, 0718, 0727, 0728, and 0731. Continues plan 3.3 (owner-approved 2026-12-10).

## Context

K-739 gave the assistant four proposal tools that write nothing until the reader confirms: add bills to a list, set a position, turn on an alert, and add a note. Plan 3.3's next step is the two workspace changes a lobbyist makes most often after reading a bill: start an amendment draft and produce a client report.

Both already have their own button and server action. Amendment drafting is the bill page's **New draft** form, and it is a Firm feature for editors and above. Reports are the Reports page's **Save report** form followed by **Run now**, for editors on Team and Firm, and the render runs on the worker server (AGENTS.md rule 24). A proposal must not invent a second way to write either one, and the assistant must not write on the model's behalf.

## Decision

### 1. Two more tools, offered only to Team and Firm

`lib/assistant/proposals.ts` adds `propose_draft` and `propose_report`. `draftReportAllowed(tier, guest)` is true only for a Team or Firm account that is not a client guest. `toolDefsFor` adds them to the provider's list only when that predicate is true; K-739's four tools keep their own rule (Advocate and up). The on-device loop and MCP never receive any proposal tool. A forged call from an Advocate, a free account, or a guest is refused without a card.

The workspace's own plan and the reader's role are checked again when the card is built. A draft card needs `canDraft(ws)`: `ws.canEdit` and a Firm workspace. A report card needs `ws.canEdit` and a Team or Firm workspace. These are the same rules the New draft form and the Reports page apply. A card that names another workspace fails at Confirm with that action's own error.

### 2. A draft proposal carries only the New draft form's fields

The bill page's New draft form sends a title, the version to amend, and an optional client. It has no starting-text field: the draft starts from the printed version's sections and is edited on the draft page. `propose_draft` therefore takes `bill_id`, `title`, an optional `version_id` (the newest printed version by default), and an optional `client_id`. It validates the bill, the draftable version, and the client in one read-only transaction and writes nothing. It deliberately adds no field the form does not have.

Confirm calls `createDraftAction` with exactly those form fields, through a small server-side transport `createDraftForCardAction` (`lib/actions/proposalDrafts.ts`) that turns the action's own redirect into the new draft's id. The transport adds no write of its own: every row, audit entry, live notice, and revalidation is `createDraftAction`'s. The card's row result carries `/w/[ws]/drafts/[id]`. Keeping the transport out of `drafts.ts` leaves the bill page's first-load chunk exactly as it was.

### 3. A report proposal creates and queues the existing report

`propose_report` takes the Save report form's fields: name, template, format, an optional schedule, client, share flag, lists, and positions. It checks them against `createReport`'s rules (template, format, schedule, workspace client and lists, grades) and writes nothing. Its card says, in Neon's placeholder words, that the file will arrive by email or on the Reports page.

Confirm calls `createReportAction` (with the same `{ returnId: true }` option) and then `runReportAction` with the in-place form the Reports page's **Run now** button already sends. The queue is therefore exactly `createReport` plus `queueRun`: one `app.reports` row, one `app.report_runs` row, one `ingest.jobs` `render_report` job, and the same audit rows. Rule 24 holds because the Worker only queues; the report is the existing non-AI report on the worker server.

### 4. One card, one Confirm, and the draft opens last

The K-739 `proposal` SSE event is reused unchanged; the item `kind` may now be `draft` or `report`. Saved chats keep only the step line, as before. A draft row does not leave the page while other rows are still to run: after the loop, `ActionCard` opens the draft only when the draft row is last. When any row follows, that row shows an "Open the draft" link instead. A report row keeps the card in place and shows the queue result.

### 5. No schema change

Nothing new is stored. The report and draft actions write their existing tables and audit entries. The card and its arguments live only in the turn's stream, and saved chats keep the same one-line step.

## Consequence

- The model can propose a draft or a report but cannot create one. A prompt injection in a tool result can at most produce a card the reader declines.
- A draft proposal is exactly the New draft form: it cannot carry starting text until that form itself can.
- A report proposal does not run a model while the reader is away; it queues the existing render job.
- Turns with no proposal tool, the on-device loop, and MCP keep their exact output. The card's words are in `proposal-copy.ts` under `// COPY: Neon`, and its small note uses the K-737 motion rules and `controls.css`.
