# 0731 The assistant's proposal tools and action cards

Date: 2026-12-11

Task: K-739. Builds on decisions 0157, 0718, 0722, 0727, and 0728. K-740 adds `propose_draft` and
`propose_report` on this shape.

## Context

K-735's turn loop can read, query, and run code, but it cannot change anything. Plan 3.3 asks the
assistant to help a reader act inside a workspace: add bills to a list, set a position, turn on an
alert, or write a note. The model must not write on its own: a bill's text is untrusted input, and
a prompt injection must at most produce a card the reader declines. Confirm has to go through the
same server action the app's own button calls, so the action keeps its plan and role check, row-level
security (rule 15), audit row (rule 19), and rate limit (rule 17).

The protocol in decision 0718 allows a field or event to be added, never renamed or removed. The
MCP server and the on-device loop (K-736) must keep their exact tool lists. The drawer and saved
chats (K-737, K-743) already have copy, motion, and a steps-only save.

## Decision

### 1. Four proposal tools, offered only to paid accounts

`lib/assistant/proposals.ts` defines `propose_add_to_list`, `propose_position`, `propose_alert`,
and `propose_note`. The route adds them to the provider's tool list only when
`proposalsAllowed(tier, guest)` is true: an Advocate, Team, or Firm account (the MCP `userTier`,
decision 0718 section 5) that is not a client guest. A free account and a guest are never offered
them; a forged call is refused without a card. The on-device loop passes no proposals flag, and MCP
has its own list, so neither changes.

A proposal tool **writes nothing**. In one read-only transaction it binds the named workspace,
refuses a guest or a workspace plan outside Advocate/Team/Firm, applies the same role rule the
action applies (`canEdit` for a list, position, or note; membership for the reader's own alert),
and checks every id: the bills exist, a list or client belongs to that workspace, a position's bill
is tracked, an alert's bill is tracked, a note's version belongs to the bill and carries a page and
line or a quote. It returns a short unmodified summary to the model ("Card shown to the reader:
add 3 bills to Casework") and nothing is executed.

### 2. One card, one workspace, one Confirm

The turn joins every proposal call in a turn into one card per workspace, in call order, and streams
one `proposal` event before `done` (or before a `run_code` pause):

```
{ id, workspace: { id, name }, items: [{ kind, label, args }] }
```

`args` are what the matching server action takes, validated again when the card is built and once
more by the action at Confirm:

| kind | matching action | args |
| --- | --- | --- |
| `add_to_list` | `trackBillAction` | `slug`, `listId`, `billId`, `back` |
| `position` | `savePositionAction` | `slug`, `billId`, `clientId`, `fields` |
| `alert` | `saveBillAlertAction` | `slug`, `kind`, `id`, `form` |
| `note` | `addAnnotationAction` | `slug`, `billId`, `versionId`, `body`, `page`, `line`, `quote` |

A card for another workspace is impossible from the model path and refused by the action on a
tampered card, because `inWorkspace` binds the card's slug and every data lookup filters by that
workspace (rule 16).

### 3. The drawer confirms through the existing action

`components/assistant/ActionCard.tsx` draws the workspace heading, one checked row per item,
Confirm, and Not now. Confirm runs the checked rows in order through
`lib/assistant/client/proposalActions.ts`, which imports the same server-action modules the app's
buttons import; each row shows its own success or error line, unchecked rows show as skipped, and
the card cannot be confirmed twice. A completed `add_to_list` offers Undo, which calls the existing
`untrackBillAction`. Not now runs nothing. The card uses the site's own motion (`--ease`, a 160 ms
rise on `transform` and `opacity`), the `.btn` controls, 8 px+ corners, and an explicit
`prefers-reduced-motion: reduce` rule (decision 0727). All prose is `PROPOSAL_COPY` under
`// COPY: Neon`.

### 4. Saved chats keep one line

The `proposal` event adds one step line, "Proposed 3 actions", to the turn's `steps`. K-743 saves
`steps` and never the arguments, so a reopened chat shows a plain text line and no confirmable card.

### 5. No schema change

Nothing here stores a card, an argument, or a result. The four actions keep writing their own rows
and audit entries as before, and the `proposal` event lives only in the turn's SSE stream.

## Consequence

- The model can propose four workspace changes but cannot make one. A prompt injection in a tool
  result can at most produce a card the reader declines, and every confirmed change keeps the
  button's own checks and audit trail.
- A free account or a client guest sees no proposal tools, not a refusal after the model calls one.
  The on-device loop and MCP stay byte-identical.
- A batch is one card with one Confirm; unchecked rows are skipped and each result is its own line.
- A turn that uses no proposal tool streams the same events as before. The card, its actions, and
  its styles live in the lazy drawer chunk, so first-load JavaScript does not grow.
- K-740 adds `propose_draft` and `propose_report` as two more kinds with their own action modules.
