# 0814. Upgrade offers at points of friction, and billing returns to the billing tab

## Context

K-600 moved billing from the settings page to its own Plan and billing tab
(`/w/<ws>/settings/billing`), the only page that shows the `?billing=` notices.
The billing actions still sent Checkout's success and cancel, the Stripe portal
return, and every refusal to `/w/<ws>/settings`, and the dashboard plan note
still linked to `/settings#billing`, so an owner came back from Stripe to a page
that said nothing. The places where a workspace meets its plan (the dashboard,
scheduled reports, the Free plan's one list and 25 bills) only said a plan was
needed.

## Decision

- Every return, notice, and refusal of `lib/actions/billing.ts` lands on the
  Plan and billing tab. The destinations are fixed in the action; no form field
  can name one.
- `components/UpgradePrompt.tsx` shows one calm white band (`.band.pad`, no box,
  no gradient): why the offer shows, the plan's price, seats, and features from
  `PLAN_OFFERS`, then one action for the reader. An owner with no running
  subscription posts a plain form to Checkout for the plan, with a quiet
  "Compare plans" link; an owner with a running subscription
  (`hasRunningSubscription`) opens the Stripe portal, since a second Checkout
  would bill twice; anyone else is asked to have an owner upgrade. A page that
  does not know the reader's role passes no viewer and gets a link to Plan and
  billing, which shows each role what it may do.
- Pages read the owner's billing row (one row) only where the offer shows. A
  figure in the offer comes from rows the page already read, and links to the
  bills behind it; no gated page runs a new count.
- The dashboard (Free and Advocate) and scheduled reports offer Team. The
  reports page says which plans schedule in the offer only; the When field's
  help says "On demand only." (design spec section 10, say it once).
- Advocate is offered at each place a Free-plan list or bill limit refuses,
  beside the refusal and outside its form, since forms do not nest:
  - The New list form, in the folder tree and in a client's empty folder: in
    place through the form's settled result, and without scripts through the
    `?error=` the action redirects with, which the tracked bills page shows.
  - The list page's bulk add, from the structured `overLimit` the action
    returns. The band renders from the action's result, so a no-script post,
    which the server renders with that result, shows it too.
  - Track this bill, on public and workspace bill pages. A refusal at the limit
    comes back with the reader: the refused work rolled back, so the action
    reads the role, and an owner's billing row, in a fresh transaction. The
    button needs scripts (signed out it is a link), so there is no no-script
    path to cover.
  - The tracked bills page also offers it once the workspace holds 25 bills.
  The refusal is recognized by the opening words of `lib/data/limits.ts`'s
  messages (`freeLimitPlan` in `lib/billing/plans.ts`, so the server actions
  can read it), and `test/k913-upgrade.test.tsx` holds the two to each other.
- Every caller knows its reader: the pages that show an offer pass the role and,
  on the Free plan, the owner's billing row, so an owner gets Checkout or the
  portal and anyone else is asked to have an owner upgrade.
- Nothing here writes the plan; the Stripe webhook remains its only writer
  (AGENTS.md rule 20).

## Consequence

An owner meets the plan at the moment it matters and comes back from Stripe to
the notice that says what happened. The workspace layout reads one more row
(the owner's billing) on every page of a Free workspace an owner opens, for the
folder tree's New list form. The unknown-reader path (a link to Plan and
billing) remains for a track refusal whose reader cannot be read afresh. The
follow limit, the seat limit on the members page, and keeping a pending action
across Checkout are left to follow-up tasks.
