"use server";
// Billing actions for workspace owners (spec section 6: the owner handles billing). They only
// send the owner to a Stripe-hosted page. Neither one writes the plan: the Stripe webhook does
// that when Stripe reports the result (AGENTS.md rule 20). Every return, notice, and refusal lands
// on the Plan and billing tab, the one page that shows the ?billing= notices (K-913, decision 0814).
import { redirect } from "next/navigation";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { appUrl, stripeFromEnv } from "@/lib/billing/env";
import { BILLING_INTERVALS, lookupKey, PAID_PLANS, type BillingInterval, type PaidPlan } from "@/lib/billing/plans";
import { billingFor, hasRunningSubscription } from "@/lib/data/billing";
import { cleanWhat, resumeQuery, safeResume } from "@/lib/freeLimit";

async function ownerContext(slug: string) {
  const userId = await requireUserId(billingPath(slug));
  let found;
  try {
    found = await inWorkspace(
      userId,
      slug,
      async (tx) => {
        const email = (
          await tx.client.query<{ email: string }>("select email from app.users where id = $1", [userId])
        ).rows[0]?.email;
        return { ws: tx.ws, billing: await billingFor(tx), email: email ?? null };
      },
      { readOnly: true },
    );
  } catch (error) {
    if (error instanceof NotFound) redirect("/w");
    throw error;
  }
  if (found.ws.role !== "owner") redirect(billingPath(slug, "owner"));
  return found;
}

/** The Plan and billing tab, with its ?billing= notice: a fixed place, never one the form names. */
function billingPath(slug: string, notice?: string): string {
  return `/w/${encodeURIComponent(slug)}/settings/billing${notice ? `?billing=${notice}` : ""}`;
}

/** The same tab as an absolute address, for Stripe to send the owner back to. */
function billingUrl(slug: string, notice?: string): string {
  return `${appUrl()}${billingPath(slug, notice)}`;
}

/** The task the limit interrupted, when the form carries one that is safe to return to. */
function resumeOf(form: FormData): { what: string; resume: string } | null {
  const resume = safeResume(form.get("resume"));
  const what = cleanWhat(form.get("what"));
  return resume && what ? { what, resume } : null;
}

/** Start Stripe Checkout for a card-paid plan, billed monthly or yearly. */
export async function startCheckoutAction(slug: string, form: FormData): Promise<void> {
  const plan = form.get("plan");
  if (typeof plan !== "string" || !(PAID_PLANS as readonly string[]).includes(plan)) {
    redirect(billingPath(slug, "bad-plan"));
  }
  const interval = form.get("interval");
  if (typeof interval !== "string" || !(BILLING_INTERVALS as readonly string[]).includes(interval)) {
    redirect(billingPath(slug, "bad-interval"));
  }
  const { ws, billing, email } = await ownerContext(slug);
  if (hasRunningSubscription(billing)) redirect(billingPath(slug, "already"));
  let url: string;
  try {
    const stripe = stripeFromEnv();
    const price = await stripe.priceByLookupKey(lookupKey(plan as PaidPlan, interval as BillingInterval));
    const session = await stripe.createCheckoutSession({
      workspaceId: ws.id,
      priceId: price.id,
      customerId: billing?.customerId ?? null,
      email,
      // What the reader was doing when the Free plan's limit stopped it, so the billing tab can offer to resume it (K-940).
      successUrl: billingUrl(ws.slug, "started") + resumeQuery(resumeOf(form)),
      cancelUrl: billingUrl(ws.slug, "canceled"),
    });
    url = session.url;
  } catch (error) {
    console.error("stripe checkout failed:", error instanceof Error ? error.message : error);
    redirect(billingPath(slug, "error"));
  }
  redirect(url);
}

/** Open the Stripe customer portal: change plan, update the card, cancel, see invoices. */
export async function openPortalAction(slug: string): Promise<void> {
  const { ws, billing } = await ownerContext(slug);
  if (!billing) redirect(billingPath(slug, "none"));
  let url: string;
  try {
    const session = await stripeFromEnv().createPortalSession({
      customerId: billing.customerId,
      returnUrl: billingUrl(ws.slug),
    });
    url = session.url;
  } catch (error) {
    console.error("stripe portal failed:", error instanceof Error ? error.message : error);
    redirect(billingPath(slug, "error"));
  }
  redirect(url);
}
