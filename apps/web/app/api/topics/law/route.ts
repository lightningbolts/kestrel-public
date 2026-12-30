// POST /api/topics/law (K-1082, decision 0940): one step of comparing the law on a topic with the
// reader's own model. A session, the route's rate limit, and a weekly limit by plan (decision 0969). The
// key arrives only in X-AI-Key. The topic is read here from the words searched, never taken as a key.
import { currentUserId } from "@/lib/auth";
import { asUser } from "@/lib/db";
import { isKeyProvider, isModelId } from "@/lib/ai/providers/models";
import { isKey, json, KEY_HEADER } from "@/lib/ai/server/generate";
import { lawAllowance, planLaw, readStateLaw, readStatesLaw } from "@/lib/ai/server/topicLaw";
import { TOGETHER } from "@/lib/topics/law/cost";
import { interpretTopic } from "@/lib/topics/interpret";
import { lawKey, lawTopic } from "@/lib/topics/law/key";
import { policyTopic } from "@/lib/topics/policies";

export const dynamic = "force-dynamic";

/** GET ?q=: the comparisons the reader has left, and whether this topic is one they began (K-1193). */
export async function GET(request: Request) {
  const userId = await currentUserId();
  if (!userId) return json(401, { error: "unauthorized" });
  const q = new URL(request.url).searchParams.get("q") ?? "";
  const topic = q.length > 200 ? null : lawKey(interpretTopic(q).parts);
  if (!topic) return json(400, { error: "bad_request" });
  return json(200, await asUser(userId, (_db, c) => lawAllowance(c, userId, topic)));
}

export async function POST(request: Request) {
  const userId = await currentUserId();
  if (!userId) return json(401, { error: "unauthorized" });
  let body: Record<string, unknown>;
  try {
    body = (await request.json()) as Record<string, unknown>;
  } catch {
    return json(400, { error: "bad_request" });
  }
  const { q, step, state, states, provider, model } = body ?? {};
  if (typeof q !== "string" || q.length > 200 || !isKeyProvider(provider) || !isModelId(model)) return json(400, { error: "bad_request" });
  const read = interpretTopic(q);
  const { parts } = read;
  const topic = lawKey(parts);
  // A topic Kestrel's own readings cover is never compared again.
  if (!topic || policyTopic(parts)) return json(400, { error: "bad_request" });
  const key = request.headers.get(KEY_HEADER);
  if (!isKey(key)) return json(400, { error: "key_required" });
  const deps = { userId, key, provider, model, signal: request.signal };
  if (step === "plan") return json(200, await planLaw(topic, lawTopic(read), deps));
  if (step === "state" && typeof state === "string") return json(200, await readStateLaw(topic, state, deps));
  // Up to TOGETHER states whose second look shares a call (K-1186).
  if (step === "states" && Array.isArray(states) && states.length > 0 && states.length <= TOGETHER && states.every((s): s is string => typeof s === "string")) {
    return json(200, { status: "states", states: await readStatesLaw(topic, states, deps) });
  }
  return json(400, { error: "bad_request" });
}
