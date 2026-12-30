// Starting a workspace from a legislature and a topic (K-966). Public reads only for the
// suggestions, through K-951's interpreter and topicBills (the same words and open-bill rule as the
// topic comparison page), and the write helpers the onboarding action needs: the workspace's own
// list, and a topic alert saved through saveTopicAlert.
import type { ClientBase } from "pg";
import type { WorkspaceTx } from "@/lib/db";
import { sourcesFor } from "@/lib/data/bills";
import { defaultJurisdiction } from "@/lib/data/lists";
import { ensureWorkspaceWatchlist } from "@/lib/data/personal";
import { HOME_STATE, latestRead, LEGISLATURE_KINDS, withPublic } from "@/lib/data/public";
import { topicBills } from "@/lib/data/topicCompare";
import { collides, stemCollisionCondition } from "@/lib/data/stemCollision";
import { ACROSS_LEGISLATURES_ZONE } from "@/lib/format";
import { isTopicPlace, TOPIC_PLACE_KEYS, TOPIC_PLACES, type TopicDraft } from "@/lib/topicAlertKinds";
import { topicToday } from "@/lib/topics/reads";
import { interpretTopic, type Topic } from "@/lib/topics/interpret";
import { PIP_STAGES } from "@/lib/stages";

export type StartQuery = Record<string, string | string[] | undefined>;
export type StartJurisdiction = { id: string; name: string; abbr: string };

/** The most legislatures one start request may name (the topic page compares up to four). */
export const MAX_START_LEGISLATURES = 4;

export type StartErrorCode =
  | "emptyTopic"
  | "noTopic"
  | "chooseLegislature"
  | "invalidLegislature"
  | "maxLegislatures"
  | "maxTen"
  | "chooseOne"
  | "tickAlert"
  | "chooseFromList"
  | "chooseList"
  | "invalidList"
  | "chooseAlertPlace"
  | "alertRefused"
  | "overLimit"
  | "noAccess"
  | "roleNoAccess"
  | "failed";

export type StartNoteCode = "already";

export class StartTopicRefused extends Error {
  code: StartErrorCode;
  constructor(message: string, code: StartErrorCode = "failed") {
    super(message);
    this.code = code;
  }
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function first(v: string | string[] | undefined | null): string {
  const s = Array.isArray(v) ? v[0] : (v ?? "");
  return typeof s === "string" ? s : "";
}

function strings(v: string | string[] | undefined | null): string[] {
  if (Array.isArray(v)) return v.filter((x): x is string => typeof x === "string");
  return typeof v === "string" && v ? [v] : [];
}

/** Lower-case unique legislature abbreviations from a GET address. */
export function startAbbrs(query: StartQuery): string[] {
  const out: string[] = [];
  for (const raw of strings(query.legislature)) {
    for (const part of raw.split(",")) {
      const abbr = part.trim().toLowerCase();
      if (abbr && !out.includes(abbr)) out.push(abbr);
    }
  }
  return out;
}

/** The one legislature the paste form starts on: Washington, else the first loaded one. */
export function defaultStartAbbr(jurisdictions: readonly StartJurisdiction[]): string | null {
  const id = defaultJurisdiction([], [...jurisdictions], HOME_STATE);
  return jurisdictions.find((j) => j.id === id)?.abbr ?? jurisdictions[0]?.abbr ?? null;
}

export type ParsedStartQuery = {
  started: boolean;
  rawTopic: string;
  topic: Topic;
  abbrs: string[];
  defaultAbbr: string | null;
  invalidLegislature: boolean;
  tooManyLegislatures: boolean;
};

/** Read the GET address for one page: topic words and chosen legislatures, defaulting as the paste form does. */
export function parseStartQuery(
  query: StartQuery,
  jurisdictions: readonly StartJurisdiction[],
): ParsedStartQuery {
  const started = first(query.start) === "topic" || query.topic !== undefined;
  const rawTopic = first(query.topic);
  const topic = interpretTopic(rawTopic);
  const defaultAbbr = defaultStartAbbr(jurisdictions);
  const known = new Set(jurisdictions.map((j) => j.abbr));
  const asked = startAbbrs(query);
  const invalidLegislature = asked.some((a) => !known.has(a));
  const tooManyLegislatures = asked.length > MAX_START_LEGISLATURES;
  const abbrs = started
    ? asked.filter((a) => known.has(a)).slice(0, MAX_START_LEGISLATURES)
    : defaultAbbr
      ? [defaultAbbr]
      : [];
  return { started, rawTopic, topic, abbrs, defaultAbbr, invalidLegislature, tooManyLegislatures };
}

export function startHref(
  path: string,
  opts: {
    topic?: string;
    abbrs?: readonly string[];
    list?: string | null;
    saved?: "alert" | null;
    error?: StartErrorCode | null;
    note?: StartNoteCode | null;
    paste?: boolean;
  },
): string {
  const p = new URLSearchParams();
  p.set("start", "topic");
  if (opts.topic !== undefined) p.set("topic", opts.topic);
  for (const abbr of opts.abbrs ?? []) p.append("legislature", abbr);
  if (opts.list) p.set("list", opts.list);
  if (opts.paste) p.set("paste", "1");
  if (opts.saved) p.set("startSaved", opts.saved);
  if (opts.error) p.set("startError", opts.error);
  if (opts.note) p.set("startNote", opts.note);
  const qs = p.toString();
  return qs ? `${path}?${qs}` : path;
}

export type StartBill = {
  id: string;
  identifier: string;
  title: string;
  stage: string;
  session: string;
  abbr: string;
  lastActionOn: string | null;
  lastAction: string | null;
};

export type StartSource = { adapter: string | null; asOf: Date | string | null };

export type StartSuggestions = {
  rows: StartBill[];
  /** Every open bill that matches in the chosen legislatures, even when more than the 10 shown. */
  totalOpen: number;
  sources: StartSource[];
  timeZone: string;
};

/**
 * Up to `limit` (10 by default) open bills that match the interpreted topic in the chosen
 * legislatures, from K-951's topicBills with its open group. Round robin across the legislatures so
 * each one is represented, and the total open count is the sum of what topicBills counted.
 */
export async function loadStartSuggestions(
  client: ClientBase,
  opts: {
    topic: Topic;
    abbrs: readonly string[];
    today?: string;
    limit?: number;
    withSources?: boolean;
  },
): Promise<StartSuggestions> {
  const abbrs = [
    ...new Set(opts.abbrs.map((a) => a.trim().toLowerCase()).filter(Boolean)),
  ].slice(0, MAX_START_LEGISLATURES);
  const empty: StartSuggestions = {
    rows: [],
    totalOpen: 0,
    sources: [],
    timeZone: ACROSS_LEGISLATURES_ZONE,
  };
  if (!opts.topic.bills || opts.topic.parts.length === 0 || abbrs.length === 0) return empty;
  const limit = Math.max(1, Math.min(opts.limit ?? 10, 10));
  const today = opts.today ?? topicToday();
  const perAbbr: { abbr: string; rows: Awaited<ReturnType<typeof topicBills>>["rows"] }[] = [];
  let totalOpen = 0;
  for (const abbr of abbrs) {
    const found = await topicBills(client, {
      q: opts.topic.bills,
      abbr,
      group: "open",
      page: 1,
      pageSize: limit,
      today,
    });
    totalOpen += found.total;
    perAbbr.push({ abbr, rows: found.rows });
  }
  const rows: StartBill[] = [];
  for (let i = 0; i < limit; i++) {
    for (const { abbr, rows: list } of perAbbr) {
      const row = list[i];
      if (!row) continue;
      rows.push({
        id: row.id,
        identifier: row.identifier,
        title: row.title,
        stage: row.stage,
        session: row.session,
        abbr,
        lastActionOn: row.lastActionOn,
        lastAction: row.lastAction ?? null,
      });
      if (rows.length >= limit) break;
    }
    if (rows.length >= limit) break;
  }
  if (opts.withSources === false) return { ...empty, rows, totalOpen };

  const places = await client.query<{ id: string; abbr: string; timezone: string }>(
    `select id, abbr, timezone from core.jurisdictions
      where abbr = any($1::text[]) and ${LEGISLATURE_KINDS}`,
    [abbrs],
  );
  const timeZone =
    places.rows.length === 1 && abbrs.length === 1 ? places.rows[0]!.timezone : ACROSS_LEGISLATURES_ZONE;
  let sources: StartSource[] = [];
  if (rows.length > 0) {
    sources = (await sourcesFor({ client }, rows.map((r) => r.id))).filter((s) => s.adapter || s.asOf);
  }
  if (sources.length === 0) {
    for (const place of places.rows) {
      const latest = await latestRead(client, place.id);
      if (latest) sources.push({ adapter: latest.adapter, asOf: latest.asOf });
    }
  }
  return { rows, totalOpen, sources, timeZone };
}

/** The suggestions on a public read-only connection, for the page's streaming panel. */
export function readStartSuggestions(opts: {
  topic: Topic;
  abbrs: readonly string[];
  today?: string;
  limit?: number;
}): Promise<StartSuggestions> {
  return withPublic((client) => loadStartSuggestions(client, opts));
}

/** The topic page's view of the same words and chosen legislatures in this workspace. */
export function topicPageHref(
  slug: string,
  topic: Topic | string,
  abbrs: readonly string[],
  status: "open" | "ended" = "ended",
): string {
  const p = new URLSearchParams();
  const words = typeof topic === "string" ? topic : topic.raw;
  const clean = [...new Set(abbrs.map((a) => a.trim().toLowerCase()).filter(Boolean))];
  const names = clean.map((a) => TOPIC_PLACES[a] ?? a.toUpperCase());
  let q = words.trim();
  if (names.length > 0) {
    const suffix = ` in ${names.join(" and ")}`;
    const room = Math.max(0, 200 - suffix.length);
    q = `${q.slice(0, room).trim()}${suffix}`;
  }
  if (q) p.set("q", q);
  p.set("status", status);
  if (clean.length === 1) p.set("state", clean[0]!);
  else if (clean.length >= 2 && clean.length <= MAX_START_LEGISLATURES) p.set("states", clean.join(","));
  const qs = p.toString();
  return `/w/${slug}/insights/topics${qs ? `?${qs}` : ""}`;
}

/**
 * Whether each submitted bill id is still open, matches the topic, and belongs to one of the
 * chosen legislatures. One cheap read of at most ten rows, independent of the suggestion ranking.
 */
export async function validateStartBills(
  client: ClientBase,
  opts: { topic: Topic; ids: readonly string[]; abbrs: readonly string[]; today?: string },
): Promise<boolean> {
  const ids = [...new Set(opts.ids.filter((id) => UUID.test(id)))];
  const abbrs = [...new Set(opts.abbrs.map((a) => a.trim().toLowerCase()).filter(Boolean))];
  if (ids.length === 0 || ids.length > 10 || abbrs.length === 0 || !opts.topic.bills) return false;
  const query = "websearch_to_tsquery('english', $3)";
  const matches = collides(opts.topic.bills)
    ? `(b.search @@ ${query} and ${stemCollisionCondition("b", query)})`
    : `(b.search @@ ${query})`;
  const { rows } = await client.query<{
    id: string;
    stage: string;
    identifier: string;
    endDate: string | null;
    parentEndDate: string | null;
    matches: boolean;
  }>(
    `select b.id, b.stage, s.identifier, s.end_date::text as "endDate",
            p.end_date::text as "parentEndDate",
            ${matches} as matches
       from core.bills b
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
       left join core.sessions p on p.id = s.parent_id
      where b.id = any($1::uuid[])
        and b.removed_at is null
        and j.abbr = any($2::text[])
        and j.${LEGISLATURE_KINDS}`,
    [ids, abbrs, opts.topic.bills],
  );
  if (rows.length !== ids.length) return false;
  const today = opts.today ?? topicToday();
  const active = new Set<string>(PIP_STAGES.filter((s) => s !== "enacted"));
  return rows.every((row) => {
    if (!row.matches || !active.has(row.stage)) return false;
    let end = row.endDate ?? row.parentEndDate;
    if (!end) {
      const years = [...row.identifier.matchAll(/(?<!\d)(\d{4})(?!\d)/g)].map((m) => m[1]!);
      if (years.length > 0) end = `${years[years.length - 1]}-12-31`;
    }
    return !end || end >= today;
  });
}

/** The chosen legislatures that exist and, when any bill ids are sent, that every one is allowed. */
export async function checkStartSelection(opts: {
  topic: Topic;
  ids: readonly string[];
  abbrs: readonly string[];
}): Promise<{ found: string[]; billsOk: boolean }> {
  return withPublic(async (client) => {
    const found = await existingLegislatures(client, opts.abbrs);
    const billsOk = opts.ids.length === 0 || (await validateStartBills(client, opts));
    return { found, billsOk };
  });
}

/** True only when this user has a live topic alert matching the address's topic words and places. */
export async function startSavedAlert(tx: WorkspaceTx, query: StartQuery): Promise<boolean> {
  if (first(query.startSaved) !== "alert") return false;
  const topic = interpretTopic(first(query.topic));
  const abbrs = startAbbrs(query);
  if (!topic.bills || topic.parts.length === 0 || abbrs.length === 0 || abbrs.length > MAX_START_LEGISLATURES) {
    return false;
  }
  if (!abbrs.every(isTopicPlace)) return false;
  const places = TOPIC_PLACE_KEYS.filter((p) => abbrs.includes(p));
  const { rows } = await tx.client.query<{ ok: boolean }>(
    `select exists (
       select 1 from app.alert_rules r
        where r.workspace_id = $1 and r.user_id = $2
          and r.scope->'filter'->>'q' = $3
          and r.scope->'filter'->'jurisdictions' = $4::jsonb
          and 'bill.introduced' = any(r.event_types)
     ) as ok`,
    [tx.ws.id, tx.ws.userId, topic.bills, JSON.stringify(places)],
  );
  return rows[0]?.ok === true;
}

/** The draft saveTopicAlert stores for "tell me when a new bill on this topic is filed there". */
export function startAlertDraft(rawTopic: string, topic: Topic, abbrs: readonly string[]): TopicDraft {
  const places = [...new Set(abbrs.map((a) => a.trim().toLowerCase()).filter(Boolean))];
  if (!topic.bills || topic.parts.length === 0) {
    throw new StartTopicRefused("Enter a topic to watch.", "noTopic");
  }
  if (places.length === 0 || !places.every(isTopicPlace)) {
    throw new StartTopicRefused("Choose a state or Congress for the alert.", "chooseAlertPlace");
  }
  return {
    said: rawTopic.replace(/\s+/g, " ").trim().slice(0, 300),
    q: topic.bills,
    text: false,
    places,
    types: ["bill.introduced"],
    channels: ["in_app", "email"],
  };
}

/** The chosen legislatures that exist in core. */
export async function existingLegislatures(client: ClientBase, abbrs: readonly string[]): Promise<string[]> {
  const clean = [...new Set(abbrs.map((a) => a.trim().toLowerCase()).filter(Boolean))];
  if (clean.length === 0) return [];
  const { rows } = await client.query<{ abbr: string }>(
    `select abbr from core.jurisdictions where abbr = any($1::text[]) and ${LEGISLATURE_KINDS}`,
    [clean],
  );
  const found = new Set(rows.map((r) => r.abbr));
  return clean.filter((a) => found.has(a));
}

/**
 * The workspace's own list for the ticked bills. A named open list is used only when it belongs to
 * this workspace and is not a client's; a client's list is never used, and with no workspace list
 * ensureWorkspaceWatchlist makes Watchlist. A forged or foreign list id is refused.
 */
export async function resolveStartList(tx: WorkspaceTx, listId: string | null): Promise<string> {
  if (!tx.ws.canEdit) throw new StartTopicRefused("Viewers cannot add bills.", "roleNoAccess");
  if (listId) {
    if (!UUID.test(listId)) throw new StartTopicRefused("Choose a list from this workspace.", "invalidList");
    const { rows } = await tx.client.query<{ id: string; clientId: string | null }>(
      `select id, client_id as "clientId" from app.watchlists
        where workspace_id = $1 and id = $2 and archived_at is null`,
      [tx.ws.id, listId],
    );
    const list = rows[0];
    if (!list) throw new StartTopicRefused("That list is gone or you do not have access.", "invalidList");
    if (list.clientId === null) return list.id;
  }
  return ensureWorkspaceWatchlist(tx);
}
