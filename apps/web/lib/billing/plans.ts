// Plans, Stripe prices, and subscription states (spec section 11;
// docs/decisions/0013-k18-stripe-billing.md).
//
// Each paid plan has two Stripe prices, monthly and yearly, each found by its lookup key
// (kestrel_team_monthly, kestrel_team_yearly; decision 0856), so the code holds no price ids and a
// price change in Stripe needs no deploy. A lookup key only picks the price for new
// purchases: moving it to a replacement price clears it on the old price, which existing
// subscriptions keep using. So the webhook reads a subscription's plan from the price's lookup
// key, else the price's `kestrel_plan` metadata, else its product's `kestrel_plan` metadata.
import type { Plan } from "@kestrel/schema/app";
import type { StripePrice, StripeSubscription, StripeSubscriptionItem } from "./stripe";

export type PaidPlan = Exclude<Plan, "public">;

export const PAID_PLANS: readonly PaidPlan[] = ["advocate", "team", "firm"];

const LOOKUP_PREFIX = "kestrel_";

/** How often a paid plan bills. A year costs ten months (decision 0856). */
export type BillingInterval = "monthly" | "yearly";

export const BILLING_INTERVALS: readonly BillingInterval[] = ["monthly", "yearly"];

export function lookupKey(plan: PaidPlan, interval: BillingInterval): string {
  return `${LOOKUP_PREFIX}${plan}_${interval}`;
}

export function planForLookupKey(key: string | null | undefined): PaidPlan | null {
  if (!key?.startsWith(LOOKUP_PREFIX)) return null;
  // A key from before monthly and yearly prices has no interval, and still names its plan.
  const plan = key.slice(LOOKUP_PREFIX.length).replace(/_(?:monthly|yearly)$/, "");
  return (PAID_PLANS as readonly string[]).includes(plan) ? (plan as PaidPlan) : null;
}

/** Prices to test, from spec section 11 (decision 0856). Shown wherever a plan is offered; Stripe
 * holds the real ones. */
export const PLAN_OFFERS: Record<PaidPlan, { monthly: string; yearly: string; seats: string; adds: string }> = {
  advocate: {
    monthly: "$25",
    yearly: "$250",
    seats: "1 seat",
    adds: "Unlimited lists, instant email alerts, version diff, notes, CSV export, effective dates",
  },
  team: {
    monthly: "$100",
    yearly: "$1,000",
    seats: "Up to 10 seats",
    adds: "Shared workspace, roles, Slack alerts, dashboards, scheduled reports",
  },
  firm: {
    monthly: "$300",
    yearly: "$3,000",
    seats: "Up to 50 seats",
    adds: "Clients, client guest access, client conflict check, client reports, amendment drafting, audit log",
  },
};

/** "$100 a month or $1,000 a year". */
export function priceLine(plan: PaidPlan): string {
  const { monthly, yearly } = PLAN_OFFERS[plan];
  return `${monthly} a month or ${yearly} a year`;
}

/** Where a reader asks about Enterprise: more seats than Firm holds (decision 0856). */
export const TALK_TO_US = "mailto:hello@kestrel.joinclick.co";

/**
 * The plan that lifts a Free-plan limit named in a refusal, or null for any other refusal
 * (decision 0814). The words are lib/data/limits.ts's LimitReached messages;
 * test/k913-upgrade.test.tsx holds them to it. Here, not in components/UpgradePrompt.tsx, because
 * the track actions read it on the server and a client module's functions do not run there.
 */
export function freeLimitPlan(message: string | null | undefined): PaidPlan | null {
  return message && /^The Free plan (?:has one list|tracks up to \d+ bills)/.test(message) ? "advocate" : null;
}

/**
 * Seats per plan, from spec section 11: Public 1, Advocate 1, Team up to 10, Firm up to 50.
 * PLAN_OFFERS above says the same in words, and app.join_by_domain() in SQL.
 */
export const SEAT_LIMITS: Record<Plan, number> = { public: 1, advocate: 1, team: 10, firm: 50 };

/**
 * The seats a workspace has. An Enterprise workspace is on the Firm plan with a larger Stripe
 * quantity, which the webhook keeps in app.billing.seats (decision 0856).
 */
export function seatLimit(plan: Plan, billedSeats: number | null | undefined): number {
  return plan === "firm" ? Math.max(SEAT_LIMITS.firm, billedSeats ?? 0) : SEAT_LIMITS[plan];
}

/** A plan with more than one seat can invite people: Team and Firm ("Shared workspace, roles"). */
export function canInvite(plan: Plan): boolean {
  return SEAT_LIMITS[plan] > 1;
}

/** Clients and client guest access are Firm features (spec section 11). */
export function hasClients(plan: Plan): boolean {
  return plan === "firm";
}

/** app.billing.status values (schema.sql section 14). */
export type BillingStatus = "trialing" | "active" | "past_due" | "canceled" | "incomplete" | "invoiced";

/** Stripe states that keep the paid plan. past_due keeps it while Stripe retries the payment. */
const PAID_STATES = new Set<StripeSubscription["status"]>(["trialing", "active", "past_due"]);

export function isLive(sub: Pick<StripeSubscription, "status">): boolean {
  return PAID_STATES.has(sub.status);
}

/** The app.billing.status for a Stripe subscription. */
export function billingStatus(sub: Pick<StripeSubscription, "status" | "collection_method">): BillingStatus {
  switch (sub.status) {
    case "trialing":
      return "trialing";
    case "active":
      // A pilot paid by invoice (Stripe Invoicing) rather than a card on file.
      return sub.collection_method === "send_invoice" ? "invoiced" : "active";
    case "past_due":
    case "unpaid":
      return "past_due";
    case "incomplete":
    case "paused":
      return "incomplete";
    case "incomplete_expired":
    case "canceled":
      return "canceled";
  }
}

/** The metadata key that names a price's or product's plan, kept when a lookup key moves. */
export const PLAN_METADATA_KEY = "kestrel_plan";

function planForName(name: string | null | undefined): PaidPlan | null {
  return (PAID_PLANS as readonly string[]).includes(name ?? "") ? (name as PaidPlan) : null;
}

/** The plan a Stripe price stands for: its lookup key, else price metadata, else product metadata. */
export function planForPrice(price: StripePrice): PaidPlan | null {
  const product = typeof price.product === "object" ? price.product : null;
  return (
    planForLookupKey(price.lookup_key) ??
    planForName(price.metadata?.[PLAN_METADATA_KEY]) ??
    planForName(product?.metadata?.[PLAN_METADATA_KEY])
  );
}

/** The subscription item that carries a Kestrel price. */
export function kestrelItem(sub: StripeSubscription): StripeSubscriptionItem | null {
  return sub.items.data.find((i) => planForPrice(i.price)) ?? null;
}

export class UnknownPrice extends Error {}

/**
 * The plan a workspace should have under this subscription: the price's plan while the
 * subscription is live, otherwise the Public tier. Throws UnknownPrice for a live subscription
 * with no Kestrel price, so a misconfigured price fails loudly instead of granting nothing.
 */
export function planFor(sub: StripeSubscription): Plan {
  if (!isLive(sub)) return "public";
  const item = kestrelItem(sub);
  const plan = item ? planForPrice(item.price) : null;
  if (!plan) {
    const prices = sub.items.data.map((i) => `${i.price.id} (${i.price.lookup_key ?? "no lookup key"})`).join(", ");
    throw new UnknownPrice(
      `Subscription ${sub.id} has no price with a kestrel_ lookup key or ${PLAN_METADATA_KEY} metadata (found: ${prices}).`,
    );
  }
  return plan;
}

/** The end of the paid period, in seconds, from the subscription or (2025-03-31.basil on) its item. */
export function periodEnd(sub: StripeSubscription): number | null {
  return sub.current_period_end ?? kestrelItem(sub)?.current_period_end ?? sub.items.data[0]?.current_period_end ?? null;
}

export function customerId(sub: StripeSubscription): string {
  return typeof sub.customer === "string" ? sub.customer : sub.customer.id;
}
