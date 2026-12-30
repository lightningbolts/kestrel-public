// One assistant turn is one generation against AI_DAILY_LIMIT (K-735, decision 0718; AGENTS.md
// rule 18). The count and the started row are written in one transaction under the same per-user
// advisory lock /api/ai/generate uses, so two turns cannot both slip under the limit. A resume
// continues the row its code event named and does not count again.
import type { AiErrorKind } from "@kestrel/schema/ai";
import { asUser, type TxOptions } from "@/lib/db";
import {
  dailyLimit,
  logGeneration,
  settleGeneration,
  usedToday,
} from "@/lib/ai/server/store";
import type { KeyProvider } from "@/lib/ai/providers";

export type StartGeneration =
  | { ok: true; id: string; startedAt: number }
  | { ok: false; reason: "limit_reached" | "not_found" };

const TASK = "assistant_turn" as const;

function timeOf(value: unknown): number {
  const ms = value instanceof Date ? value.getTime() : Date.parse(String(value));
  return Number.isFinite(ms) ? ms : Date.now();
}

/** Start a fresh turn, or reopen the row a resume names. Returns the row's id and start time. */
export async function startAssistantGeneration(
  input: { userId: string; provider: KeyProvider; model: string; resume?: string | null },
  options: TxOptions = {},
): Promise<StartGeneration> {
  if (input.resume) {
    const row = await asUser(
      input.userId,
      async (_db, client) => {
        const { rows } = await client.query<{ id: string; task: string; status: string; errorKind: string | null; createdAt: Date }>(
          `select id, task, status, error_kind as "errorKind", created_at as "createdAt" from app.ai_generations
            where id = $1 and user_id = $2`,
          [input.resume, input.userId],
        );
        return rows[0] ?? null;
      },
      { ...options, readOnly: true },
    );
    if (!row || row.task !== TASK) return { ok: false, reason: "not_found" };
    if (row.status === "limited") return { ok: false, reason: "limit_reached" };
    // Only the row a pause left open can be resumed: never a done, rejected, running, or
    // provider-failed turn (K-735 review). The one-use KV record is the pause's real proof.
    if (row.status !== "failed" || row.errorKind !== "interrupted") return { ok: false, reason: "not_found" };
    return { ok: true, id: row.id, startedAt: timeOf(row.createdAt) };
  }

  const result = await asUser(
    input.userId,
    async (_db, client) => {
      const used = await usedToday(client, input.userId);
      if (used.generations >= dailyLimit(process.env, used.plan)) {
        await logGeneration(client, {
          userId: input.userId,
          provider: input.provider,
          model: input.model,
          task: TASK,
          status: "limited",
          errorKind: "limit_reached",
          subjectKind: null,
        });
        return { kind: "limited" as const };
      }
      const id = await logGeneration(client, {
        userId: input.userId,
        provider: input.provider,
        model: input.model,
        task: TASK,
        status: "failed",
        errorKind: "interrupted",
        subjectKind: null,
      });
      const { rows } = await client.query<{ createdAt: Date }>(
        `select created_at as "createdAt" from app.ai_generations where id = $1`,
        [id],
      );
      return { kind: "ok" as const, id, startedAt: timeOf(rows[0]?.createdAt) };
    },
    options,
  );
  return result.kind === "limited" ? { ok: false, reason: "limit_reached" } : { ok: true, id: result.id, startedAt: result.startedAt };
}

export type SettleAssistant = {
  status: "done" | "failed";
  errorKind?: AiErrorKind | null;
  /** The turn's wall-clock time, tokens, and exact provider model, for the usage page. */
  msTotal?: number;
  inputTokens?: number | null;
  outputTokens?: number | null;
  model?: string | null;
};

/** Close a turn's row. A paused run_code turn stays open (failed/interrupted) for its resume. */
export async function settleAssistantGeneration(
  userId: string,
  id: string,
  settle: SettleAssistant,
  options: TxOptions = {},
): Promise<void> {
  await asUser(
    userId,
    async (_db, client) =>
      settleGeneration(client, id, {
        status: settle.status,
        errorKind: settle.errorKind ?? null,
        msTotal: settle.msTotal,
        inputTokens: settle.inputTokens,
        outputTokens: settle.outputTokens,
        model: settle.model ?? undefined,
      }),
    options,
  );
}
