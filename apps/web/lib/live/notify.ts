// The action side of live sync (K-438, decision 0496). A server action wraps its inWorkspace work
// with `live.bind(...)`, which only notes the workspace and user, and once the transaction has
// committed calls `live.send(kind, ids)`: one small notice to the workspace's Durable Object,
// which passes it to the other open tabs. The send never delays the action's answer (it runs in
// waitUntil) and never fails it: without the binding (`next dev`, tests) or on any error it does
// nothing, and the page works as it did before live sync.
import { asUser, type WorkspaceTx } from "@/lib/db";
import { cleanTab, notice, TAB_HEADER, type Audience, type Envelope, type NoticeKind } from "./notice";

/** The Durable Object binding wrangler.jsonc declares. */
export const LIVE_BINDING = "WORKSPACE_LIVE";

type Stub = { fetch(url: string, init: RequestInit): Promise<Response> };
type Namespace = { idFromName(name: string): unknown; get(id: unknown): Stub };

/** Delivers one envelope to one workspace's object. Tests replace it with setLiveSender. */
export type LiveSender = (workspaceId: string, envelope: Envelope) => Promise<void>;

async function binding(): Promise<{ ns: Namespace; ctx: { waitUntil(p: Promise<unknown>): void } } | null> {
  try {
    const { getCloudflareContext } = await import("@opennextjs/cloudflare");
    const { env, ctx } = await getCloudflareContext({ async: true });
    const ns = (env as unknown as Record<string, unknown>)[LIVE_BINDING] as Namespace | undefined;
    return ns ? { ns, ctx } : null;
  } catch {
    return null;
  }
}

async function cloudflareSender(workspaceId: string, envelope: Envelope): Promise<void> {
  const bound = await binding();
  if (!bound) return;
  const stub = bound.ns.get(bound.ns.idFromName(workspaceId));
  const sent = stub
    .fetch("https://live/notify", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(envelope),
    })
    .then(() => undefined)
    .catch(() => undefined);
  bound.ctx.waitUntil(sent);
}

let custom: LiveSender | null = null;

/** Tests only: where notices go (null puts back the Durable Object). */
export function setLiveSender(next: LiveSender | null): void {
  custom = next;
}

const sender: LiveSender = (workspaceId, envelope) => (custom ?? cloudflareSender)(workspaceId, envelope);

/** The acting tab's id, from the header its server action request carries (client.ts). */
async function actorTab(): Promise<string | null> {
  try {
    const { headers } = await import("next/headers");
    return cleanTab((await headers()).get(TAB_HEADER));
  } catch {
    return null;
  }
}

async function deliver(workspaceId: string, kind: NoticeKind, ids: readonly unknown[], audience: Audience): Promise<void> {
  try {
    await sender(workspaceId, { ...notice(kind, ids, await actorTab()), audience });
  } catch {
    // Live sync is a convenience: a failed notice leaves the other tabs to their focus refresh.
  }
}

/** Who gets a notice: members, members and one client's guests, or only the acting user. */
export type Scope = "members" | "self" | { client: string | null | undefined };

export class Live {
  private ws: { id: string; userId: string } | null = null;

  /** Wraps the work given to inWorkspace, noting which workspace and user it ran as. */
  bind<T>(fn: (tx: WorkspaceTx) => Promise<T>): (tx: WorkspaceTx) => Promise<T> {
    return (tx) => {
      this.ws = { id: tx.ws.id, userId: tx.ws.userId };
      return fn(tx);
    };
  }

  /** For work done outside inWorkspace (accepting an invitation): the workspace it changed. */
  at(workspaceId: string, userId: string): this {
    this.ws = { id: workspaceId, userId };
    return this;
  }

  /** After the commit: tell the workspace's other tabs what changed. Does nothing if no work ran. */
  async send(kind: NoticeKind, ids: readonly unknown[] = [], scope: Scope = "members"): Promise<void> {
    if (!this.ws) return;
    const audience: Audience =
      scope === "self"
        ? { to: "self", user: this.ws.userId }
        : scope === "members" || !scope.client
          ? { to: "members" }
          : { to: "client", client: scope.client };
    await deliver(this.ws.id, kind, ids, audience);
  }
}

export function live(): Live {
  return new Live();
}

/**
 * A change to the user's own account rather than one workspace (the alert bell): the notice goes
 * to the user's own tabs in every workspace they belong to. A caller that already read those
 * workspaces passes their ids, and no connection is opened here (decision 0824).
 */
export async function sendToSelf(userId: string, kind: NoticeKind, workspaceIds?: readonly string[]): Promise<void> {
  try {
    // No binding (`next dev`, tests): skip the membership read too.
    if (!custom && !(await binding())) return;
    const ids =
      workspaceIds ??
      (await asUser(
        userId,
        async (_db, client) =>
          (await client.query<{ id: string }>("select workspace_id as id from app.memberships where user_id = $1", [userId])).rows.map((r) => r.id),
        { readOnly: true },
      ));
    await Promise.all(ids.map((id) => deliver(id, kind, [], { to: "self", user: userId })));
  } catch {
    // As in deliver: the other tabs catch up on focus.
  }
}
