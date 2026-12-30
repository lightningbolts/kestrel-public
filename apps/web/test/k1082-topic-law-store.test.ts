// K-1082 (decision 0940) against a real database: a comparison is paid for once and kept for everyone,
// a signed-out reader sees only what is finished, nobody can rewrite it, and it has a limit of its own.
import type { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { admin, makeUser, tag } from "./fixtures";
import { withPublic } from "@/lib/data/public";
import { asUser } from "@/lib/db";
import { lawAllowance, lawSections, planLaw, readStateLaw, readStatesLaw, storedLaw, phraseOf, topicCommon, topicHeadings } from "@/lib/ai/server/topicLaw";
import { countWords, namesInLaw, sectionsByQuestion } from "@/lib/ai/server/lawSearch";
import { usedToday } from "@/lib/ai/server/store";
import { LAW_VERSION, OLDER_LAW_VERSIONS } from "@/lib/topics/law/plan";
import { freshIn } from "@/lib/topics/law/compare";
import { LAW_RUN_CALLS, LAW_WEEKLY } from "@/lib/topics/law/cost";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));
const { GET, POST } = await import("@/app/api/topics/law/route");

const TOPIC = "k1082 hoverboards";
const WA = "ocd-jurisdiction/country:us/state:wa/government";
const PLAN = JSON.stringify({ name: "hoverboards", strict: "more is required", terms: ["k1082 hoverboard", "k1082 hoverboards"], policies: [
  { key: "age", label: "Minimum age", question: "How old must a rider be?", help: "State law.", about: ["rider"], says: ["years of age"], answers: [{ key: "none", label: "No minimum", short: "set no age" }, { key: "16", label: "16 or older", short: "ask for 16" }] },
  { key: "helmet", label: "Helmet", question: "Who must wear a helmet?", help: "State law.", about: ["rider"], says: ["helmet"], answers: [{ key: "no", label: "Nobody", short: "ask for none" }, { key: "all", label: "Every rider", short: "ask for one" }] },
] });
const LAW = "A rider must be at least sixteen years of age. Every rider must wear a helmet.";
type Drafted = { name: string; policies: { key: string; answers: { key: string }[] }[] };
/** What the call that settles a plan was sent: the draft, and each passage's text. */
const sentTo = (body: string) => {
  const text = (JSON.parse(body) as { messages: { content: string }[] }).messages[0]!.content;
  return { draft: JSON.parse(/<draft>\n(.*)\n<\/draft>/.exec(text)![1]!) as Drafted, passages: [...text.matchAll(/<passage n="\d+"[^>]*>\n.*\n([\s\S]*?)\n<\/passage>/g)].map((m) => m[1]!) };
};
/** The draft as it was, with the words of every passage given for its last answers. */
const settled = (body: string, change: object = {}) => {
  const { draft, passages } = sentTo(body);
  const plan = { ...draft, ...change };
  return JSON.stringify({ ...plan, policies: plan.policies.map((p) => ({ ...p, fits: passages.map((words, i) => ({ passage: i + 1, answer: p.answers.at(-1)!.key, words: words.slice(0, 500) })) })) });
};
const READ = JSON.stringify({ readings: [{ policy: "age", answer: "16", value: "16", cite: "RCW 199.82.010", quote: "must be at least sixteen years of age" }, { policy: "helmet", answer: "all", value: "All", cite: "RCW 199.82.010", quote: "these words are not in the section" }], none: [] });

const CHECK = JSON.stringify({ checks: [{ item: 1, answer: "16" }] });

const ev = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const sse = (text: string) =>
  ev("message_start", { type: "message_start", message: { model: "claude-test-1", usage: { input_tokens: 9, output_tokens: 1 } } }) +
  ev("content_block_delta", { type: "content_block_delta", index: 0, delta: { type: "text_delta", text } }) +
  ev("message_delta", { type: "message_delta", delta: { stop_reason: "end_turn" }, usage: { output_tokens: 5 } }) + ev("message_stop", { type: "message_stop" });

let db: Client;
let alice: string;
let bob: string;
let calls: string[] = [];
/** The calls that settle a plan on the law (K-1205), kept apart: each plan is settled as it was drafted unless a test says otherwise. */
let mended: string[] = [];
let mend = (body: string) => settled(body);
const provider = (answer?: (body: string) => Response) => (async (_url: string, init: RequestInit) => {
  const body = String(init.body);
  if (body.includes("You settle a comparison")) {
    mended.push(body);
    return new Response(sse(mend(body)), { status: 200, headers: { "content-type": "text/event-stream" } });
  }
  calls.push(body);
  return answer?.(body) ?? new Response(sse(body.includes("You plan a comparison") ? PLAN : body.includes("You check what single sections") ? CHECK : READ), { status: 200, headers: { "content-type": "text/event-stream" } });
}) as unknown as typeof fetch;
const deps = (userId: string, answer?: (body: string) => Response) => ({ userId, key: "sk-ant-test-0000", provider: "anthropic" as const, model: "claude-test", fetch: provider(answer) });

beforeAll(async () => {
  db = await admin();
  const t = tag();
  alice = (await makeUser(t, "Alice")).id;
  bob = (await makeUser(t, "Bob")).id;
  await db.query(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth, section_count, child_count)
     values ($1, 'RCW 199.82', 'chapter', null, '199.82', 'K1082 hoverboards', 'https://x.test', 'https://x.test', 1, 1, 1),
            ($1, 'RCW 199.82.010', 'section', 'RCW 199.82', '199.82.010', 'Age of riders.', 'https://x.test', 'https://x.test', 2, 0, 0)`, [WA]);
  await db.query(
    `insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256)
     values ($1, 'RCW 199.82.010', 'Age', 'Old text.', '2024-01-01', 'https://x.test', '\\x01'),
            ($1, 'RCW 199.82.010', 'Age', '${LAW}', '2026-01-01', 'https://x.test', '\\x02')`, [WA]);
});
// Each test begins with a week of comparisons left: together they plan more topics than one reader may.
beforeEach(async () => { await db.query("delete from app.topic_law_runs where user_id = $1", [alice]); calls = []; mended = []; mend = (body) => settled(body); });
afterAll(async () => {
  await db.query("delete from app.topic_laws where topic_key like 'k1082%' or topic_key like 'k1211%'");
  await db.query("delete from core.statutes where cite = 'RCW 199.82.010'");
  await db.query("delete from core.statute_nodes where cite like 'RCW 199.82%'");
  await db.query("delete from app.users where id = any($1::uuid[])", [[alice, bob]]);
  await db.end();
});

describe("comparing the law", () => {
  it("plans once, reads the newest text, and keeps only what the section says", async () => {
    expect(await readStateLaw(TOPIC, "wa", deps(alice))).toEqual({ status: "failed", kind: "no_plan" });
    expect(await planLaw(TOPIC, { label: TOPIC }, deps(alice))).toEqual({ status: "done" });
    expect(await planLaw(TOPIC, { label: TOPIC }, deps(bob))).toEqual({ status: "done" });
    expect(calls).toHaveLength(1);
    expect(mended).toHaveLength(1);
    expect(await readStateLaw(TOPIC, "wa", deps(alice))).toEqual({ status: "done" });
    expect(await readStateLaw(TOPIC, "wa", deps(bob))).toEqual({ status: "done" });
    // The plan, then a first look, one more at the helmet quote that is not in the law, the second look, and a third
    // at the section that quote was said to be in (K-1212), which leaves it unconfirmed.
    expect(calls).toHaveLength(5);
    expect(calls[4]).toContain("Two readers answered");
    expect(calls[4]).not.toContain("age: How old");
    expect(calls[1]).toContain("at least sixteen years");
    expect(calls.join("")).not.toContain("Old text");
    expect(calls[2]).toContain("the quote is not in that section word for word");
    expect(calls[2]).not.toContain("How old must a rider be?");
    expect(calls[3]).toContain("You check what single sections");
    expect(calls[3]).not.toContain("helmet: Who");
    const law = await withPublic((c) => storedLaw(c, TOPIC));
    expect(law!.states).toHaveLength(1);
    expect(law!.states[0]).toMatchObject({ abbr: "wa", model: "claude-test-1", sections: 1, gaps: { helmet: { why: "unsettled", cite: "RCW 199.82.010", maybe: ["all"] } }, readings: [{ policy: "age", answer: "16", cite: "RCW 199.82.010" }] });
    expect(law!.held).toContain("wa");
  });
  it("pays once when two readers ask together", async () => {
    const both = await Promise.all([planLaw("k1082 race", { label: "k1082 race" }, deps(alice)), planLaw("k1082 race", { label: "k1082 race" }, deps(bob))]);
    expect(calls).toHaveLength(1);
    expect(both.map((r) => r.status).filter((s) => s === "done").length).toBeGreaterThanOrEqual(1);
    expect(both.every((r) => r.status === "done" || r.status === "busy")).toBe(true);
  });
  it("lets a refused key be tried again, and stores no key", async () => {
    const no = () => new Response(JSON.stringify({ type: "error", error: { type: "authentication_error" } }), { status: 401 });
    expect(await planLaw("k1082 again", { label: "k1082 again" }, deps(alice, no))).toEqual({ status: "failed", kind: "key_rejected" });
    expect(await planLaw("k1082 again", { label: "k1082 again" }, deps(bob))).toEqual({ status: "done" });
    const { rows } = await db.query("select (select jsonb_agg(t) from app.topic_laws t)::text || (select jsonb_agg(g) from app.ai_generations g where g.user_id = $1)::text as all", [alice]);
    expect(rows[0].all).not.toContain("sk-ant-test");
  });
  it("cannot be rewritten or deleted once done, nor seen by a signed-out reader before", async () => {
    await db.query("insert into app.topic_laws (topic_key, label, prompt_version, status, provider, model) values ('k1082 pending', 'x', $1, 'pending', 'openai', 'm')", [LAW_VERSION]);
    const seen = await withPublic(async (c) => (await c.query("select topic_key from app.topic_laws where topic_key like 'k1082%'")).rows.map((r) => r.topic_key as string));
    expect(seen).toContain(TOPIC);
    expect(seen).not.toContain("k1082 pending");
    expect(await asUser(alice, async (_d, c) => (await c.query("update app.topic_laws set label = 'mine' where topic_key = $1", [TOPIC])).rowCount)).toBe(0);
    expect(await asUser(alice, async (_d, c) => (await c.query("update app.topic_law_states set readings = '[]'")).rowCount)).toBe(0);
    await expect(asUser(alice, (_d, c) => c.query("delete from app.topic_laws"))).rejects.toThrow(/permission denied/);
    await expect(withPublic((c) => c.query("insert into app.topic_laws (topic_key, label, prompt_version, status, provider, model) values ('k1082 z', 'x', 'l', 'pending', 'openai', 'm')"))).rejects.toThrow();
  });
  it("asks once more when a model refuses a topic the codes have headings on (K-1180)", async () => {
    const refuse = (body: string) => new Response(sse(body.includes("You refused this topic before") ? PLAN : '{"refuse": true}'), { status: 200, headers: { "content-type": "text/event-stream" } });
    const topic = { label: "hoverboards", meaning: "self-balancing boards", headingsQuery: "k1082 & hoverboards", terms: ["hoverboard rider"] };
    expect(await planLaw("k1082 refused", topic, deps(alice, refuse))).toEqual({ status: "done" });
    expect(calls).toHaveLength(2);
    expect(calls[0]).toContain("WA: K1082 hoverboards");
    expect(calls[0]).toContain("self-balancing boards");
    const law = await withPublic((c) => storedLaw(c, "k1082 refused"));
    expect(law!.plan.terms).toEqual(["hoverboard rider", "k1082 hoverboard", "k1082 hoverboards"]);
    // With no heading to say otherwise, the refusal stands, and costs one call.
    calls = [];
    expect(await planLaw("k1082 nothing", { label: "zzqx", headingsQuery: "zzqxnothing" }, deps(alice, refuse))).toEqual({ status: "refused" });
    expect(calls).toHaveLength(1);
  });
  it("asks once more when the first reply holds no plan, and gives up after that (K-1207)", async () => {
    const empty = (body: string) => new Response(sse(body.includes("held no whole plan") ? PLAN : '{"refuse": false}'), { status: 200, headers: { "content-type": "text/event-stream" } });
    expect(await planLaw("k1082 empty", { label: "x" }, deps(alice, empty))).toEqual({ status: "done" });
    expect(calls).toHaveLength(2);
    calls = [];
    const never = () => new Response(sse('{"refuse": false}'), { status: 200, headers: { "content-type": "text/event-stream" } });
    expect(await planLaw("k1082 never", { label: "x" }, deps(alice, never))).toEqual({ status: "failed", kind: "unreadable" });
    expect(calls).toHaveLength(2);
  });
  it("sends a plan that breaks a rule back once with what was wrong, and keeps the first if that fails (K-1189, K-1205)", async () => {
    const withNeeds = (needs: string[], name: string) => JSON.stringify({ ...JSON.parse(PLAN), name, policies: JSON.parse(PLAN).policies.map((p: { answers: object[] }) => ({ ...p, answers: p.answers.map((a) => ({ ...a, needs })) })) });
    const reply = (second: string) => (body: string) => (body.includes("were loose words, which prove nothing") ? (second.startsWith("{") ? settled(body, JSON.parse(second)) : second) : settled(body, JSON.parse(withNeeds(["age"], "first"))));
    mend = reply(withNeeds(["a rider must be sixteen"], "second"));
    expect(await planLaw("k1082 loose", { label: "x" }, deps(alice))).toEqual({ status: "done" });
    expect([calls.length, mended.length]).toEqual([1, 2]);
    expect((await withPublic((c) => storedLaw(c, "k1082 loose")))!.plan).toMatchObject({ name: "second", policies: [{ answers: [{ needs: ["a rider must be sixteen"] }, {}] }, {}] });
    mend = reply("Sorry.");
    expect(await planLaw("k1082 loose kept", { label: "x" }, deps(alice))).toEqual({ status: "done" });
    const kept = (await withPublic((c) => storedLaw(c, "k1082 loose kept")))!.plan;
    expect(kept.name).toBe("first");
    expect(kept.policies.flatMap((p) => p.answers).some((a) => a.needs)).toBe(false);
  });
  it("settles a plan on passages of the law its draft found, and stores none that was never held against it (K-1205)", async () => {
    const draft = JSON.parse(PLAN) as { policies: object[] };
    draft.policies = draft.policies.map((p) => ({ ...p, about: ["rider"], says: ["years of age"] }));
    const answer = () => new Response(sse(JSON.stringify(draft)), { status: 200, headers: { "content-type": "text/event-stream" } });
    mend = () => JSON.stringify({ ...draft, name: "settled", policies: draft.policies.map((p) => ({ ...p, fits: [{ passage: 1, answer: "16", words: "at least sixteen years of age" }, { passage: 1, answer: "all", words: "sixteen years of age" }] })) });
    expect(await planLaw("k1082 passages", { label: "x" }, deps(alice, answer))).toEqual({ status: "done" });
    expect(mended[0]).toContain('state=\\"Washington\\" for=');
    expect(mended[0]).toContain("A rider must be at least sixteen years of age.");
    expect((await withPublic((c) => storedLaw(c, "k1082 passages")))!.plan.name).toBe("settled");
    const limited = (body: string) => (body.includes("You plan a comparison") ? answer() : new Response("{}", { status: 429 }));
    const only = { ...deps(alice), fetch: (async (_url: string, init: RequestInit) => limited(String(init.body))) as unknown as typeof fetch };
    expect(await planLaw("k1082 unsettled", { label: "x" }, only)).toEqual({ status: "failed", kind: "provider_limited" });
    expect(await withPublic((c) => storedLaw(c, "k1082 unsettled"))).toBeNull();
  });
  it("tries once more after one passing error of the provider's, and no more than once (K-1209)", async () => {
    const ok = () => new Response(sse(PLAN), { status: 200, headers: { "content-type": "text/event-stream" } });
    let asked = 0;
    const failing = (times: number) => ({ ...deps(alice), fetch: (async () => ((asked += 1) <= times ? new Response("{}", { status: 503 }) : ok())) as unknown as typeof fetch });
    await planLaw("k1209 stumbles", { label: "x" }, failing(1));
    expect(asked).toBeGreaterThan(2);
    asked = 0;
    expect(await planLaw("k1209 falls", { label: "x" }, failing(9))).toEqual({ status: "failed", kind: "provider_error" });
    expect(asked).toBe(2);
  });
  it("keeps to headings that print the topic's words side by side once enough states do (K-1209)", async () => {
    expect(phraseOf("((loan | loans) & (caps | cap))")).toBe("((loan | loans) <-> (caps | cap))");
    expect(phraseOf("(loan | (rent <-> cap))")).toBeNull();
    const asked: string[] = [];
    const fake = (near: number) => ({ query: async (_sql: string, values?: string[]) => {
      if (!values) return { rows: [] };
      asked.push(values[0]!);
      return { rows: Array.from({ length: values[0]!.includes("<->") ? near : 9 }, (_, i) => ({ abbr: `s${i}`, heading: values[0]!.includes("<->") ? "Loan caps" : "Caps on a loan" })) };
    } }) as never;
    expect((await topicHeadings(fake(5), "loan & cap"))[0]).toBe("S0: Loan caps");
    expect(asked).toEqual(["loan <-> cap"]);
    expect(await topicHeadings(fake(4), "loan & cap")).toHaveLength(9);
  });
  it("tells which parts of the code a section stands in (K-1209)", async () => {
    const got = await withPublic((c) => lawSections(c, WA, JSON.parse(PLAN) as never));
    const { rows } = await db.query("select heading from core.statute_nodes where cite = 'RCW 199.82'");
    expect(rows[0].heading).toBeTruthy();
    for (const s of got.sections.filter((x) => x.cite.startsWith("RCW 199.82."))) expect(s.within).toContain(rows[0].heading);
    expect(got.sections.some((s) => s.within)).toBe(true);
  });
  it("counts what most states' headings on a topic are about (K-1209)", async () => {
    const seen = await withPublic((c) => topicCommon(c, "rider"));
    for (const line of seen) expect(line).toMatch(/^[a-z-]+ [a-z-]+ \(\d+ states\)/);
    expect(await withPublic((c) => topicCommon(c, ""))).toEqual([]);
  });
  it("searches again for less when the first search runs out of time, and gives up on nothing else (K-1205)", async () => {
    const plan = { ...JSON.parse(PLAN), policies: JSON.parse(PLAN).policies.map((p: object) => ({ ...p, about: ["rider"], says: ["years of age"] })) };
    const asked: string[] = [];
    const slow = (code: string) => withPublic((c) => sectionsByQuestion({
      query: async (sql: string, values?: unknown[]) => {
        if (!sql.startsWith("with ")) return c.query(sql, values);
        asked.push(sql);
        if (asked.length > 1) return c.query(sql, values);
        await c.query("select 1/0").catch(() => undefined);
        throw Object.assign(new Error("stopped"), { code });
      },
    } as never, WA, plan));
    expect((await slow("57014")).map((s) => s.cite)).toContain("RCW 199.82.010");
    // The second leaves out the texts read for their length alone, and the third reads only those.
    expect(asked.map((sql) => sql.includes("octet_length(s.body) > 200000"))).toEqual([true, false, true]);
    asked.length = 0;
    await expect(slow("22012")).rejects.toThrow("stopped");
    expect(asked).toHaveLength(1);
  });
  it("uses a second section when the first is not confirmed, for no request more, and asks a third time only when none is (K-1205, K-1212)", async () => {
    const cite = "RCW 199.82.020";
    await db.query("insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth, section_count, child_count) values ($1, $2, 'section', 'RCW 199.82', '199.82.020', 'K1082 hoverboards on ferries.', 'https://x.test', 'https://x.test', 2, 0, 0)", [WA, cite]);
    await db.query("insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256) values ($1, $2, 'Ferries', 'No person under sixteen years of age may ride on a ferry.', '2026-01-01', 'https://x.test', '\\x09')", [WA, cite]);
    try {
      const read = JSON.stringify({ ...JSON.parse(READ), readings: [JSON.parse(READ).readings[0], { policy: "age", answer: "16", value: "16", cite, quotes: ["No person under sixteen years of age may ride"] }], none: ["helmet"] });
      const say = (check: object[]) => (body: string) => new Response(sse(body.includes("You plan a comparison") ? PLAN : body.includes("You check what single sections") ? JSON.stringify({ checks: check }) : read), { status: 200, headers: { "content-type": "text/event-stream" } });
      const go = async (topic: string, check: object[], takes = 2) => {
        await planLaw(topic, { label: topic }, deps(alice, say(check)));
        calls = [];
        expect(await readStateLaw(topic, "wa", deps(alice, say(check)))).toEqual({ status: "done" });
        expect(calls).toHaveLength(takes);
        return (await withPublic((c) => storedLaw(c, topic)))!.states[0]!;
      };
      expect((await go("k1082 second", [{ item: 1, answer: "none" }, { item: 2, answer: "16" }])).readings).toMatchObject([{ policy: "age", cite }]);
      expect((await go("k1082 both", [{ item: 1, answer: "16" }, { item: 2, answer: "16" }])).readings).toMatchObject([{ cite: "RCW 199.82.010" }]);
      const neither = await go("k1082 neither", [{ item: 1, answer: "none" }, { item: 2, answer: "none" }], 3);
      expect(neither).toMatchObject({ readings: [], gaps: { age: { why: "unsettled", cite: "RCW 199.82.010", said: ["16 16", ""], maybe: ["16"], orNone: true } } });
    } finally {
      await db.query("delete from core.statutes where cite = $1", [cite]);
      await db.query("delete from core.statute_nodes where cite = $1", [cite]);
    }
  });
  it("keeps both answers when two sections hold up and set different numbers (K-1205, K-1212)", async () => {
    const cite = "RCW 199.82.030";
    const body = "No person under eighteen years of age may ride on a public dock.";
    await db.query("insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth, section_count, child_count) values ($1, $2, 'section', 'RCW 199.82', '199.82.030', 'K1082 hoverboards on docks.', 'https://x.test', 'https://x.test', 2, 0, 0)", [WA, cite]);
    await db.query("insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256) values ($1, $2, 'Docks', $3, '2026-01-01', 'https://x.test', '\\x0a')", [WA, cite, body]);
    try {
      const base = JSON.parse(PLAN) as { policies: { key: string; answers: object[] }[] };
      const plan = JSON.stringify({ ...base, policies: base.policies.map((p) => (p.key === "age" ? { ...p, answers: [...p.answers, { key: "18", label: "18 or older", short: "ask for 18" }] } : p)) });
      const read = JSON.stringify({ readings: [{ policy: "age", answer: "16", cite: "RCW 199.82.010", quotes: ["must be at least sixteen years of age"] }, { policy: "age", answer: "18", cite, quotes: ["No person under eighteen years of age may ride"] }], none: ["helmet"] });
      const answer = (b: string) => new Response(sse(b.includes("You plan a comparison") ? plan : b.includes("You check what single sections") ? '{"checks": [{"item": 1, "answer": "16"}, {"item": 2, "answer": "18"}]}' : read), { status: 200, headers: { "content-type": "text/event-stream" } });
      expect(await planLaw("k1082 split", { label: "x" }, deps(alice, answer))).toEqual({ status: "done" });
      expect(await readStateLaw("k1082 split", "wa", deps(alice, answer))).toEqual({ status: "done" });
      expect((await withPublic((c) => storedLaw(c, "k1082 split")))!.states[0]).toMatchObject({ readings: [{ answer: "16", cite: "RCW 199.82.010" }, { answer: "18", cite }], gaps: { helmet: { why: "none" } } });
    } finally {
      await db.query("delete from core.statutes where cite = $1", [cite]);
      await db.query("delete from core.statute_nodes where cite = $1", [cite]);
    }
  });
  it("asks a third time where two looks differ, and stores what two of the three say (K-1212)", async () => {
    const go = async (topic: string, third: string | null, check = '{"checks": [{"item": 1, "answers": []}]}', read = JSON.stringify({ ...JSON.parse(READ), readings: [JSON.parse(READ).readings[0]], none: ["helmet"] })) => {
      const answer = (b: string) => (b.includes("Two readers answered") && third === null ? new Response("{}", { status: 500 })
        : new Response(sse(b.includes("You plan a comparison") ? PLAN : b.includes("Two readers answered") ? third! : b.includes("You check what single sections") ? check : read), { status: 200, headers: { "content-type": "text/event-stream" } }));
      await planLaw(topic, { label: topic }, deps(alice, answer));
      calls = [];
      expect(await readStateLaw(topic, "wa", deps(alice, answer))).toEqual({ status: "done" });
      return (await withPublic((c) => storedLaw(c, topic)))!.states[0]!;
    };
    const proof = (key: string, quote: string) => JSON.stringify({ items: [{ item: 1, same: "yes", rule: "r", answers: [{ answer: key, quotes: [quote], states: "yes" }] }] });
    expect(await go("k1211 yes", proof("16", "must be at least sixteen years of age"))).toMatchObject({ readings: [{ policy: "age", answer: "16", cite: "RCW 199.82.010", quote: "must be at least sixteen years of age" }] });
    expect(calls).toHaveLength(3);
    expect(await go("k1211 no", '{"items": [{"item": 1, "rule": "r", "answers": []}]}')).toMatchObject({ readings: [], gaps: { age: { why: "none" } } });
    // What was paid for is kept when the third call fails or brings no proof.
    for (const [topic, third] of [["k1211 down", null], ["k1211 unproved", proof("16", "must be at least sixteen months of age")]] as const) {
      expect(await go(topic, third)).toMatchObject({ readings: [], gaps: { age: { why: "unsettled", cite: "RCW 199.82.010", maybe: ["16"], orNone: true } } });
    }
    // An answer that came without its words is not lost: the section it named is read again.
    const bare = JSON.stringify({ readings: [{ policy: "age", answer: "16", cite: "RCW 199.82.010", quotes: ["these words are not in the section"] }], none: ["helmet"] });
    expect(await go("k1211 bare", proof("16", "must be at least sixteen years of age"), "", bare)).toMatchObject({ readings: [{ answer: "16" }] });
    expect(calls).toHaveLength(3);
    expect(calls.filter((c) => c.includes("You check what single sections"))).toHaveLength(0);
  }, 15_000);
  it("settles a scope disagreement in the third look deterministically (K-1221)", async () => {
    const read = JSON.stringify({ readings: [{ policy: "age", answer: "16", value: "sixteen years", cite: "RCW 199.82.010", quotes: ["must be at least sixteen years of age"], covers: "all" }], none: ["helmet"] });
    const check = JSON.stringify({ checks: [{ item: 1, binds: "operators", words: "sixteen years of age", answers: [{ answer: "16", says: "yes", covers: "some", who: "operators", limit: "at least sixteen years" }] }] });
    const third = JSON.stringify({ items: [{ item: 1, same: "yes", rule: "r", answers: [{ answer: "16", quotes: ["must be at least sixteen years of age"], states: "yes", covers: "all" }] }] });
    const answer = (b: string) => new Response(sse(b.includes("You plan a comparison") ? PLAN : b.includes("Two readers answered") ? third : b.includes("You check what single sections") ? check : read), { status: 200, headers: { "content-type": "text/event-stream" } });
    await planLaw("k1082 scope", { label: "k1082 scope" }, deps(alice, answer));
    calls = [];
    expect(await readStateLaw("k1082 scope", "wa", deps(alice, answer))).toEqual({ status: "done" });
    expect(calls).toHaveLength(3);
    expect((await withPublic((c) => storedLaw(c, "k1082 scope")))!.states[0]).toMatchObject({ readings: [{ policy: "age", answer: "16", scope: "all" }] });
  });
  it("stores no plan that was never settled, or that no law was found for (K-1205)", async () => {
    mend = () => "Sorry.";
    expect(await planLaw("k1082 unread", { label: "x" }, deps(alice))).toEqual({ status: "failed", kind: "unreadable" });
    expect([calls.length, mended.length]).toEqual([1, 2]);
    calls = [];
    mend = (body) => settled(body);
    const none = JSON.stringify({ ...JSON.parse(PLAN), policies: JSON.parse(PLAN).policies.map((p: object) => ({ ...p, about: ["zzqx"], says: ["zzqy"] })) });
    expect(await planLaw("k1082 lawless", { label: "x" }, deps(alice, () => new Response(sse(none), { status: 200, headers: { "content-type": "text/event-stream" } })))).toEqual({ status: "failed", kind: "no_law" });
    for (const topic of ["k1082 unread", "k1082 lawless"]) expect(await withPublic((c) => storedLaw(c, topic))).toBeNull();
  });
  it("lets a reader whose claim was taken over neither write nor end the other's work (K-1205)", async () => {
    const take = (table: string, topic: string) => db.query(`update app.${table} set claimed_at = now() + interval '1 second' where status = 'pending' and ${table === "topic_laws" ? "topic_key = $1" : "topic_law_id = (select id from app.topic_laws where topic_key = $1)"}`, [topic]);
    let taken: Promise<unknown> = Promise.resolve();
    // Bob takes the plan while Alice's draft is on its way.
    const slow = (topic: string, table: string, at: string): typeof fetch => (async (url: string, init: RequestInit) => {
      if (String(init.body).includes(at)) await (taken = take(table, topic));
      return (deps(alice).fetch as unknown as (u: string, i: RequestInit) => Promise<Response>)(url, init);
    }) as unknown as typeof fetch;
    expect(await planLaw("k1082 taken", { label: "x" }, { ...deps(alice), fetch: slow("k1082 taken", "topic_laws", "You plan a comparison") })).toEqual({ status: "busy" });
    await taken;
    expect((await db.query("select status from app.topic_laws where topic_key = 'k1082 taken'")).rows).toEqual([{ status: "pending" }]);
    expect(await planLaw("k1082 taken state", { label: "x" }, deps(alice))).toEqual({ status: "done" });
    expect(await readStateLaw("k1082 taken state", "wa", { ...deps(alice), fetch: slow("k1082 taken state", "topic_law_states", "You check what single") })).toEqual({ status: "busy" });
    expect((await db.query("select s.status from app.topic_law_states s join app.topic_laws t on t.id = s.topic_law_id where t.topic_key = 'k1082 taken state'")).rows).toEqual([{ status: "pending" }]);
  });
  it("keeps a state for another try when the second look gave no verdict at all (K-1205)", async () => {
    const empty = (body: string) => new Response(sse(body.includes("You plan a comparison") ? PLAN : body.includes("You check what single sections") ? '{"checks": []}' : READ), { status: 200, headers: { "content-type": "text/event-stream" } });
    await planLaw("k1082 empty check", { label: "x" }, deps(alice, empty));
    expect(await readStateLaw("k1082 empty check", "wa", deps(alice, empty))).toEqual({ status: "failed", kind: "unreadable" });
  });
  it("offers a state read more than 90 days ago to be read again (K-1205)", async () => {
    await db.query("update app.topic_law_states set done_at = now() - interval '91 days' where topic_law_id = (select id from app.topic_laws where topic_key = $1 and prompt_version = $2)", [TOPIC, LAW_VERSION]);
    const law = await withPublic((c) => storedLaw(c, TOPIC));
    expect(law!.states).toHaveLength(1);
    expect(freshIn(law)).toEqual([]);
  });
  it("keeps an older comparison up until a new one has read every state it did (K-1184)", async () => {
    const topic = "k1082 older";
    const { rows } = await db.query("insert into app.topic_laws (topic_key, label, prompt_version, status, provider, model, plan, done_at) values ($1, $1, $2, 'done', 'openai', 'm-old', $3, now()) returning id", [topic, OLDER_LAW_VERSIONS[1], JSON.stringify({ ...JSON.parse(PLAN), name: "older boards" })]);
    await db.query("insert into app.topic_law_states (topic_law_id, abbr, status, provider, model, done_at) values ($1, 'wa', 'done', 'openai', 'm-old', now())", [rows[0].id]);
    const shown = () => withPublic((c) => storedLaw(c, topic));
    expect(await shown()).toMatchObject({ plan: { name: "older boards" }, again: { read: [] } });
    expect(await planLaw(topic, { label: topic }, deps(alice))).toEqual({ status: "done" });
    expect(calls).toHaveLength(1);
    expect(await shown()).toMatchObject({ plan: { name: "older boards" }, again: { read: [] }, states: [{ model: "m-old" }] });
    expect(await readStateLaw(topic, "wa", deps(alice))).toEqual({ status: "done" });
    const now = await shown();
    expect(now).toMatchObject({ plan: { name: "hoverboards" }, states: [{ model: "claude-test-1" }] });
    expect(now).not.toHaveProperty("again");
    expect((await db.query("select count(*)::int as n from app.topic_laws where topic_key = $1", [topic])).rows[0].n).toBe(2);
  });
  it("finds a rule by the words of its text, under a heading that says nothing (K-1185)", async () => {
    const topic = "k1082 text";
    const plan = JSON.parse(PLAN) as { policies: object[] };
    plan.policies = plan.policies.map((p, i) => ({ ...p, about: ["zorbing sphere", "zorbing helmet"], says: i === 0 ? ["person", "years of age"] : ["chin strap"] }));
    const cite = "RCW 199.90.010";
    const law = "No person under twelve years of age may ride in zorbing spheres on a public hill.";
    await db.query("insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth) values ($1, $2, 'section', null, '199.90.010', '1.', 'https://x.test', 'https://x.test', 1), ($1, 'RCW 199.90.020', 'section', null, '199.90.020', '2.', 'https://x.test', 'https://x.test', 1)", [WA, cite]);
    // The second section said it once and no longer does: only the newest text counts.
    await db.query("insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256) values ($1, $2, '1.', $3, '2026-01-01', 'https://x.test', '\\x03'), ($1, 'RCW 199.90.020', '2.', 'A zorbing sphere is allowed.', '2024-01-01', 'https://x.test', '\\x04'), ($1, 'RCW 199.90.020', '2.', 'This section is about parks.', '2026-01-01', 'https://x.test', '\\x05')", [WA, cite, law]);
    try {
      const got = await withPublic((c) => lawSections(c, WA, { ...plan, name: "zorbing", terms: ["zorbing parks"] } as never));
      expect(got).toEqual({ sections: [{ cite, heading: "1.", body: law, asked: [0] }], found: ["age"] });
      const { rows } = await db.query(`explain (costs off) select cite from core.statutes s where to_tsvector('english', left(s.body, 200000)) @@ plainto_tsquery('english', 'zorbing sphere')`);
      await db.query("set enable_seqscan = off");
      const forced = await db.query(`explain (costs off) select cite from core.statutes s where to_tsvector('english', left(s.body, 200000)) @@ plainto_tsquery('english', 'zorbing sphere')`);
      expect(JSON.stringify([...rows, ...forced.rows])).toContain("statutes_state_words");
      // A first answer the second look does not share is left out, and the page is told why.
      const provider = (body: string) => new Response(sse(body.includes("You plan a comparison") ? JSON.stringify(plan) : body.includes("You check what single sections") ? '{"checks": [{"item": 1, "answer": "none"}]}' : JSON.stringify({ readings: [{ policy: "age", answer: "16", value: "16", cite, quote: "No person under twelve years of age" }], none: ["helmet"] })), { status: 200, headers: { "content-type": "text/event-stream" } });
      expect(await planLaw(topic, { label: topic }, deps(alice, provider))).toEqual({ status: "done" });
      // Its second question was dropped, since no law answers it. Put back here, to see what a state without a match is told.
      expect((await withPublic((c) => storedLaw(c, topic)))!.plan.policies.map((p) => p.key)).toEqual(["age"]);
      await db.query("update app.topic_laws set plan = $2 where topic_key = $1 and prompt_version = $3", [topic, JSON.stringify({ ...plan, name: "zorbing" }), LAW_VERSION]);
      expect(await readStateLaw(topic, "wa", deps(alice, provider))).toEqual({ status: "done" });
      expect(calls).toHaveLength(4);
      expect((await withPublic((c) => storedLaw(c, topic)))!.states[0]).toMatchObject({ readings: [], gaps: { age: { why: "unsettled", cite, quote: "No person under twelve years of age" }, helmet: { why: "nothing" } } });
    } finally {
      await db.query("reset enable_seqscan");
      await db.query("delete from core.statutes where cite like 'RCW 199.90%'");
      await db.query("delete from core.statute_nodes where cite like 'RCW 199.90%'");
    }
  });
  it("tries a plan's words on the law, asks for better ones, and keeps those that find some (K-1187)", async () => {
    const topic = "k1082 words";
    const plan = JSON.parse(PLAN) as { policies: object[] };
    plan.policies = plan.policies.map((p) => ({ ...p, about: ["zzqx board"], says: ["zzqx"] }));
    // No law at first: the words are bettered and looked up anew before any question is settled.
    mend = (body) => settled(body, sentTo(body).passages.length > 0 ? {} : { policies: plan.policies.map((p, i) => (i === 0 ? { ...p, about: ["rider", "qqzz"], says: ["years of age", "zzqy"] } : p)) });
    const answer = () => new Response(sse(JSON.stringify(plan)), { status: 200, headers: { "content-type": "text/event-stream" } });
    expect(await planLaw(topic, { label: topic }, deps(alice, answer))).toEqual({ status: "done" });
    expect(calls).toHaveLength(1);
    expect(mended).toHaveLength(2);
    expect(mended[0]).toContain("0 sections in 0 of");
    expect(mended[1]).toContain("A rider must be at least sixteen years of age.");
    const { policies } = (await withPublic((c) => storedLaw(c, topic)))!.plan;
    expect(policies[0]).toMatchObject({ about: ["rider"], says: ["years of age"] });
    expect(policies[1]).toMatchObject({ about: ["zzqx board"], says: ["zzqx"] });
    const counts = await withPublic((c) => countWords(c, { name: "n", terms: [], policies } as never));
    expect(counts.find((c) => c.q === 0 && c.side === null)).toMatchObject({ places: 1, n: 1 });
    expect(counts.find((c) => c.q === 1 && c.side === null)).toMatchObject({ places: 0, n: 0 });
  });
  it("reads what the codes call a thing from their headings, each name once with its states (K-1187)", async () => {
    const add = (n: number, heading: string, removed: string | null = null) => db.query("insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth, removed_at) values ($1, $2, 'section', null, $2, $3, 'https://x.test', 'https://x.test', 1, $4)", [WA, `RCW 199.92.${n}`, heading, removed]);
    try {
      await add(1, "Zorbing spheres; use on hills");
      await add(2, "Zorbing sphere defined");
      await add(3, "Zorbing parks and zorbing-related fees");
      await add(4, "Zorbing for minors");
      await add(5, "Zorbing helmets", "2026-01-01");
      const names = (about: string[]) => withPublic((c) => namesInLaw(c, { policies: [{ about }] } as never));
      const got = await names(["zorbing globe", "zorbing"]);
      expect(got.map((n) => n.name).sort()).toEqual(["zorbing parks", "zorbing sphere", "zorbing-related"]);
      expect(got.every((n) => n.places === 1)).toBe(true);
      expect(await names(["zzqx (", "'); drop", "of the"])).toEqual([]);
    } finally {
      await db.query("delete from core.statute_nodes where cite like 'RCW 199.92%'");
    }
  });
  it("searches safely whatever the words are, and never asks the database for a phrase (K-1187)", async () => {
    const p = JSON.parse(PLAN).policies as object[];
    const odd = { name: "n", terms: [], policies: [{ ...p[0], about: ["the", "'); drop table x; --", "rider & !"], says: ["of the", "sixteen's"] }, { ...p[1], about: ["and"], says: ["or"] }] } as never;
    expect(await withPublic((c) => sectionsByQuestion(c, WA, odd))).toEqual([{ q: 0, cite: "RCW 199.82.010", heading: "Age of riders.", topic: false }]);
    expect(await withPublic((c) => sectionsByQuestion(c, WA, { ...(odd as object), terms: ["the", "a rider"] } as never))).toMatchObject([{ q: 0, topic: true }]);
    expect((await withPublic((c) => countWords(c, odd))).find((c) => c.q === 0 && c.side === null)).toMatchObject({ n: 1 });
  });
  it("finds the short law on a topic behind any number of long ones that hold more of the words (K-1196)", async () => {
    const add = async (cite: string, heading: string, body: string) => {
      await db.query("insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth) values ($1, $2, 'section', null, $2, $3, 'https://x.test', 'https://x.test', 1)", [WA, cite, heading]);
      await db.query("insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256) values ($1, $2, $3, $4, '2026-01-01', 'https://x.test', '\\x07')", [WA, cite, heading, body]);
    };
    try {
      // More long laws than either share of places holds, each with the topic's name and every word of the rule.
      const long = `A keeper may own a wombat. ${"The board may set a fee. ".repeat(20)} A permit, a license, a bond and an inspection are described elsewhere.`;
      for (let i = 0; i < 170; i += 1) await add(`RCW 199.93.${100 + i}`, "Fees.", long);
      await add("RCW 199.93.900", "Keeping of animals.", "No person may keep a wombat without a permit.");
      const plan = { name: "wombats", terms: ["wombat"], policies: [{ ...(JSON.parse(PLAN).policies as object[])[0], about: ["wombat"], says: ["permit", "license", "bond", "inspection"] }] } as never;
      const got = await withPublic((c) => sectionsByQuestion(c, WA, plan));
      expect(got[0]).toMatchObject({ cite: "RCW 199.93.900", topic: true });
    } finally {
      await db.query("delete from core.statutes where cite like 'RCW 199.93%'");
      await db.query("delete from core.statute_nodes where cite like 'RCW 199.93%'");
    }
  });
  it("finds a phrase anywhere in a very long section, across its parts and past what the word index holds (K-1186)", async () => {
    const cite = "RCW 199.91.010";
    const at = (n: number, words: string) => `${"The board may set a fee. ".repeat(Math.ceil(n / 25)).slice(0, n)} ${words} `;
    // One phrase lies over the seam at 250,000 characters, one past 300,000; the index holds 200,000.
    const body = `${at(249_992, "quagga mussel levy")}${at(70_000, "every ferry shall post a zebrafish notice")}${at(20_000, "end")}`;
    await db.query("insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth) values ($1, $2, 'section', null, '199.91.010', '1.', 'https://x.test', 'https://x.test', 1)", [WA, cite]);
    await db.query("insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256) values ($1, $2, '1.', $3, '2026-01-01', 'https://x.test', '\\x06')", [WA, cite, body]);
    try {
      const plan = JSON.parse(PLAN) as { policies: object[] };
      plan.policies = plan.policies.map((p, i) => ({ ...p, about: i === 0 ? ["quagga mussel"] : ["ferry"], says: i === 0 ? ["levy"] : ["zebrafish notice"] }));
      const got = await withPublic((c) => lawSections(c, WA, { ...plan, name: "n", terms: ["zzqx"] } as never));
      expect(got.found).toEqual(["age", "helmet"]);
      expect(got.sections.map((s) => [s.cite, s.asked])).toEqual([[cite, [0, 1]]]);
      await db.query("set enable_seqscan = off");
      const { rows } = await db.query("explain (costs off) select cite from core.statutes s where s.jurisdiction_id = $1 and octet_length(s.body) > 90000", [WA]);
      expect(JSON.stringify(rows)).toContain("statutes_long_bodies");
    } finally {
      await db.query("reset enable_seqscan");
      await db.query("delete from core.statutes where cite = $1", [cite]);
      await db.query("delete from core.statute_nodes where cite = $1", [cite]);
    }
  });
  describe("states read together (K-1186)", () => {
    const OTHERS = ["ocd-jurisdiction/country:us/state:or/government", "ocd-jurisdiction/country:us/state:id/government"];
    const CITE = ["ORS 199.010", "Idaho Code § 199-1"];
    // Only what these tests add is taken away again.
    const made: string[] = [];
    const coded: string[] = [];
    beforeAll(async () => {
      for (const [i, j] of OTHERS.entries()) {
        const abbr = ["or", "id"][i]!;
        const { rowCount } = await db.query("insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values ($1, 'state', $2, $2, 'America/Boise', 'Legislature') on conflict do nothing", [j, abbr]);
        if (rowCount) made.push(j);
        const code = await db.query("insert into core.statute_codes (abbr, jurisdiction_id, name, short, prefix, source, time_zone, home_url, slug_prefix) values ($1, $2, 'K1186', 'K', 'K', 'k1186', 'America/Boise', 'https://x.test', 'K') on conflict do nothing", [abbr, j]);
        if (code.rowCount) coded.push(abbr);
        await db.query("insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth) values ($1, $2, 'section', null, '199', 'K1082 hoverboards', 'https://x.test', 'https://x.test', 1)", [j, CITE[i]]);
        await db.query(`insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256) values ($1, $2, 'Age', '${LAW}', '2026-01-01', 'https://x.test', $3)`, [j, CITE[i], Buffer.from([7 + i])]);
      }
    });
    afterAll(async () => {
      await db.query("delete from core.statutes where cite = any($1)", [CITE]);
      await db.query("delete from core.statute_nodes where cite = any($1)", [CITE]);
      await db.query("delete from core.statute_codes where abbr = any($1) and source = 'k1186'", [coded]);
      await db.query("delete from core.jurisdictions where id = any($1)", [made]);
    });
    const text = (t: string) => new Response(sse(t), { status: 200, headers: { "content-type": "text/event-stream" } });
    /** Reads each state's own section, and answers the shared check with `check`. */
    const model = (check: (body: string) => string) => (body: string) => {
      if (body.includes("You plan a comparison")) return text(PLAN);
      if (body.includes("You check what single sections")) return text(check(body));
      const cite = ["RCW 199.82.010", ...CITE].find((c) => body.includes(c))!;
      return text(JSON.stringify({ readings: [{ policy: "age", answer: "16", value: "16", cite, quote: "at least sixteen years of age" }], none: ["helmet"] }));
    };
    const stored = async (topic: string) => Object.fromEntries((await withPublic((c) => storedLaw(c, topic)))!.states.map((s) => [s.abbr, s.readings.map((r) => r.cite)]));
    it("are each read in a call of their own and share one check, whose verdicts go to their own state", async () => {
      const topic = "k1082 together";
      const answer = model(() => '{"checks": [{"item": 1, "answer": "16"}, {"item": 2, "answer": "none"}, {"item": 3, "answer": "16"}]}');
      await planLaw(topic, { label: topic }, deps(alice, answer));
      calls = [];
      expect(await readStatesLaw(topic, ["wa", "or", "id"], deps(alice, answer))).toEqual({ wa: { status: "done" }, or: { status: "done" }, id: { status: "done" } });
      // The state the check turned down is looked at once more, alone (K-1212).
      expect(calls).toHaveLength(5);
      expect(calls.filter((c) => c.includes("You check what single sections"))).toHaveLength(1);
      // No first read ever holds another state's law.
      for (const c of calls.slice(0, 3)) expect(["RCW 199.82.010", ...CITE].filter((x) => c.includes(x))).toHaveLength(1);
      expect(await stored(topic)).toEqual({ wa: ["RCW 199.82.010"], or: [], id: [CITE[1]] });
      expect((await withPublic((c) => storedLaw(c, topic)))!.states.find((s) => s.abbr === "or")!.gaps).toMatchObject({ age: { why: "unsettled", cite: CITE[0] } });
    });
    it("ask an unreadable check once more, and lose no state that did not fail itself", async () => {
      const topic = "k1082 together again";
      let n = 0;
      const fine = '{"checks": [{"item": 1, "answer": "16"}, {"item": 2, "answer": "16"}]}';
      const answer = model(() => (n++ === 0 ? "Fine." : fine));
      await planLaw(topic, { label: topic }, deps(alice, answer));
      const broken = (body: string) => (body.includes(CITE[0]!) && !body.includes("You check") ? new Response("{}", { status: 500 }) : answer(body));
      expect(await readStatesLaw(topic, ["wa", "or", "id", "zz"], deps(alice, broken))).toMatchObject({ wa: { status: "done" }, or: { status: "failed" }, id: { status: "done" }, zz: { status: "failed", kind: "no_code" } });
      expect(n).toBe(2);
      expect(await stored(topic)).toEqual({ wa: ["RCW 199.82.010"], id: [CITE[1]] });
      // The failed one is free to be read again, alone.
      expect(await readStateLaw(topic, "or", deps(alice, model(() => '{"checks": [{"item": 1, "answer": "16"}]}')))).toEqual({ status: "done" });
    });
    it("store none of them when the check stays unreadable", async () => {
      const topic = "k1082 together broken";
      const answer = model(() => "Fine.");
      await planLaw(topic, { label: topic }, deps(alice, answer));
      expect(await readStatesLaw(topic, ["wa", "or"], deps(alice, answer))).toEqual({ wa: { status: "failed", kind: "unreadable" }, or: { status: "failed", kind: "unreadable" } });
      expect(await stored(topic)).toEqual({});
    });
  });
  it("stores nothing when the second look cannot be read, and tries again when asked (K-1185)", async () => {
    const topic = "k1082 second look";
    const broken = (body: string) => new Response(sse(body.includes("You plan a comparison") ? PLAN : body.includes("You check what single sections") ? "It looks fine." : READ), { status: 200, headers: { "content-type": "text/event-stream" } });
    await planLaw(topic, { label: topic }, deps(alice));
    expect(await readStateLaw(topic, "wa", deps(alice, broken))).toEqual({ status: "failed", kind: "unreadable" });
    expect((await withPublic((c) => storedLaw(c, topic)))!.states).toEqual([]);
    expect(await readStateLaw(topic, "wa", deps(alice))).toEqual({ status: "done" });
    expect((await withPublic((c) => storedLaw(c, topic)))!.states).toHaveLength(1);
  });
  describe("the weekly limit (K-1193, decision 0969)", () => {
    const left = (userId: string, key: string) => asUser(userId, (_d, c) => lawAllowance(c, userId, key));
    const clear = () => db.query("delete from app.topic_law_runs where user_id = $1", [bob]);
    const begin = (n: number, days: number) => db.query("insert into app.topic_law_runs (user_id, topic_key, prompt_version, started_at) select $1, 'k1082 filler ' || g, $2, now() - make_interval(days => $4) from generate_series(1, $3) g", [bob, LAW_VERSION, n, days]);
    it("counts whole comparisons, not the calls inside one, and leaves the reader's other answers alone", async () => {
      await clear();
      const before = await asUser(bob, (_d, c) => usedToday(c, bob));
      const topic = "k1082 weekly";
      expect(await left(bob, topic)).toEqual({ limit: LAW_WEEKLY.public, used: 0, begun: false, next: null });
      expect(await planLaw(topic, { label: topic }, deps(bob))).toEqual({ status: "done" });
      expect(await readStateLaw(topic, "wa", deps(bob))).toEqual({ status: "done" });
      expect(await left(bob, topic)).toEqual({ limit: LAW_WEEKLY.public, used: 1, begun: true, next: null });
      const { rows } = await db.query("select calls from app.topic_law_runs where user_id = $1", [bob]);
      expect(rows).toEqual([{ calls: calls.length + mended.length }]);
      expect((await asUser(bob, (_d, c) => usedToday(c, bob))).generations).toBe(before.generations);
    });
    it("ends new comparisons, lets one begun be finished, and opens again as the oldest passes 7 days", async () => {
      await clear();
      const topic = "k1082 begun";
      expect(await planLaw(topic, { label: topic }, deps(bob))).toEqual({ status: "done" });
      await begin(LAW_WEEKLY.public - 1, 6);
      calls = [];
      expect(await planLaw("k1082 limit", { label: "k1082 limit" }, deps(bob))).toEqual({ status: "failed", kind: "limit_reached" });
      expect(calls).toHaveLength(0);
      const full = await left(bob, "k1082 limit");
      expect(full).toMatchObject({ used: LAW_WEEKLY.public, begun: false });
      expect((Date.parse(full.next!) - Date.now()) / 86_400_000).toBeCloseTo(1, 1);
      expect(await readStateLaw(topic, "wa", deps(bob))).toEqual({ status: "done" });
      await db.query("update app.topic_law_runs set started_at = now() - interval '8 days' where user_id = $1 and topic_key = 'k1082 filler 1'", [bob]);
      expect(await planLaw("k1082 limit", { label: "k1082 limit" }, deps(bob))).toEqual({ status: "done" });
    });
    it("counts nothing for a reader who only waits for another, and never goes past a comparison's calls (K-1205)", async () => {
      await clear();
      await db.query("insert into app.topic_laws (topic_key, label, prompt_version, status, provider, model) values ('k1082 waited', 'x', $1, 'pending', 'openai', 'm')", [LAW_VERSION]);
      expect(await planLaw("k1082 waited", { label: "x" }, deps(bob))).toEqual({ status: "busy" });
      expect((await left(bob, "k1082 waited")).used).toBe(0);
      expect(await planLaw("k1082 capped", { label: "x" }, deps(bob))).toEqual({ status: "done" });
      // The last calls go to others while this state is being read: it ends there, and is free to be read again.
      const used = deps(bob);
      const send = used.fetch as unknown as (u: string, i: RequestInit) => Promise<Response>;
      used.fetch = (async (u: string, i: RequestInit) => {
        await db.query("update app.topic_law_runs set calls = $2 where user_id = $1", [bob, LAW_RUN_CALLS]);
        return send(u, i);
      }) as unknown as typeof fetch;
      expect(await readStateLaw("k1082 capped", "wa", used)).toEqual({ status: "failed", kind: "limit_reached" });
      expect((await db.query("select calls from app.topic_law_runs where user_id = $1", [bob])).rows).toEqual([{ calls: LAW_RUN_CALLS }]);
    });
    it("follows the best plan the reader is a member on, and caps the calls of one comparison", async () => {
      await clear();
      const { rows } = await db.query("insert into app.workspaces (name, slug, plan, created_by) values ('k1193', $1, 'team', $2) returning id", [`k1193-${tag()}`, alice]);
      try {
        await db.query("insert into app.memberships (workspace_id, user_id, role) values ($1, $2, 'viewer')", [rows[0].id, bob]);
        await begin(LAW_WEEKLY.public, 1);
        expect((await left(bob, "k1082 plan")).limit).toBe(LAW_WEEKLY.team);
        expect(await planLaw("k1082 plan", { label: "k1082 plan" }, deps(bob))).toEqual({ status: "done" });
        await db.query("update app.topic_law_runs set calls = $2 where user_id = $1 and topic_key = 'k1082 plan'", [bob, LAW_RUN_CALLS]);
        expect((await left(bob, "k1082 plan")).begun).toBe(false);
      } finally {
        await db.query("delete from app.memberships where workspace_id = $1", [rows[0].id]);
        await db.query("delete from app.workspaces where id = $1", [rows[0].id]);
      }
    });
    it("shows a reader only their own, and lets nobody take a comparison back", async () => {
      await clear();
      await begin(2, 1);
      expect(await asUser(alice, async (_d, c) => (await c.query("select 1 from app.topic_law_runs where user_id = $1", [bob])).rowCount)).toBe(0);
      expect(await asUser(alice, async (_d, c) => (await c.query("update app.topic_law_runs set calls = 0 where user_id = $1", [bob])).rowCount)).toBe(0);
      await expect(asUser(alice, (_d, c) => c.query("insert into app.topic_law_runs (user_id, topic_key, prompt_version) values ($1, 'k1082 x', 'l')", [bob]))).rejects.toThrow(/row-level security/);
      await expect(asUser(bob, (_d, c) => c.query("delete from app.topic_law_runs"))).rejects.toThrow(/permission denied/);
      await expect(asUser(bob, (_d, c) => c.query("update app.topic_law_runs set started_at = now() - interval '8 days'"))).rejects.toThrow(/permission denied/);
    });
  });
});

describe("the route", () => {
  const post = (body: object, key: string | null = "sk-ant-test-0000") => POST(new Request("http://localhost/api/topics/law", { method: "POST", headers: key ? { "x-ai-key": key } : {}, body: JSON.stringify({ q: "hoverboards", step: "plan", provider: "anthropic", model: "claude-test", ...body }) }));
  it("needs a session, a key, a topic, and one Kestrel has not read itself", async () => {
    session.userId = null;
    expect((await post({})).status).toBe(401);
    session.userId = alice;
    expect((await post({}, null)).status).toBe(400);
    expect((await post({ q: "" })).status).toBe(400);
    expect((await post({ q: "abortion" })).status).toBe(400);
    expect((await post({ step: "delete" })).status).toBe(400);
    expect(await (await post({ step: "state", state: "zz" })).json()).toEqual({ status: "failed", kind: "no_code" });
  });
  it("tells a signed-in reader what they have left, and nobody else (K-1193)", async () => {
    const get = (q: string) => GET(new Request(`http://localhost/api/topics/law?q=${encodeURIComponent(q)}`));
    session.userId = null;
    expect((await get("hoverboards")).status).toBe(401);
    session.userId = alice;
    expect((await get("")).status).toBe(400);
    expect(await (await get("hoverboards")).json()).toMatchObject({ limit: LAW_WEEKLY.public, begun: false });
  });
});
