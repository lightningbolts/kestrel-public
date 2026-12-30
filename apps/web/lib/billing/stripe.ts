// A small Stripe REST client over fetch (docs/decisions/0013-k18-stripe-billing.md).
//
// The `stripe` npm package is about 18 MB unpacked, over the 1 MB limit in AGENTS.md, so Kestrel
// calls the few endpoints it needs with fetch. Every call goes through the `fetch` passed in, so
// tests swap in a fake HTTP layer and never reach Stripe.
//
// This file imports nothing from the app, so scripts/pilot-invoice.ts can run it under plain
// Node with type stripping.

/** The API version every request asks for. Set the webhook endpoint to the same version. */
export const STRIPE_API_VERSION = "2025-03-31.basil";

export type Fetch = (input: string, init: RequestInit) => Promise<Response>;

export type StripeProduct = { id: string; metadata?: Record<string, string> | null };

export type StripePrice = {
  id: string;
  lookup_key: string | null;
  /** Kestrel sets `kestrel_plan` on every price, so a price keeps its plan after its lookup key moves. */
  metadata?: Record<string, string> | null;
  /** A product id, or the product itself when the request expands it. */
  product?: string | StripeProduct | null;
  unit_amount: number | null;
  currency: string;
  recurring: { interval: string } | null;
};

export type StripeSubscriptionItem = {
  id: string;
  quantity?: number | null;
  price: StripePrice;
  /** Moved here from the subscription in API version 2025-03-31.basil. */
  current_period_end?: number | null;
};

export type StripeSubscription = {
  id: string;
  object: "subscription";
  customer: string | { id: string };
  status:
    | "incomplete"
    | "incomplete_expired"
    | "trialing"
    | "active"
    | "past_due"
    | "canceled"
    | "unpaid"
    | "paused";
  collection_method: "charge_automatically" | "send_invoice";
  cancel_at_period_end: boolean;
  /** Present in API versions before 2025-03-31.basil. */
  current_period_end?: number | null;
  ended_at?: number | null;
  metadata: Record<string, string>;
  items: { data: StripeSubscriptionItem[] };
};

export type StripeEvent = {
  id: string;
  object: "event";
  type: string;
  created: number;
  livemode: boolean;
  data: { object: Record<string, unknown> & { id: string; object: string } };
};

export class StripeError extends Error {
  // A plain field, not a parameter property: Node's type stripping cannot run those.
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

/** Stripe's form encoding: nested keys as a[b][c], arrays as a[0][b]. */
export function formEncode(params: Record<string, unknown>): string {
  const out = new URLSearchParams();
  const walk = (prefix: string, value: unknown) => {
    if (value === undefined || value === null) return;
    if (Array.isArray(value)) value.forEach((v, i) => walk(`${prefix}[${i}]`, v));
    else if (typeof value === "object") {
      for (const [k, v] of Object.entries(value)) walk(prefix ? `${prefix}[${k}]` : k, v);
    } else out.append(prefix, String(value));
  };
  walk("", params);
  return out.toString();
}

export type StripeApi = ReturnType<typeof stripeApi>;

/**
 * A client for one secret key. A live key (sk_live_ or rk_live_) is refused unless `allowLive`
 * is set, so local code and tests can only reach test mode (AGENTS.md section 7, Safety).
 */
export function stripeApi(secretKey: string, options: { fetch?: Fetch; allowLive?: boolean } = {}) {
  if (!secretKey) throw new Error("STRIPE_SECRET_KEY is not set (see .env.example)");
  if (/^(sk|rk)_live_/.test(secretKey) && !options.allowLive) {
    throw new Error("A live Stripe key is allowed only in a deployed production environment.");
  }
  const doFetch: Fetch = options.fetch ?? ((input, init) => fetch(input, init));

  async function call<T>(
    method: "GET" | "POST" | "DELETE",
    path: string,
    params: Record<string, unknown> = {},
    idempotencyKey?: string,
  ): Promise<T> {
    const body = formEncode(params);
    const inQuery = method !== "POST";
    const url = `https://api.stripe.com/v1${path}${inQuery && body ? `?${body}` : ""}`;
    const res = await doFetch(url, {
      method,
      headers: {
        authorization: `Bearer ${secretKey}`,
        "stripe-version": STRIPE_API_VERSION,
        ...(method === "POST" ? { "content-type": "application/x-www-form-urlencoded" } : {}),
        ...(idempotencyKey ? { "idempotency-key": idempotencyKey } : {}),
      },
      body: inQuery ? undefined : body,
    });
    const json = (await res.json().catch(() => ({}))) as { error?: { message?: string } };
    if (!res.ok) throw new StripeError(json.error?.message ?? `Stripe returned ${res.status}`, res.status);
    return json as T;
  }

  return {
    /** The active price with this lookup key (kestrel_team_monthly, kestrel_firm_yearly). */
    async priceByLookupKey(lookupKey: string): Promise<StripePrice> {
      const list = await call<{ data: StripePrice[] }>("GET", "/prices", {
        lookup_keys: [lookupKey],
        active: true,
        limit: 1,
      });
      const price = list.data[0];
      if (!price) throw new StripeError(`No active Stripe price has the lookup key ${lookupKey}.`, 404);
      return price;
    },

    /** The subscription, with each item's product expanded so its `kestrel_plan` metadata is readable. */
    retrieveSubscription(id: string): Promise<StripeSubscription> {
      return call("GET", `/subscriptions/${encodeURIComponent(id)}`, { expand: ["items.data.price.product"] });
    },

    /**
     * Cancel a subscription at once. The idempotency key makes a retried call a no-op at Stripe.
     * Used only by the webhook, for a second subscription that would bill one workspace twice.
     */
    cancelSubscription(id: string): Promise<StripeSubscription> {
      return call("DELETE", `/subscriptions/${encodeURIComponent(id)}`, {}, `kestrel-cancel-duplicate-${id}`);
    },

    /** A hosted Checkout page for a new card-paid subscription. */
    createCheckoutSession(params: {
      workspaceId: string;
      priceId: string;
      customerId: string | null;
      email: string | null;
      successUrl: string;
      cancelUrl: string;
    }): Promise<{ id: string; url: string }> {
      return call("POST", "/checkout/sessions", {
        mode: "subscription",
        line_items: [{ price: params.priceId, quantity: 1 }],
        client_reference_id: params.workspaceId,
        metadata: { workspace_id: params.workspaceId },
        subscription_data: { metadata: { workspace_id: params.workspaceId } },
        // Subscription mode always creates a customer when none is given.
        ...(params.customerId ? { customer: params.customerId } : { customer_email: params.email ?? undefined }),
        success_url: params.successUrl,
        cancel_url: params.cancelUrl,
      });
    },

    /** The customer portal: change plan, update the card, cancel, download invoices. */
    createPortalSession(params: { customerId: string; returnUrl: string }): Promise<{ id: string; url: string }> {
      return call("POST", "/billing_portal/sessions", {
        customer: params.customerId,
        return_url: params.returnUrl,
      });
    },

    createCustomer(params: { email: string; name: string; workspaceId: string }): Promise<{ id: string }> {
      return call("POST", "/customers", {
        email: params.email,
        name: params.name,
        metadata: { workspace_id: params.workspaceId },
      });
    },

    /**
     * A subscription paid by invoice (Stripe Invoicing), for pilots. Stripe emails the invoice
     * with `daysUntilDue` payment terms and sends a new one each period.
     */
    createInvoicedSubscription(params: {
      customerId: string;
      priceId: string;
      workspaceId: string;
      daysUntilDue: number;
    }): Promise<StripeSubscription> {
      return call("POST", "/subscriptions", {
        customer: params.customerId,
        items: [{ price: params.priceId, quantity: 1 }],
        collection_method: "send_invoice",
        days_until_due: params.daysUntilDue,
        metadata: { workspace_id: params.workspaceId },
      });
    },
  };
}
