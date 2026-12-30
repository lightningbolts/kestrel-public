// Domain joining (F-35, docs/decisions/0129-domain-joining.md). An owner or admin turns it on for
// the domain of their own verified email; anyone signed in whose verified email is at that domain
// may then join as a viewer. The verified email always comes from Click's Auth server
// (verifiedAccount in lib/auth.ts), never from the browser, and the SQL functions check it is the
// caller's own email again.
import { canInvite } from "@/lib/billing/plans";
import { asUser, type TxOptions, type WorkspaceTx } from "@/lib/db";
import { LimitReached } from "@/lib/data/limits";

/**
 * Public mail services, refused for domain joining: anyone can get an address there, so turning
 * it on would open the workspace to everyone. A short list of the big providers (decision 0129).
 */
export const PUBLIC_MAIL_DOMAINS: ReadonlySet<string> = new Set([
  "gmail.com",
  "googlemail.com",
  "outlook.com",
  "hotmail.com",
  "live.com",
  "msn.com",
  "yahoo.com",
  "ymail.com",
  "aol.com",
  "icloud.com",
  "me.com",
  "mac.com",
  "proton.me",
  "protonmail.com",
  "pm.me",
  "gmx.com",
  "gmx.net",
  "mail.com",
  "zoho.com",
  "yandex.com",
  "fastmail.com",
  "hey.com",
  "comcast.net",
  "att.net",
  "verizon.net",
]);

// Copy from Gemini Neon, word for word.
export const DOMAIN_COPY = {
  heading: "Join by email domain",
  label: "Allow anyone with a verified @{domain} email to join without an invitation",
  help: "People join as viewers and an admin can change their role later; each person who joins takes a seat on the Team plan.",
  unverified: "Verify your email address to turn this on.",
  publicDomain: "{domain} is a public email service and cannot be used here.",
  plan: "This plan does not include joining by email domain. Owners can upgrade to the Team or Firm plan under Plan and billing.",
  save: "Save",
  enabled: "Joining by email domain turned on for {domain}",
  disabled: "Joining by email domain turned off",
  status: "Open to verified {domain} email addresses.",
  pickerHeading: "Workspaces you can join",
  pickerNote: "These workspaces are open to your verified {domain} email address. You will join as a viewer.",
  join: "Join {workspace}",
  full: "This workspace has used every seat on its plan. Ask an owner or admin to free a seat or add more.",
  closed: "This workspace is no longer open to your email domain. Ask an owner or admin for an invitation.",
  notVerified: "Your email address is not verified. Verify it before joining.",
} as const;

export function fill(text: string, values: Record<string, string>): string {
  return text.replace(/\{(\w+)\}/g, (m, k: string) => values[k] ?? m);
}

/** The lower-case domain of an email address, or "" when it has none. */
export function domainOf(email: string): string {
  const at = email.lastIndexOf("@");
  return at < 0 ? "" : email.slice(at + 1).trim().toLowerCase();
}

export function isPublicMailDomain(domain: string): boolean {
  return PUBLIC_MAIL_DOMAINS.has(domain.toLowerCase());
}

/** Why this admin cannot turn domain joining on, or null when they can. */
export function enableBlocker(plan: WorkspaceTx["ws"]["plan"], verifiedEmail: string | null): string | null {
  if (!canInvite(plan)) return DOMAIN_COPY.plan;
  if (!verifiedEmail || !domainOf(verifiedEmail)) return DOMAIN_COPY.unverified;
  const domain = domainOf(verifiedEmail);
  if (isPublicMailDomain(domain)) return fill(DOMAIN_COPY.publicDomain, { domain });
  return null;
}

/** The domain this workspace is open to, or null. Owners and admins only (domains_manage). */
export async function domainJoining(tx: WorkspaceTx): Promise<string | null> {
  const { rows } = await tx.client.query<{ domain: string }>(
    "select domain from app.workspace_domains where workspace_id = $1 order by domain limit 1",
    [tx.ws.id],
  );
  return rows[0]?.domain ?? null;
}

/**
 * Open the workspace to the domain of the admin's own verified email. Replaces any other domain,
 * so a workspace is open to one domain at a time. Throws LimitReached with the note to show.
 */
export async function enableDomainJoining(tx: WorkspaceTx, verifiedEmail: string | null): Promise<string> {
  if (!tx.ws.canManage) throw new Error("Your role does not allow this change.");
  const blocker = enableBlocker(tx.ws.plan, verifiedEmail);
  if (blocker) throw new LimitReached(blocker);
  const domain = domainOf(verifiedEmail!);
  const removed = await tx.client.query<{ domain: string }>(
    "delete from app.workspace_domains where workspace_id = $1 and domain <> $2 returning domain",
    [tx.ws.id, domain],
  );
  const added = await tx.client.query(
    `insert into app.workspace_domains (workspace_id, domain, join_role, verified_at)
     values ($1, $2, 'viewer', now()) on conflict (workspace_id, domain) do nothing`,
    [tx.ws.id, domain],
  );
  if (added.rowCount || removed.rowCount) {
    await tx.audit({
      action: "domain.enabled",
      targetType: "workspace_domain",
      targetId: domain,
      before: removed.rows.length ? { domains: removed.rows.map((r) => r.domain) } : null,
      after: { domain, joinRole: "viewer" },
    });
  }
  return domain;
}

/** Close the workspace to every domain. */
export async function disableDomainJoining(tx: WorkspaceTx): Promise<void> {
  if (!tx.ws.canManage) throw new Error("Your role does not allow this change.");
  const { rows } = await tx.client.query<{ domain: string }>(
    "delete from app.workspace_domains where workspace_id = $1 returning domain",
    [tx.ws.id],
  );
  for (const r of rows) {
    await tx.audit({ action: "domain.disabled", targetType: "workspace_domain", targetId: r.domain, before: { domain: r.domain } });
  }
}

export type Joinable = { id: string; name: string; slug: string };

/** The workspaces this user may join with their verified email (app.domain_workspaces). */
export async function joinableWorkspaces(
  userId: string,
  verifiedEmail: string | null,
  options: TxOptions = {},
): Promise<Joinable[]> {
  if (!verifiedEmail) return [];
  return asUser(
    userId,
    async (_db, client) =>
      (
        await client.query<Joinable>("select id, name, slug from app.domain_workspaces($1) order by name", [
          verifiedEmail,
        ])
      ).rows,
    { ...options, readOnly: true },
  );
}

export class JoinRefused extends Error {}

/** Join a workspace as a viewer by domain; returns its slug. Throws JoinRefused with the note to show. */
export async function joinByDomain(
  userId: string,
  workspaceId: string,
  verifiedEmail: string | null,
  options: TxOptions = {},
): Promise<string> {
  if (!verifiedEmail) throw new JoinRefused(DOMAIN_COPY.notVerified);
  try {
    return await asUser(
      userId,
      async (_db, client) => {
        const { rows } = await client.query<{ slug: string }>("select app.join_by_domain($1, $2) as slug", [
          workspaceId,
          verifiedEmail,
        ]);
        return rows[0]!.slug;
      },
      options,
    );
  } catch (error) {
    const text = error instanceof Error ? error.message : "";
    if (/email not verified/.test(text)) throw new JoinRefused(DOMAIN_COPY.notVerified);
    if (/workspace is full/.test(text)) throw new JoinRefused(DOMAIN_COPY.full);
    if (/not open to this domain|already a member|invalid input syntax/.test(text)) throw new JoinRefused(DOMAIN_COPY.closed);
    throw error;
  }
}
