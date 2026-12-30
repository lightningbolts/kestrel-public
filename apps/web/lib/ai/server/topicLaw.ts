// The law on any topic, read by a signed-in reader's own model and kept for everyone (K-1082, decision
// 0940). Two steps: a plan for the topic, its words tried on the codes, then one state at a time. A step someone
// else is running is waited for by asking again, never paid for twice. The key arrives per call and is
// sent only to its provider: it is never stored or logged (decision 0681).
import type { ClientBase } from "pg";
import { withPublic } from "@/lib/data/public";
import { asUser } from "@/lib/db";
import { BUILTIN_CODES } from "@/lib/data/statutes";
import { ADAPTERS } from "@/lib/ai/providers";
import { ProviderError, type KeyProvider, type ProviderErrorKind } from "@/lib/ai/providers/types";
import { logGeneration, settleGeneration, usedToday } from "@/lib/ai/server/store";
import { shownLaw, type StoredLaw } from "@/lib/topics/law/compare";
import { PART, countWords, namesInLaw, searchLaw, sectionsByQuestion } from "./lawSearch";
import { LAW_RUN_CALLS, LAW_WEEKLY, PLAN_CALLS, TOGETHER, mostCalls, type LawAllowance } from "@/lib/topics/law/cost";
import { FIRST_WEIGHT, SAMPLE_EACH, SAMPLE_SECTIONS, chooseSections, sectionsToRead, headingQuery, sampleStates, withBare, withoutIdle, type FoundSection, type LawPassage } from "@/lib/topics/law/find";
import { LAW_VERSION, OLDER_LAW_VERSIONS, faultsKept, isEnough, pooled, tallies, checkPrompt, excerpt, nearPlaces, shareRoom, passageAt, parsePlan, planPrompt, propagateLimits, readAnswers, readPrompt, settlePrompt, secondSaid, agreed, borneOut, isGeneral, items, thirdPrompt, thirdSaid, settled, severalHold, type Second, type PlanPolicy, type Open, type Failed, type GapInfo, balanced, billQuery, unbalanced, type Moving, type Evidence, type Gaps, type PlanTopic, type LawPlan, type LawReading, type LawSection, type Settled } from "@/lib/topics/law/plan";
import { todayIso, together, type Covers } from "@/lib/topics/law/scope";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";

const CLAIM = "3 minutes";
const CALL_MS = 120_000;
const MAX_TOKENS = 8_000;
/** A plan tries up to eight questions and lists every passage that answers each (K-1209). */
const PLAN_TOKENS = 16_000;
const MAX_CHARS = 120_000;
/** The most of any one section: the parts around the topic's words when it is longer. */
const SECTION_CHARS = 9_000;
/** And of a very long one, where the words that matter can be far apart (K-1186). */
const LONG_CHARS = 18_000;

export type LawStepResult =
  | { status: "done" }
  | { status: "busy" }
  | { status: "refused" }
  | { status: "failed"; kind: ProviderErrorKind | "limit_reached" | "no_plan" | "no_code" | "unreadable" | /** No section of any code was found for the topic (K-1205). */ "no_law" | /** Fewer than two questions were found that most states' laws answer (K-1209). */ "too_few" };
type Kind = Extract<LawStepResult, { status: "failed" }>["kind"];

type Deps = { userId: string; key: string; provider: KeyProvider; model: string; signal?: AbortSignal; fetch?: typeof fetch; /** The day the law is read for; the clock's when absent (K-1221). */ today?: string };
type CodeRow = { abbr: string; jurisdictionId: string; loadedAt: Date | string | null };

const isState = (abbr: string) => abbr !== "us" && Object.hasOwn(TOPIC_PLACES, abbr);

async function codes(c: ClientBase): Promise<CodeRow[]> {
  const { rows } = await c.query<CodeRow>(`select abbr, jurisdiction_id as "jurisdictionId", loaded_at as "loadedAt" from core.statute_codes`);
  const by = new Map<string, CodeRow>(Object.values(BUILTIN_CODES).map((k) => [k.abbr, { abbr: k.abbr, jurisdictionId: k.jurisdictionId, loadedAt: null }]));
  for (const row of rows) by.set(row.abbr, row);
  return [...by.values()].filter((r) => isState(r.abbr)).sort((a, b) => a.abbr.localeCompare(b.abbr));
}

/** The states whose code Kestrel holds. */
export const heldCodes = async (c: ClientBase): Promise<string[]> => (await codes(c)).map((r) => r.abbr);

/** What a page shows for a topic, or null when nobody has asked for it yet. One read by key. */
export async function storedLaw(c: ClientBase, key: string): Promise<StoredLaw | null> {
  const { rows } = await c.query<{ version: string; plan: LawPlan; states: { abbr: string; readings: LawReading[]; gaps: Gaps | null; sections: number; readOn: string; stale: boolean; model: string }[] }>(
    `select t.prompt_version as version, t.plan, coalesce((select jsonb_agg(jsonb_build_object('abbr', s.abbr, 'readings', s.readings, 'gaps', s.gaps, 'sections', s.sections,
              'readOn', to_char(s.done_at, 'YYYY-MM-DD'), 'stale', s.done_at < now() - interval '90 days', 'model', s.model) order by s.abbr)
              from app.topic_law_states s where s.topic_law_id = t.id and s.status = 'done'), '[]') as states
       from app.topic_laws t
      where t.topic_key = $1 and t.prompt_version = any($2::text[]) and t.status = 'done'`,
    [key, [LAW_VERSION, ...OLDER_LAW_VERSIONS]],
  );
  if (rows.length === 0) return null;
  const held = await heldCodes(c);
  const of = (version: string): StoredLaw | null => {
    const row = rows.find((r) => r.version === version);
    return row ? { key, version, plan: row.plan, states: row.states, held } : null;
  };
  // Fold from oldest to newest through shownLaw so a partially read newer version never masks a more complete older one (K-1224).
  const older = [...OLDER_LAW_VERSIONS].reverse().map(of).reduce<StoredLaw | null>((prev, cur) => shownLaw(cur, prev), null);
  return shownLaw(of(LAW_VERSION), older);
}

/** Comparisons a user's best plan includes in 7 days (K-1193, decision 0969). */
const weekly = (plan: string | null | undefined): number => LAW_WEEKLY[plan && Object.hasOwn(LAW_WEEKLY, plan) ? (plan as keyof typeof LAW_WEEKLY) : "public"];

/** This user's comparison of the topic that has room for `need` more calls. States are read anew after 90 days, so that is a new one. */
async function begun(c: ClientBase, userId: string, key: string, need: number): Promise<string | null> {
  const { rows } = await c.query<{ id: string }>(
    `select id from app.topic_law_runs
      where user_id = $1 and topic_key = $2 and prompt_version = $3 and started_at > now() - interval '90 days' and calls + $4 <= ${LAW_RUN_CALLS}
      order by started_at desc limit 1`,
    [userId, key, LAW_VERSION, need],
  );
  return rows[0]?.id ?? null;
}

/**
 * The comparison these calls belong to: the one this user began, or a new one when their plan has one
 * left this week; null when it has none. Going on with one is never counted again.
 */
async function run(c: ClientBase, userId: string, key: string, need: number): Promise<string | null> {
  const { plan } = await usedToday(c, userId); // takes the user's lock
  const open = await begun(c, userId, key, need);
  if (open) return open;
  const { rows } = await c.query<{ id: string }>(
    `insert into app.topic_law_runs (user_id, topic_key, prompt_version)
     select $1, $2, $3 where (select count(*) from app.topic_law_runs where user_id = $1 and started_at > now() - interval '7 days') < $4
     returning id`,
    [userId, key, LAW_VERSION, weekly(plan)],
  );
  return rows[0]?.id ?? null;
}

/** What the page says before a comparison starts. `next`: when one opens up, once all are used. */
export async function lawAllowance(c: ClientBase, userId: string, key: string): Promise<LawAllowance> {
  const { plan } = await usedToday(c, userId);
  const limit = weekly(plan);
  const { rows } = await c.query<{ at: Date }>(
    "select started_at as at from app.topic_law_runs where user_id = $1 and started_at > now() - interval '7 days' order by started_at desc",
    [userId],
  );
  const frees = rows[limit - 1]?.at;
  return { limit, used: rows.length, begun: (await begun(c, userId, key, mostCalls(1))) !== null, next: frees ? new Date(frees.getTime() + 7 * 86_400_000).toISOString() : null };
}

/** Thrown in a claim's own transaction, so a claim nobody may pay for, or a comparison begun for work someone else has, is undone with it (K-1205). */
class NoRoom extends Error {}

/** One whole answer, with its log row settled whatever happens. */
async function ask(deps: Deps, logId: string, prompt: { system: string; user: string }, maxTokens = MAX_TOKENS): Promise<{ text: string; model: string } | ProviderErrorKind> {
  const started = Date.now();
  const own = new AbortController();
  const stop = () => own.abort();
  deps.signal?.addEventListener("abort", stop);
  if (deps.signal?.aborted) stop();
  const timer = setTimeout(stop, CALL_MS);
  let kind: ProviderErrorKind | null = null;
  let text = "";
  let end = { model: deps.model, inputTokens: null as number | null, outputTokens: null as number | null };
  try {
    if (own.signal.aborted) throw new ProviderError("aborted");
    const stream = ADAPTERS[deps.provider]({ key: deps.key, model: deps.model, ...prompt, maxTokens, temperature: 0, signal: own.signal, fetch: deps.fetch });
    let step = await stream.next();
    while (!step.done) {
      text += step.value;
      step = await stream.next();
    }
    end = step.value;
  } catch (error) {
    kind = error instanceof ProviderError ? error.kind : "provider_error";
  } finally {
    clearTimeout(timer);
    deps.signal?.removeEventListener("abort", stop);
  }
  await asUser(deps.userId, (_db, c) =>
    settleGeneration(c, logId, {
      model: end.model,
      status: kind === null ? "done" : kind === "key_rejected" ? "rejected" : "failed",
      errorKind: kind,
      msTotal: Date.now() - started,
      inputTokens: end.inputTokens,
      outputTokens: end.outputTokens,
    }),
  );
  return kind ?? { text, model: end.model };
}

/** Counts a call on the reader's comparison and logs it; null when the comparison has none left. */
const logStart = async (c: ClientBase, deps: Deps, runId: string): Promise<string | null> => {
  const { rowCount } = await c.query(`update app.topic_law_runs set calls = calls + 1 where id = $1 and calls < ${LAW_RUN_CALLS}`, [runId]);
  if (!rowCount) return null;
  return logGeneration(c, { userId: deps.userId, provider: deps.provider, model: deps.model, task: "topic_law", status: "failed", errorKind: "interrupted" });
};

/** States whose headings, or bills, must print the reader's words side by side for only those to be shown. */
const SIDE_BY_SIDE = 5;
/**
 * A topic's words side by side, or null when it is one word or already a phrase (K-1209). Apart, they
 * name other things: "security for public deposits" and "security interests in deposit accounts" are
 * no security deposits, and questions were built on both.
 */
export const phraseOf = (query: string): string | null => (query.includes("&") ? query.replace(/\s*&\s*/g, " <-> ") : null);
const billPhrase = (query: string): string | null => (/^[^"\s]+(?:\s+[^"\s]+)+$/.test(query) && !/(?:^|\s)(?:or|-\S+)(?:\s|$)/i.test(query) ? `"${query}"` : null);
/** What the words side by side find when that is enough states, else what they find anywhere. */
async function closest(close: string | null, loose: string, look: (query: string) => Promise<{ found: string[]; places: number }>): Promise<string[]> {
  const near = close ? await look(close) : null;
  return near && near.places >= SIDE_BY_SIDE ? near.found : (await look(loose)).found;
}

/** Headings a plan is shown, at most a few from any one state. */
const PLAN_HEADINGS = 40;

/** What state codes call the topic, a few headings from each state. None when the search fails or runs long. */
export async function topicHeadings(c: ClientBase, query: string): Promise<string[]> {
  if (!query) return [];
  await c.query("set local statement_timeout = '5s'");
  return closest(phraseOf(query), query, async (q) => {
    const { rows } = await c.query<{ abbr: string; heading: string }>(
      `with hits as materialized (
         select jurisdiction_id, heading, level, sort_key from core.statute_nodes
          where removed_at is null and to_tsvector('simple', heading) @@ to_tsquery('simple', $1) limit 2000),
       ranked as (
         select j.abbr, h.heading, row_number() over (partition by j.abbr order by (h.level = 'section'), h.sort_key) as n
           from hits h join core.jurisdictions j on j.id = h.jurisdiction_id
          where j.abbr <> 'us' and h.heading !~* '\\m(repealed|reserved|expired|renumbered)\\M')
       select abbr, heading from ranked where n <= 3 order by n, abbr limit ${PLAN_HEADINGS}`,
      [q],
    );
    return { places: new Set(rows.map((r) => r.abbr)).size, found: rows.map((r) => `${r.abbr.toUpperCase()}: ${r.heading.replace(/\s+/g, " ").trim().slice(0, 140)}`) };
  });
}

/** Word pairs of headings a plan is shown, and the headings read for them: more than any topic's but the widest. */
const COMMON = 45;
const COMMON_READ = 20_000;

/**
 * What most states legislate on within a topic (K-1209): the word pairs their headings on it print, by
 * how many states print each, with two headings that hold it. A model asked for questions most states
 * answer can only guess which those are; this is counted. None when the search fails or runs long.
 */
export async function topicCommon(c: ClientBase, query: string): Promise<string[]> {
  if (!query) return [];
  await c.query("set local statement_timeout = '8s'");
  return closest(phraseOf(query), query, async (q) => {
    const { rows } = await c.query<{ pair: string; places: number; headings: string[] }>(
      `with hits as materialized (
         select n.jurisdiction_id, n.heading, regexp_split_to_array(lower(regexp_replace(n.heading, '[^[:alpha:] -]', ' | ', 'g')), '\\s+') as w
           from core.statute_nodes n
          where n.removed_at is null and to_tsvector('simple', n.heading) @@ to_tsquery('simple', $1)
            and n.jurisdiction_id <> 'ocd-jurisdiction/country:us/government' limit ${COMMON_READ}),
       pairs as materialized (
         select h.jurisdiction_id, h.heading, regexp_replace(h.w[i] || ' ' || h.w[i + 1], '([[:alpha:]]{3})s$', '\\1') as pair
           from hits h cross join lateral generate_series(1, least(array_length(h.w, 1) - 1, 30)) as i
          where length(h.w[i]) >= 2 and length(h.w[i + 1]) >= 2
            and (length(h.w[i]) > 3 or length(h.w[i + 1]) > 3)
            and not h.w[i] || ' ' || h.w[i + 1] ~ '\\m(a|an|as|at|be|by|do|if|in|is|it|no|of|on|or|so|to|up|us|all|and|any|are|but|for|has|her|his|its|may|new|not|now|one|our|out|per|see|she|the|too|two|use|was|way|who|you|with|from|that|other|than|this|such|under|within|into|when)\\M'),
       top as (
         select pair, count(distinct jurisdiction_id)::int as places from pairs group by pair
         having count(distinct jurisdiction_id) >= 3 order by places desc, pair limit ${COMMON})
       select t.pair, t.places, x.headings from top t cross join lateral (
         select array_agg(heading) as headings from (
           select distinct on (p.jurisdiction_id) p.heading from pairs p where p.pair = t.pair order by p.jurisdiction_id, length(p.heading) desc limit 40) d
          where true) x
        order by t.places desc, t.pair`,
      [q],
    );
    // Two headings each, none shown twice, so the list tells as much as it can.
    const seen = new Set<string>();
    const found = rows.map(({ pair, places, headings }) => {
      const own = headings.map((h) => oneLine(h).slice(0, 110)).filter((h) => !seen.has(h)).slice(0, 2);
      for (const h of own) seen.add(h);
      return `${pair} (${places} states)${own.length > 0 ? `: ${own.join("; ")}` : ""}`;
    });
    return { places: rows[0]?.places ?? 0, found };
  });
}

/** Titles of recent bills a plan is shown, one from each legislature (K-1205). */
const PROPOSED = 40;
const oneLine = (s: string) => s.replace(/\s+/g, " ").trim().slice(0, 160);

/** What legislatures are proposing on a topic: one bill of each from the last two years, its newest that names the topic in the title. None when the search fails or runs long. */
export async function topicProposed(c: ClientBase, query: string): Promise<string[]> {
  if (!query) return [];
  await c.query("set local statement_timeout = '8s'");
  return closest(billPhrase(query), query, async (q) => {
    const { rows } = await c.query<{ abbr: string; title: string }>(
      `select j.abbr, x.title from (
         select distinct on (b.jurisdiction_id) b.jurisdiction_id, b.title, b.last_action_on
           from core.bills b
          where b.removed_at is null and b.search @@ websearch_to_tsquery('english', $1) and b.last_action_on > current_date - interval '2 years'
          order by b.jurisdiction_id, (to_tsvector('english', b.title) @@ websearch_to_tsquery('english', $1)) desc, b.last_action_on desc) x
         join core.jurisdictions j on j.id = x.jurisdiction_id
        order by x.last_action_on desc limit ${PROPOSED}`,
      [q],
    );
    return { places: rows.length, found: rows.map((r) => `${r.abbr.toUpperCase()}: ${oneLine(r.title)}`) };
  });
}

/** What recent bills each question's own searches find. Without them when they cannot be counted in time. */
async function billsOn(plan: LawPlan): Promise<Moving> {
  const asked = plan.policies.map((p) => ({ key: p.key, q: billQuery(p.bills) })).filter((p) => p.q);
  if (asked.length === 0) return {};
  try {
    return await withPublic(async (c) => {
      await c.query("set local statement_timeout = '15s'");
      const { rows } = await c.query<{ key: string; bills: number; places: number; enacted: number; titles: string[] | null }>(
        `select x.key, r.* from unnest($1::text[], $2::text[]) as x(key, q) cross join lateral (
           select count(*)::int as bills, count(distinct b.jurisdiction_id)::int as places,
                  (count(*) filter (where b.stage = 'enacted'))::int as enacted,
                  (array_agg(b.title order by (to_tsvector('english', b.title) @@ websearch_to_tsquery('english', x.q)) desc, b.last_action_on desc))[1:5] as titles
             from core.bills b
            where b.removed_at is null and b.search @@ websearch_to_tsquery('english', x.q) and b.last_action_on > current_date - interval '2 years') r`,
        [asked.map((p) => p.key), asked.map((p) => p.q)],
      );
      return Object.fromEntries(rows.map(({ key, titles, ...n }) => [key, { ...n, titles: (titles ?? []).map(oneLine) }]));
    });
  } catch (error) {
    console.error("topic law: the bills on a plan's questions were not counted", error);
    return {};
  }
}

export type LawTopic = PlanTopic & { /** The search of bills on it. */ billsQuery?: string; headingsQuery?: string; /** Words that find it in the codes, added to the plan's. */ terms?: readonly string[] };

/** The topic's plan, made once. */
export async function planLaw(key: string, topic: LawTopic, deps: Deps): Promise<LawStepResult> {
  const { label } = topic;
  const got = await asUser(deps.userId, async (_db, c) => {
    const { rows: have } = await c.query<{ status: string }>("select status from app.topic_laws where topic_key = $1 and prompt_version = $2", [key, LAW_VERSION]);
    if (have[0]?.status === "done") return "done" as const;
    const { rows } = await c.query<{ id: string; claim: string }>(
      `insert into app.topic_laws (topic_key, label, prompt_version, status, provider, model) values ($1, $2, $3, 'pending', $4, $5)
       on conflict (topic_key, prompt_version) do update
         set status = 'pending', claimed_at = now(), provider = excluded.provider, model = excluded.model
       where topic_laws.status = 'failed' or (topic_laws.status = 'pending' and topic_laws.claimed_at < now() - interval '${CLAIM}')
       returning id, claimed_at::text as claim`,
      [key, label, LAW_VERSION, deps.provider, deps.model],
    );
    if (!rows[0]) return "busy" as const;
    const runId = await run(c, deps.userId, key, PLAN_CALLS);
    const logId = runId && (await logStart(c, deps, runId));
    if (!logId) throw new NoRoom();
    return { ...rows[0], runId, logId };
  }).catch((error: unknown) => {
    if (error instanceof NoRoom) return "limit" as const;
    throw error;
  });
  if (got === "done") return { status: "done" };
  if (got === "busy") return { status: "busy" };
  if (got === "limit") return { status: "failed", kind: "limit_reached" };
  // The time a claim was last renewed is also its owner's mark: whoever takes over a late one changes it, and the first can no longer write (K-1205).
  let claim = got.claim;
  const mine = "id = $1 and status = 'pending' and claimed_at = $2::timestamptz";
  /** Starts the claim over, so nobody else pays for the topic meanwhile; false when someone has taken it. */
  const renew = async (c: ClientBase): Promise<boolean> => {
    const { rows } = await c.query<{ claim: string }>(`update app.topic_laws set claimed_at = now() where ${mine} returning claimed_at::text as claim`, [got.id, claim]);
    if (rows[0]) claim = rows[0].claim;
    return rows.length > 0;
  };
  const end = async (kind: Kind | "refused"): Promise<LawStepResult> => {
    const owned = await asUser(deps.userId, async (_db, c) => (await c.query(`update app.topic_laws set status = 'failed' where ${mine}`, [got.id, claim])).rowCount);
    if (!owned) return { status: "busy" };
    return kind === "refused" ? { status: "refused" } : { status: "failed", kind };
  };
  let calls = 1;
  /** One more call for the plan. */
  const more = async (prompt: { system: string; user: string }) => {
    if (deps.signal?.aborted) return "aborted" as const;
    const logId = await asUser(deps.userId, async (_db, c) => ((await renew(c)) ? logStart(c, deps, got.runId) : ("lost" as const)));
    if (logId === "lost") return "provider_error" as const; // end() finds the claim gone and says so
    calls += 1;
    return logId ? ask(deps, logId, prompt, PLAN_TOKENS) : ("limit_reached" as const);
  };
  try {
    const headings = await withPublic((c) => topicHeadings(c, topic.headingsQuery ?? "")).catch((error: unknown) => {
      console.error("topic law: the topic's headings were not read", error);
      return [] as string[];
    });
    const proposed = await withPublic((c) => topicProposed(c, topic.billsQuery ?? "")).catch((error: unknown) => {
      console.error("topic law: the topic's bills were not read", error);
      return [] as string[];
    });
    const common = await withPublic((c) => topicCommon(c, topic.headingsQuery ?? "")).catch((error: unknown) => {
      console.error("topic law: what states' headings share was not read", error);
      return [] as string[];
    });
    const told: PlanTopic = { label, meaning: topic.meaning, headings, common, proposed };
    let answer: Awaited<ReturnType<typeof more>> = await ask(deps, got.logId, planPrompt(told), PLAN_TOKENS);
    // One passing error of the provider's cost the whole plan, and all paid for it (K-1209).
    let stumbled = answer === "provider_error";
    if (stumbled) answer = await more(planPrompt(told));
    if (typeof answer === "string") return await end(answer);
    let draft = parsePlan(answer.text);
    // K-1180: a small model refuses "AI". Where the codes or the bills name the topic it is wrong, so it is
    // asked once more, and so is one whose reply held no plan (K-1207): both would end the comparison here.
    const again = draft.kind === "bad" ? "unreadable" as const : draft.kind === "refused" && headings.length + proposed.length > 0 ? "refused" as const : null;
    if (again) {
      console.error(`topic law: a first draft was ${again}, a reply of ${answer.text.length} characters that begins ${JSON.stringify(answer.text.slice(0, 60))}`);
      answer = await more(planPrompt(told, again));
      if (typeof answer === "string") return await end(answer);
      draft = parsePlan(answer.text);
    }
    if (draft.kind !== "plan") return await end(draft.kind === "refused" ? "refused" : "unreadable");
    const named = (p: LawPlan): LawPlan => (topic.terms?.length ? { ...p, terms: [...new Set([...topic.terms, ...p.terms])] } : p);
    const look = async (p: LawPlan) => {
      if (!(await asUser(deps.userId, (_db, c) => renew(c)))) return null;
      return lawEvidence(key, p);
    };
    // Settled on the law its own words find, and asked once more when it breaks a rule code can see
    // (K-1189, K-1205). Words that find no law are bettered first, and looked up anew. A plan that no
    // law was held against is never stored: it would stand for every reader on a model's memory alone.
    let tried = named(draft.plan);
    let evidence = await look(tried);
    let best: (Settled & { model: string }) | null = null;
    /** Keep the latest plan that already passed `isEnough` so a later retry never turns a passing plan into `too_few` (K-1223). */
    let passing: (Settled & { model: string }) | null = null;
    let faults: readonly string[] = [];
    let unread = 0;
    while (evidence && calls < PLAN_CALLS) {
      const next = await more(settlePrompt(told, tried, evidence, faults));
      if (next === "provider_error" && !stumbled && calls < PLAN_CALLS) {
        stumbled = true;
        continue;
      }
      if (typeof next === "string") {
        // A plan already settled stands.
        if (passing || best) break;
        return await end(next);
      }
      const read = parsePlan(next.text, tried, evidence.passages, evidence.looked, evidence.read);
      if (read.kind !== "plan") {
        // Twice is enough: a model that cannot write the plan is not paid for again.
        if ((unread += 1) === 2) break;
        faults = best?.faults ?? ["The reply was not one JSON object with a name, terms and at least two policies."];
        continue;
      }
      if (evidence.passages.length === 0) {
        tried = named(read.plan);
        evidence = await look(tried);
        faults = [];
        if (evidence?.passages.length === 0) break;
        continue;
      }
      // Its questions may be new, so their bills are counted before it is weighed. What it measured is
      // kept beside what an earlier try did, and the best questions of both are taken (K-1209).
      const moving = await billsOn(read.plan);
      const pool: Settled & { model: string } = { ...pooled({ ...read, plan: named(read.plan), moving, billsIn: proposed.length }, best), model: next.model };
      best = pool;
      const enough = isEnough(pool);
      if (enough) passing = pool;
      const off = [...faultsKept(pool), ...unbalanced(pool)];
      if (enough && off.length === 0) break;
      if (!enough && calls + 2 <= PLAN_CALLS) {
        // Questions few states answer are not mended by asking them again: others are drafted, told how
        // these did, and get passages of their own.
        const other = await more(planPrompt(told, null, tallies(pool)));
        const redraft = typeof other === "string" ? null : parsePlan(other.text);
        if (redraft?.kind === "plan") {
          const wider = await look(named(redraft.plan)).catch(() => null);
          if (wider && wider.passages.length > 0) {
            tried = named(redraft.plan);
            evidence = wider;
            faults = [];
            continue;
          }
        }
        if (other === "aborted") break;
      }
      // Looked up anew with the better words before the next try, which costs the reader's key nothing.
      // The passages then have other numbers, so faults that name one by its number no longer hold.
      tried = pool.plan;
      faults = off;
      const wider = calls < PLAN_CALLS ? await look(tried).catch(() => null) : null;
      if (wider && wider.passages.length > 0) {
        evidence = wider;
        faults = faults.filter((f) => !/\bpassages \d/i.test(f));
      }
    }
    const chosen = passing ?? best;
    if (!chosen) return await end(evidence?.passages.length === 0 ? "no_law" : "unreadable");
    // Stored, it would stand for every reader with most of its map blank.
    if (!isEnough(chosen)) return await end("too_few");
    const { model } = chosen;
    const plan = balanced(chosen);
    if (plan.policies.length === 0) return await end("unreadable");
    const kept = await withPublic((c) => countWords(c, plan)).then((counts) => withBare(withoutIdle(plan, counts), counts), () => plan);
    const stored = await asUser(deps.userId, async (_db, c) =>
      (await c.query(`update app.topic_laws set status = 'done', plan = $3, model = $4, done_at = now() where ${mine}`, [got.id, claim, JSON.stringify(kept), model])).rowCount);
    return stored ? { status: "done" } : { status: "busy" };
  } catch (error) {
    // The codes could not be read. Said as a failure, so the topic is free to be tried again.
    console.error("topic law: a plan was not made", error);
    return end("provider_error");
  }
}

/** The most of a passage shown to the call that settles a plan. */
const PASSAGE_CHARS = 2_600;

/** No code is begun after this long, so a claim outlasts the looking. */
const EVIDENCE_MS = 60_000;

/**
 * What a plan's words find in the codes. Counts and names that cannot be read are left out. But when no
 * passage was found and a code could not be read, that is a failure and never "no such law".
 */
export async function lawEvidence(key: string, plan: LawPlan): Promise<Evidence> {
  const missed = <T,>(what: string, without: T) => (error: unknown): T => {
    console.error(`topic law: ${what} not read`, error);
    return without;
  };
  const [held, counts, names, moving] = await Promise.all([
    withPublic(codes),
    withPublic((c) => countWords(c, plan)).catch(missed("the counts of a plan's words were", [])),
    withPublic((c) => namesInLaw(c, plan)).catch(missed("the names in headings were", [])),
    billsOn(plan),
  ]);
  const tried = withBare(withoutIdle(plan, counts), counts);
  const from = Date.now();
  let broke: unknown = null;
  const ids = sampleStates(counts, held.map((h) => h.jurisdictionId), key);
  const queue = ids.entries();
  // A code that could not be read stays out: it is not one that holds no answer.
  const found: (LawPassage[] | undefined)[] = [];
  await Promise.all(Array.from({ length: SAMPLES_AT_ONCE }, async () => {
    for (const [i, id] of queue) {
      if (Date.now() - from > EVIDENCE_MS) break;
      found[i] = await withPublic((c) => samplesOf(c, held.find((h) => h.jurisdictionId === id)!, tried)).catch((error: unknown) => {
        broke = error;
        return missed("a sample of one code was", undefined)(error);
      });
    }
  }));
  const passages = found.flatMap((f) => f ?? []);
  if (passages.length === 0 && broke) throw broke;
  return { counts, names, passages, held: held.length, tried, looked: found.filter(Boolean).length, read: ids.flatMap((id, i) => (found[i] ? [TOPIC_PLACES[held.find((h) => h.jurisdictionId === id)!.abbr]!] : [])), moving };
}

/**
 * The best finds of one code, each section once, cut to where the questions that found it are ruled on
 * (K-1209). One window on the first find of each question missed the law most states share: a deposit's
 * cap stands in the same long section as its return, and a law on fees in place of deposits came before it.
 */
async function samplesOf(c: ClientBase, code: CodeRow, plan: LawPlan): Promise<LawPassage[]> {
  const best = chooseSections(await sectionsByQuestion(c, code.jurisdictionId, plan), [], plan, SAMPLE_EACH, SAMPLE_SECTIONS);
  const bodies = await newestText(c, code.jurisdictionId, best.map((s) => s.cite));
  return best.flatMap((s) => {
    const body = bodies.get(s.cite)?.trim();
    if (!body) return [];
    const near = s.asked.map((q) => nearPlaces(body, plan.policies[q]!.about ?? [], plan.policies[q]!.says ?? []));
    const places = [0, 1].flatMap((turn) => near.flatMap((at) => at[turn] ?? []));
    return [{ place: TOPIC_PLACES[code.abbr]!, cite: s.cite, heading: s.heading, text: passageAt(body, places, PASSAGE_CHARS), for: s.asked.map((q) => plan.policies[q]!.key) }];
  });
}

/** The newest text of each section. */
async function newestText(c: ClientBase, jurisdictionId: string, cites: readonly string[]): Promise<Map<string, string>> {
  const { rows } = await c.query<{ cite: string; body: string }>(
    `select distinct on (cite) cite, body from core.statutes
      where jurisdiction_id = $1 and cite = any($2::text[]) order by cite, as_of desc`,
    [jurisdictionId, cites],
  );
  return new Map(rows.map((b) => [b.cite, b.body]));
}

/**
 * The parts of the code each section stands in, widest first (K-1209). "Any covenant not to compete is
 * void" in a chapter on homemaker agencies bans no one else's, and the section alone does not say so.
 */
async function partsOf(c: ClientBase, jurisdictionId: string, cites: readonly string[]): Promise<Map<string, string>> {
  const { rows } = await c.query<{ of: string; within: string }>(
    `with recursive up as (
       select cite as of, parent_cite, 0 as d, null::text as heading from core.statute_nodes
        where jurisdiction_id = $1 and cite = any($2::text[]) and removed_at is null
       union all
       select u.of, n.parent_cite, u.d + 1, n.heading
         from up u join core.statute_nodes n on n.jurisdiction_id = $1 and n.cite = u.parent_cite and n.removed_at is null
        where u.d < 8)
     select of, string_agg(left(heading, 120), ' > ' order by d desc) as within from up where heading is not null group by of`,
    [jurisdictionId, cites],
  );
  return new Map(rows.map((r) => [r.of, r.within]));
}

/** States of one request read at the same time: a Worker may hold six connections open at once. */
/** States sampled in parallel during planning: kept at 3 to bound concurrent DB reads. */
const SAMPLES_AT_ONCE = 3;
/** States read in parallel inside one batch: matches TOGETHER (5) so a batch finishes Look 1 in one wave instead of two serial waves (K-1229, decision 0997). */
const LOOKS_AT_ONCE = TOGETHER;

/** The sections of one code that may answer the plan's questions, with their newest text, and the questions whose own search found any. */
export async function lawSections(c: ClientBase, jurisdictionId: string, plan: LawPlan): Promise<{ sections: (LawSection & { asked: number[] })[]; found: string[]; /** Part of the code could not be searched in time. */ partial?: true }> {
  await c.query("set local statement_timeout = '15s'");
  const { asked, partial } = await searchLaw(c, jurisdictionId, plan);
  const less = partial ? { partial: true as const } : {};
  const found = plan.policies.filter((_, q) => asked.some((s) => s.q === q)).map((p) => p.key);
  const query = headingQuery(plan.terms);
  const { rows } = !query ? { rows: [] } : await c.query<FoundSection>(
    `with recursive hits as materialized (
       select cite, level, heading, sort_key from core.statute_nodes
        where jurisdiction_id = $1 and removed_at is null and to_tsvector('simple', heading) @@ to_tsquery('simple', $2)
        order by (level = 'section'), sort_key limit 400),
     tops as (select cite from hits where level <> 'section' limit 20),
     under as (
       select n.cite, n.level, n.heading, n.sort_key, 1 as deep
         from tops t join core.statute_nodes n on n.jurisdiction_id = $1 and n.parent_cite = t.cite and n.removed_at is null
       union all
       select n.cite, n.level, n.heading, n.sort_key, u.deep + 1
         from under u join core.statute_nodes n on n.jurisdiction_id = $1 and n.parent_cite = u.cite and n.removed_at is null
        where u.level <> 'section' and u.deep < 4),
     sections as (
       select cite, heading, sort_key, true as named, false as under from hits where level = 'section'
       union all
       select cite, heading, sort_key, false, true from (select * from under where level = 'section' limit 800) x)
     select cite, max(heading) as heading, bool_or(named) as named, bool_or(under) as under
       from sections group by cite, sort_key order by sort_key limit 1000`,
    [jurisdictionId, query],
  );
  const picked = sectionsToRead(asked, rows, plan);
  if (picked.length === 0) return { sections: [], found, ...less };
  const by = await newestText(c, jurisdictionId, picked.map((p) => p.cite));
  const parts = await partsOf(c, jurisdictionId, picked.map((p) => p.cite));
  const sections = picked.flatMap((p) => {
    const body = by.get(p.cite)?.trim();
    const within = parts.get(p.cite);
    return body ? [{ cite: p.cite, heading: p.heading, body, asked: p.asked, ...(within ? { within } : {}) }] : [];
  });
  return { sections, found, ...less };
}

type Claimed = { abbr: string; place: string; runId: string; /** When it was last renewed: its owner's mark (K-1205). */ claim: string; law: { id: string; plan: LawPlan; label: string }; code: Awaited<ReturnType<typeof codes>>[number] };
/** A state whose first look is over: what holds so far, and what did not. */
type Looked = Claimed & { readings: LawReading[]; sections: LawSection[]; sent: number; model: string; found: string[]; partial?: true; failed: Failed[] };
type Doubt = { policy: string } & Omit<GapInfo, "why">;

/** Takes a state to read, or says why it cannot be taken. `need`: the calls its whole group may make. */
async function claimState(key: string, abbr: string, deps: Deps, need: number): Promise<Claimed | LawStepResult> {
  if (!isState(abbr)) return { status: "failed", kind: "no_code" };
  return asUser(deps.userId, async (_db, c): Promise<Claimed | LawStepResult> => {
    const { rows } = await c.query<{ id: string; plan: LawPlan; label: string }>("select id, plan, label from app.topic_laws where topic_key = $1 and prompt_version = $2 and status = 'done'", [key, LAW_VERSION]);
    const law = rows[0];
    if (!law) return { status: "failed", kind: "no_plan" };
    const code = (await codes(c)).find((r) => r.abbr === abbr);
    if (!code) return { status: "failed", kind: "no_code" };
    const { rows: have } = await c.query<{ done: boolean }>(
      "select status = 'done' and done_at >= now() - interval '90 days' as done from app.topic_law_states where topic_law_id = $1 and abbr = $2",
      [law.id, abbr],
    );
    if (have[0]?.done) return { status: "done" };
    const { rows: claimed } = await c.query<{ claim: string }>(
      `insert into app.topic_law_states (topic_law_id, abbr, status, provider, model) values ($1, $2, 'pending', $3, $4)
       on conflict (topic_law_id, abbr) do update
         set status = 'pending', claimed_at = now(), provider = excluded.provider, model = excluded.model
       where topic_law_states.status = 'failed'
          or (topic_law_states.status = 'pending' and topic_law_states.claimed_at < now() - interval '${CLAIM}')
          or (topic_law_states.status = 'done' and topic_law_states.done_at < now() - interval '90 days')
       returning claimed_at::text as claim`,
      [law.id, abbr, deps.provider, deps.model],
    );
    if (!claimed[0]) return { status: "busy" };
    // A state is taken only with room for every call it may make, so none is paid for and lost half-way.
    const runId = await run(c, deps.userId, key, need);
    if (!runId) throw new NoRoom();
    return { abbr, place: TOPIC_PLACES[abbr]!, runId, claim: claimed[0].claim, law, code };
  }).catch((error: unknown): LawStepResult => {
    if (error instanceof NoRoom) return { status: "failed", kind: "limit_reached" };
    throw error;
  });
}

/** One state's law on a planned topic. */
export const readStateLaw = async (key: string, abbr: string, deps: Deps): Promise<LawStepResult> => (await readStatesLaw(key, [abbr], deps))[abbr]!;

/**
 * The law of one state, or of up to TOGETHER (K-1186). Each state's sections are always read in calls
 * of its own; states read together share only the second look, where every answer is judged alone from
 * its own section. One state's failure is only that state's.
 */
export async function readStatesLaw(key: string, abbrs: readonly string[], deps: Deps): Promise<Record<string, LawStepResult>> {
  const states = [...new Set(abbrs)].slice(0, TOGETHER);
  const results: Record<string, LawStepResult> = {};
  const today = deps.today ?? todayIso();
  const claimed: Claimed[] = [];
  for (const abbr of states) {
    const got = await claimState(key, abbr, deps, mostCalls(states.length));
    if ("status" in got) results[abbr] = got;
    else claimed.push(got);
  }
  if (claimed.length === 0) return results;

  /** The marks of the states still held, by state: one write at a time, since each renewal changes them. */
  const marks = new Map(claimed.map((s) => [s.abbr, s.claim]));
  let last: Promise<unknown> = Promise.resolve();
  const inTurn = <T,>(work: () => Promise<T>): Promise<T> => {
    const mine = last.then(work);
    last = mine.catch(() => undefined);
    return mine;
  };
  /** Settles a state if it is still this request's; false when another reader has taken it over. */
  const finish = (s: Claimed, status: "done" | "failed", o: { readings?: LawReading[]; gaps?: Gaps; sent?: number; model?: string } = {}): Promise<boolean> =>
    inTurn(() => asUser(deps.userId, async (_db, c) => {
      const { rowCount } = await c.query(
        `update app.topic_law_states set status = $3, readings = $4, sections = $5, law_as_of = $6, model = $7, gaps = $8,
                done_at = case when $3 = 'done' then now() end
          where topic_law_id = $1 and abbr = $2 and status = 'pending' and claimed_at = $9::timestamptz`,
        [s.law.id, s.abbr, status, JSON.stringify(o.readings ?? []), o.sent ?? 0, s.code.loadedAt, o.model ?? deps.model, JSON.stringify(o.gaps ?? {}), marks.get(s.abbr)],
      );
      return rowCount === 1;
    }));
  const fail = async (s: Claimed, kind: Kind, sent = 0): Promise<null> => {
    results[s.abbr] = (await finish(s, "failed", { sent })) ? { status: "failed", kind } : { status: "busy" };
    return null;
  };
  const broke = async (s: Claimed, error: unknown): Promise<null> => {
    console.error("topic law: a state's sections were not read", s.abbr, error);
    results[s.abbr] = { status: "failed", kind: "provider_error" };
    await finish(s, "failed").catch(() => undefined);
    return null;
  };
  /**
   * One call for the states in `whose`, counted on the reader's comparison. The claims of every state still open
   * start over with it, so nobody else pays for one that waits for the others.
   */
  const call = async (whose: readonly Claimed[], prompt: { system: string; user: string }) => {
    if (deps.signal?.aborted) return "aborted" as const;
    const logId = await inTurn(async () => {
      const open = claimed.filter((s) => !results[s.abbr]).map((s) => s.abbr);
      const got = await asUser(deps.userId, async (_db, c) => {
        const { rows } = await c.query<{ abbr: string; claim: string }>(
          `update app.topic_law_states s set claimed_at = now() from unnest($2::text[], $3::timestamptz[]) as x(abbr, claim)
            where s.topic_law_id = $1 and s.abbr = x.abbr and s.claimed_at = x.claim and s.status = 'pending' returning s.abbr, s.claimed_at::text as claim`,
          [claimed[0]!.law.id, open, open.map((abbr) => marks.get(abbr))]);
        return { rows, logId: whose.some((s) => rows.some((r) => r.abbr === s.abbr)) ? await logStart(c, deps, whose[0]!.runId) : ("lost" as const) };
      });
      for (const r of got.rows) marks.set(r.abbr, r.claim);
      return got.logId;
    });
    // Another reader took every one of them over: finishing finds the claims gone and says they are busy.
    if (logId === "lost") return "provider_error" as const;
    return logId ? ask(deps, logId, prompt) : ("limit_reached" as const);
  };
  /** Why each question without an answer has none: said on the page, so a blank is never read as "no rule". */
  const gapsBut = (s: Looked, readings: readonly LawReading[], doubts: readonly Doubt[]): Gaps =>
    Object.fromEntries(s.law.plan.policies.filter((p) => !readings.some((r) => r.policy === p.key && isGeneral(p, r, today))).map((p) => {
      const doubt = doubts.find((u) => u.policy === p.key);
      if (doubt) {
        const { cite, quote, said, maybe, orNone } = doubt;
        return [p.key, { why: "unsettled", ...(cite ? { cite } : {}), ...(quote ? { quote } : {}), ...(said ? { said } : {}), ...(maybe?.length ? { maybe } : {}), ...(orNone ? { orNone } : {}) }];
      }
      // Part of the code was not searched, so "no law found" would claim more than is known.
      if (s.partial) return [p.key, { why: "unsettled" }];
      return [p.key, { why: s.found.includes(p.key) ? "none" : "nothing" }];
    }));
  const done = async (s: Looked, readings: LawReading[], doubts: readonly Doubt[]) => {
    const failedDoubts: Doubt[] = s.failed.map((f) => ({
      policy: f.policy,
      ...(f.cite && s.sections.some((x) => x.cite === f.cite) ? { cite: f.cite } : {}),
    }));
    const kept = await finish(s, "done", { readings, gaps: gapsBut(s, readings, [...doubts, ...failedDoubts]), sent: s.sent, model: s.model });
    results[s.abbr] = { status: kept ? "done" : "busy" };
  };

  /** The first look at a state, and one more at the answers that failed a check. */
  const look = async (s: Claimed): Promise<Looked | null> => {
    const { plan } = s.law;
    const { sections, found, partial } = await withPublic((c) => lawSections(c, s.code.jurisdictionId, plan));
    // Nothing to read is an answer too, and needs no model.
    if (sections.length === 0) return { ...s, readings: [], sections: [], sent: 0, model: deps.model, found, partial, failed: [] };
    const room = shareRoom(sections.map((x) => Math.min(x.body.length, x.body.length > PART ? LONG_CHARS : SECTION_CHARS)), MAX_CHARS, sections.map((_, i) => (i < plan.policies.length * 2 ? FIRST_WEIGHT : 1)));
    const sent: LawSection[] = [];
    const whole: LawSection[] = [];
    for (const [i, { asked, ...section }] of sections.entries()) {
      // The phrases of the questions that chose it come first: they are why it is here.
      const own = asked.map((q) => plan.policies[q]!);
      const words = [...new Set([...own, ...plan.policies].flatMap((p) => p.about ?? []).concat(plan.terms))];
      const near = section.body.length > room[i]! ? own.map((p) => nearPlaces(section.body, p.about ?? [], p.says ?? [])) : [];
      const best = Array.from({ length: 4 }, (_, n) => near.flatMap((found) => found[n] ?? [])).flat();
      const body = excerpt(section.body, words, room[i]!, best);
      sent.push({ ...section, body, for: own.map((p) => p.key) });
      whole.push(section);
    }
    // Quotes are looked for in the whole section, and only in sections that were sent.
    let answer = await call([s], readPrompt(plan, s.place, sent, [], s.law.label, today));
    if (typeof answer === "string") return fail(s, answer, sent.length);
    let first = readAnswers(answer.text, plan, whole);
    if (!first || first.failed.length > 0) {
      const failed = first?.failed ?? [];
      answer = await call([s], readPrompt(plan, s.place, sent, failed, s.law.label, today));
      if (typeof answer === "string") return fail(s, answer, sent.length);
      const again = readAnswers(answer.text, plan, whole, first ? failed.map((f) => f.policy) : undefined);
      if (!first && !again) return fail(s, "unreadable", sent.length);
      first = first ? { readings: [...first.readings, ...(again?.readings ?? [])], none: first.none, failed: again ? again.failed : failed } : again!;
    }
    return { ...s, readings: first.readings, sections: whole, sent: sent.length, model: answer.model, found, partial, failed: first.failed };
  };
  const looks: (Looked | null)[] = [];
  const next = claimed.entries();
  await Promise.all(Array.from({ length: SAMPLES_AT_ONCE }, async () => {
    for (const [i, s] of next) looks[i] = await look(s).catch((error: unknown) => broke(s, error));
  }));
  const looked = looks.filter((s) => s !== null);

  // Second look: each answer's section on its own, without the first answer. Only what both say is kept.
  const settle = async (s: Looked, work: () => Promise<unknown>) => { await work().catch((error: unknown) => broke(s, error)); };
  /** What a first look named without words that prove it: only a third look can bear it out (K-1212). */
  const unproved = (s: Looked): Open[] => s.failed.flatMap((f) => {
    const policy = s.law.plan.policies.find((p) => p.key === f.policy);
    const section = s.sections.find((x) => x.cite === f.cite);
    return policy && section && f.answer ? [{ place: s.place, policy, section, first: [f.answer], second: null, words: "" }] : [];
  });
  for (const s of looked.filter((x) => x.readings.length === 0 && unproved(x).length === 0)) await settle(s, () => done(s, [], []));
  const toCheck = looked.filter((s) => s.readings.length > 0);
  /** Every item in the order it is numbered, with the answers the second look gave it; null until it has said something. */
  const asked = toCheck.flatMap((s) => items(s.readings).map((own) => ({ s, own, said: null as string[] | null, second: null as Second | null })));
  /** A reading with whom it covers, as every look that judged it says: its own, and those given (K-1221). */
  const covered = (r: LawReading, ...looks: (Covers | null | undefined)[]): LawReading => {
    const rest = { ...r };
    for (const k of ["scope", "who", "limit"] as const) delete rest[k];
    return { ...rest, ...together([r, ...looks]) };
  };
  /** An item's readings that both looks bear out, in words that say the answer. */
  const proved = (policy: PlanPolicy, x: (typeof asked)[number]): LawReading[] =>
    borneOut(policy, x.own, x.said).filter((r) => !x.second?.unsaid.includes(r.answer)).map((r) => covered(r, x.second?.covers[r.answer]));
  let kind: Kind = "unreadable";
  try {
    // States that share the call would all be lost with one unreadable reply, so what has no verdict is asked for once more.
    for (let tries = 0; tries < (states.length > 1 ? 2 : 1); tries += 1) {
      const left = asked.filter((x) => x.said === null);
      if (left.length === 0) break;
      const whose = toCheck.filter((s) => left.some((x) => x.s === s)).map((s) => ({ ...s, readings: left.filter((x) => x.s === s).flatMap((x) => x.own) }));
      const checked = await call(whose, checkPrompt(whose[0]!.law.plan, whose, whose[0]!.law.label, today));
      if (typeof checked === "string") {
        kind = checked;
        break;
      }
      const judged = secondSaid(checked.text, left.map((x) => ({ place: x.s.place, policy: x.s.law.plan.policies.find((p) => p.key === x.own[0].policy)!, section: x.s.sections.find((y) => y.cite === x.own[0].cite) })));
      for (const [i, second] of judged.entries()) if (second) Object.assign(left[i]!, { said: second.answers, second });
    }
    // Re-run cross-question scope propagation across all settled Look 2 items so retries never lose earlier items on the same section.
    const propagated = propagateLimits(asked.map((x) => ({ place: x.s.place, policy: x.s.law.plan.policies.find((p) => p.key === x.own[0].policy)!, section: x.s.sections.find((y) => y.cite === x.own[0].cite), second: x.second })));
    for (const [i, second] of propagated.entries()) if (second) asked[i]!.second = second;
  } catch (error) {
    for (const s of toCheck) await broke(s, error);
  }
  // Two looks that differ on an answer, its quote, or whom it covers get a third (K-1212, K-1221), shared like the second.
  // Every state's open items are settled deterministically, never dependent on whether another state in the batch triggered Look 3.
  const left: { s: Looked; own: typeof asked; open: Open[] }[] = [];
  for (const s of looked.filter((x) => !results[x.abbr] && (x.readings.length > 0 || unproved(x).length > 0))) {
    const own = asked.filter((x) => x.s === s);
    // No verdict at all is a failed call, not a state whose answers were all turned down.
    if (own.length > 0 && own.every((x) => x.said === null)) {
      await settle(s, () => fail(s, kind, s.sent));
      continue;
    }
    const asOpen = (policy: PlanPolicy, x: (typeof own)[number]): Open[] => {
      const section = s.sections.find((y) => y.cite === x.own[0].cite);
      return section && x.said ? [{ place: s.place, policy, section, first: x.own.map((r) => r.answer), second: x.said, words: [...new Set(x.own.map((r) => r.quote))].join(" [...] ") }] : [];
    };
    const open = s.law.plan.policies.flatMap((policy) => {
      const mine = own.filter((x) => x.own[0].policy === policy.key);
      // Where a law may give several answers, one that a single look gave is still open beside those both gave.
      const differ = (x: (typeof mine)[number]) => x.own.some((r) => !x.said?.includes(r.answer)) || !!x.said?.some((a) => !x.own.some((r) => r.answer === a));
      const general = mine.some((x) => proved(policy, x).some((r) => isGeneral(policy, r, today)));
      const unclear = (x: (typeof mine)[number]) => (x.second?.unsaid.length ?? 0) > 0 || proved(policy, x).some((r) => r.scope === "unsure") || (!general && borneOut(policy, x.own, x.said).length === 0);
      return mine.filter((x) => unclear(x) || (severalHold(policy) && differ(x) && x.said?.length)).flatMap((x) => asOpen(policy, x));
    });
    left.push({ s, own, open: [...open, ...unproved(s)] });
  }
  const open = left.flatMap((x) => x.open);
  let thirds: ReturnType<typeof thirdSaid> = [];
  if (open.length > 0) {
    const whose = left.filter((x) => x.open.length > 0).map((x) => x.s);
    try {
      const reply = await call(whose, thirdPrompt(open, whose[0]!.law.label, today));
      if (typeof reply !== "string") thirds = thirdSaid(reply.text, open);
    } catch (error) {
      console.error("topic law: the third look failed", error);
    }
  }
  for (const { s, own, open: mineOpen } of left) {
    const kept: LawReading[] = [];
    const doubts: Doubt[] = [];
    const nothing: string[] = [];
    for (const policy of s.law.plan.policies) {
      const mine = own.filter((x) => x.own[0].policy === policy.key);
      const asking = mineOpen.filter((o) => o.policy === policy);
      if (mine.length === 0 && asking.length === 0) continue;
      const ends = asking.map((o) => ({ o, third: thirds[open.indexOf(o)] ?? null })).map((x) => ({ ...x, end: settled(x.o, x.third) }));
      // Whom each covers is what all the looks that gave it say, the third among them; also preserve verified dates/adjusts from Look 1 if Look 3 quoted a shorter passage.
      const earlier = (cite: string, answer: string) => mine.filter((x) => x.own[0].cite === cite).flatMap((x) => [x.own.find((r) => r.answer === answer), x.second?.covers[answer]]);
      const prevOf = (cite: string, answer: string) => mine.filter((x) => x.own[0].cite === cite).flatMap((x) => x.own).find((r) => r.answer === answer);
      const late = ends.flatMap((x) => (Array.isArray(x.end) ? x.end : [])).map((r) => {
        const prev = prevOf(r.cite, r.answer);
        const merged = covered(r, ...earlier(r.cite, r.answer));
        return { ...merged, ...(!merged.dates && prev?.dates ? { dates: prev.dates } : {}), ...(!merged.adjusts && prev?.adjusts ? { adjusts: prev.adjusts } : {}) };
      });
      const early = mine.flatMap((x) => proved(policy, x)).filter((r) => !late.some((l) => l.answer === r.answer && l.cite === r.cite));
      const best = agreed(policy, [...early, ...late], today);
      kept.push(...best);
      if (best.some((r) => isGeneral(policy, r, today))) continue;
      if (ends.length > 0 && ends.every((x) => x.end === "none")) {
        nothing.push(policy.key);
        continue;
      }
      const still = ends.filter((x) => x.end === null && !best.some((r) => r.cite === x.o.section.cite));
      // Where narrow or later rules are kept, only another section still open leaves the question unconfirmed.
      if (best.length > 0 && still.length === 0) continue;
      const about = still[0]?.o.section.cite ?? mine[0]?.own[0].cite;
      const named = still.filter((x) => x.o.section.cite === about).flatMap((x) => [...x.o.first, ...(x.o.second ?? []), ...(x.third?.named ?? [])]);
      doubts.push({
        policy: policy.key,
        cite: about,
        quote: mine.flatMap((x) => x.own).find((r) => r.cite === about)?.quote,
        said: [mine.flatMap((x) => x.own.map((r) => r.answer)).join(" "), mine.flatMap((x) => x.said ?? []).join(" ")],
        maybe: policy.answers.filter((a) => named.includes(a.key)).map((a) => a.key),
        ...(still.some((x) => x.o.section.cite === about && (x.o.second?.length === 0 || x.third?.named.length === 0)) ? { orNone: true as const } : {}),
      });
    }
    await settle(s, () => done({ ...s, failed: s.failed.filter((f) => !nothing.includes(f.policy)) }, kept, doubts));
  }
  return results;
}
