// Stripe billing (K-18; AGENTS.md rule 20 and section 6, "Webhook replay").
//
// Every test runs the real webhook handler against the local database as kestrel_billing, with
// Stripe replaced by a fake HTTP layer: no test reaches Stripe, and events are built here in
// Stripe's own shape and signed with a test secret.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser } from "@/lib/db";
import { asBilling } from "@/lib/db/billing";
import { signStripePayload, verifyStripeSignature } from "@/lib/billing/signature";
import { formEncode, stripeApi, type Fetch, type StripeSubscription } from "@/lib/billing/stripe";
import { handleStripeWebhook } from "@/lib/billing/webhook";
import { liveBillingAllowed, stripeFromEnv } from "@/lib/billing/env";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

const t = tag();
const SECRET = `whsec_test_${t}`;
const DAY = 86_400;
const NOW = Math.floor(Date.now() / 1000);

// The fake Stripe ------------------------------------------------------------------------------

type Call = { method: string; url: string; body: string | null; headers?: Record<string, string> };

/** A fake Stripe API: subscriptions live in `subs`; every request is recorded in `calls`. */
function fakeStripe() {
  const subs = new Map<string, StripeSubscription>();
  const calls: Call[] = [];
  const fetch: Fetch = async (url, init) => {
    calls.push({
      method: init.method ?? "GET",
      url,
      body: (init.body as string | undefined) ?? null,
      headers: init.headers as Record<string, string>,
    });
    const m = /^https:\/\/api\.stripe\.com\/v1\/subscriptions\/([^/?]+)(\?.*)?$/.exec(url);
    if ((init.method === "GET" || init.method === "DELETE") && m) {
      const id = decodeURIComponent(m[1]!);
      const sub = subs.get(id);
      if (!sub) return Response.json({ error: { message: "No such subscription" } }, { status: 404 });
      if (init.method === "DELETE") {
        if (sub.status === "canceled") {
          return Response.json({ error: { message: "This subscription is already canceled" } }, { status: 400 });
        }
        subs.set(id, { ...sub, status: "canceled", ended_at: NOW });
        return Response.json(subs.get(id));
      }
      return Response.json(sub);
    }
    return Response.json({ error: { message: `fake Stripe has no route for ${init.method} ${url}` } }, { status: 500 });
  };
  return { subs, calls, api: stripeApi("sk_test_fake", { fetch }) };
}

function subscription(
  id: string,
  workspaceId: string,
  over: Partial<StripeSubscription> & { lookupKey?: string; periodEnd?: number; quantity?: number } = {},
): StripeSubscription {
  const { lookupKey = "kestrel_team", periodEnd = NOW + 365 * DAY, quantity = 1, ...rest } = over;
  return {
    id,
    object: "subscription",
    customer: `cus_${t}_${workspaceId.slice(-6)}`,
    status: "active",
    collection_method: "charge_automatically",
    cancel_at_period_end: false,
    metadata: { workspace_id: workspaceId },
    items: {
      data: [
        {
          id: `si_${id}`,
          quantity,
          current_period_end: periodEnd,
          price: {
            id: `price_${lookupKey}`,
            lookup_key: lookupKey,
            unit_amount: 150000,
            currency: "usd",
            recurring: { interval: "year" },
          },
        },
      ],
    },
    ...rest,
  };
}

let eventSeq = 0;
function event(type: string, obj: object, created = NOW) {
  eventSeq += 1;
  return {
    id: `evt_${t}_${eventSeq}`,
    object: "event",
    type,
    created,
    livemode: false,
    data: { object: obj },
  };
}

/** The request Stripe would send for this event, signed now (each retry is signed afresh). */
async function delivery(evt: object, secret = SECRET, at = NOW): Promise<Request> {
  const body = JSON.stringify(evt);
  return new Request("http://localhost:3000/api/stripe/webhook", {
    method: "POST",
    headers: { "content-type": "application/json", "stripe-signature": await signStripePayload(body, secret, at) },
    body,
  });
}

async function send(stripe: ReturnType<typeof fakeStripe>, evt: object): Promise<{ status: number; outcome?: string }> {
  const res = await handleStripeWebhook(await delivery(evt), {
    secret: SECRET,
    stripe: stripe.api,
    tx: asBilling,
    nowSeconds: () => NOW,
  });
  const body = (await res.json()) as { outcome?: string };
  return { status: res.status, outcome: body.outcome };
}

// Database state ------------------------------------------------------------------------------

let c: Client;
let ownerId: string;

async function state(workspaceId: string) {
  const ws = await c.query("select plan from app.workspaces where id = $1", [workspaceId]);
  const billing = await c.query("select * from app.billing where workspace_id = $1", [workspaceId]);
  const audit = await c.query(
    "select action, before, after from app.audit_log where workspace_id = $1 order by id",
    [workspaceId],
  );
  const events = await c.query("select id, type, processed_at from app.stripe_events where id like $1 order by id", [
    `evt_${t}_%`,
  ]);
  return { plan: ws.rows[0]?.plan, billing: billing.rows[0] ?? null, audit: audit.rows, events: events.rows };
}

async function newWorkspace(name: string): Promise<string> {
  return makeWorkspace(ownerId, `${name}-${t}`, `${name} ${t}`);
}

beforeAll(async () => {
  c = await admin();
  ownerId = (await makeUser(t, "Owner")).id;
});

afterAll(async () => {
  await c.query("delete from app.stripe_events where id like $1", [`evt_${t}_%`]);
  await c.end();
  await cleanup(t);
});

// Tests ---------------------------------------------------------------------------------------

describe("Stripe signature", () => {
  const body = '{"id":"evt_1","object":"event"}';

  it("accepts a good signature and rejects tampering, a wrong secret, and old timestamps", async () => {
    const header = await signStripePayload(body, SECRET, NOW);
    expect(await verifyStripeSignature(body, header, SECRET, NOW)).toEqual({ ok: true });
    expect((await verifyStripeSignature(body + " ", header, SECRET, NOW)).ok).toBe(false);
    expect((await verifyStripeSignature(body, header, "whsec_other", NOW)).ok).toBe(false);
    expect((await verifyStripeSignature(body, header, SECRET, NOW + 301)).ok).toBe(false);
    expect((await verifyStripeSignature(body, null, SECRET, NOW)).ok).toBe(false);
    expect((await verifyStripeSignature(body, header, "", NOW)).ok).toBe(false);
  });

  it("accepts any one matching v1 value, as during a secret roll", async () => {
    const good = await signStripePayload(body, SECRET, NOW);
    const v1 = good.split("v1=")[1];
    const header = `t=${NOW},v1=${"0".repeat(64)},v1=${v1}`;
    expect(await verifyStripeSignature(body, header, SECRET, NOW)).toEqual({ ok: true });
  });

  it("matches a signature computed the way Stripe documents it", async () => {
    const { createHmac } = await import("node:crypto");
    const expected = createHmac("sha256", SECRET).update(`${NOW}.${body}`).digest("hex");
    expect(await signStripePayload(body, SECRET, NOW)).toBe(`t=${NOW},v1=${expected}`);
  });

  it("writes nothing for a badly signed event", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("badsig");
    stripe.subs.set(`sub_${t}_badsig`, subscription(`sub_${t}_badsig`, ws));
    const evt = event("customer.subscription.created", stripe.subs.get(`sub_${t}_badsig`)!);
    const res = await handleStripeWebhook(await delivery(evt, "whsec_forged"), {
      secret: SECRET,
      stripe: stripe.api,
      tx: asBilling,
      nowSeconds: () => NOW,
    });
    expect(res.status).toBe(400);
    expect((await state(ws)).plan).toBe("public");
    expect((await state(ws)).events.map((e) => e.id)).not.toContain(evt.id);
    expect(stripe.calls).toHaveLength(0);
  });
});

describe("webhook replay", () => {
  it("applies an event once; a replayed event changes nothing", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("replay");
    const id = `sub_${t}_replay`;
    stripe.subs.set(id, subscription(id, ws, { quantity: 4 }));
    const created = event("customer.subscription.created", stripe.subs.get(id)!);

    expect(await send(stripe, created)).toEqual({ status: 200, outcome: "applied" });
    const after = await state(ws);
    expect(after.plan).toBe("team");
    expect(after.billing).toMatchObject({ stripe_subscription_id: id, status: "active", seats: 4 });
    expect(after.audit).toEqual([
      {
        action: "plan.changed",
        before: { plan: "public" },
        after: { plan: "team", status: "active", stripe_subscription: id, stripe_event: created.id },
      },
    ]);
    expect(after.events.find((e) => e.id === created.id)?.processed_at).toBeTruthy();
    const callsBefore = stripe.calls.length;

    // Stripe sends the same event again (a retry or a manual resend). Nothing moves, not even
    // updated_at, and Stripe is not asked again.
    expect(await send(stripe, created)).toEqual({ status: 200, outcome: "duplicate" });
    expect(await state(ws)).toEqual(after);
    expect(stripe.calls.length).toBe(callsBefore);

    // A later change, then the old event replayed once more: the newer state stands.
    stripe.subs.set(id, subscription(id, ws, { lookupKey: "kestrel_firm", quantity: 4 }));
    expect((await send(stripe, event("customer.subscription.updated", stripe.subs.get(id)!))).outcome).toBe("applied");
    const upgraded = await state(ws);
    expect(upgraded.plan).toBe("firm");
    expect(await send(stripe, created)).toEqual({ status: 200, outcome: "duplicate" });
    expect(await state(ws)).toEqual(upgraded);
  });

  it("processes one event once when two copies arrive together", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("race");
    const id = `sub_${t}_race`;
    stripe.subs.set(id, subscription(id, ws));
    const evt = event("customer.subscription.created", stripe.subs.get(id)!);
    const outcomes = await Promise.all([send(stripe, evt), send(stripe, evt)]);
    expect(outcomes.map((o) => o.outcome).sort()).toEqual(["applied", "duplicate"]);
    const s = await state(ws);
    expect(s.plan).toBe("team");
    expect(s.audit).toHaveLength(1);
  });

  it("rolls back a failed event so Stripe's retry can apply it", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("retry");
    const id = `sub_${t}_retry`;
    stripe.subs.set(id, subscription(id, ws, { lookupKey: "some_other_product" }));
    const evt = event("customer.subscription.created", stripe.subs.get(id)!);
    expect((await send(stripe, evt)).status).toBe(500);
    let s = await state(ws);
    expect(s.plan).toBe("public");
    expect(s.billing).toBeNull();
    expect(s.events.map((e) => e.id)).not.toContain(evt.id);

    stripe.subs.set(id, subscription(id, ws, { lookupKey: "kestrel_advocate" }));
    expect(await send(stripe, evt)).toEqual({ status: 200, outcome: "applied" });
    s = await state(ws);
    expect(s.plan).toBe("advocate");
  });

  it.each(["monthly", "yearly"])("reads the plan from the %s price's lookup key (decision 0856)", async (interval) => {
    const stripe = fakeStripe();
    const ws = await newWorkspace(interval);
    const id = `sub_${t}_${interval}`;
    stripe.subs.set(id, subscription(id, ws, { lookupKey: `kestrel_firm_${interval}` }));
    expect((await send(stripe, event("customer.subscription.created", stripe.subs.get(id)!))).outcome).toBe("applied");
    expect((await state(ws)).plan).toBe("firm");
  });

  it("records events it does not act on, once", async () => {
    const stripe = fakeStripe();
    const evt = event("invoice.finalized", { id: `in_${t}`, object: "invoice" });
    expect(await send(stripe, evt)).toEqual({ status: 200, outcome: "ignored" });
    expect(await send(stripe, evt)).toEqual({ status: 200, outcome: "duplicate" });
    expect(stripe.calls).toHaveLength(0);
  });
});

describe("canceling a subscription", () => {
  it("keeps the plan until the period ends, then moves the workspace to the Public tier", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("cancel");
    const id = `sub_${t}_cancel`;
    const periodEnd = NOW + 30 * DAY;
    stripe.subs.set(id, subscription(id, ws, { periodEnd }));
    expect((await send(stripe, event("customer.subscription.created", stripe.subs.get(id)!, NOW - 300 * DAY))).outcome).toBe(
      "applied",
    );
    expect((await state(ws)).plan).toBe("team");

    // The owner cancels in the portal. Stripe marks the subscription to end at the period end.
    stripe.subs.set(id, subscription(id, ws, { periodEnd, cancel_at_period_end: true }));
    const scheduled = event("customer.subscription.updated", stripe.subs.get(id)!, NOW);
    expect((await send(stripe, scheduled)).status).toBe(200);
    let s = await state(ws);
    expect(s.plan).toBe("team");
    expect(s.billing.status).toBe("active");
    expect(new Date(s.billing.current_period_end).getTime()).toBe(periodEnd * 1000);

    // The period ends. Stripe cancels the subscription and sends customer.subscription.deleted.
    stripe.subs.set(id, subscription(id, ws, { periodEnd, cancel_at_period_end: true, status: "canceled", ended_at: periodEnd }));
    const ended = event("customer.subscription.deleted", stripe.subs.get(id)!, periodEnd);
    expect(await send(stripe, ended)).toEqual({ status: 200, outcome: "applied" });
    s = await state(ws);
    expect(s.plan).toBe("public");
    expect(s.billing.status).toBe("canceled");
    expect(s.audit.at(-1)).toEqual({
      action: "plan.changed",
      before: { plan: "team" },
      after: { plan: "public", status: "canceled", stripe_subscription: id, stripe_event: ended.id },
    });

    // An older "updated" event delivered late cannot bring the plan back: the handler reads the
    // subscription's current state from Stripe.
    const late = event("customer.subscription.updated", subscription(id, ws, { periodEnd }), NOW - DAY);
    expect((await send(stripe, late)).status).toBe(200);
    expect((await state(ws)).plan).toBe("public");
  });

  it("ignores the end of an old subscription after the workspace moved to a new one", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("switch");
    const oldId = `sub_${t}_old`;
    const newId = `sub_${t}_new`;
    stripe.subs.set(newId, subscription(newId, ws, { lookupKey: "kestrel_firm" }));
    expect((await send(stripe, event("customer.subscription.created", stripe.subs.get(newId)!))).outcome).toBe("applied");
    stripe.subs.set(oldId, subscription(oldId, ws, { status: "canceled" }));
    expect((await send(stripe, event("customer.subscription.deleted", stripe.subs.get(oldId)!))).outcome).toBe("stale");
    expect((await state(ws)).plan).toBe("firm");
  });
});

describe("one running subscription per workspace", () => {
  it("cancels a second paid Checkout for a workspace that already has a live subscription", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("dup");
    const first = `sub_${t}_dup_a`;
    const second = `sub_${t}_dup_b`;
    // Alice and Bob each opened Checkout before either paid; both paid.
    stripe.subs.set(first, subscription(first, ws, { lookupKey: "kestrel_team" }));
    stripe.subs.set(second, subscription(second, ws, { lookupKey: "kestrel_firm" }));

    expect((await send(stripe, event("customer.subscription.created", stripe.subs.get(first)!))).outcome).toBe("applied");
    const before = await state(ws);
    const secondEvent = event("customer.subscription.created", stripe.subs.get(second)!);
    expect(await send(stripe, secondEvent)).toEqual({ status: 200, outcome: "superseded" });

    // Stripe was told to cancel the second subscription, once, with an idempotency key.
    const cancels = stripe.calls.filter((call) => call.method === "DELETE");
    expect(cancels.map((call) => call.url)).toEqual([`https://api.stripe.com/v1/subscriptions/${second}`]);
    expect(cancels[0]!.headers?.["idempotency-key"]).toBe(`kestrel-cancel-duplicate-${second}`);
    expect(stripe.subs.get(second)!.status).toBe("canceled");
    expect(stripe.subs.get(first)!.status).toBe("active");
    // The workspace keeps the first subscription and its plan; nothing else was written.
    const after = await state(ws);
    expect(after.plan).toBe("team");
    expect(after.billing).toEqual(before.billing);
    expect(after.audit).toEqual(before.audit);

    // Stripe then reports the cancellation, and the checkout completion arrives late. Neither
    // cancels anything again or touches the workspace.
    const deleted = event("customer.subscription.deleted", stripe.subs.get(second)!);
    expect(await send(stripe, deleted)).toEqual({ status: 200, outcome: "stale" });
    const session = {
      id: `cs_${t}_dup`,
      object: "checkout.session",
      mode: "subscription",
      subscription: second,
      customer: `cus_${t}_bob`,
      client_reference_id: ws,
      metadata: { workspace_id: ws },
    };
    expect(await send(stripe, event("checkout.session.completed", session))).toEqual({ status: 200, outcome: "stale" });
    expect(stripe.calls.filter((call) => call.method === "DELETE")).toHaveLength(1);
    const end = await state(ws);
    expect(end.plan).toBe("team");
    expect(end.billing).toEqual(before.billing);
    expect(end.audit).toEqual(before.audit);
  });

  it("moves to a new subscription when the recorded one has already ended in Stripe", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("dupended");
    const oldId = `sub_${t}_dupended_old`;
    const newId = `sub_${t}_dupended_new`;
    stripe.subs.set(oldId, subscription(oldId, ws));
    expect((await send(stripe, event("customer.subscription.created", stripe.subs.get(oldId)!))).outcome).toBe("applied");
    // The old subscription ended, but its deleted event has not arrived yet.
    stripe.subs.set(oldId, subscription(oldId, ws, { status: "canceled" }));
    stripe.subs.set(newId, subscription(newId, ws, { lookupKey: "kestrel_firm" }));
    expect((await send(stripe, event("customer.subscription.created", stripe.subs.get(newId)!))).outcome).toBe("applied");
    expect(stripe.calls.filter((call) => call.method === "DELETE")).toHaveLength(0);
    const s = await state(ws);
    expect(s.plan).toBe("firm");
    expect(s.billing.stripe_subscription_id).toBe(newId);
  });
});

describe("a price that lost its lookup key", () => {
  it("keeps an existing subscription's plan through the price's kestrel_plan metadata", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("oldprice");
    const id = `sub_${t}_oldprice`;
    stripe.subs.set(id, subscription(id, ws));
    expect((await send(stripe, event("customer.subscription.created", stripe.subs.get(id)!))).outcome).toBe("applied");

    // An operator moves kestrel_team to a new price. Stripe clears the key on the old price,
    // which this subscription still uses, and the subscription renews.
    const renewed = subscription(id, ws, { periodEnd: NOW + 730 * DAY });
    renewed.items.data[0]!.price = {
      ...renewed.items.data[0]!.price,
      lookup_key: null,
      metadata: { kestrel_plan: "team" },
    };
    stripe.subs.set(id, renewed);
    expect(await send(stripe, event("customer.subscription.updated", renewed))).toEqual({
      status: 200,
      outcome: "applied",
    });
    const s = await state(ws);
    expect(s.plan).toBe("team");
    expect(new Date(s.billing.current_period_end).getTime()).toBe((NOW + 730 * DAY) * 1000);
    // The webhook asks Stripe to expand the product, so product metadata is readable too.
    const get = stripe.calls.filter((call) => call.method === "GET").at(-1)!;
    expect(decodeURIComponent(get.url)).toBe(
      `https://api.stripe.com/v1/subscriptions/${id}?expand[0]=items.data.price.product`,
    );
  });

  it("reads the plan from the product's kestrel_plan metadata when the price has none", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("product");
    const id = `sub_${t}_product`;
    const sub = subscription(id, ws);
    sub.items.data[0]!.price = {
      ...sub.items.data[0]!.price,
      lookup_key: null,
      product: { id: `prod_${t}`, metadata: { kestrel_plan: "firm" } },
    };
    stripe.subs.set(id, sub);
    expect((await send(stripe, event("customer.subscription.created", sub))).outcome).toBe("applied");
    expect((await state(ws)).plan).toBe("firm");
  });

  it("still fails loudly for a live price with no key and no valid plan metadata", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("nometa");
    const id = `sub_${t}_nometa`;
    const sub = subscription(id, ws);
    sub.items.data[0]!.price = {
      ...sub.items.data[0]!.price,
      lookup_key: null,
      metadata: { kestrel_plan: "platinum" },
      product: `prod_${t}`,
    };
    stripe.subs.set(id, sub);
    expect((await send(stripe, event("customer.subscription.created", sub))).status).toBe(500);
    expect((await state(ws)).plan).toBe("public");
  });
});

describe("pilot billed by invoice", () => {
  it("gives the Firm plan with status invoiced, and keeps it while the invoice is past due", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("pilot");
    const id = `sub_${t}_pilot`;
    stripe.subs.set(id, subscription(id, ws, { lookupKey: "kestrel_firm", collection_method: "send_invoice" }));
    expect((await send(stripe, event("customer.subscription.created", stripe.subs.get(id)!))).outcome).toBe("applied");
    let s = await state(ws);
    expect(s.plan).toBe("firm");
    expect(s.billing.status).toBe("invoiced");

    stripe.subs.set(
      id,
      subscription(id, ws, { lookupKey: "kestrel_firm", collection_method: "send_invoice", status: "past_due" }),
    );
    await send(stripe, event("customer.subscription.updated", stripe.subs.get(id)!));
    s = await state(ws);
    expect(s.plan).toBe("firm");
    expect(s.billing.status).toBe("past_due");

    stripe.subs.set(id, subscription(id, ws, { lookupKey: "kestrel_firm", collection_method: "send_invoice", status: "unpaid" }));
    await send(stripe, event("customer.subscription.updated", stripe.subs.get(id)!));
    expect((await state(ws)).plan).toBe("public");
  });

  it("finds the workspace from checkout.session.completed", async () => {
    const stripe = fakeStripe();
    const ws = await newWorkspace("checkout");
    const id = `sub_${t}_checkout`;
    stripe.subs.set(id, subscription(id, ws, { lookupKey: "kestrel_advocate" }));
    const session = {
      id: `cs_${t}`,
      object: "checkout.session",
      mode: "subscription",
      subscription: id,
      customer: `cus_${t}_x`,
      client_reference_id: ws,
      metadata: { workspace_id: ws },
    };
    expect((await send(stripe, event("checkout.session.completed", session))).outcome).toBe("applied");
    expect((await state(ws)).plan).toBe("advocate");
  });
});

describe("only the webhook writes a plan", () => {
  it("refuses plan and billing writes from the web role", async () => {
    const ws = await newWorkspace("webrole");
    await expect(
      asUser(ownerId, (_db, client) => client.query("update app.workspaces set plan = 'firm' where id = $1", [ws])),
    ).rejects.toThrow(/permission denied/);
    await expect(
      asUser(ownerId, (_db, client) =>
        client.query("insert into app.billing (workspace_id, stripe_customer_id, status) values ($1, 'cus_x', 'active')", [
          ws,
        ]),
      ),
    ).rejects.toThrow(/permission denied/);
    await expect(
      asUser(ownerId, (_db, client) => client.query("insert into app.stripe_events (id, type) values ('evt_x', 'x')")),
    ).rejects.toThrow(/permission denied/);
  });
});

describe("Stripe requests", () => {
  it("sends Checkout and portal requests in Stripe's form encoding", async () => {
    const calls: Call[] = [];
    const fetch: Fetch = async (url, init) => {
      calls.push({ method: init.method!, url, body: init.body as string });
      return Response.json({ id: "cs_1", url: "https://checkout.stripe.com/c/pay/cs_1" });
    };
    const api = stripeApi("sk_test_fake", { fetch });
    await api.createCheckoutSession({
      workspaceId: "ws-1",
      priceId: "price_1",
      customerId: null,
      email: "owner@example.test",
      successUrl: "http://localhost:3000/w/a/settings?billing=started",
      cancelUrl: "http://localhost:3000/w/a/settings?billing=canceled",
    });
    await api.createPortalSession({ customerId: "cus_1", returnUrl: "http://localhost:3000/w/a/settings" });
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      "POST https://api.stripe.com/v1/checkout/sessions",
      "POST https://api.stripe.com/v1/billing_portal/sessions",
    ]);
    const form = new URLSearchParams(calls[0]!.body!);
    expect(form.get("mode")).toBe("subscription");
    expect(form.get("line_items[0][price]")).toBe("price_1");
    expect(form.get("subscription_data[metadata][workspace_id]")).toBe("ws-1");
    expect(form.get("client_reference_id")).toBe("ws-1");
    expect(form.get("customer_email")).toBe("owner@example.test");
    expect(form.has("customer")).toBe(false);
  });

  it("encodes nested params and lookup-key arrays", () => {
    expect(decodeURIComponent(formEncode({ lookup_keys: ["kestrel_team"], active: true, a: { b: { c: 1 } } }))).toBe(
      "lookup_keys[0]=kestrel_team&active=true&a[b][c]=1",
    );
  });

  it("refuses a live key outside production", () => {
    expect(() => stripeApi("sk_live_abc")).toThrow(/live Stripe key/);
    expect(() => stripeApi("rk_live_abc")).toThrow(/live Stripe key/);
    expect(() => stripeApi("")).toThrow(/STRIPE_SECRET_KEY/);
  });

  it("refuses a live key in a local production build without KESTREL_ENV=production", () => {
    // `next build && next start` on a laptop: NODE_ENV is production, but this is not the deployment.
    const local = { NODE_ENV: "production", STRIPE_SECRET_KEY: "sk_live_abc" };
    expect(liveBillingAllowed(local)).toBe(false);
    expect(() => stripeFromEnv(local)).toThrow(/live Stripe key/);
    expect(() => stripeFromEnv({ ...local, KESTREL_ENV: "staging" })).toThrow(/live Stripe key/);
    expect(() => stripeFromEnv({ ...local, KESTREL_ENV: "production", NODE_ENV: "development" })).toThrow(
      /live Stripe key/,
    );
    // Test keys work everywhere; a live key only on the production Worker.
    expect(() => stripeFromEnv({ ...local, STRIPE_SECRET_KEY: "sk_test_abc" })).not.toThrow();
    expect(liveBillingAllowed({ ...local, KESTREL_ENV: "production" })).toBe(true);
    expect(() => stripeFromEnv({ ...local, KESTREL_ENV: "production" })).not.toThrow();
  });
});
