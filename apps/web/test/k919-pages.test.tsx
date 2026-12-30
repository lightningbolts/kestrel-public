// K-919 (decision 0820) against the local database: the anchors, compare link, and workspace link on
// the bill page, the vote anchors, the ready-made vote lists, the week strip on /reps, the hearing
// pills, and the two one-click actions (move saved bills, follow all).
//
// One stand-in legislature: kind 'territory' with an abbreviation no real legislature uses.
import { isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { ShortlistMove } from "@/components/LocalShortlist";

const req = vi.hoisted(() => ({ userId: null as string | null, cookies: new Map<string, string>(), cookieWrites: 0 }));
vi.mock("next/headers", () => ({
  cookies: async () => ({
    get: (name: string) => (req.cookies.has(name) ? { name, value: req.cookies.get(name)! } : undefined),
    has: (name: string) => req.cookies.has(name),
    getAll: () => [...req.cookies].map(([name, value]) => ({ name, value })),
    set: () => void req.cookieWrites++,
    delete: () => void req.cookieWrites++,
  }),
  headers: async () => new Headers(),
}));
vi.mock("next/cache", async (orig) => ({ ...(await orig<object>()), revalidatePath: () => {} }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  redirect: (to: string) => {
    throw new Error(`REDIRECT ${to}`);
  },
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/live/notify", () => ({ live: () => ({ bind: <T,>(fn: T) => fn, send: async () => {} }) }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => req.userId,
  requireUserId: async (back: string) => {
    if (!req.userId) throw new Error(`SIGN IN ${back}`);
    return req.userId;
  },
}));

import * as billModule from "@/app/(public)/bills/[state]/[session]/[id]/page";
import * as billsModule from "@/app/(public)/bills/(index)/page";
import * as hearingsModule from "@/app/(public)/hearings/page";
import * as personModule from "@/app/(public)/people/[id]/page";
import * as repsModule from "@/app/(public)/reps/(index)/page";
import * as voteModule from "@/app/(public)/votes/[id]/page";
import * as votesModule from "@/app/(public)/votes/page";
import { FollowButton } from "@/components/FollowButton";
import { TrackButton } from "@/components/TrackButton";
import { menuNamesAction } from "@/lib/actions/track";
import { upcomingHearings } from "@/lib/data/public";
import { TEXT_LIMIT } from "@/lib/data/versions";
import { DISTRICT_COOKIE, encodeDistricts } from "@/lib/data/districts";
import { CURRENT_WORKSPACE_COOKIE } from "@/lib/data/viewCookie";
import { createList } from "@/lib/data/lists";
import { trackBill } from "@/lib/data/track";
import { addMember, admin, cleanup, inWorkspace, makeUser, makeWorkspace, tag } from "./fixtures";

const t = tag();
const AB = "qw";
const JID = `ocd-jurisdiction/test:k919-${t}/government`;
const LOWER = `k919-${t}-lower`;
const UPPER = `k919-${t}-upper`;
const DAY = 86_400_000;
const bills: Record<string, string> = {};
const ids: Record<string, string> = {};
let c: Client;

const one = async (sql: string, values: unknown[]) => (await c.query<{ id: string }>(sql, values)).rows[0]!.id;
/** A day in the legislature's own zone, `n` days from today. */
const localDay = (n: number) => new Intl.DateTimeFormat("en-CA", { timeZone: "America/Chicago" }).format(new Date(Date.now() + n * DAY));

async function hearing(key: string, committee: string, days: number, status: string, bill: string | null, kind = "committee", item = "public_hearing") {
  ids[key] = await one(
    `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, starts_at, status, source_key, content_hash, kind)
     values ($1, $2, $3, $4, $5, $6, $7, '\\x00', $8) returning id`,
    [JID, ids.session, LOWER, ids[committee], new Date(Date.now() + days * DAY), status, `k919-${t}-${key}`, kind],
  );
  if (bill) {
    await c.query("insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, $3)", [ids[key], bills[bill], item]);
  }
}

/** `ada` and `grace` cast as named, and `more` others vote aye; with no `ada`, no cast is stored. */
async function vote(key: string, bill: string, days: number, counts: string, ada: string | null, grace: string, broke: string | null, more = 0) {
  ids[key] = await one(
    `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result,
                             reported_counts, counts_match, source_key)
     values ($1, $2, $3, $4, $5, 'passage', 'majority_elected', 'roll_call', 'pass', $6, true, $7) returning id`,
    [ids.session, LOWER, bills[bill], localDay(days), `Motion ${key}`, counts, `k919-${t}-${key}`],
  );
  if (ada === null) return;
  await c.query("insert into core.vote_casts (vote_id, name_raw, position) select $1, 'Member ' || n, 'aye' from generate_series(1, $2::int) n", [ids[key], more]);
  await c.query(
    "insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote) values ($1, $2, 'Ada', $3, 'Democratic'), ($1, $4, 'Grace', $5, 'Republican')",
    [ids[key], ids.ada, ada, ids.grace, grace],
  );
  if (broke) {
    await c.query("insert into ml.member_party_breaks (person_id, session_id, vote_id, jurisdiction_id) values ($1, $2, $3, $4)", [ids[broke], ids.session, ids[key], JID]);
  }
}

beforeAll(async () => {
  c = await admin();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'territory', $2, $3, 'America/Chicago', 'Test Legislature')`,
    [JID, `K-919 ${t}`, AB],
  );
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
     ($1, $3, 'lower', 'House', 'Representative', 99), ($2, $3, 'upper', 'Senate', 'Senator', 33)`,
    [LOWER, UPPER, JID],
  );
  ids.session = await one(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
     values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
    [JID],
  );
  for (const n of [1, 2, 3, ...Array.from({ length: 27 }, (_, i) => 101 + i)]) {
    bills[`HB ${n}`] = await one(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage,
                               introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, $3, 'HB', $4::int, 'HB ' || $4::int, 'Concerning rivers', 'in_committee', '2025-03-25', '2026-02-20', '\\x00', now())
       returning id`,
      [JID, ids.session, LOWER, n],
    );
  }
  const square = "MULTIPOLYGON(((-90 30,-89 30,-89 31,-90 31,-90 30)))";
  for (const [key, name, chamber, party] of [["ada", "Ada", LOWER, "Democratic"], ["grace", "Grace", UPPER, "Republican"]] as const) {
    ids[key] = await one("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [`${name} ${t}`]);
    const district = await one(
      `insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom, centroid)
       values ($1, 2022, '2022-01-01', '1', 'District 1', st_geogfromtext($2), st_centroid(st_geogfromtext($2))) returning id`,
      [chamber, square],
    );
    await c.query("insert into core.person_roles (person_id, chamber_id, district_id, party, start_date) values ($1, $2, $3, $4, '2025-01-06')", [ids[key], chamber, district, party]);
  }
  await c.query("insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'Ada', 'primary', 1)", [bills["HB 1"], ids.ada]);
  await c.query("insert into core.bill_relations (bill_id, related_bill_id, related_identifier, kind, source) values ($1, $2, 'HB 2', 'companion', 'source')", [bills["HB 1"], bills["HB 2"]]);
  for (const [key, name] of [["rivers", "Rivers"], ["roads", "Roads"], ["lakes", "Lakes"]] as const) {
    ids[key] = await one("insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, $3) returning id", [JID, UPPER, `${name} ${t}`]);
  }
  await c.query("insert into core.committee_members (committee_id, person_id, session_id) values ($1, $2, $4), ($3, $2, $4)", [ids.rivers, ids.grace, ids.lakes, ids.session]);
  await hearing("seat", "rivers", 2, "scheduled", null);
  await hearing("sponsored", "roads", 3, "scheduled", "HB 1");
  await hearing("unrelated", "roads", 3, "scheduled", "HB 2");
  await hearing("lake", "lakes", 4, "scheduled", null);
  // On an agenda, but nobody may testify: a work session, a committee vote, a floor session, one held.
  await hearing("work", "roads", 3, "scheduled", "HB 2", "committee", "work_session");
  await hearing("exec", "roads", 3, "scheduled", "HB 2", "committee", "executive_action");
  await hearing("floor", "roads", 3, "scheduled", "HB 2", "floor");
  await hearing("held", "roads", 3, "held", "HB 2");
  await hearing("cancelled", "rivers", 2, "cancelled", null);
  await hearing("later", "rivers", 20, "scheduled", null);
  await vote("close", "HB 1", -1, '{"aye": 20, "nay": 18}', "nay", "aye", "ada");
  await vote("wide", "HB 2", -1, '{"aye": 50, "nay": 2}', "aye", "aye", null, 5);
  // Printed and counted totals that disagree, one each way, and a roll call with no names.
  await vote("printedClose", "HB 2", -1, '{"aye": 51, "nay": 49}', "aye", "aye", null, 8);
  await vote("countedClose", "HB 3", -1, '{"aye": 55, "nay": 45}', "aye", "nay", null);
  await vote("nameless", "HB 3", -1, '{"aye": 20, "nay": 18}', null, "", null);
  await vote("uncounted", "HB 3", -2, "{}", "aye", "nay", null);
  await vote("oldBreak", "HB 2", -20, '{"aye": 40, "nay": 9}', "nay", "aye", "ada", 5);
  ids.version = await one(
    `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, text_object_key, text_sha256)
     values ($1, 'v1', 'Original bill', 1, 'https://example.test/hb1.pdf', 'k919/none.txt', '\\x01') returning id`,
    [bills["HB 1"]],
  );
  for (const [n, heading, start] of [[1, "Sec. 1.", 0], [2, "NEW SECTION. Sec. 2.", 50], [3, "Sec. 3.", TEXT_LIMIT + 1]] as const) {
    await c.query(
      "insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end) values ($1, $2, $3, 'Text', $4::int, $4::int + 4)",
      [ids.version, n, heading, start],
    );
  }
});

afterAll(async () => {
  await cleanup(t);
  const all = Object.values(bills);
  await c.query("delete from ingest.jobs where payload->>'bill_id' = any($1::text[])", [all]);
  await c.query("delete from ml.member_party_breaks where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.hearing_items where hearing_id in (select id from core.hearings where jurisdiction_id = $1)", [JID]);
  await c.query("delete from core.hearings where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.vote_casts where vote_id in (select id from core.votes where session_id = $1)", [ids.session]);
  await c.query("delete from core.votes where session_id = $1", [ids.session]);
  await c.query("delete from core.committee_members where session_id = $1", [ids.session]);
  await c.query("delete from core.committees where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.bill_relations where bill_id = any($1::uuid[])", [all]);
  await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.person_roles where person_id = any($1::uuid[])", [[ids.ada, ids.grace]]);
  await c.query("delete from core.districts where chamber_id = any($1)", [[LOWER, UPPER]]);
  await c.query("delete from core.people where id = any($1::uuid[])", [[ids.ada, ids.grace]]);
  await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.jurisdictions where id = $1", [JID]);
  await c.end();
});

beforeEach(() => {
  req.userId = null;
  req.cookies.clear();
  req.cookieWrites = 0;
});

type Search = Record<string, string>;
const districts = encodeDistricts({ stateAbbr: AB, districts: [{ kind: "lower", code: "1" }, { kind: "upper", code: "1" }] });
const billTree = async () => (await billModule.default({ params: Promise.resolve({ state: AB, session: "2025-2026", id: "hb-1" }), searchParams: Promise.resolve({}) })) as ReactNode;
const billsTree = async (sp: Search = { state: AB }) => (await billsModule.default({ searchParams: Promise.resolve(sp) })) as ReactNode;
const repsTree = async (sp: Search = {}) => (await repsModule.default({ searchParams: Promise.resolve(sp) })) as ReactNode;
const hearings = async (sp: Search) => html((await hearingsModule.default({ searchParams: Promise.resolve(sp) })) as ReactNode);
const votes = async (sp: Search) => html((await votesModule.default({ searchParams: Promise.resolve(sp) })) as ReactNode);
const html = (node: ReactNode) => renderToStaticMarkup(node);
const text = (markup: string) => markup.replace(/<[^>]+>/g, "").replace(/&#x27;|’/g, "'").replace(/&amp;/g, "&");

/** The first prop named `name` holding a function, on an element drawing `label`, in the page's tree. */
function propOf<T>(node: unknown, name: string, label = ""): T | null {
  if (Array.isArray(node)) {
    for (const child of node) {
      const found = propOf<T>(child, name, label);
      if (found) return found;
    }
    return null;
  }
  if (!isValidElement(node)) return null;
  const props = (node as ReactElement<Record<string, unknown>>).props;
  if (typeof props[name] === "function" && (!label || html(node).includes(label))) return props[name] as T;
  for (const value of Object.values(props)) {
    const found = typeof value === "object" ? propOf<T>(value, name, label) : null;
    if (found) return found;
  }
  return null;
}

describe("the pages' exports", () => {
  it("are only what Next allows in a page file", () => {
    const allowed = new Set(["default", "dynamic", "generateMetadata", "metadata", "revalidate", "viewport"]);
    for (const m of [billModule, billsModule, hearingsModule, repsModule, voteModule, votesModule]) {
      expect(Object.keys(m).filter((k) => !allowed.has(k))).toEqual([]);
    }
  });
});

describe("the bill page", () => {
  it("compares with its companion, anchors its sections, and says what the stage means", async () => {
    const page = html(await billTree());
    const compare = /href="(\/compare\?[^"]+)"[^>]*>Compare side by side/.exec(page)![1]!;
    expect(decodeURIComponent(compare)).toContain(bills["HB 1"]);
    expect(decodeURIComponent(compare)).toContain(bills["HB 2"]);
    expect(page).toContain(`<li id="sec-1"><a href="/bills/${AB}/2025-2026/hb-1/text?version=${ids.version}#sec-1">Sec. 1.</a>`);
    expect(page).toContain('id="sec-2"');
    // A section past what the text page prints would be a dead link.
    expect(page).not.toContain('id="sec-3"');
    expect(text(page)).toContain("In committee: A committee is reviewing it");
    expect(page).not.toContain("Open in workspace");
    expect(req.cookieWrites).toBe(0);
  });

  it("keeps the same buttons once a bill is tracked, and prints no workspace's name", async () => {
    const user = await makeUser(t, "Opener");
    await makeWorkspace(user.id, `opener-${t}`, "Secret Client Firm");
    req.userId = user.id;
    const before = html(await billTree());
    await inWorkspace(user.id, `opener-${t}`, async (tx) => trackBill(tx, await createList(tx, "Secret list", null), bills["HB 1"]!));
    const page = html(await billTree());
    // The link is in the Track menu, so tracking adds nothing beside the button and moves nothing (K-1225).
    const buttons = (h: string) => [...h.matchAll(/<(?:a|button)[^>]*class="btn[^>]*>(.*?)<\/(?:a|button)>/g)].map((m) => m[1]!.replace(/<[^>]*>/g, ""));
    expect(buttons(before).join()).toContain("Track this bill");
    expect(buttons(page)).toEqual(buttons(before));
    expect(page).not.toContain("Open in workspace");
    expect(page).not.toContain("Secret Client Firm");
    expect(page).not.toContain("Secret list");
  });
});

describe("the vote pages", () => {
  it("gives each member one address on the roll call", async () => {
    const page = html((await voteModule.default({ params: Promise.resolve({ id: ids.close! }), searchParams: Promise.resolve({}) })) as ReactNode);
    for (const who of ["ada", "grace"]) {
      expect(page.split(`id="member-${ids[who]}"`)).toHaveLength(2);
      expect(page).toContain(`href="#member-${ids[who]}"`);
    }
    expect(page).not.toMatch(/>(Yes|No)</);
  });

  it("lists close votes by the tally each row shows: the counted casts, else the printed counts", async () => {
    const page = await votes({ state: AB, list: "close" });
    expect(page).toContain(`/votes/${ids.close}`);
    expect(page).toContain(`/votes/${ids.uncounted}`);
    expect(page).not.toContain(`/votes/${ids.wide}`);
    // Counted 1 to 1 but printed 55 to 45: close. Counted 10 to 0 but printed 51 to 49: not.
    expect(page).toContain(`/votes/${ids.countedClose}`);
    expect(text(page)).toContain("1 to 1, reported 55 to 45");
    expect(page).not.toContain(`/votes/${ids.printedClose}`);
    expect(page).toContain(`/votes/${ids.nameless}`);
    expect(text(await votes({ state: AB }))).toContain("10 to 0, reported 51 to 49");
    expect(text(page)).toContain("4 close floor roll calls");
    expect(text(page)).toContain("among the newest 500 floor roll calls");
  });

  it("lists party breaks, and links both lists from the full list", async () => {
    const page = await votes({ state: AB, list: "breaks" });
    expect(page).toContain(`/votes/${ids.close}`);
    expect(page).toContain(`/votes/${ids.oldBreak}`);
    expect(page).not.toContain(`/votes/${ids.wide}`);
    const full = await votes({ state: AB });
    expect(full).toContain(`href="/votes?state=${AB}&amp;list=close"`);
    expect(full).toContain(`href="/votes?state=${AB}&amp;list=breaks"`);
    expect(full).toContain(`/votes/${ids.wide}`);
    // A made-up list is the full list.
    expect(await votes({ state: AB, list: "x" })).toContain(`/votes/${ids.wide}`);
  });
});

describe("/hearings", () => {
  it("offers the two pills as plain links, only to a reader with saved districts", async () => {
    expect(text(await hearings({}))).not.toContain("My state");
    req.cookies.set(DISTRICT_COOKIE, districts);
    const page = await hearings({});
    expect(page).toMatch(new RegExp(`<a[^>]*href="/hearings\\?state=${AB}"[^>]*>My state`));
    expect(page).toMatch(/<a[^>]*href="\/hearings\?mine=committees"[^>]*>My legislators&#x27; committees/);
  });

  it("lists only the committees the reader's legislators sit on", async () => {
    req.cookies.set(DISTRICT_COOKIE, districts);
    const page = await hearings({ mine: "committees" });
    expect(page).toContain(`Rivers ${t}`);
    expect(page).toContain(`Lakes ${t}`);
    expect(page).not.toContain(`Roads ${t}`);
    expect(await hearings({ state: AB })).toContain(`Roads ${t}`);
  });

  it("reads every committee in one query, with the ids as parameters", async () => {
    const query = vi.fn(async () => ({ rows: [] }));
    const committeeIds = Array.from({ length: 12 }, (_, i) => `00000000-0000-4000-8000-${String(i).padStart(12, "0")}`);
    await upcomingHearings({ query } as unknown as Client, { days: 7, anyOf: { committeeIds, sponsorIds: [ids.ada!] } });
    expect(query).toHaveBeenCalledTimes(1);
    const [sql, params] = query.mock.calls[0] as unknown as [string, unknown[]];
    expect(params).toContainEqual(committeeIds);
    expect(params).toContainEqual([ids.ada]);
    expect(sql).not.toContain(committeeIds[0]);
  });

  it("adds the hearings of bills they sponsor for the list /reps continues into", async () => {
    req.cookies.set(DISTRICT_COOKIE, districts);
    const page = await hearings({ mine: "legislators" });
    for (const key of ["seat", "lake", "sponsored"]) expect(page, key).toContain(`id="hearing-${ids[key]}"`);
    expect(page).not.toContain(`id="hearing-${ids.unrelated}"`);
    // The week links keep the same list.
    expect(page).toMatch(/href="\/hearings\?from=[\d-]+&amp;mine=legislators"/);
  });

  it("lists only what takes testimony behind the bill list's Open for testimony link", async () => {
    const link = /href="(\/hearings\?[^"]+)"[^>]*>Open for testimony/.exec(html(await billsTree()))![1]!.replace(/&amp;/g, "&");
    const page = await hearings(Object.fromEntries(new URL(link, "https://kestrel.test").searchParams));
    for (const key of ["sponsored", "unrelated"]) expect(page, key).toContain(`id="hearing-${ids[key]}"`);
    for (const key of ["seat", "work", "exec", "floor", "held", "cancelled"]) expect(page, key).not.toContain(`id="hearing-${ids[key]}"`);
    expect(text(page)).toContain("2 hearings, open for testimony");
    // Without the filter the same week holds them all, so the filter is what left them out.
    expect(await hearings({ state: AB, agenda: "bill" })).toContain(`id="hearing-${ids.work}"`);
  });

  it("ignores the filter without the cookie", async () => {
    expect(await hearings({ state: AB, mine: "committees" })).toContain(`Roads ${t}`);
  });
});

describe("this week for your legislators", () => {
  it("shows their committees' hearings, their bills' hearings, and this week's party breaks", async () => {
    req.cookies.set(DISTRICT_COOKIE, districts);
    const page = html(await repsTree());
    const strip = page.slice(page.indexOf("<h3>This week for your legislators</h3>"), page.indexOf('class="reps3"'));
    expect(strip).toContain(ids.seat);
    expect(text(strip)).toContain(`Sen. Grace ${t} sits on it`);
    expect(strip).toContain(ids.sponsored);
    expect(text(strip)).toContain(`HB 1 sponsored by Rep. Ada ${t}`);
    for (const key of ["unrelated", "cancelled", "later", "wide", "oldBreak"]) expect(strip, key).not.toContain(ids[key]);
    expect(strip).toContain(`/votes/${ids.close}`);
    expect(text(strip)).toContain(`Rep. Ada ${t} voted Nay on HB 1, Motion close`);
    expect(text(strip)).toContain(String(Number(localDay(-1).slice(8))));
    expect(strip).toMatch(/class="source"/);
    // Above the cards, and no button for a reader who is not signed in.
    expect(strip.length).toBeGreaterThan(0);
    // No members of Congress on file here, so no strip for them.
    expect(page).not.toContain("This week for your members of Congress");
    expect(page).not.toContain("Follow all my legislators");
  });
});

describe("a week with more hearings than the strip shows", () => {
  it("continues into a list that holds every one of them", async () => {
    req.cookies.set(DISTRICT_COOKIE, districts);
    const more = Array.from({ length: 8 }, (_, i) => `more${i}`);
    for (const key of more) await hearing(key, "roads", 5, "scheduled", "HB 1");
    try {
      const page = html(await repsTree());
      expect(text(page)).toContain("Showing the first 8 of 11");
      const link = /href="(\/hearings\?mine=[^"]+)"/.exec(page)![1]!;
      const all = await hearings(Object.fromEntries(new URL(link, "https://kestrel.test").searchParams));
      for (const key of ["seat", "lake", "sponsored", ...more]) expect(all, key).toContain(`id="hearing-${ids[key]}"`);
    } finally {
      const made = more.map((key) => ids[key]);
      await c.query("delete from core.hearing_items where hearing_id = any($1::uuid[])", [made]);
      await c.query("delete from core.hearings where id = any($1::uuid[])", [made]);
    }
  });
});

/** Every value the page hands a Track or Follow button, as the page's HTML would carry it. */
function buttonProps(node: unknown): string[] {
  if (Array.isArray(node)) return node.flatMap(buttonProps);
  if (!isValidElement(node)) return [];
  const { type, props } = node as ReactElement<Record<string, unknown>>;
  if (type === TrackButton || type === FollowButton) return [JSON.stringify(props)];
  return Object.values(props).flatMap((v) => (typeof v === "object" ? buttonProps(v) : []));
}

describe("workspace names on public pages", () => {
  it("are in no page's HTML and in nothing a page passes to its buttons, even back from sign-in", async () => {
    const user = await makeUser(t, "Several");
    for (const [slug, name, list] of [["alpha", "Zebra Quartz LLP", "Falcon Merger"], ["beta", "Yellow Onyx PAC", "Heron Appeal"]] as const) {
      await makeWorkspace(user.id, `${slug}-${t}`, name);
      await inWorkspace(user.id, `${slug}-${t}`, async (tx) => trackBill(tx, await createList(tx, list, null), bills["HB 1"]!));
    }
    req.userId = user.id;
    req.cookies.set(DISTRICT_COOKIE, districts);
    const bill = (await billModule.default({
      params: Promise.resolve({ state: AB, session: "2025-2026", id: "hb-1" }),
      searchParams: Promise.resolve({ intent: "track" }),
    })) as ReactNode;
    const pages = {
      bill,
      bills: await billsTree({ state: AB, intent: "track", track: bills["HB 1"]! }),
      reps: await repsTree(),
      person: (await personModule.default({ params: Promise.resolve({ id: ids.ada! }), searchParams: Promise.resolve({}) })) as ReactNode,
    };
    for (const [where, tree] of Object.entries(pages)) {
      const props = buttonProps(tree);
      expect(props.length, where).toBeGreaterThan(0);
      // The buttons still know both places.
      expect(props[0], where).toContain(`beta-${t}`);
      expect(html(tree) + props.join(), where).not.toMatch(/Zebra Quartz|Falcon Merger|Yellow Onyx|Heron Appeal/);
    }
  });

  it("come only to their own signed-in reader, when the menu asks", async () => {
    const [mine, other] = [await makeUser(t, "Asker"), await makeUser(t, "Neighbor")];
    await makeWorkspace(mine.id, `asker-${t}`, "Asker Firm");
    await makeWorkspace(other.id, `neighbor-${t}`, "Neighbor Firm");
    const list = await inWorkspace(mine.id, `asker-${t}`, (tx) => createList(tx, "Asker list", null));
    await expect(menuNamesAction("/bills")).rejects.toThrow("SIGN IN /bills");
    req.userId = mine.id;
    expect(await menuNamesAction("/bills")).toEqual({ workspaces: { [`asker-${t}`]: "Asker Firm" }, lists: { [list]: "Asker list" } });
  });
});

const followAll = async () => propOf<() => Promise<void>>(await repsTree(), "action", "Follow all my legislators");
const followed = async (slug: string) =>
  (await c.query<{ id: string }>("select f.person_id as id from app.follows f join app.workspaces w on w.id = f.workspace_id where w.slug = $1", [slug])).rows.map((r) => r.id);

describe("follow all my legislators", () => {
  it("follows everyone on the click, not on opening the page, then keeps the button and says so", async () => {
    const user = await makeUser(t, "Follower");
    const slug = `follower-${t}`;
    await makeWorkspace(user.id, slug, "Follower Workspace");
    req.userId = user.id;
    req.cookies.set(DISTRICT_COOKIE, districts);
    const act = (await followAll())!;
    expect(await followed(slug)).toEqual([]);
    await expect(act()).rejects.toThrow("REDIRECT /reps?followed=done");
    expect((await followed(slug)).sort()).toEqual([ids.ada, ids.grace].sort());
    const page = html(await repsTree({ followed: "done" }));
    expect(page).toContain("You now follow all your legislators.");
    // The button stays, off, so the ones after it do not move (K-1225).
    expect(page).toMatch(/<button[^>]*disabled=""[^>]*>(?:(?!<\/button>).)*✓ Following all/);
    expect(page).not.toContain("Follower Workspace");
  });

  it("adds no one when the Free limit has room for only one", async () => {
    const user = await makeUser(t, "Full");
    const slug = `full-${t}`;
    const ws = await makeWorkspace(user.id, slug, "Full");
    const { rows } = await c.query<{ id: string }>(
      "insert into core.people (full_name, sort_name) select 'P' || n || $1, 'P' || n || $1 from generate_series(1, 24) n returning id", [t],
    );
    const extra = rows.map((r) => r.id);
    await c.query("insert into app.follows (workspace_id, person_id, added_by) select $1, unnest($2::uuid[]), $3", [ws, extra, user.id]);
    req.userId = user.id;
    req.cookies.set(DISTRICT_COOKIE, districts);
    try {
      await expect((await followAll())!()).rejects.toThrow("REDIRECT /reps?followed=limit");
      expect(await followed(slug)).toHaveLength(24);
    } finally {
      await c.query("delete from app.follows where workspace_id = $1", [ws]);
      await c.query("delete from core.people where id = any($1::uuid[])", [extra]);
    }
  });

  it("refuses a request with no session", async () => {
    const user = await makeUser(t, "Leaver");
    req.userId = user.id;
    req.cookies.set(DISTRICT_COOKIE, districts);
    const act = (await followAll())!;
    req.userId = null;
    await expect(act()).rejects.toThrow("SIGN IN /reps");
  });

  it("never prints words from the address", async () => {
    req.userId = (await makeUser(t, "Reader")).id;
    req.cookies.set(DISTRICT_COOKIE, districts);
    expect(html(await repsTree({ followed: "Call this number" }))).not.toContain("Call this number");
    expect(html(await repsTree({ followed: "constructor" }))).not.toContain('role="status"');
  });
});

type Move = (ids: string[]) => Promise<ShortlistMove>;
const mover = async () => propOf<Move>(await billsTree(), "move");
const tracked = async (slug: string) =>
  (await c.query<{ id: string }>("select distinct i.bill_id as id from app.watchlist_items i join app.workspaces w on w.id = i.workspace_id where w.slug = $1", [slug])).rows.map((r) => r.id);

describe("moving browser-saved bills", () => {
  it("is offered on /bills only to a signed-in reader, beside the quick links", async () => {
    expect(await mover()).toBeNull();
    const page = html(await billsTree());
    expect(page).toMatch(/\/bills\?[^"]*from=\d{4}-\d\d-\d\d[^"]*"[^>]*>Acted on this week/);
    expect(page).toContain(">Open for testimony</a>");
    expect(req.cookieWrites).toBe(0);
  });

  it("makes a first workspace and Watchlist, and gives back the ids it moved", async () => {
    const user = await makeUser(t, "First");
    req.userId = user.id;
    const gone = "00000000-0000-4000-8000-0000000000ff";
    const move = (await mover())!;
    const result = await move([bills["HB 1"]!, bills["HB 2"]!, gone, "not an id"]);
    expect(result).toMatchObject({ ok: true, done: [bills["HB 1"], bills["HB 2"], gone] });
    const { rows } = await c.query<{ slug: string; name: string }>(
      `select w.slug, l.name from app.workspaces w join app.memberships m on m.workspace_id = w.id
         join app.watchlists l on l.workspace_id = w.id where m.user_id = $1`, [user.id],
    );
    try {
      expect(rows).toHaveLength(1);
      expect(rows[0]!.name).toBe("Watchlist");
      expect((await tracked(rows[0]!.slug)).sort()).toEqual([bills["HB 1"], bills["HB 2"]].sort());
    } finally {
      // The personal workspace's own slug has no tag; give it one so cleanup finds it.
      await c.query("update app.workspaces set slug = $2 where slug = $1", [rows[0]!.slug, `first-${t}`]);
    }
  });

  it("takes what fits under the Free limit, counts a tracked bill once, and leaves the rest saved", async () => {
    const user = await makeUser(t, "Packed");
    const slug = `packed-${t}`;
    await makeWorkspace(user.id, slug, "Packed");
    const pack = Array.from({ length: 23 }, (_, i) => bills[`HB ${101 + i}`]!);
    await inWorkspace(user.id, slug, async (tx) => {
      const list = await createList(tx, "Watchlist", null);
      for (const id of pack) await trackBill(tx, list, id);
    });
    req.userId = user.id;
    const posted = [pack[0]!, bills["HB 1"]!, bills["HB 2"]!, bills["HB 3"]!, bills["HB 127"]!];
    const result = await (await mover())!(posted);
    expect(result.done).toEqual(posted.slice(0, 3));
    expect(result.message).toContain("so 2 bills stayed in this browser");
    expect(await tracked(slug)).toHaveLength(25);
  });

  it("uses the workspace the reader was last in, and only theirs", async () => {
    const user = await makeUser(t, "Double");
    const other = await makeUser(t, "Stranger");
    await makeWorkspace(user.id, `one-${t}`, "One");
    await makeWorkspace(user.id, `two-${t}`, "Two");
    await makeWorkspace(other.id, `stranger-${t}`, "Stranger");
    req.userId = user.id;
    const move = (await mover())!;
    // Several and none current: nothing is guessed.
    expect(await move([bills["HB 1"]!])).toMatchObject({ ok: false, done: [] });
    // A cookie naming someone else's workspace never reaches it.
    req.cookies.set(CURRENT_WORKSPACE_COOKIE, `stranger-${t}`);
    expect(await move([bills["HB 1"]!])).toMatchObject({ ok: false, done: [] });
    expect(await tracked(`stranger-${t}`)).toEqual([]);
    req.cookies.set(CURRENT_WORKSPACE_COOKIE, `two-${t}`);
    expect(await move([bills["HB 1"]!])).toMatchObject({ ok: true, done: [bills["HB 1"]] });
    expect(await tracked(`two-${t}`)).toEqual([bills["HB 1"]]);
    expect(await tracked(`one-${t}`)).toEqual([]);
  });

  /** A workspace on `plan` whose lists are these, with a guest of the one client. */
  async function clientWorkspace(key: string, plan: string, lists: { name: string; client: boolean }[]) {
    const slug = `${key}-${t}`;
    const owner = await makeUser(t, `${key}Owner`);
    const guest = await makeUser(t, `${key}Guest`);
    const ws = await makeWorkspace(owner.id, slug, `${key} firm`);
    await c.query("update app.workspaces set plan = $2 where id = $1", [ws, plan]);
    const client = await one("insert into app.clients (workspace_id, name) values ($1, 'Client') returning id", [ws]);
    await addMember(guest.id, ws, "guest", client);
    const made: string[] = [];
    for (const l of lists) made.push(await inWorkspace(owner.id, slug, (tx) => createList(tx, l.name, l.client ? client : null)));
    req.userId = owner.id;
    const seen = () =>
      inWorkspace(guest.id, slug, async (tx) =>
        (await tx.client.query<{ id: string }>("select bill_id as id from app.watchlist_items where workspace_id = $1", [ws])).rows.map((r) => r.id));
    const stored = async () =>
      (await c.query<{ list: string; name: string; listClient: string | null; itemClient: string | null }>(
        `select l.id as list, l.name, l.client_id as "listClient", i.client_id as "itemClient"
           from app.watchlist_items i join app.watchlists l on l.id = i.watchlist_id where i.workspace_id = $1`, [ws])).rows;
    return { slug, made, seen, stored };
  }

  it("never lands on a client's list, so the client's guest sees none of the bills", async () => {
    // The only list is the client's, and it even has the Watchlist's name.
    const w = await clientWorkspace("solo", "firm", [{ name: "Watchlist", client: true }]);
    expect(await (await mover())!([bills["HB 1"]!])).toMatchObject({ ok: true, done: [bills["HB 1"]] });
    const items = await w.stored();
    expect(items).toMatchObject([{ name: "Watchlist", listClient: null, itemClient: null }]);
    expect(items[0]!.list).not.toBe(w.made[0]);
    expect(await w.seen()).toEqual([]);
    // The guest does read the client's own list, so an empty answer above means something.
    await inWorkspace(req.userId!, w.slug, (tx) => trackBill(tx, w.made[0]!, bills["HB 2"]!));
    expect(await w.seen()).toEqual([bills["HB 2"]]);
  });

  it("uses the one workspace-wide list beside a client's, and asks when there are several", async () => {
    const w = await clientWorkspace("beside", "firm", [{ name: "Client list", client: true }, { name: "Rivers", client: false }]);
    const move = (await mover())!;
    expect(await move([bills["HB 1"]!])).toMatchObject({ ok: true });
    expect(await w.stored()).toMatchObject([{ list: w.made[1], itemClient: null }]);
    await inWorkspace(req.userId!, w.slug, (tx) => createList(tx, "Roads", null));
    expect(await move([bills["HB 2"]!])).toMatchObject({ ok: false, done: [] });
    expect(await w.stored()).toHaveLength(1);
  });

  it("moves nothing when the plan has no room for a Watchlist beside the client's list", async () => {
    const w = await clientWorkspace("small", "public", [{ name: "Private matter", client: true }]);
    const result = await (await mover())!([bills["HB 1"]!]);
    expect(result).toMatchObject({ ok: false, done: [] });
    expect(result.message).toContain("no room for a Watchlist");
    expect(result.message).not.toMatch(/Private matter|small firm/);
    expect(await w.stored()).toEqual([]);
  });

  it("refuses a viewer, and a request with no session", async () => {
    const owner = await makeUser(t, "Owner");
    const viewer = await makeUser(t, "Viewer");
    const ws = await makeWorkspace(owner.id, `shared-${t}`, "Shared");
    await addMember(viewer.id, ws, "viewer");
    req.userId = viewer.id;
    const move = (await mover())!;
    expect(await move([bills["HB 1"]!])).toEqual({ ok: false, message: "Your role does not allow adding bills.", done: [] });
    expect(await tracked(`shared-${t}`)).toEqual([]);
    req.userId = null;
    await expect(move([bills["HB 1"]!])).rejects.toThrow("SIGN IN /bills");
  });
});
