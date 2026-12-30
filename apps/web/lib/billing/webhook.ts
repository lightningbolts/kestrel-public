// The Stripe webhook: the only writer of a workspace's plan (AGENTS.md rule 20;
// docs/decisions/0013-k18-stripe-billing.md).
//
// One event runs in one transaction as kestrel_billing:
//   1. Insert the event id into app.stripe_events. A replayed or retried event that already
//      committed hits the primary key, and the handler stops there and changes nothing.
//   2. Find the workspace from the signed payload (metadata.workspace_id, else the billing row
//      for the Stripe customer) and take a transaction lock on it, so two events for one
//      workspace apply one after the other.
//   3. Fetch the subscription from Stripe and apply its current state. Stripe does not promise
//      to deliver events in order; reading the current state means an older event arriving late
//      cannot undo a newer one.
//   4. One workspace, one running subscription. Two Checkout sessions opened before either is
//      paid (or a pilot started beside a card plan) can each create a subscription. When a
//      second live subscription arrives while the recorded one is still live in Stripe, the
//      webhook cancels the newcomer at once and keeps the recorded one, so only one keeps billing.
// Any error rolls the whole transaction back, including the stripe_events row, and returns 500,
// so Stripe sends the event again later.
import type { ClientBase } from "pg";
import type { Plan } from "@kestrel/schema/app";
import type { BillingTx } from "@/lib/db/billing";
import { billingStatus, customerId, isLive, kestrelItem, periodEnd, planFor } from "./plans";
import { verifyStripeSignature } from "./signature";
import { StripeError, type StripeApi, type StripeEvent, type StripeSubscription } from "./stripe";

export type WebhookDeps = {
  /** The endpoint's signing secret (STRIPE_WEBHOOK_SECRET). */
  secret: string;
  stripe: Pick<StripeApi, "retrieveSubscription" | "cancelSubscription">;
  tx: BillingTx;
  nowSeconds?: () => number;
};

export type Outcome =
  | "duplicate" // this event id was handled before; nothing changed
  | "ignored" // an event type that does not touch the plan
  | "no-workspace" // no Kestrel workspace for this subscription
  | "stale" // an old subscription for a workspace that has moved to a newer one
  | "superseded" // a second live subscription for a workspace that has one; canceled in Stripe
  | "unchanged" // state matched what was stored
  | "applied"; // billing or plan changed

/** The subscription an event is about, or null for an event Kestrel does not act on. */
function subscriptionRef(event: StripeEvent): { id: string; workspaceId: string | null; customer: string | null } | null {
  const obj = event.data.object as Record<string, unknown>;
  const meta = (obj.metadata ?? {}) as Record<string, string>;
  const customer = typeof obj.customer === "string" ? obj.customer : null;
  if (event.type.startsWith("customer.subscription.") && obj.object === "subscription") {
    return { id: obj.id as string, workspaceId: meta.workspace_id ?? null, customer };
  }
  if (event.type === "checkout.session.completed" && obj.mode === "subscription" && typeof obj.subscription === "string") {
    const ref = (obj.client_reference_id as string | null) ?? null;
    return { id: obj.subscription, workspaceId: meta.workspace_id ?? ref, customer };
  }
  return null;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

async function findWorkspace(
  client: ClientBase,
  ref: { workspaceId: string | null; customer: string | null },
): Promise<{ id: string; plan: Plan } | null> {
  if (ref.workspaceId && UUID.test(ref.workspaceId)) {
    const r = await client.query<{ id: string; plan: Plan }>("select id, plan from app.workspaces where id = $1", [
      ref.workspaceId,
    ]);
    if (r.rows[0]) return r.rows[0];
  }
  if (ref.customer) {
    const r = await client.query<{ id: string; plan: Plan }>(
      `select w.id, w.plan from app.billing b join app.workspaces w on w.id = b.workspace_id
        where b.stripe_customer_id = $1`,
      [ref.customer],
    );
    if (r.rows[0]) return r.rows[0];
  }
  return null;
}

type BillingRow = {
  stripe_customer_id: string;
  stripe_subscription_id: string | null;
  status: string;
  seats: number | null;
  current_period_end: Date | null;
};

const RUNNING = new Set(["trialing", "active", "past_due", "invoiced"]);

/** The recorded subscription, fresh from Stripe, or null if Stripe no longer has it. */
async function recordedSubscription(stripe: WebhookDeps["stripe"], id: string): Promise<StripeSubscription | null> {
  try {
    return await stripe.retrieveSubscription(id);
  } catch (error) {
    if (error instanceof StripeError && error.status === 404) return null;
    throw error;
  }
}

async function apply(
  client: ClientBase,
  stripe: WebhookDeps["stripe"],
  event: StripeEvent,
  ws: { id: string; plan: Plan },
  sub: StripeSubscription,
): Promise<Outcome> {
  const current = (
    await client.query<BillingRow>(
      `select stripe_customer_id, stripe_subscription_id, status, seats, current_period_end
         from app.billing where workspace_id = $1`,
      [ws.id],
    )
  ).rows[0];
  // A workspace that moved to a new subscription ignores the end of its old one.
  if (current?.stripe_subscription_id && current.stripe_subscription_id !== sub.id && !isLive(sub)) return "stale";

  // A second live subscription while the recorded one still runs would bill the workspace twice.
  // Ask Stripe whether the recorded one is still live (its own end event may not have arrived
  // yet); if it is, cancel the newcomer. A retry finds the newcomer canceled and returns "stale".
  if (current?.stripe_subscription_id && current.stripe_subscription_id !== sub.id && RUNNING.has(current.status)) {
    const recorded = await recordedSubscription(stripe, current.stripe_subscription_id);
    if (recorded && isLive(recorded)) {
      await stripe.cancelSubscription(sub.id);
      // The newcomer's first payment, if any, needs a refund from the Stripe dashboard.
      console.error(
        `stripe: canceled duplicate subscription ${sub.id} for workspace ${ws.id}; ` +
          `${recorded.id} stays. Refund any payment on ${sub.id} in Stripe.`,
      );
      return "superseded";
    }
  }

  const plan = planFor(sub);
  const status = billingStatus(sub);
  const seats = kestrelItem(sub)?.quantity ?? null;
  const end = periodEnd(sub);
  const endIso = end === null ? null : new Date(end * 1000).toISOString();

  const written = await client.query(
    `insert into app.billing as b (workspace_id, stripe_customer_id, stripe_subscription_id, status, seats,
                                   current_period_end)
     values ($1, $2, $3, $4, $5, $6)
     on conflict (workspace_id) do update
        set stripe_customer_id = excluded.stripe_customer_id,
            stripe_subscription_id = excluded.stripe_subscription_id,
            status = excluded.status,
            seats = excluded.seats,
            current_period_end = excluded.current_period_end,
            updated_at = now()
      where (b.stripe_customer_id, b.stripe_subscription_id, b.status, b.seats, b.current_period_end)
            is distinct from
            (excluded.stripe_customer_id, excluded.stripe_subscription_id, excluded.status, excluded.seats,
             excluded.current_period_end)`,
    [ws.id, customerId(sub), sub.id, status, seats, endIso],
  );

  let planChanged = false;
  if (ws.plan !== plan) {
    await client.query("update app.workspaces set plan = $2 where id = $1", [ws.id, plan]);
    await client.query(
      `insert into app.audit_log (workspace_id, actor_id, action, target_type, target_id, before, after)
       values ($1::uuid, null, 'plan.changed', 'workspace', $1::text, $2, $3)`,
      [
        ws.id,
        JSON.stringify({ plan: ws.plan }),
        JSON.stringify({ plan, status, stripe_subscription: sub.id, stripe_event: event.id }),
      ],
    );
    planChanged = true;
  }
  return planChanged || (written.rowCount ?? 0) > 0 ? "applied" : "unchanged";
}

/** Handle one verified event. Exported for tests; the route calls handleStripeWebhook. */
export async function processEvent(event: StripeEvent, deps: Omit<WebhookDeps, "secret">): Promise<Outcome> {
  return deps.tx(async (client) => {
    const first = await client.query(
      "insert into app.stripe_events (id, type) values ($1, $2) on conflict (id) do nothing returning id",
      [event.id, event.type],
    );
    if (first.rowCount === 0) return "duplicate";

    let outcome: Outcome = "ignored";
    const ref = subscriptionRef(event);
    if (ref) {
      const ws = await findWorkspace(client, ref);
      if (!ws) outcome = "no-workspace";
      else {
        await client.query("select pg_advisory_xact_lock(hashtextextended($1, 0))", [`billing:${ws.id}`]);
        // Read the plan again under the lock; another event may have changed it meanwhile.
        const locked = (await client.query<{ plan: Plan }>("select plan from app.workspaces where id = $1", [ws.id]))
          .rows[0]!;
        const sub = await deps.stripe.retrieveSubscription(ref.id);
        const subWorkspace = sub.metadata?.workspace_id;
        outcome =
          subWorkspace && subWorkspace !== ws.id ? "no-workspace" : await apply(client, deps.stripe, event, { ...ws, ...locked }, sub);
      }
    }
    await client.query("update app.stripe_events set processed_at = now() where id = $1", [event.id]);
    return outcome;
  });
}

function json(status: number, body: Record<string, unknown>): Response {
  return Response.json(body, { status });
}

/** POST /api/stripe/webhook. Verifies the signature, then processes the event once. */
export async function handleStripeWebhook(request: Request, deps: WebhookDeps): Promise<Response> {
  const raw = await request.text();
  const check = await verifyStripeSignature(
    raw,
    request.headers.get("stripe-signature"),
    deps.secret,
    deps.nowSeconds?.() ?? Math.floor(Date.now() / 1000),
  );
  if (!check.ok) return json(400, { error: `bad signature: ${check.reason}` });

  let event: StripeEvent;
  try {
    event = JSON.parse(raw) as StripeEvent;
  } catch {
    return json(400, { error: "body is not JSON" });
  }
  if (event?.object !== "event" || typeof event.id !== "string" || typeof event.type !== "string") {
    return json(400, { error: "body is not a Stripe event" });
  }
  try {
    const outcome = await processEvent(event, deps);
    return json(200, { received: true, outcome });
  } catch (error) {
    // Logged without the payload. Stripe retries a 500 with backoff for up to three days.
    console.error(`stripe webhook ${event.id} (${event.type}) failed:`, error instanceof Error ? error.message : error);
    return json(500, { error: "event not processed; Stripe will retry" });
  }
}
