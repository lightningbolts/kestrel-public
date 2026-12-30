# 0013 Stripe billing for K-18

- Date: 2026-11-20
- Task: K-18

## Context

K-18 builds Stripe Checkout, the customer portal, Stripe Invoicing for pilots, `app.billing`,
and the webhook as the only writer of a workspace's plan (AGENTS.md rule 20). Spec section 11
gives the tiers and test prices but not how Stripe maps to them. TASKS.md cites "section 19
(billing)", which the spec does not have yet (see decision 0001). The open points:

1. How to call Stripe from Cloudflare Workers.
2. How the webhook gets write access to the plan when the web role has none.
3. How a Stripe price maps to a plan, and Stripe's subscription states to `app.billing.status`.
4. Stripe sends events at least once and in no fixed order.
5. How to bill the first pilot (Firm, about $4,000 a year) by invoice.

## Decision

1. **No `stripe` package.** `stripe` 23.2.0 is MIT but 18.8 MB unpacked, over the 1 MB limit.
   `apps/web/lib/billing/stripe.ts` calls the seven endpoints Kestrel needs with `fetch`, pinned to
   API version `2025-03-31.basil`. Webhook signatures are checked in `lib/billing/signature.ts`
   with Web Crypto HMAC-SHA256 over `"<t>.<raw body>"`, any matching `v1`, and a 300-second
   tolerance, as Stripe documents. The client takes a `fetch` argument, so tests use a fake HTTP
   layer and never reach Stripe.
2. **Live keys only on the production Worker.** The client refuses `sk_live_` and `rk_live_`
   keys unless `KESTREL_ENV` is `production` and `NODE_ENV` is `production`. `NODE_ENV` alone is
   not enough: `next build && next start` on a laptop also sets it. Only the deployed production
   Worker sets `KESTREL_ENV=production`, as a Worker variable or secret outside the repo; never in
   `.env`, `.dev.vars`, or `wrangler.jsonc`, which local and preview runs read. The pilot script
   needs `--live` for a live key.
3. **The webhook connects as `kestrel_billing`.** The baseline schema already gives that role,
   and only that role, write access to `app.billing`, `app.stripe_events`, and
   `app.workspaces.plan`. The webhook uses `KESTREL_BILLING_DATABASE_URL`
   (`apps/web/lib/db/billing.ts`). `kestrel_web` cannot change a plan, so no other code path can,
   and a test checks it. On Workers this needs a second Hyperdrive config for the billing role.
   No schema change was needed.
4. **One price per plan, found by lookup key.** The prices in Stripe carry the lookup keys
   `kestrel_advocate`, `kestrel_team`, and `kestrel_firm`. Checkout looks the price up by key, and
   the webhook reads the plan back from the key on the subscription item. The code holds no
   price ids, and a price change in Stripe needs no deploy. A lookup key only picks the price
   for new purchases: moving it to a replacement price (`transfer_lookup_key`) clears it on the
   old price, which existing subscriptions keep. So every Kestrel price also carries the metadata
   `kestrel_plan=<plan>`, and the webhook reads the plan from the lookup key, else the price's
   `kestrel_plan`, else its product's `kestrel_plan` (the subscription is fetched with
   `items.data.price.product` expanded). A live subscription with none of these fails the event
   (500), so a misconfigured price shows up in Stripe's webhook log instead of silently granting
   nothing.
5. **Status mapping** to `app.billing.status`, and the plan each gives:

   | Stripe status | `app.billing.status` | Plan |
   | --- | --- | --- |
   | trialing | trialing | the price's plan |
   | active, card | active | the price's plan |
   | active, `send_invoice` | invoiced | the price's plan |
   | past_due | past_due | the price's plan, while Stripe retries |
   | unpaid | past_due | public |
   | incomplete, paused | incomplete | public |
   | incomplete_expired, canceled | canceled | public |

6. **Cancel at the period end.** Canceling in the portal sets `cancel_at_period_end`, and the
   subscription stays `active`, so the workspace keeps its plan. At the end of the period Stripe
   cancels it and sends `customer.subscription.deleted`, and the webhook moves the workspace to
   the Public tier. Kestrel runs no timer of its own; a sweeper would be a second writer of the
   plan. Configure the portal to cancel at the end of the period, not at once.
7. **Each event once, in order of truth.** One event is one transaction as `kestrel_billing`:
   insert the event id into `app.stripe_events` (a replay hits the primary key and stops, before
   any Stripe call or write), find the workspace from the signed payload's
   `metadata.workspace_id` (else the billing row for the customer), take a transaction-scoped
   advisory lock on the workspace, then fetch the subscription from Stripe and apply its current
   state. Reading current state means a late, older event cannot undo a newer one. A failure
   rolls back the event row too, so Stripe's retry runs the event again. Only rows that change
   are written, and every plan change adds an `app.audit_log` row with a null actor.
   Events handled: `customer.subscription.*` and `checkout.session.completed`. Others are
   recorded and ignored. When a workspace moves to a new subscription, the end of the old one
   is ignored.
   **One running subscription per workspace.** Two owners can each open Checkout before either
   pays (and a pilot could be started beside a card plan), so two subscriptions can start for one
   workspace. When a live subscription arrives for a workspace whose recorded subscription is
   different and, fetched fresh from Stripe, still live, the webhook cancels the newcomer at once
   (`DELETE /v1/subscriptions/<id>` with the idempotency key `kestrel-cancel-duplicate-<id>`),
   leaves the workspace unchanged, and returns `superseded`. Its later events are `stale`. If the
   recorded subscription has already ended in Stripe, the newcomer is applied as usual. The
   newcomer's first payment is not refunded automatically; the webhook logs an error naming it,
   and the owner refunds it in the Stripe dashboard. To move a customer to a new subscription by
   hand, cancel the old one first.
8. **Checkout and portal.** Owners only (spec section 6), from the "Plan and billing" section of
   `/w/[ws]/settings`. Checkout sets `client_reference_id` and the subscription's
   `metadata.workspace_id` to the workspace id. A workspace with a running subscription gets the
   portal instead of a second Checkout. Admins see the plan and status but no controls. Neither
   action writes the plan.
9. **Pilots by invoice.** `pnpm --filter @kestrel/web billing:pilot -- --workspace <slug>
   --email <billing email> --name "<company>"` creates a customer and a Firm subscription with
   `collection_method=send_invoice` and 30-day terms. It writes nothing to the database; the
   webhook sets the plan from the subscription, as for Checkout. A pilot gets the plan when the
   subscription starts, before the invoice is paid, and keeps it while the invoice is past due.
   If it goes unpaid, the plan drops to Public.
10. **The webhook route is public**: `POST /api/stripe/webhook`, through `route.public` and
    listed in `PUBLIC_ROUTES`. Without a valid signature it returns 400 and writes nothing. The
    public IP rate limit (120 a minute) still applies; Stripe retries a 429.

## Consequence

- Before the first sale, the owner must, in Stripe test mode first and then live:
  - Create the products and yearly or monthly prices with the three lookup keys, and set the
    metadata `kestrel_plan` (`advocate`, `team`, or `firm`) on each price and product, including
    every replacement price.
  - Add the webhook endpoint `https://<domain>/api/stripe/webhook` with API version
    `2025-03-31.basil` and at least `checkout.session.completed` and the
    `customer.subscription.*` events. Put its signing secret in `STRIPE_WEBHOOK_SECRET`.
  - Configure the customer portal: plan switching among the three prices, cancel at the end of
    the period, and invoice history.
  - Turn on "Email finalized invoices to customers" for invoiced pilots.
  - Set `KESTREL_ENV=production` on the production Worker only, or it refuses the live key.
  - Set `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and the billing role's password and
    connection (`KESTREL_BILLING_DATABASE_URL`, through its own Hyperdrive config) as Worker
    secrets.
- Seat limits (Team, up to 10) are stored as `app.billing.seats` but not enforced yet.
- The settings page cannot say "cancels on <date>", because `app.billing` has no
  `cancel_at_period_end` column. It shows the end of the current period. Adding the column
  would need a migration.
- A plan's features are not gated by the plan yet. Each feature task should check
  `ws.plan`.
