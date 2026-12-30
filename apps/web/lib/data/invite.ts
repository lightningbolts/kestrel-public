// The invitation page reads one invitation by its token, before the reader is a member.
import { asUser, type TxOptions } from "@/lib/db";
import { tokenBytes } from "@/lib/data/members";

export type Preview = {
  workspaceName: string;
  plan: string;
  inviterName: string | null;
  inviterEmail: string;
  role: string;
  clientName: string | null;
  note: string | null;
  email: string;
  invitedAt: Date;
  expiresAt: Date;
  billCount: number;
};

export async function previewInvitation(token: string, options: TxOptions = {}): Promise<Preview | null> {
  const raw = tokenBytes(token);
  if (!raw) return null;
  return asUser(
    null,
    async (_db, client) => {
      const { rows } = await client.query<Preview>(
        `select workspace_name as "workspaceName", plan, inviter_name as "inviterName",
                inviter_email as "inviterEmail", role, client_name as "clientName", note, email,
                invited_at as "invitedAt", expires_at as "expiresAt", bill_count::int as "billCount"
           from app.invitation_preview($1)`,
        [raw],
      );
      return rows[0] ?? null;
    },
    { ...options, readOnly: true },
  );
}

/** Accept as `userId`; returns the workspace slug. */
export async function acceptInvitation(userId: string, token: string, options: TxOptions = {}): Promise<string> {
  const raw = tokenBytes(token);
  if (!raw) throw new Error("invitation not valid");
  return asUser(
    userId,
    async (_db, client) => {
      const ws = await client.query<{ id: string }>("select app.accept_invitation($1) as id", [raw]);
      const row = await client.query<{ slug: string }>("select slug from app.workspaces where id = $1", [
        ws.rows[0]!.id,
      ]);
      return row.rows[0]!.slug;
    },
    options,
  );
}
