// The workspace menu: every workspace the user belongs to, and invitations waiting for them.
import type { ClientBase } from "pg";
import { asUser, type TxOptions } from "@/lib/db";
import type { Plan, Role } from "@kestrel/schema/app";
import { OPEN_ITEMS } from "@/lib/data/openItems";

export type MenuWorkspace = { slug: string; name: string; plan: Plan; role: Role; billCount: number };

/** Where a workspace opens: its dashboard on Team and Firm, its tracked bills otherwise
 * (decision 0315). `/w/<ws>` stays the All tracked bills list either way. */
export function workspaceHome(slug: string, plan: Plan | string): string {
  return plan === "team" || plan === "firm" ? `/w/${slug}/insights` : `/w/${slug}`;
}
export type PendingInvitation = {
  id: string;
  workspaceName: string;
  role: string;
  clientName: string | null;
  inviterName: string | null;
  invitedAt: Date;
  expiresAt: Date;
};

export type WorkspaceMenu = { workspaces: MenuWorkspace[]; invitations: PendingInvitation[] };

export async function workspaceMenu(userId: string, options: TxOptions = {}): Promise<WorkspaceMenu> {
  return asUser(userId, (_db, client) => workspaceMenuOn(client, userId), { ...options, readOnly: true });
}

/** The same menu on a transaction already open as `userId` (the workspace layout's, decision 0824). */
export async function workspaceMenuOn(client: ClientBase, userId: string): Promise<WorkspaceMenu> {
  const [ws, inv] = await Promise.all([
    client.query<MenuWorkspace>(
      `select w.slug, w.name, w.plan, m.role,
              (select count(distinct wi.bill_id)::int from ${OPEN_ITEMS}
                where wi.workspace_id = w.id) as "billCount"
         from app.workspaces w
         join app.memberships m on m.workspace_id = w.id and m.user_id = $1
        where w.deleted_at is null
        order by w.name`,
      [userId],
    ),
    client.query<PendingInvitation>(
      `select id, workspace_name as "workspaceName", role, client_name as "clientName",
              inviter_name as "inviterName", invited_at as "invitedAt", expires_at as "expiresAt"
         from app.my_invitations()`,
    ),
  ]);
  return { workspaces: ws.rows, invitations: inv.rows };
}

export const ROLE_HELP: Record<string, { name: string; help: string }> = {
  owner: { name: "Owner", help: "Everything, plus billing and removing members" },
  admin: { name: "Admin", help: "Invite and remove members, change roles, manage clients" },
  editor: { name: "Editor", help: "Add bills, set positions, write notes and drafts" },
  viewer: { name: "Viewer", help: "Read everything in the workspace, change nothing" },
  guest: { name: "Client guest", help: "Read one client's folder, its bills, and its reports" },
};

export const PLAN_NAMES: Record<Plan, string> = {
  public: "Free plan",
  advocate: "Advocate plan",
  team: "Team plan",
  firm: "Firm plan",
};
