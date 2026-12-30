// Members, roles, invitations, and clients (spec section 6; design spec section 7, Share dialog).
// Row-level security already limits these writes to owners and admins; the checks here give
// readable errors and add two rules of their own (docs/decisions/0006): an admin cannot change
// or remove an owner, and the last owner cannot leave or lose the role.
import { createHash, randomBytes } from "node:crypto";
import type { WorkspaceTx } from "@/lib/db";
import { INVITE_ROLES, type InviteRole, type Role } from "@kestrel/schema/app";
import { sendEmail } from "@/lib/email";
import { ROLE_HELP } from "@/lib/data/menu";

export type Member = {
  userId: string;
  name: string | null;
  email: string;
  avatarUrl?: string | null;
  role: Role;
  clientName: string | null;
  joinedAt: Date;
};

export async function members(tx: WorkspaceTx): Promise<Member[]> {
  return (
    await tx.client.query<Member>(
      `select m.user_id as "userId", u.name, u.email, u.avatar_url as "avatarUrl", m.role, c.name as "clientName",
              m.joined_at as "joinedAt"
         from app.memberships m
         join app.users u on u.id = m.user_id
         left join app.clients c on c.id = m.client_id
        where m.workspace_id = $1
        order by array_position(array['owner','admin','editor','viewer','guest'], m.role), u.name`,
      [tx.ws.id],
    )
  ).rows;
}

export type Pending = {
  id: string;
  email: string;
  role: InviteRole;
  clientName: string | null;
  createdAt: Date;
  expiresAt: Date;
};

export async function pendingInvitations(tx: WorkspaceTx): Promise<Pending[]> {
  if (!tx.ws.canManage) return [];
  return (
    await tx.client.query<Pending>(
      `select i.id, i.email, i.role, c.name as "clientName", i.created_at as "createdAt",
              i.expires_at as "expiresAt"
         from app.invitations i left join app.clients c on c.id = i.client_id
        where i.workspace_id = $1 and i.accepted_at is null
        order by i.created_at desc`,
      [tx.ws.id],
    )
  ).rows;
}

const EMAIL = /^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/;

export function splitAddresses(text: string): string[] {
  return [...new Set(text.split(/[\s,;]+/).map((s) => s.trim().toLowerCase()).filter(Boolean))];
}

/** A random 32-byte token for the link, and the SHA-256 hash that is stored (spec section 6). */
export function newToken(): { token: string; hash: Buffer } {
  const raw = randomBytes(32);
  return { token: raw.toString("base64url"), hash: createHash("sha256").update(raw).digest() };
}

/** The raw token bytes from the link, or null for a malformed one. */
export function tokenBytes(token: string): Buffer | null {
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) return null;
  const raw = Buffer.from(token, "base64url");
  return raw.length === 32 ? raw : null;
}

function appUrl(): string {
  return (process.env.APP_URL ?? "http://localhost:3000").replace(/\/$/, "");
}

export type InviteResult = { sent: string[]; failed: { email: string; reason: string }[] };

export async function invite(
  tx: WorkspaceTx,
  input: { addresses: string; role: string; clientId: string | null; note: string | null },
): Promise<InviteResult> {
  if (!tx.ws.canManage) throw new Error("Only owners and admins can invite people.");
  const role = input.role as InviteRole;
  if (!(INVITE_ROLES as readonly string[]).includes(role)) throw new Error("Choose a role.");
  const clientId = role === "guest" ? input.clientId : null;
  if (role === "guest") {
    const ok = clientId
      ? await tx.client.query("select 1 from app.clients where workspace_id = $1 and id = $2", [
          tx.ws.id,
          clientId,
        ])
      : null;
    if (!ok?.rowCount) throw new Error("Choose the client folder this guest may read.");
  }
  const result: InviteResult = { sent: [], failed: [] };
  const addresses = splitAddresses(input.addresses);
  if (addresses.length === 0) throw new Error("Enter at least one email address.");
  const valid = addresses.filter((a) => {
    if (EMAIL.test(a)) return true;
    result.failed.push({ email: a, reason: "Check this address" });
    return false;
  });
  const existing = await tx.client.query<{ email: string }>(
    `select u.email from app.memberships m join app.users u on u.id = m.user_id
      where m.workspace_id = $1 and u.email = any($2::citext[])`,
    [tx.ws.id, valid],
  );
  const members = new Set(existing.rows.map((r) => r.email.toLowerCase()));
  const open = await tx.client.query<{ email: string }>(
    `select email from app.invitations
      where workspace_id = $1 and accepted_at is null and email = any($2::citext[])`,
    [tx.ws.id, valid],
  );
  const invited = new Set(open.rows.map((r) => r.email.toLowerCase()));
  const inviter = await tx.client.query<{ name: string | null; email: string }>(
    "select name, email from app.users where id = $1",
    [tx.ws.userId],
  );
  const from = inviter.rows[0]?.name ?? inviter.rows[0]?.email ?? "A colleague";
  for (const email of valid) {
    if (members.has(email)) {
      result.failed.push({ email, reason: "Already has access" });
      continue;
    }
    if (invited.has(email)) {
      result.failed.push({ email, reason: "Already invited; use Resend below" });
      continue;
    }
    // One savepoint per address: when an email fails, only that address's invitation is undone.
    // The ones already emailed stay saved, so their links keep working.
    await tx.client.query("savepoint invite_one");
    try {
      const { token, hash } = newToken();
      const { rows } = await tx.client.query<{ id: string }>(
        `insert into app.invitations (workspace_id, email, role, client_id, note, token_hash, invited_by)
         values ($1, $2, $3, $4, $5, $6, $7) returning id`,
        [tx.ws.id, email, role, clientId, input.note || null, hash, tx.ws.userId],
      );
      await tx.audit({
        action: "invitation.sent",
        targetType: "invitation",
        targetId: rows[0]!.id,
        after: { email, role, clientId },
      });
      await sendInvitation(email, from, tx.ws.name, role, input.note, token);
      await tx.client.query("release savepoint invite_one");
      result.sent.push(email);
    } catch {
      await tx.client.query("rollback to savepoint invite_one");
      result.failed.push({ email, reason: "The email did not send; try again" });
    }
  }
  return result;
}

async function sendInvitation(
  to: string,
  from: string,
  workspace: string,
  role: InviteRole,
  note: string | null,
  token: string,
) {
  const lines = [
    `${from} invited you to join ${workspace} on Kestrel as ${ROLE_HELP[role]?.name.toLowerCase()}.`,
    note ? `\n"${note}"\n` : "",
    `Accept or decline: ${appUrl()}/invite/${token}`,
    "",
    "The link expires in 14 days.",
  ];
  await sendEmail({ to, subject: `Join ${workspace} on Kestrel`, text: lines.join("\n") });
}

export async function resendInvitation(tx: WorkspaceTx, id: string): Promise<void> {
  const { token, hash } = newToken();
  const { rows } = await tx.client.query<{ email: string; role: InviteRole; note: string | null }>(
    `update app.invitations set token_hash = $3, expires_at = now() + interval '14 days'
      where workspace_id = $1 and id = $2 and accepted_at is null
      returning email, role, note`,
    [tx.ws.id, id, hash],
  );
  const inv = rows[0];
  if (!inv) throw new Error("That invitation is no longer open.");
  const me = await tx.client.query<{ name: string | null; email: string }>(
    "select name, email from app.users where id = $1",
    [tx.ws.userId],
  );
  await tx.audit({ action: "invitation.resent", targetType: "invitation", targetId: id });
  await sendInvitation(inv.email, me.rows[0]?.name ?? me.rows[0]!.email, tx.ws.name, inv.role, inv.note, token);
}

/** Revoking deletes the row, so the link stops working at once (spec section 6). */
export async function revokeInvitation(tx: WorkspaceTx, id: string): Promise<void> {
  const { rows } = await tx.client.query<{ email: string }>(
    "delete from app.invitations where workspace_id = $1 and id = $2 and accepted_at is null returning email",
    [tx.ws.id, id],
  );
  if (!rows[0]) throw new Error("That invitation is no longer open.");
  await tx.audit({ action: "invitation.revoked", targetType: "invitation", targetId: id, before: rows[0] });
}

async function memberRole(tx: WorkspaceTx, userId: string): Promise<Role | null> {
  const { rows } = await tx.client.query<{ role: Role }>(
    "select role from app.memberships where workspace_id = $1 and user_id = $2 for update",
    [tx.ws.id, userId],
  );
  return rows[0]?.role ?? null;
}

async function ownerCount(tx: WorkspaceTx): Promise<number> {
  const { rows } = await tx.client.query<{ n: number }>(
    "select count(*)::int as n from app.memberships where workspace_id = $1 and role = 'owner'",
    [tx.ws.id],
  );
  return rows[0]?.n ?? 0;
}

export const MEMBER_ROLES = ["owner", "admin", "editor", "viewer"] as const;

export async function changeRole(tx: WorkspaceTx, userId: string, role: string): Promise<void> {
  if (!tx.ws.canManage) throw new Error("Only owners and admins can change roles.");
  if (userId === tx.ws.userId) throw new Error("You cannot change your own role.");
  if (!(MEMBER_ROLES as readonly string[]).includes(role)) throw new Error("Choose a role.");
  const current = await memberRole(tx, userId);
  if (!current) throw new Error("That person is not a member.");
  if (current === "guest") throw new Error("A client guest's role is set by invitation.");
  if ((current === "owner" || role === "owner") && tx.ws.role !== "owner") {
    throw new Error("Only an owner can change an owner or make someone an owner.");
  }
  if (current === "owner" && role !== "owner" && (await ownerCount(tx)) <= 1) {
    throw new Error("A workspace needs at least one owner.");
  }
  if (current === role) return;
  await tx.client.query(
    "update app.memberships set role = $3 where workspace_id = $1 and user_id = $2",
    [tx.ws.id, userId, role],
  );
  await tx.audit({
    action: "member.role_changed",
    targetType: "membership",
    targetId: userId,
    before: { role: current },
    after: { role },
  });
}

export async function removeMember(tx: WorkspaceTx, userId: string): Promise<void> {
  if (!tx.ws.canManage) throw new Error("Only owners and admins can remove members.");
  if (userId === tx.ws.userId) throw new Error("You cannot remove yourself here.");
  const current = await memberRole(tx, userId);
  if (!current) throw new Error("That person is not a member.");
  if (current === "owner" && tx.ws.role !== "owner") throw new Error("Only an owner can remove an owner.");
  if (current === "owner" && (await ownerCount(tx)) <= 1) {
    throw new Error("A workspace needs at least one owner.");
  }
  await tx.client.query("delete from app.memberships where workspace_id = $1 and user_id = $2", [
    tx.ws.id,
    userId,
  ]);
  await tx.audit({
    action: "member.removed",
    targetType: "membership",
    targetId: userId,
    before: { role: current },
  });
}

export async function addClient(tx: WorkspaceTx, name: string): Promise<string> {
  if (!tx.ws.canManage) throw new Error("Only owners and admins can add clients.");
  const trimmed = name.trim();
  if (!trimmed) throw new Error("Enter the client's name.");
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.clients (workspace_id, name) values ($1, $2)
     on conflict (workspace_id, name) do nothing returning id`,
    [tx.ws.id, trimmed],
  );
  if (!rows[0]) throw new Error(`A client named ${trimmed} already exists.`);
  await tx.audit({ action: "client.added", targetType: "client", targetId: rows[0].id, after: { name: trimmed } });
  return rows[0].id;
}

export async function clients(tx: WorkspaceTx) {
  return (
    await tx.client.query<{ id: string; name: string }>(
      "select id, name from app.clients where workspace_id = $1 and archived_at is null order by name",
      [tx.ws.id],
    )
  ).rows;
}
