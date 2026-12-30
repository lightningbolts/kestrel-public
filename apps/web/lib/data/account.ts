// The account page (K-339, decision 0411): who is signed in, their workspaces with role and plan,
// the saved "Open bills in" choice, and how many of their own alerts each workspace holds. One
// read-only transaction as the user: users_read, memberships_read, ws_read and rules_own limit
// every row to the reader's own (AGENTS.md rules 15 and 16), and each query also filters by the
// session user's id.
import type { ClientBase } from "pg";
import { asUser, type TxOptions } from "@/lib/db";
import { parseBillOpen, type BillOpen } from "@/lib/billOpen";
import { currentUserId, hasSession, sessionProfile } from "@/lib/auth";
import { UNREAD_COUNT_SQL } from "@/lib/data/inbox";
import type { Plan, Role } from "@kestrel/schema/app";

export type AccountWorkspace = {
  slug: string;
  name: string;
  plan: Plan;
  role: Role;
  /** The reader's own alerts in this workspace that are on, and that are paused. */
  alertsOn: number;
  alertsPaused: number;
};

export type Account = {
  email: string;
  name: string | null;
  createdAt: Date;
  billOpen: BillOpen;
  /** Custom Kestrel avatar (compressed data URL) or saved URL; null falls back to Click's OAuth photo. */
  avatarUrl: string | null;
  workspaces: AccountWorkspace[];
};

export type NavUser = {
  id: string;
  email: string | null;
  name: string | null;
  avatarUrl: string | null;
  unread: number;
};

/** Validates an avatar URL or compressed data URL before persisting to app.users. */
export function isValidAvatarUrl(value: string): boolean {
  if (value.length > 95_000) return false;
  if (/^data:image\/(webp|jpeg|png);base64,[A-Za-z0-9+/=]+$/.test(value)) return true;
  if (/^https:\/\/\S+$/i.test(value) && value.length <= 2048) return true;
  return false;
}

/** The signed-in reader's account, or null when their row is gone. */
export async function account(userId: string, options: TxOptions = {}): Promise<Account | null> {
  return asUser(
    userId,
    async (_db, client) => {
      const u = await client.query<{
        email: string;
        name: string | null;
        created_at: Date;
        bill_open: string;
        avatar_url: string | null;
      }>(
        "select email::text as email, name, created_at, bill_open, avatar_url from app.users where id = $1 and deleted_at is null",
        [userId],
      );
      const row = u.rows[0];
      if (!row) return null;
      const ws = await client.query<AccountWorkspace>(
        `select w.slug::text as slug, w.name, w.plan, m.role,
                count(r.id) filter (where r.paused_at is null)::int as "alertsOn",
                count(r.id) filter (where r.paused_at is not null)::int as "alertsPaused"
           from app.memberships m
           join app.workspaces w on w.id = m.workspace_id and w.deleted_at is null
           left join app.alert_rules r on r.workspace_id = m.workspace_id and r.user_id = $1
          where m.user_id = $1
          group by w.id, w.slug, w.name, w.plan, m.role
          order by w.name`,
        [userId],
      );
      return {
        email: row.email,
        name: row.name,
        createdAt: row.created_at,
        billOpen: parseBillOpen(row.bill_open),
        avatarUrl: row.avatar_url,
        workspaces: ws.rows,
      };
    },
    { ...options, readOnly: true },
  );
}

/** Compact identity + unread count for the unified top nav bar, in one read-only transaction. */
export async function navUser(userId: string, clickAvatar: string | null = null, options: TxOptions = {}): Promise<NavUser | null> {
  let profile: NavUser | null;
  try {
    profile = await readNavUser(userId, clickAvatar, options);
  } catch {
    // One retry for a transient read failure (a pooled connection reset, say), then fall back.
    profile = await readNavUser(userId, clickAvatar, options).catch(() => null);
  }
  if (profile) return profile;
  // The row is missing (deleted) or the read still failed: fall back to the session's own claims
  // so the nav name and avatar never degrade to "?" while the session is valid (K-887).
  const claims = await sessionProfile();
  return {
    id: userId,
    email: claims.email,
    name: claims.name,
    avatarUrl: clickAvatar ?? claims.avatarUrl,
    unread: 0,
  };
}

/** The one header identity for the public, assistant, and workspace nav bars. */
export type HeaderIdentity = {
  /** The app.users id, or null when only the session claims are available. */
  id: string | null;
  email: string | null;
  name: string | null;
  avatarUrl: string | null;
  unread: number;
};

/**
 * Resolve the signed-in reader's header identity once, from the verified Click session claims
 * merged with the optional app.users profile. A valid session never degrades to a "?" avatar, even
 * when the account read fails or the reader has no resolvable app user yet (K-887, decision 0788).
 * Returns null only when signed out.
 *
 * A known userId (from `requireUserId`, say) may be passed to skip the lookup; it is then resolved
 * from that id rather than from the session again.
 */
export async function headerIdentity(userId?: string | null): Promise<HeaderIdentity | null> {
  if (userId == null) {
    if (!(await hasSession())) return null;
    userId = await currentUserId().catch(() => null);
  }
  const claims = await sessionProfile();
  const profile = userId ? await navUser(userId, claims.avatarUrl).catch(() => null) : null;
  return {
    id: userId,
    email: profile?.email ?? claims.email,
    name: profile?.name ?? claims.name,
    avatarUrl: profile?.avatarUrl ?? claims.avatarUrl,
    unread: profile?.unread ?? 0,
  };
}

/** The header's one row: the reader's profile, saved "Open bills in" choice, and unread alerts. */
export type HeaderRow = {
  email: string | null;
  name: string | null;
  avatarUrl: string | null;
  billOpen: string;
  unread: number;
};

/** The header row on a transaction already open as `userId`, or null when the account is gone. */
export async function headerRowOn(client: ClientBase, userId: string): Promise<HeaderRow | null> {
  const { rows } = await client.query<HeaderRow>(
    `select u.email::text as email, u.name, u.avatar_url as "avatarUrl", u.bill_open as "billOpen",
            (${UNREAD_COUNT_SQL}) as unread
       from app.users u
      where u.id = $1 and u.deleted_at is null`,
    [userId],
  );
  return rows[0] ?? null;
}

/** Persist Click's OAuth photo once so workspace teammates also see it in member lists and Share. */
function backfillAvatar(userId: string, row: HeaderRow, clickAvatar: string | null, options: TxOptions = {}): void {
  if (row.avatarUrl === null && clickAvatar && isValidAvatarUrl(clickAvatar)) {
    void saveAvatar(userId, clickAvatar, options).catch(() => undefined);
  }
}

/**
 * The header identity from a row the caller already read (the workspace layout, decision 0824):
 * the session claims fill what the row lacks, as in headerIdentity. Call it after the transaction
 * has ended, because the photo backfill opens its own connection.
 */
export async function headerIdentityFrom(userId: string, row: HeaderRow | null): Promise<HeaderIdentity> {
  const claims = await sessionProfile();
  if (row) backfillAvatar(userId, row, claims.avatarUrl);
  return {
    id: userId,
    email: row?.email ?? claims.email,
    name: row?.name ?? claims.name,
    avatarUrl: row?.avatarUrl ?? claims.avatarUrl,
    unread: row?.unread ?? 0,
  };
}

async function readNavUser(userId: string, clickAvatar: string | null, options: TxOptions): Promise<NavUser | null> {
  return asUser(
    userId,
    async (_db, client) => {
      const row = await headerRowOn(client, userId);
      if (!row) return null;
      backfillAvatar(userId, row, clickAvatar, options);
      return {
        id: userId,
        email: row.email,
        name: row.name,
        avatarUrl: row.avatarUrl ?? clickAvatar,
        unread: row.unread,
      };
    },
    { ...options, readOnly: true },
  );
}

/** Save or clear the signed-in reader's custom profile picture (users_self policy). */
export async function saveAvatar(userId: string, avatarUrl: string | null, options: TxOptions = {}): Promise<void> {
  if (avatarUrl !== null && !isValidAvatarUrl(avatarUrl)) {
    throw new Error("Invalid avatar image.");
  }
  await asUser(
    userId,
    async (_db, client) => {
      await client.query("update app.users set avatar_url = $2 where id = $1 and deleted_at is null", [userId, avatarUrl]);
    },
    options,
  );
}
