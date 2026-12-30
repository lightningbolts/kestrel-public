// Public-tier limits (technical spec pricing table: one watchlist of 25 bills; decision 0040).
// The server actions check them inside the same transaction as the insert, under an advisory
// lock per workspace, so two requests cannot both slip under a limit.
import type { WorkspaceTx } from "@/lib/db";
import { canInvite, hasClients, seatLimit } from "@/lib/billing/plans";
import { PLAN_NAMES } from "@/lib/data/menu";
import { OPEN_ITEMS } from "@/lib/data/openItems";

export const PUBLIC_BILL_LIMIT = 25;
/** Open lists on the Free plan: "1 watchlist" (spec section 11; enforced from K-38, decision 0046). */
export const PUBLIC_LIST_LIMIT = 1;
/** Followed legislators on the Free plan, by the same rule as bills (decision 0040). */
export const PUBLIC_FOLLOW_LIMIT = 25;

export class LimitReached extends Error {
  constructor(message: string) {
    super(message);
  }
}

async function lock(tx: WorkspaceTx, what: string): Promise<void> {
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2))", [`kestrel.${what}:`, tx.ws.id]);
}

/**
 * Throw LimitReached when a Public-tier workspace already tracks 25 bills and these would add
 * more. The advisory lock keeps two requests from both slipping under the limit.
 */
export async function checkBillLimit(
  tx: WorkspaceTx,
  newBillIds: string[],
  newRulemakings: string[] = [],
): Promise<number> {
  if (tx.ws.plan !== "public") return Number.POSITIVE_INFINITY;
  await lock(tx, "track");
  const { rows } = await tx.client.query<{ count: number; present: string[] }>(
    `select count(distinct bill_id)::int as count,
            coalesce(array_agg(distinct bill_id) filter (where bill_id = any($2::uuid[])), '{}') as present
       from ${OPEN_ITEMS} where wi.workspace_id = $1`,
    [tx.ws.id, newBillIds],
  );
  const count = rows[0]?.count ?? 0;
  const present = new Set(rows[0]?.present ?? []);
  const fresh = new Set(newBillIds.filter((b) => !present.has(b)));
  // K-944: followed and listed rules and organizations use the same allowance (decision 0845).
  const others = await tx.client.query<{ count: number; present: number }>(
    `select count(*)::int as count,
            count(*) filter (where kind = 'rulemaking' and target = any($2::text[]))::int as present from (
       select kind, target from app.rule_follows where workspace_id = $1
       union
       select 'rulemaking', i.target from app.watchlist_rules i join app.watchlists w on w.id = i.watchlist_id
        where i.workspace_id = $1 and w.archived_at is null) x`,
    [tx.ws.id, newRulemakings],
  );
  const followed = others.rows[0]?.count ?? 0;
  const room = PUBLIC_BILL_LIMIT - count - followed;
  const adding = fresh.size + new Set(newRulemakings).size - (others.rows[0]?.present ?? 0);
  if (adding > 0 && adding > room) {
    throw new LimitReached(
      `The Free plan tracks up to ${PUBLIC_BILL_LIMIT} bills, and ${tx.ws.name} has ${count}` +
        `${followed > 0 ? `, plus ${followed} followed rules and organizations` : ""}. ` +
        "Stop tracking a bill or upgrade the workspace to add more.",
    );
  }
  return room;
}

/** Throw LimitReached when a Free-plan workspace already follows 25 legislators. */
export async function checkFollowLimit(tx: WorkspaceTx, personId: string): Promise<void> {
  if (tx.ws.plan !== "public") return;
  await lock(tx, "follow");
  const { rows } = await tx.client.query<{ count: number; present: boolean }>(
    `select count(*)::int as count, coalesce(bool_or(person_id = $2), false) as present
       from app.follows where workspace_id = $1`,
    [tx.ws.id, personId],
  );
  const count = rows[0]?.count ?? 0;
  if (!rows[0]?.present && count >= PUBLIC_FOLLOW_LIMIT) {
    throw new LimitReached(
      `The Free plan follows up to ${PUBLIC_FOLLOW_LIMIT} legislators, and ${tx.ws.name} follows ${count}. ` +
        "Unfollow someone or upgrade the workspace to add more.",
    );
  }
}

/**
 * Throw LimitReached when a Free-plan workspace already has its one open list. Archived lists do
 * not count. Called before a person makes a list (the New list form and the first Track);
 * createList itself stays unchecked, like the bill limit and its superuser fixtures (decision 0040).
 */
export async function checkListLimit(tx: WorkspaceTx): Promise<void> {
  if (tx.ws.plan !== "public") return;
  await lockLists(tx);
  const { rows } = await tx.client.query<{ count: number; name: string | null }>(
    `select count(*)::int as count, min(name) as name
       from app.watchlists where workspace_id = $1 and archived_at is null`,
    [tx.ws.id],
  );
  const count = rows[0]?.count ?? 0;
  if (count >= PUBLIC_LIST_LIMIT) {
    const which = count === 1 && rows[0]?.name ? `, ${rows[0].name}` : "";
    throw new LimitReached(
      `The Free plan has one list, and ${tx.ws.name} has ${count === 1 ? "one" : count}${which}. ` +
        "Add bills there, or upgrade the workspace to make more lists.",
    );
  }
}

/** The lock that orders list making in one workspace, so two requests cannot both make one. */
export async function lockLists(tx: WorkspaceTx): Promise<void> {
  await lock(tx, "list");
}

/** The note shown where the Free and Advocate plans would offer invitations (spec section 11). */
export const INVITE_PLAN_NOTE = "This plan has one seat. Owners can upgrade to the Team or Firm plan under Plan and billing to invite people.";
/** The note shown where a plan without clients would offer them (spec section 11). */
export const CLIENTS_PLAN_NOTE = "Clients and client guests require the Firm plan. Owners can upgrade under Plan and billing.";

/**
 * Throw LimitReached when this plan cannot send these invitations (spec section 11): the Free and
 * Advocate plans have one seat, a client guest needs the Firm plan, and the Team plan holds 10
 * people and the Firm plan 50, counting open invitations. A larger seat count on the subscription
 * raises the Firm limit (decision 0856). Called by the invite action, like the other limits here;
 * invite() itself stays unchecked for the superuser fixtures (decision 0040).
 */
export async function checkInviteLimit(tx: WorkspaceTx, role: string, adding: number): Promise<void> {
  if (!canInvite(tx.ws.plan)) throw new LimitReached(INVITE_PLAN_NOTE);
  if (role === "guest" && !hasClients(tx.ws.plan)) throw new LimitReached(CLIENTS_PLAN_NOTE);
  await lock(tx, "invite");
  const { rows } = await tx.client.query<{ count: number; billed: number | null }>(
    `select ((select count(*) from app.memberships where workspace_id = $1)
           + (select count(*) from app.invitations
               where workspace_id = $1 and accepted_at is null and expires_at > now()))::int as count,
            (select seats from app.billing where workspace_id = $1) as billed`,
    [tx.ws.id],
  );
  const used = Number(rows[0]?.count ?? 0);
  const seats = seatLimit(tx.ws.plan, rows[0]?.billed);
  if (used + adding > seats) {
    throw new LimitReached(
      `Not enough seats on the {plan}: {used} of {seats} used by members and open invitations. Revoke an open invitation, remove someone, or {more}.`
        .replace("{plan}", PLAN_NAMES[tx.ws.plan])
        .replace("{seats}", String(seats))
        .replace("{more}", tx.ws.plan === "team" ? "move to the Firm plan" : "talk to us about more seats")
        .replace("{used}", String(used)),
    );
  }
}

/**
 * Throw LimitReached when resending this invitation would break the plan's rules. An expired
 * invitation holds no seat, so resending one needs a free seat, as a new invitation does; an open
 * one already holds its seat. The plan checks of checkInviteLimit apply either way. Called by the
 * resend action before resendInvitation, which stays unchecked like invite().
 */
export async function checkResendLimit(tx: WorkspaceTx, invitationId: string): Promise<void> {
  const { rows } = await tx.client.query<{ role: string; expired: boolean }>(
    `select role, expires_at <= now() as expired from app.invitations
      where workspace_id = $1 and id = $2 and accepted_at is null`,
    [tx.ws.id, invitationId],
  );
  const inv = rows[0];
  if (!inv) return; // resendInvitation says the invitation is no longer open.
  await checkInviteLimit(tx, inv.role, inv.expired ? 1 : 0);
}

/** Throw LimitReached when the plan has no clients (spec section 11). Called by the add-client action. */
export function checkClientsAllowed(tx: WorkspaceTx): void {
  if (!hasClients(tx.ws.plan)) throw new LimitReached(CLIENTS_PLAN_NOTE);
}
