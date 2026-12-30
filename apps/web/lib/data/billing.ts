// A workspace's billing record, for the settings page. Row-level security lets owners and admins
// read app.billing (billing_read); the web role cannot write it. Only the Stripe webhook does.
import type { WorkspaceTx } from "@/lib/db";
import type { BillingStatus } from "@/lib/billing/plans";

export type Billing = {
  customerId: string;
  subscriptionId: string | null;
  status: BillingStatus;
  seats: number | null;
  currentPeriodEnd: Date | null;
  updatedAt: Date;
};

export async function billingFor(tx: WorkspaceTx): Promise<Billing | null> {
  const r = await tx.client.query<Billing>(
    `select stripe_customer_id as "customerId", stripe_subscription_id as "subscriptionId", status, seats,
            current_period_end as "currentPeriodEnd", updated_at as "updatedAt"
       from app.billing where workspace_id = $1`,
    [tx.ws.id],
  );
  return r.rows[0] ?? null;
}

/** Statuses with a subscription still running; a new Checkout would bill twice. */
export function hasRunningSubscription(b: Billing | null): boolean {
  return !!b && ["trialing", "active", "past_due", "invoiced"].includes(b.status);
}
