// POST /api/ai/private's work (K-700, decision 0681): an on-device answer, stored private to the
// user who made it, with the metadata the browser sends (the model name its API gives, timings).
// The prompt template, text hash, and checks are Kestrel's own: computed here from stored rows.
import { asUser } from "@/lib/db";
import { withPublic } from "@/lib/data/public";
import { checkOutput, checkSource } from "../checks";
import { voteFacts } from "../facts";
import { sha256Hex } from "../hash";
import { cacheKey, needsCompare, parsePreset, PRESET_VERSION } from "../presets";
import { ON_DEVICE_READ_LIMIT } from "../reading";
import { json, rereadKey } from "./generate";
import { billTemplate, READ_VERSION } from "./readBill";
import { readSources, versionSource } from "./source";
import { dailyLimit, isUuid, logGeneration, storePrivate, usedToday } from "./store";

/** The longest on-device answer Kestrel stores. */
export const MAX_PRIVATE_BODY = 20_000;

const int = (v: unknown, max: number) =>
  typeof v === "number" && Number.isInteger(v) && v >= 0 && v <= max ? v : null;

/** A model name as a browser's API reports it: printable, at most 120 characters. */
function isDeviceModel(v: unknown): v is string {
  return typeof v === "string" && /^[\x20-\x7e]{1,120}$/.test(v) && v.trim() === v;
}

export async function storeOnDevice(raw: unknown, deps: { userId: string; limit?: number }): Promise<Response> {
  const b = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const preset = parsePreset(b);
  const compare = b.compare ?? null;
  if (
    !preset ||
    !isUuid(b.version) ||
    (compare !== null && !isUuid(compare)) ||
    needsCompare(preset.task) !== (compare !== null) ||
    !isDeviceModel(b.model) ||
    typeof b.body !== "string" ||
    b.body.trim() === "" ||
    b.body.length > MAX_PRIVATE_BODY
  ) {
    return json(400, { error: "bad_request" });
  }
  const body = b.body;
  const model = b.model;
  const loaded = await withPublic(async (client) => {
    const src = await versionSource(client, b.version as string);
    const cmp = compare ? await versionSource(client, compare) : null;
    if (!src?.textSha256 || (compare && (!cmp?.textSha256 || cmp.billId !== src.billId))) return null;
    // The checks read what the browser was given: the text up to the on-device read limit.
    const cap = cmp ? Math.floor(ON_DEVICE_READ_LIMIT / 2) : ON_DEVICE_READ_LIMIT;
    const refs = [{ billId: src.billId, versionId: src.versionId }, ...(cmp ? [{ billId: cmp.billId, versionId: cmp.versionId }] : [])];
    const [text, earlier = null] = await readSources(client, refs, cap);
    const facts = preset.task === "vote_outlook" ? await voteFacts(client, src.billId) : null;
    return text ? { src, cmp, text, earlier, facts } : null;
  });
  if (!loaded) return json(404, { error: "not_found" });
  const { src, cmp, text, earlier, facts } = loaded;
  const temperature = typeof b.temperature === "number" && b.temperature >= 0 && b.temperature <= 2 ? b.temperature : null;
  const params = { temperature: temperature ?? 0, max_tokens: 0 };
  const base = await cacheKey({
    textSha256: src.textSha256!,
    compareSha256: cmp?.textSha256 ?? null,
    factsSha256: facts ? await sha256Hex(facts.text) : null,
    preset,
    provider: "on_device",
    model,
    params,
    ownerUserId: deps.userId,
  });
  // A private answer replaces its owner's earlier one for the key, except one cut at the former cap
  // (decision 0899): that row is kept as it is, and the new answer takes a second key.
  const key = await asUser(deps.userId, async (_db, c) => {
    const { rows } = await c.query<{ old: boolean }>(
      `select (o.truncated and not (o.params ? 'read')) as old from app.ai_outputs o where o.cache_key = $1 and o.owner_user_id = $2`,
      [base, deps.userId],
    );
    return rows[0]?.old ? rereadKey(base) : base;
  }, { readOnly: true });
  const parts = int(b.parts, 1_000);
  // The prompt stored is the one the browser ran: the notes and final prompts for an answer read in
  // parts (decision 0899), else the whole-text prompt, each with placeholders for the text.
  const template = billTemplate(
    {
      preset,
      billLabel: src.billLabel,
      current: { role: "current", versionLabel: src.versionLabel, text: "" },
      earlier: cmp && earlier ? { role: "earlier", versionLabel: cmp.versionLabel, text: "" } : null,
      facts: facts?.text ?? null,
      plan: { mode: "whole" },
      freeTokens: 0,
      params: { temperature: temperature ?? 0, max_tokens: 0 },
    },
    (parts ?? 1) > 1,
  );
  const checks = checkOutput(
    body,
    preset,
    checkSource({
      billLabel: src.billLabel,
      versionLabel: src.versionLabel,
      text: text.text,
      compare: cmp && earlier ? { versionLabel: cmp.versionLabel, text: earlier.text } : null,
    }),
  );
  const msTotal = int(b.msTotal, 3_600_000);
  return asUser(deps.userId, async (_db, c) => {
    const used = await usedToday(c, deps.userId);
    if (used.generations >= (deps.limit ?? dailyLimit(process.env, used.plan))) {
      await logGeneration(c, { userId: deps.userId, provider: "on_device", model, task: preset.task, status: "limited", errorKind: "limit_reached" });
      return json(429, { error: "limit_reached" });
    }
    const id = await storePrivate(c, deps.userId, {
      ...preset,
      cacheKey: key,
      billId: src.billId,
      versionId: src.versionId,
      compareVersionId: cmp?.versionId ?? null,
      presetVersion: PRESET_VERSION,
      model,
      params: { ...(temperature === null ? {} : { temperature }), read: READ_VERSION, parts: parts ?? 1 },
      promptTemplate: template,
      textSha256: src.textSha256!,
      inputChars: int(b.inputChars, ON_DEVICE_READ_LIMIT) ?? text.inputChars + (earlier?.inputChars ?? 0),
      textChars: text.textChars + (earlier?.textChars ?? 0),
      truncated: typeof b.truncated === "boolean" ? b.truncated : text.truncated || (earlier?.truncated ?? false),
      msFirstToken: int(b.msFirstToken, 3_600_000),
      msTotal,
      finishReason: typeof b.finishReason === "string" ? b.finishReason.slice(0, 40) : null,
      checks,
      body,
    });
    await logGeneration(c, { userId: deps.userId, outputId: id, provider: "on_device", model, task: preset.task, status: "done", msTotal });
    return json(200, { id, checks });
  });
}
