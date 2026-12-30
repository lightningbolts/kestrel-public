// Turning off one alert rule from the link in an alert email (spec section 10). The signed
// token (lib/unsubscribe.ts) stands in for the session: it names the rule and its user, and the
// reads and the write run as that user through the shared helper, so row-level security
// (rules_own) and the workspace filter both still apply. The rule is paused, not deleted, so it
// can be turned back on in settings, and the change is audited. Decision 0018.
import { eq, isNull, sql } from "drizzle-orm";
import { alertRules } from "@kestrel/schema/app";
import { asUser, inWorkspace, NotFound, type TxOptions } from "@/lib/db";

export type RuleSummary = {
  workspaceName: string;
  workspaceSlug: string;
  channel: string;
  cadence: string;
  paused: boolean;
};

/** The rule as its own user sees it, or null when the rule or the user's access is gone. */
export async function ruleForUnsubscribe(
  ruleId: string,
  userId: string,
  options: TxOptions = {},
): Promise<RuleSummary | null> {
  return asUser(
    userId,
    async (_db, client) => {
      const { rows } = await client.query<{
        workspace_name: string;
        workspace_slug: string;
        channel: string;
        cadence: string;
        paused: boolean;
      }>(
        `select w.name as workspace_name, w.slug::text as workspace_slug, r.channel, r.cadence,
                r.paused_at is not null as paused
           from app.alert_rules r join app.workspaces w on w.id = r.workspace_id
          where r.id = $1 and r.user_id = $2 and w.deleted_at is null`,
        [ruleId, userId],
      );
      const r = rows[0];
      return r
        ? {
            workspaceName: r.workspace_name,
            workspaceSlug: r.workspace_slug,
            channel: r.channel,
            cadence: r.cadence,
            paused: r.paused,
          }
        : null;
    },
    { ...options, readOnly: true },
  );
}

/** Pause the rule. Returns false when the rule is gone or the user has left the workspace. */
export async function pauseRule(ruleId: string, userId: string, options: TxOptions = {}): Promise<boolean> {
  const rule = await ruleForUnsubscribe(ruleId, userId, options);
  if (!rule) return false;
  if (rule.paused) return true;
  try {
    return await inWorkspace(
      userId,
      rule.workspaceSlug,
      async (tx) => {
        const changed = await tx.db
          .update(alertRules)
          .set({ pausedAt: sql`now()` })
          .where(tx.where(alertRules, eq(alertRules.id, ruleId), eq(alertRules.userId, userId), isNull(alertRules.pausedAt)))
          .returning({ id: alertRules.id });
        if (changed.length > 0) {
          await tx.audit({
            action: "alert_rule.unsubscribed",
            targetType: "alert_rule",
            targetId: ruleId,
            after: { paused: true, via: "email link" },
          });
        }
        return true;
      },
      options,
    );
  } catch (error) {
    if (error instanceof NotFound) return false;
    throw error;
  }
}
