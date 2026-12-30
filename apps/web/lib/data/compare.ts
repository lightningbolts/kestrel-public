// Bills side by side, the machine-written synthesis of how they differ, and where a policy spread
// (K-58, decision 0069). Everything here reads precomputed rows: the bills, their stored plain and
// detailed summaries (K-53, K-54), core.related_bills (K-54), and core.bill_comparisons, which the
// text worker's compare_bills job writes. Nothing here asks a model for anything. A signed-in
// reader's request only queues that job (requestComparison), under a per-user daily limit
// (AGENTS.md rules 18 and 24).
import type { ClientBase } from "pg";
import { billTag, sharedRead, type PublicConnection } from "@/lib/cache";
import type { WorkspaceTx } from "@/lib/db";
import { detailBody, type DetailBody, type DetailSection } from "@/lib/data/machineText";
import { BILL_PATH_SQL, billSponsors, type Sponsor } from "@/lib/data/public";
import type { Stage } from "@/lib/stages";

export const MIN_BILLS = 2;
export const MAX_BILLS = 6;
/** Comparisons one signed-in reader may ask for in any 24 hours (rule 18). */
export const DAILY_COMPARE_LIMIT = 5;
export const COMPARE_KIND = "compare_bills";
/** Jobs a reader is waiting on run before live text (kestrel_ingest.text.compare.PRIORITY). */
const COMPARE_PRIORITY = 4;
/** Sponsors named per bill; the rest are counted. */
export const SPONSORS_NAMED = 3;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * The bill ids in `?bills=`, in the order given, lower case, without repeats or anything that is
 * not an id. At most MAX_BILLS are kept.
 */
export function parseBillIds(raw: string | string[] | undefined): string[] {
  const text = Array.isArray(raw) ? raw.join(",") : (raw ?? "");
  const out: string[] = [];
  for (const part of text.split(/[,\s]+/)) {
    const id = part.trim().toLowerCase();
    if (UUID.test(id) && !out.includes(id)) out.push(id);
  }
  return out.slice(0, MAX_BILLS);
}

/** The same key as kestrel_ingest.text.compare.set_key: sorted ids joined by commas. */
export function setKey(ids: string[]): string {
  return [...ids].map((i) => i.toLowerCase()).sort().join(",");
}

export function compareHref(ids: string[]): string {
  return `/compare?bills=${ids.join(",")}`;
}

export type CompareBill = {
  id: string;
  identifier: string;
  title: string;
  abbr: string;
  jurisdictionId: string;
  jurisdictionName: string;
  sessionName: string;
  timeZone: string;
  stage: Stage;
  introducedOn: string | null;
  lastActionOn: string | null;
  lastAction: string | null;
  href: string;
  adapter: string | null;
  asOf: Date | null;
  sponsors: Sponsor[];
  plain: { body: string; versionLabel: string; model: string; createdAt: Date } | null;
  detail: {
    versionId: string;
    versionLabel: string;
    model: string;
    body: DetailBody;
    createdAt: Date;
  } | null;
};

type BillRow = Omit<CompareBill, "sponsors" | "plain" | "detail">;

async function compareBills(client: ClientBase, ids: string[]): Promise<CompareBill[]> {
  if (ids.length === 0) return [];
  const { rows } = await client.query<BillRow>(
    `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, j.abbr, j.id as "jurisdictionId",
            j.name as "jurisdictionName", s.name as "sessionName", j.timezone as "timeZone", b.stage,
            b.introduced_on as "introducedOn", la.acted_on::text as "lastActionOn", la.description as "lastAction",
            ${BILL_PATH_SQL} as href, r.adapter,
            (select max(x.finished_at) from ingest.runs x
              where x.adapter = r.adapter and x.status = 'succeeded'
                and (x.jurisdiction_id = b.jurisdiction_id or x.jurisdiction_id is null)) as "asOf"
       from core.bills b
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
       left join ingest.runs r on r.id = b.last_run_id
       -- The newest live action: its date and description from one row (withdrawn ones are kept
       -- with removed_at set, and never shown).
       left join lateral (
         select a.acted_on, a.description from core.bill_actions a
          where a.bill_id = b.id and a.removed_at is null and a.acted_on <= b.last_action_on
          order by a.acted_on desc, a.ordinal desc limit 1) la on true
      where b.id = any($1::uuid[]) and b.removed_at is null`,
    [ids],
  );
  const plain = await client.query<{ billId: string; body: string; versionLabel: string; model: string; createdAt: Date }>(
    `select distinct on (v.bill_id) v.bill_id as "billId", s.body, v.version_label as "versionLabel", s.model,
            s.created_at as "createdAt"
       from core.summaries s join core.bill_versions v on v.id = s.version_id
      where v.bill_id = any($1::uuid[]) and v.removed_at is null and s.style = 'plain'
        and s.language = 'en' and s.body <> ''
      order by v.bill_id, v.ordinal desc, s.created_at desc`,
    [ids],
  );
  const detail = await client.query<{ billId: string; versionId: string; versionLabel: string; model: string; body: unknown; createdAt: Date }>(
    `select distinct on (v.bill_id) v.bill_id as "billId", d.version_id as "versionId",
            v.version_label as "versionLabel", d.model, d.body, d.created_at as "createdAt"
       from core.detailed_summaries d join core.bill_versions v on v.id = d.version_id
      where v.bill_id = any($1::uuid[]) and v.removed_at is null
      order by v.bill_id, v.ordinal desc, d.created_at desc`,
    [ids],
  );
  const byId = new Map(rows.map((r) => [r.id, r]));
  const out: CompareBill[] = [];
  for (const id of ids) {
    const row = byId.get(id);
    if (!row) continue;
    const p = plain.rows.find((x) => x.billId === id);
    const d = detail.rows.find((x) => x.billId === id);
    const body = d ? detailBody(d.body) : null;
    out.push({
      ...row,
      sponsors: await billSponsors(client, id),
      plain: p ? { body: p.body, versionLabel: p.versionLabel, model: p.model, createdAt: p.createdAt } : null,
      detail: d && body ? { versionId: d.versionId, versionLabel: d.versionLabel, model: d.model, body, createdAt: d.createdAt } : null,
    });
  }
  return out;
}

/** The bills to compare, in the order asked, from the shared cache (tagged with each bill). */
export function loadCompareBills(ids: string[]): Promise<CompareBill[]> {
  return sharedRead(["compare-bills", ...ids], (client) => compareBills(client, ids), {
    tags: ids.map(billTag),
  });
}

// ---- The synthesis ---------------------------------------------------------------------------

export type SynthesisInput = {
  bill_id: string;
  label: string;
  source: "detail" | "plain";
  version_id: string;
  /** When the summary row read was written. */
  summary_at?: string;
};

export type Synthesis = {
  model: string;
  promptVersion: string;
  createdAt: Date;
  inputs: SynthesisInput[];
  /** Bills whose newest stored summaries are not the ones this synthesis read. */
  staleIds: string[];
  overview: string;
  common: string[];
  differences: { topic: string; bills: { billId: string; approach: string }[] }[];
};

/** The stored body, read defensively: unknown keys dropped, bills not in the set dropped. */
export function synthesisBody(raw: unknown, ids: string[]): Pick<Synthesis, "overview" | "common" | "differences"> | null {
  const o = (typeof raw === "string" ? JSON.parse(raw) : raw) as Record<string, unknown> | null;
  if (!o || typeof o !== "object" || typeof o.overview !== "string" || !o.overview.trim()) return null;
  const known = new Set(ids);
  const common = Array.isArray(o.common) ? o.common.filter((s): s is string => typeof s === "string" && s.trim() !== "") : [];
  const differences = Array.isArray(o.differences)
    ? o.differences.flatMap((d) => {
        const r = d as Record<string, unknown> | null;
        if (!r || typeof r.topic !== "string" || !Array.isArray(r.bills)) return [];
        const bills = r.bills.flatMap((e) => {
          const x = e as Record<string, unknown> | null;
          return x && typeof x.bill_id === "string" && known.has(x.bill_id) && typeof x.approach === "string"
            ? [{ billId: x.bill_id, approach: x.approach }]
            : [];
        });
        return bills.length >= 2 ? [{ topic: r.topic, bills }] : [];
      })
    : [];
  return { overview: o.overview, common, differences };
}

export type SynthesisState = {
  synthesis: Synthesis | null;
  /** A compare_bills job for this set is waiting or running. */
  pending: boolean;
};

/**
 * The stored synthesis for this set of bills and whether one is being written. Read fresh (not
 * cached), so a reader sees the job finish. It prefers the newest row written from the summaries
 * each bill shows now (the newest live detailed summary, else the newest live plain summary,
 * matched by source, version, and when that summary row was written), so a bill that goes back to
 * an earlier version shows the row written from it; else the newest row, with the bills it is
 * stale for.
 */
export async function synthesisFor(client: ClientBase, ids: string[]): Promise<SynthesisState> {
  const key = setKey(ids);
  const { rows } = await client.query<{
    model: string;
    promptVersion: string;
    createdAt: Date;
    inputs: SynthesisInput[];
    body: unknown;
    staleIds: string[];
  }>(
    `with cur as (
       select b.id::text as bill_id,
              coalesce(d.source, p.source) as source, coalesce(d.version_id, p.version_id) as version_id,
              coalesce(d.created_at, p.created_at) as created_at
         from unnest($2::uuid[]) as b(id)
         left join lateral (
           select 'detail'::text as source, x.version_id::text as version_id, x.created_at
             from core.detailed_summaries x join core.bill_versions v on v.id = x.version_id
            where v.bill_id = b.id and v.removed_at is null
            order by v.ordinal desc, x.created_at desc limit 1) d on true
         left join lateral (
           select 'plain'::text as source, x.version_id::text as version_id, x.created_at
             from core.summaries x join core.bill_versions v on v.id = x.version_id
            where v.bill_id = b.id and v.removed_at is null and x.style = 'plain'
              and x.language = 'en' and x.body <> ''
            order by v.ordinal desc, x.created_at desc limit 1) p on true
     ),
     rows as (
       select c.model, c.prompt_version, c.created_at, c.inputs, c.body,
              array(select cur.bill_id from cur
                     where not exists (
                       select 1 from jsonb_array_elements(c.inputs) i
                        where i ->> 'bill_id' = cur.bill_id and i ->> 'source' = cur.source
                          and i ->> 'version_id' = cur.version_id
                          and nullif(i ->> 'summary_at', '')::timestamptz = cur.created_at)) as stale_ids
         from core.bill_comparisons c where c.set_key = $1
     )
     select model, prompt_version as "promptVersion", created_at as "createdAt", inputs, body,
            stale_ids as "staleIds"
       from rows order by cardinality(stale_ids) = 0 desc, created_at desc limit 1`,
    [key, ids],
  );
  const job = await client.query(
    `select 1 from ingest.jobs where kind = $1 and dedupe_key = $2 and status in ('pending', 'running')`,
    [COMPARE_KIND, `${COMPARE_KIND}:${key}`],
  );
  const row = rows[0];
  const body = row ? synthesisBody(row.body, ids) : null;
  return {
    synthesis:
      row && body
        ? {
            model: row.model,
            promptVersion: row.promptVersion,
            createdAt: row.createdAt,
            inputs: row.inputs,
            staleIds: row.staleIds,
            ...body,
          }
        : null,
    pending: (job.rowCount ?? 0) > 0,
  };
}

/** The bills whose newest stored summaries are not the ones the synthesis read. */
export function staleBills(synthesis: Synthesis, bills: CompareBill[]): CompareBill[] {
  const stale = new Set(synthesis.staleIds);
  return bills.filter((b) => stale.has(b.id));
}

export type RefusedCode = "count" | "gone" | "summary" | "limit";

export class CompareRefused extends Error {
  constructor(
    readonly code: RefusedCode,
    message: string,
  ) {
    super(message);
  }
}

/** What the page says after a refused request; the address carries only the code. */
export const REFUSED_MESSAGES: Record<RefusedCode, string> = {
  count: `Pick ${MIN_BILLS} to ${MAX_BILLS} bills to compare.`,
  gone: "One of these bills is no longer published.",
  summary: "Every bill needs a stored summary before a comparison can be written.",
  limit: `You can ask for ${DAILY_COMPARE_LIMIT} comparisons a day. Try again tomorrow.`,
};

/**
 * Queue a compare_bills job for this set, as the signed-in reader (rule 18). Throws CompareRefused
 * past DAILY_COMPARE_LIMIT requests in 24 hours, or when the set cannot be compared. Returns false
 * when a job for the set is already waiting (it does not count against the reader).
 */
export async function requestComparison(
  tx: Pick<WorkspaceTx, "client">,
  userId: string,
  ids: string[],
  limit = DAILY_COMPARE_LIMIT,
): Promise<boolean> {
  if (ids.length < MIN_BILLS || ids.length > MAX_BILLS) {
    throw new CompareRefused("count", REFUSED_MESSAGES.count);
  }
  const bills = await compareBills(tx.client, ids);
  if (bills.length !== ids.length) throw new CompareRefused("gone", REFUSED_MESSAGES.gone);
  const bare = bills.filter((b) => !b.detail && !b.plain);
  if (bare.length > 0) {
    throw new CompareRefused("summary", REFUSED_MESSAGES.summary);
  }
  // One request at a time per reader, so two cannot both slip under the limit.
  await tx.client.query("select pg_advisory_xact_lock(hashtext('kestrel.compare:' || $1))", [userId]);
  const used = await tx.client.query<{ n: number }>(
    `select count(*)::int as n from ingest.jobs
      where kind = $1 and payload ->> 'requested_by' = $2 and created_at > now() - interval '1 day'`,
    [COMPARE_KIND, userId],
  );
  if ((used.rows[0]?.n ?? 0) >= limit) {
    throw new CompareRefused("limit", REFUSED_MESSAGES.limit);
  }
  const key = setKey(ids);
  const ins = await tx.client.query(
    `insert into ingest.jobs (kind, payload, dedupe_key, priority)
     values ($1, jsonb_build_object('bill_ids', $2::text[], 'requested_by', $3::text), $4, $5)
     on conflict do nothing`,
    [COMPARE_KIND, key.split(","), userId, `${COMPARE_KIND}:${key}`, COMPARE_PRIORITY],
  );
  return (ins.rowCount ?? 0) > 0;
}

// ---- Matched sections ------------------------------------------------------------------------

const STOP = new Set(
  ("this that with from shall must will such each which their there these those under upon into than other " +
    "section sections act acts chapter subsection amends amend amended adds add new code state law laws " +
    "provide provides require requires allow allows also more any all may only when where before after " +
    "about have been being does"
  ).split(" "),
);

/** The content words of a passage: lower case, four letters or more, plural s dropped. */
export function terms(text: string): Set<string> {
  const out = new Set<string>();
  for (const w of text.toLowerCase().match(/[a-z]+/g) ?? []) {
    if (w.length < 4 || STOP.has(w)) continue;
    out.add(w.length > 4 && w.endsWith("s") && !w.endsWith("ss") ? w.slice(0, -1) : w);
  }
  return out;
}

function jaccard(a: Set<string>, b: Set<string>): number {
  if (a.size === 0 || b.size === 0) return 0;
  let shared = 0;
  for (const t of a) if (b.has(t)) shared += 1;
  return shared / (a.size + b.size - shared);
}

export type MatchRow = {
  /** Up to three content words the matched sections share; empty for a row of one bill. */
  shared: string[];
  cells: Record<string, DetailSection[]>;
};

/** Two sections are a match at this share of content words or more. */
export const MATCH_AT = 0.2;

/**
 * Line up the changed sections of each bill's detailed summary: a section joins the row it shares
 * the most content words with (MATCH_AT or more, against any section already in it), else starts
 * a row of its own. Rows that cover more bills come first; a row of one bill is what only that
 * bill does. Pure and small (at most 6 bills of 12 sections), so the page runs it on render.
 */
export function matchSections(bills: { id: string; sections: DetailSection[] }[], at = MATCH_AT): MatchRow[] {
  type Group = { order: number; members: { billId: string; section: DetailSection; terms: Set<string> }[] };
  const groups: Group[] = [];
  for (const bill of bills) {
    for (const section of bill.sections) {
      const t = terms(`${section.section} ${section.change}`);
      let best: Group | null = null;
      let bestScore = 0;
      for (const g of groups) {
        if (g.members.some((m) => m.billId === bill.id)) continue; // one section per bill per row
        const score = Math.max(...g.members.map((m) => jaccard(m.terms, t)));
        if (score >= at && score > bestScore) {
          best = g;
          bestScore = score;
        }
      }
      const member = { billId: bill.id, section, terms: t };
      if (best) best.members.push(member);
      else groups.push({ order: groups.length, members: [member] });
    }
  }
  const billsIn = (g: Group) => new Set(g.members.map((m) => m.billId)).size;
  groups.sort((a, b) => billsIn(b) - billsIn(a) || a.order - b.order);
  return groups.map((g) => {
    const cells: Record<string, DetailSection[]> = {};
    for (const m of g.members) (cells[m.billId] ??= []).push(m.section);
    let shared: string[] = [];
    if (billsIn(g) > 1) {
      const counts = new Map<string, number>();
      for (const m of g.members) for (const t of m.terms) counts.set(t, (counts.get(t) ?? 0) + 1);
      shared = [...counts]
        .filter(([, n]) => n > 1)
        .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
        .slice(0, 3)
        .map(([t]) => t);
    }
    return { shared, cells };
  });
}

// ---- Policy spread ---------------------------------------------------------------------------

export type SpreadBill = {
  billId: string;
  identifier: string;
  title: string;
  abbr: string;
  jurisdictionName: string;
  sessionName: string;
  stage: Stage;
  /** The day the bill was introduced, or its first recorded action or version when the source gives none. */
  startedOn: string | null;
  /** True for the bill the spread is about. */
  self: boolean;
  /** Shared text with that bill; null for the bill itself. */
  similarity: number | null;
  href: string;
  computedAt: Date | null;
};

/**
 * Where a policy spread: the bill and its machine-matched bills in other legislatures
 * (core.related_bills, K-54), in the order they started, earliest first. A bill with no start date
 * goes last.
 */
export async function policySpread(client: ClientBase, billId: string): Promise<SpreadBill[]> {
  const { rows } = await client.query<SpreadBill>(
    `with picked as (
       select $1::uuid as bill_id, null::real as similarity, null::timestamptz as computed_at
       union all
       select r.related_bill_id, r.similarity, r.computed_at from core.related_bills r
        where r.bill_id = $1 and not r.same_jurisdiction
     )
     select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, j.abbr,
            j.name as "jurisdictionName", s.name as "sessionName", b.stage,
            coalesce(b.introduced_on,
                     (select min(a.acted_on) from core.bill_actions a where a.bill_id = b.id and a.removed_at is null),
                     (select min(v.version_date) from core.bill_versions v
                       where v.bill_id = b.id and v.removed_at is null)) as "startedOn",
            b.id = $1 as self, p.similarity, ${BILL_PATH_SQL} as href, p.computed_at as "computedAt"
       from picked p
       join core.bills b on b.id = p.bill_id and b.removed_at is null
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      order by "startedOn" asc nulls last, j.name, b.identifier`,
    [billId],
  );
  // With no related bills in other legislatures there is no spread to show.
  if (!rows.some((r) => !r.self)) return [];
  return rows.map((r) => ({ ...r, similarity: r.similarity === null ? null : Number(r.similarity) }));
}

/** The bill's spread, from the shared cache (tagged with the bill). */
export function loadPolicySpread(billId: string, on?: PublicConnection): Promise<SpreadBill[]> {
  return sharedRead(["policy-spread", billId], (client) => policySpread(client, billId), { tags: [billTag(billId)], on });
}

/**
 * The comparison "Compare with similar bills" opens: the bill and the most similar bill in each
 * other legislature, up to MAX_BILLS in all.
 */
export function compareDefaults(billId: string, spread: SpreadBill[]): string[] {
  const seen = new Set<string>();
  const others = spread
    .filter((s) => !s.self)
    .sort((a, b) => (b.similarity ?? 0) - (a.similarity ?? 0))
    .filter((s) => (seen.has(s.abbr) ? false : (seen.add(s.abbr), true)));
  return [billId, ...others.slice(0, MAX_BILLS - 1).map((s) => s.billId)];
}

/** "First introduced in Oregon on Jan 12, 2027, then Washington, then Idaho." */
export function spreadSentence(spread: SpreadBill[], formatDate: (d: string) => string): string {
  const dated = spread.filter((s) => s.startedOn);
  if (dated.length === 0) return "";
  const names: string[] = [];
  for (const s of dated) if (!names.includes(s.jurisdictionName)) names.push(s.jurisdictionName);
  const first = dated[0]!;
  const rest = names.slice(1);
  return (
    `First introduced in ${first.jurisdictionName} on ${formatDate(first.startedOn!)}` +
    (rest.length ? `, then ${rest.join(", then ")}` : "") +
    "."
  );
}
