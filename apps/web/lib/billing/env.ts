// Stripe settings from the environment. Keys live in the host's secret store; the repo holds
// only their names in .env.example (AGENTS.md rule 21).
import { stripeApi, type StripeApi } from "./stripe";

type Env = Record<string, string | undefined>;

/**
 * True only on the deployed production Worker. NODE_ENV is "production" in any production build,
 * including `next start` on a laptop, so it cannot tell a deployment from local code. The
 * production Worker alone sets KESTREL_ENV=production, as a Worker variable outside the repo
 * (AGENTS.md section 7, Safety; docs/decisions/0013-k18-stripe-billing.md).
 */
export function liveBillingAllowed(env: Env = process.env): boolean {
  return env.KESTREL_ENV === "production" && env.NODE_ENV === "production";
}

/** The Stripe client for this deployment. Anywhere but the production Worker, test mode only. */
export function stripeFromEnv(env: Env = process.env): StripeApi {
  return stripeApi(env.STRIPE_SECRET_KEY ?? "", { allowLive: liveBillingAllowed(env) });
}

export function webhookSecret(): string {
  return process.env.STRIPE_WEBHOOK_SECRET ?? "";
}

/** The app's own address, for Checkout and portal return links. */
export function appUrl(): string {
  return (process.env.APP_URL ?? "http://localhost:3000").replace(/\/+$/, "");
}
