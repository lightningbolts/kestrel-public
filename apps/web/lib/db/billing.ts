// The billing writer's connection (AGENTS.md rule 20; docs/decisions/0013-k18-stripe-billing.md).
//
// Only the Stripe webhook writes a workspace's plan. It connects as kestrel_billing, a separate
// login role that may update app.workspaces.plan and write app.billing and app.stripe_events.
// The web role (kestrel_web) has no write grant on any of them, so no other code path can change
// a plan even by mistake. kestrel_billing bypasses row-level security, because a webhook has no
// signed-in user; it sets no app.user_id and reads no workspace data beyond the plan.
import type { ClientBase } from "pg";
import { endClient, newClient } from "@/lib/db";
import { resolveConnection } from "@/lib/db/connection";

export type BillingTx = <T>(fn: (client: ClientBase) => Promise<T>) => Promise<T>;

/** Run `fn` in one transaction as kestrel_billing. */
export const asBilling: BillingTx = async (fn) => {
  const client = newClient(await resolveConnection("billing"));
  await client.connect();
  try {
    await client.query("begin");
    const result = await fn(client);
    await client.query("commit");
    return result;
  } catch (error) {
    await client.query("rollback").catch(() => undefined);
    throw error;
  } finally {
    await endClient(client);
  }
};
