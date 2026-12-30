# 0813. Safe removal, position concurrency, and deliberate friction

## Context

The product plan's T1 and T2 found five actions that could lose work or
record something weighty after a single click. Removing a bill from its last
list deleted every position on that bill (decision 0143), and the confirm did
not say so. A position save was an upsert with no precondition, so two
editors could overwrite each other without knowing. Acknowledging a client
conflict, recording a lobbying filing, and opening a workspace to an email
domain each took one click. Sharing a draft with a client did not say who
would read it. `ConfirmButton` started as a `type="button"`, so a reader
without scripts could not confirm anything (design spec, progressive
enhancement).

## Decision

- **Removal.** When a removal's confirm opens, it reads what the removal
  deletes. For a bill's last list with positions, it adds "This is its last
  list and will delete N positions." and sends N with the form. The server
  locks every item on the bill and counts again. If the count differs, or no
  count was sent, it removes nothing and replies with the count. Only the
  exact count is accepted; there is no "all". Without scripts, the confirm
  cannot read the count as it opens, so each table row carries the count the
  page read (`removalPositions`: the bill's positions when this is its last
  item, otherwise 0). The no-script confirm shows that line beside its
  required box and sends the count as a hidden field. A position added after
  the page was read changes the count, so the removal is refused and the page
  reloads with the new count.
- **Every removal path.** Track this bill's untrack (`untrackBillAction`) and
  the assistant's Undo of an add go through the same check, under the same
  locks (`removalImpact`). They send no count at first. A last-list untrack
  with positions is held, and the answer carries the count and its line. Track
  this bill then asks in place ("Stop tracking {bill} on {list}?", the line,
  and Stop tracking or Cancel). The assistant's card shows the line and an
  "Undo and delete them" button. Only the second, deliberate click sends the
  count. Data-layer callers that send no count (`removeItem`, `untrackBill`
  without options) work as before.
- **Positions.** Every save, Mark reviewed, and inline grade change carries
  the position's `set_at` as `expectedUpdatedAt`, or an empty value when no
  position exists. No schema change was needed: `set_at` has microsecond
  precision and changes on every save. The check runs under row locks
  (`for update`, plus the bill's first item in id order), so two overlapping
  saves from one page produce one save and one refusal. A refusal writes
  nothing. It reloads the page data and says "{Name} updated this position
  {time}. Reload to see their change, or save again to replace it." The
  assistant and the bot read and write in one step, so they send no stamp and
  skip the check.
- **The edit form's snapshot.** The edit form keeps the position and stamp it
  was opened on. A live refresh (K-438) can arrive while the form is open. It
  updates the position shown above the form, but never the form's fields or
  its stamp, so a change another member saved meanwhile refuses the save
  instead of being overwritten. The stamp moves only when the server answers.
  After a save, the answer carries the new stamp. After a refusal, it carries
  the other member's stamp, which the reader has just been told about, so
  saving again replaces that change on purpose. Reload starts over. While the
  form is closed, it follows the page, so opening it starts from the newest
  position. Mark reviewed signs off on the position shown, so it sends the
  page's current stamp.
- **The inline menu.** A nonconditional grade also clears the condition and
  the draft link, which the row does not show. The grade alone is therefore
  not enough to check. Each table row carries its position's stamp
  (`positionSetAt`), and the menu sends it. Any change saved since, including
  a condition-only change, refuses the menu's change. The menu follows the
  row's stamp on a live refresh, as it follows the grade. After a save or a
  refusal, it sends the stamp the server answered with.
- **Friction.** These actions now ask first: Acknowledge (naming both clients
  and the bill, then "Recorded in audit log."), turning on domain joining
  ("Allow anyone with a verified @{domain} email to join as a viewer?", which
  is the role `enableDomainJoining` writes), and Mark filed ("Record {name}'s
  {period} report as filed?"). Choosing "Shared with the client" for a draft
  also asks first. A position or shared draft for a client names who can read
  it: "Shared with {Client} client guests (currently N guests; future guests
  will also see this)". With no guests, it says "none yet; guests added later
  will see this". Turning domain joining off, or any other step that only
  removes access, asks nothing.
- **No-script confirm.** `ConfirmButton` also renders a `<noscript>` confirm:
  a required "Yes, {action} {thing}" checkbox and a real submit button. The
  browser does not send the form until the box is checked, so a reader
  without scripts still confirms on purpose, and no server action needs a
  second step. A `button:has(+noscript …)` rule inside that block hides the
  first button, which needs scripts, only when scripts are off. Weighty
  actions that delete nothing use `tone="plain"`, so the danger color stays
  reserved for removals.

## Consequence

No reader can delete positions or overwrite another member's position
without seeing a count or a name first, from any entry point: the table,
Track this bill, or the assistant, with or without scripts. The bill page's Mark reviewed form
now goes through `ActionForm`. A refusal shows in place. Without scripts,
the action redirects to the bill page with `?error=`. The draft page passes the draft's
client name and that client's current guest count (`clientGuestCount`) to
`DraftStatusSelect`, so the share confirm names who will read it. The reports page's
"shared with client" gate (T2 step 3) belongs to K-913.
