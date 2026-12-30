// Start a pilot billed by invoice (Stripe Invoicing), for a sale made by a person rather than
// through Checkout. docs/decisions/0013-k18-stripe-billing.md.
//
//   pnpm --filter @kestrel/web billing:pilot -- --workspace <slug> --email <billing email> \
//        --name "<company>" [--plan firm] [--interval yearly] [--days-until-due 30] [--live]
//
// It creates a Stripe customer and a subscription, yearly unless --interval monthly, with collection_method=send_invoice.
// Stripe emails the invoice (turn on "Email finalized invoices to customers" in Stripe), and the
// webhook sets the workspace's plan when Stripe reports the subscription. This script writes
// nothing to the database: it only reads the workspace id, as kestrel_billing.
// It refuses a live key unless --live is given, so a test run cannot bill anyone.
import { parseArgs } from "node:util";
import pg from "pg";
import { BILLING_INTERVALS, lookupKey, PAID_PLANS, type BillingInterval, type PaidPlan } from "../lib/billing/plans.ts";
import { stripeApi } from "../lib/billing/stripe.ts";

async function main(): Promise<void> {
  const { values } = parseArgs({
    options: {
      workspace: { type: "string" },
      email: { type: "string" },
      name: { type: "string" },
      plan: { type: "string", default: "firm" },
      interval: { type: "string", default: "yearly" },
      "days-until-due": { type: "string", default: "30" },
      live: { type: "boolean", default: false },
    },
  });
  const plan = values.plan as PaidPlan;
  const interval = values.interval as BillingInterval;
  const days = Number(values["days-until-due"]);
  if (!values.workspace || !values.email || !values.name) {
    throw new Error("Give --workspace <slug>, --email <billing email>, and --name <company>.");
  }
  if (!PAID_PLANS.includes(plan)) throw new Error(`--plan must be one of ${PAID_PLANS.join(", ")}.`);
  if (!BILLING_INTERVALS.includes(interval)) throw new Error("--interval must be monthly or yearly.");
  if (!Number.isInteger(days) || days < 1 || days > 90) throw new Error("--days-until-due must be 1 to 90.");

  const dbUrl = process.env.KESTREL_BILLING_DATABASE_URL;
  if (!dbUrl) throw new Error("KESTREL_BILLING_DATABASE_URL is not set.");
  const db = new pg.Client({ connectionString: dbUrl });
  await db.connect();
  let ws: { id: string; name: string; plan: string } | undefined;
  let running = false;
  try {
    ws = (
      await db.query<{ id: string; name: string; plan: string }>(
        "select id, name, plan from app.workspaces where slug = $1 and deleted_at is null",
        [values.workspace],
      )
    ).rows[0];
    if (ws) {
      const b = await db.query("select 1 from app.billing where workspace_id = $1 and status in ('trialing', 'active', 'past_due', 'invoiced')", [
        ws.id,
      ]);
      running = (b.rowCount ?? 0) > 0;
    }
  } finally {
    await db.end();
  }
  if (!ws) throw new Error(`No workspace has the address ${values.workspace}.`);
  if (running) throw new Error(`${ws.name} already has a running subscription. Change it in the Stripe dashboard.`);

  const stripe = stripeApi(process.env.STRIPE_SECRET_KEY ?? "", { allowLive: values.live });
  const price = await stripe.priceByLookupKey(lookupKey(plan, interval));
  const customer = await stripe.createCustomer({ email: values.email, name: values.name, workspaceId: ws.id });
  const sub = await stripe.createInvoicedSubscription({
    customerId: customer.id,
    priceId: price.id,
    workspaceId: ws.id,
    daysUntilDue: days,
  });
  const amount = price.unit_amount === null ? "?" : (price.unit_amount / 100).toFixed(2);
  console.log(
    `Started ${plan} for ${ws.name}: customer ${customer.id}, subscription ${sub.id} (${sub.status}), ` +
      `${amount} ${price.currency.toUpperCase()} per ${price.recurring?.interval ?? "period"}, due in ${days} days.`,
  );
  console.log("Stripe emails the invoice. The webhook sets the plan when Stripe reports the subscription.");
}

main().catch((error: unknown) => {
  console.error(error instanceof Error ? error.message : error);
  process.exit(1);
});
