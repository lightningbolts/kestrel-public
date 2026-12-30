// K-930 (decisions 0831 and 0833): the most connections the WHOLE public bill page holds at once,
// layout excluded, on a bill that makes every read of the page do work: stored text and sections,
// a floor vote, an upcoming committee hearing, and code changes, read by a signed-in reader whose
// legislator voted on it and sits on the hearing's committee. Every shared-cache entry misses.
// The limit is what origin/main held for the same fixture (measured, see MAIN_MAX_*).
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { admin, cleanup, makeCore, makeUser, tag, type Core } from "./fixtures";

const who = vi.hoisted(() => ({ userId: null as string | null, choice: null as unknown }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => who.userId }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => who.choice }));
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => undefined }),
  headers: async () => new Headers(),
}));
// No data cache here: every shared read is a miss, read through its own connection or the page's.
vi.mock("next/cache", () => ({ unstable_cache: (fill: () => Promise<string>) => fill }));

/** origin/main's page on this fixture, measured with this same test: 10 signed in, 8 signed out. */
const MAIN_MAX_SIGNED_IN = 10;
const MAIN_MAX_SIGNED_OUT = 8;

/** `gate`: holds the versions read, after it has its rows, until it resolves. `trailing`: how many
 * of the trailing reads wrapped below have settled; `held`: the versions read has reached the gate. */
const slow = vi.hoisted(() => ({ gate: null as Promise<void> | null, held: false, trailing: 0 }));
vi.mock("@/lib/data/pageLoads", async (orig) => {
  const real = await orig<typeof import("@/lib/data/pageLoads")>();
  const counted = <A extends unknown[], R>(read: (...args: A) => Promise<R>) => (...args: A) =>
    read(...args).finally(() => slow.trailing++);
  return {
    ...real,
    loadBillMachineText: counted(real.loadBillMachineText),
    loadBillFiscal: counted(real.loadBillFiscal),
    loadBillSignIns: counted(real.loadBillSignIns),
    loadBillGraph: counted(real.loadBillGraph),
    loadBillVersions: async (...args: Parameters<typeof real.loadBillVersions>) => {
      const out = await real.loadBillVersions(...args);
      slow.held = true;
      if (slow.gate) await slow.gate;
      return out;
    },
  };
});

// `second` starts at the first read only the page's second group makes (the code sections); the
// five reads of that group are the ones that once started together.
const state = { open: 0, max: 0, second: false, maxSecond: 0 };
const t = tag();
let core: Core;
let extra: { people: string[]; committee: string; hearing: string; district: string; nodes: string[] } | null = null;

beforeAll(async () => {
  core = await makeCore(t);
  const c = await admin();
  try {
    await c.query("update core.jurisdictions set kind = 'territory', abbr = 'qy' where id = $1", [core.jurisdictionId]);
    const bill = core.bills[0]!.id;
    const session = (await c.query<{ id: string }>("select session_id as id from core.bills where id = $1", [bill])).rows[0]!.id;
    // Stored text and its sections.
    await c.query("update core.bill_versions set text_sha256 = '\\x01', text_object_key = $2 where id = $1", [core.versionId, `k930-${t}`]);
    await c.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', 'amend', 'Text.', 0, 5)`,
      [core.versionId],
    );
    // Code changes: one stored section the version amends.
    const sec = (await c.query<{ id: string }>("select id from core.bill_version_sections where version_id = $1", [core.versionId])).rows[0]!.id;
    const node = await c.query<{ id: string }>(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url)
       values ($1, $2, 'section', 'a', 'A section', 'https://example.test/s', 'https://example.test/s') returning id`,
      [core.jurisdictionId, `RCW ${t}.1`],
    );
    await c.query(
      `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
       values ($1, $2, 'amends', $3, $4, $5)`,
      [core.jurisdictionId, `RCW ${t}.1`, bill, core.versionId, sec],
    );
    // The reader's legislator: a seat in lower district 15, who cast a vote on the floor roll call.
    const district = (
      await c.query<{ id: string }>(
        `insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom, centroid)
         values ($1, 2022, '2022-01-01', '15', 'District 15',
                 st_geogfromtext('MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))'),
                 st_centroid(st_geogfromtext('MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))'))) returning id`,
        [core.lower],
      )
    ).rows[0]!.id;
    const person = (
      await c.query<{ id: string }>(
        "insert into core.people (full_name, given_name, family_name, sort_name) values ($1, 'Rosa', 'Moreno', 'Moreno, Rosa') returning id",
        [`Rosa Moreno ${t}`],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)
       values ($1, $2, $3, 'Democratic', '2020-01-01')`,
      [person, core.lower, district],
    );
    await c.query("update core.vote_casts set person_id = $2 where vote_id = $1 and name_raw = 'Moreno'", [core.voteId, person]);
    // An upcoming hearing of a committee she sits on, with the bill on its agenda.
    const committee = (
      await c.query<{ id: string }>(
        `insert into core.committees (jurisdiction_id, chamber_id, name, kind, source_key)
         values ($1, $2, 'Housing', 'policy', $3) returning id`,
        [core.jurisdictionId, core.lower, `k930-${t}-housing`],
      )
    ).rows[0]!.id;
    await c.query(
      "insert into core.committee_members (committee_id, person_id, session_id, role) values ($1, $2, $3, 'chair')",
      [committee, person, session],
    );
    const hearing = (
      await c.query<{ id: string }>(
        `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, kind, starts_at, source_key, content_hash)
         values ($1, $2, $3, $4, 'committee', now() + interval '7 days', $5, '\\x00') returning id`,
        [core.jurisdictionId, session, core.lower, committee, `k930-${t}-hearing`],
      )
    ).rows[0]!.id;
    await c.query(
      "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing')",
      [hearing, bill],
    );
    extra = { people: [person], committee, hearing, district, nodes: [node.rows[0]!.id] };
  } finally {
    await c.end();
  }
});
afterAll(async () => {
  const c = await admin();
  try {
    if (extra) {
      await c.query("delete from core.hearing_items where hearing_id = $1", [extra.hearing]);
      await c.query("delete from core.hearings where id = $1", [extra.hearing]);
      await c.query("delete from core.committee_members where committee_id = $1", [extra.committee]);
      await c.query("delete from core.committees where id = $1", [extra.committee]);
      await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [core.jurisdictionId]);
      await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [core.jurisdictionId]);
      await c.query("update core.vote_casts set person_id = null where person_id = any($1)", [extra.people]);
      await c.query("delete from core.person_roles where person_id = any($1)", [extra.people]);
      await c.query("delete from core.people where id = any($1)", [extra.people]);
      await c.query("delete from core.districts where id = $1", [extra.district]);
    }
  } finally {
    await c.end();
  }
  await cleanup(t);
});

beforeEach(() => {
  state.open = state.max = state.maxSecond = 0;
  state.second = false;
  Object.assign(slow, { gate: null, held: false, trailing: 0 });
  const connect = Client.prototype.connect as (...a: unknown[]) => Promise<unknown>;
  const end = Client.prototype.end as (...a: unknown[]) => Promise<unknown>;
  const query = Client.prototype.query as (...a: unknown[]) => unknown;
  vi.spyOn(Client.prototype, "connect").mockImplementation(async function (this: Client, ...args: unknown[]) {
    const out = await connect.apply(this, args);
    state.open++;
    state.max = Math.max(state.max, state.open);
    if (state.second) state.maxSecond = Math.max(state.maxSecond, state.open);
    return out as never;
  } as never);
  vi.spyOn(Client.prototype, "query").mockImplementation(function (this: Client, ...args: unknown[]) {
    const text = typeof args[0] === "string" ? args[0] : "";
    if (!state.second && text.includes("core.statute_bill_links")) {
      state.second = true;
      state.maxSecond = state.open;
    }
    return query.apply(this, args);
  } as never);
  vi.spyOn(Client.prototype, "end").mockImplementation(async function (this: Client, ...args: unknown[]) {
    const out = await end.apply(this, args);
    state.open--;
    return out as never;
  } as never);
});
afterEach(() => vi.restoreAllMocks());

const render = async () => {
  const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
  const bill = core.bills[0]!;
  // The page's own reads only: the layout's connections are not in this count.
  state.open = state.max = state.maxSecond = 0;
  state.second = false;
  const markup = renderToStaticMarkup(
    (await BillPage({
      params: Promise.resolve({ state: "qy", session: "2027-2028", id: bill.identifier.toLowerCase().replace(" ", "-") }),
      searchParams: Promise.resolve({}),
    })) as React.ReactElement,
  );
  return markup;
};

describe("the public bill page's peak connections", () => {
  it("signed in, with a matching legislator, a floor vote, a hearing and code changes", async () => {
    who.userId = (await makeUser(t, "Reader")).id;
    who.choice = { stateAbbr: "qy", districts: [{ kind: "lower", code: "15" }] };
    const markup = await render();
    // The fixture really exercised the second group of reads.
    expect(markup).toContain(`Rosa Moreno ${t}`); // her cast and her seat
    expect(markup).toContain("Sec. 1."); // the section headings
    expect(markup).toContain(`RCW ${t}.1`); // the code changes
    expect(state.open).toBe(0);
    expect(state.max).toBeLessThanOrEqual(MAIN_MAX_SIGNED_IN);
    // The five reads that follow the first wave take turns on one connection (they were five at once).
    expect(state.maxSecond).toBeLessThanOrEqual(1);
  });

  it("signed out, with the same bill", async () => {
    who.userId = null;
    who.choice = { stateAbbr: "qy", districts: [{ kind: "lower", code: "15" }] };
    const markup = await render();
    expect(markup).toContain(`RCW ${t}.1`);
    expect(state.open).toBe(0);
    expect(state.max).toBeLessThanOrEqual(MAIN_MAX_SIGNED_OUT);
    expect(state.maxSecond).toBeLessThanOrEqual(1);
  });

  it("closes the five trailing reads' connection when they settle, not when the slowest read does", async () => {
    who.userId = null;
    who.choice = null;
    let open!: () => void;
    slow.gate = new Promise<void>((resolve) => (open = resolve));
    const page = render();
    try {
      // The versions read is held, so the page cannot go on; every other read of the first wave ends.
      await vi.waitFor(() => expect([slow.held, slow.trailing]).toEqual([true, 4]), { timeout: 15_000, interval: 10 });
      expect(state.max).toBeGreaterThan(0);
      // The shared connection must not wait for the held read.
      await vi.waitFor(() => expect(state.open).toBe(0), { timeout: 5_000, interval: 10 });
    } finally {
      open();
      await page;
    }
  });
});
