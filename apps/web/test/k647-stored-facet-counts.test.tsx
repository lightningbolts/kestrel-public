// K-647: a bill list filtered only by legislature, session, chamber, type, and stage is counted from
// ml.bill_facet_counts, the dashboards job's per-facet counts, plus a live count of the legislatures
// it has not counted. Every sum equals the bills the list pages through (decision 0624: appointments
// left out unless asked for), and the page's total for those filters sends no live count of
// core.bills for a counted legislature.
import type { Client, ClientBase, QueryConfig } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

/** Statements sent by the /bills total's read (its key starts "bills-total"). */
const totalSent = vi.hoisted(() => [] as string[]);

function recorder<C extends ClientBase>(client: C, seen: string[]): C {
  return new Proxy(client, {
    get(target, prop, receiver) {
      if (prop === "query") {
        return (text: string | QueryConfig, values?: unknown[]) => {
          seen.push(typeof text === "string" ? text : text.text);
          return target.query(text as string, values);
        };
      }
      return Reflect.get(target, prop, receiver);
    },
  });
}

vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/cache", async (orig) => {
  const real = await orig<typeof import("@/lib/cache")>();
  return {
    ...real,
    sharedRead: ((key, read, opts) =>
      real.sharedRead(key, (client) => read(key[0] === "bills-total" ? recorder(client, totalSent) : client), opts)) as typeof real.sharedRead,
  };
});

import { countBills, listBills, type BillListFilters } from "@/lib/data/public";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
// Codes no other test file seeds: a list address takes only a two-letter code.
const A = { id: `ocd-jurisdiction/test:k647a-${t}/government`, abbr: "xa" };
const B = { id: `ocd-jurisdiction/test:k647b-${t}/government`, abbr: "xb" };
let c: Client;
let web: Client;

const CLASSIFICATIONS = [["bill"], ["resolution"], ["joint resolution"], ["appointment"], ["bill", "appointment"]];
const STAGES = ["introduced", "in_committee", "enacted"];
const SESSIONS = ["2025-2026", "2027-2028"];

/** The job's statement (services/ml kestrel_ml.dashboards count_bills) for one legislature. */
async function countFacets(jur: string) {
  await c.query("delete from ml.bill_facet_counts where jurisdiction_id = $1", [jur]);
  await c.query(
    `insert into ml.bill_facet_counts (session_id, jurisdiction_id, chamber, classification, stage, bills, counted_at)
     select b.session_id, $1, ch.kind, b.classification, b.stage, count(*)::int, now()
       from core.bills b left join core.chambers ch on ch.id = b.origin_chamber_id
      where b.jurisdiction_id = $1 and b.removed_at is null
      group by b.session_id, ch.kind, b.classification, b.stage`,
    [jur],
  );
}

/** The bills a list holds, counted live here on its own terms (billListWhere's rules). */
async function liveCount(client: ClientBase, f: BillListFilters): Promise<number> {
  const params: unknown[] = [];
  const p = (v: unknown) => {
    params.push(v);
    return `$${params.length}`;
  };
  const where = ["b.removed_at is null"];
  if (!(f.billTypes ?? []).includes("appointment")) where.push("not coalesce(b.classification && array['appointment'], false)");
  // Named legislatures are legislature kinds only; with none named, every jurisdiction's bills
  // count, as billListWhere has it (other test files seed 'city' jurisdictions).
  if (f.abbrs?.length)
    where.push(`j.abbr = any(${p(f.abbrs)}::text[]) and j.kind in ('state', 'district', 'territory', 'federal')`);
  if (f.session) where.push(`s.identifier = ${p(f.session)}`);
  if (f.chamber) where.push(`ch.kind = ${p(f.chamber)}`);
  if (f.billTypes?.length) where.push(`b.classification && ${p(f.billTypes)}::text[]`);
  if (f.stages?.length) where.push(`b.stage = any(${p(f.stages)}::text[])`);
  const { rows } = await client.query<{ n: number }>(
    `select count(*)::int as n from core.bills b
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
       left join core.chambers ch on ch.id = b.origin_chamber_id
      where ${where.join(" and ")}`,
    params,
  );
  return rows[0]!.n;
}

beforeAll(async () => {
  c = await admin();
  web = await webClient();
  for (const j of [A, B]) {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'state', $1, $2, 'America/Los_Angeles', 'Test Legislature')`,
      [j.id, j.abbr],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
       ($1 || '-lower', $1, 'lower', 'House of Representatives', 'Representative', 98),
       ($1 || '-upper', $1, 'upper', 'Senate', 'Senator', 49)`,
      [j.id],
    );
    const sessions: string[] = [];
    for (const [i, identifier] of SESSIONS.entries()) {
      sessions.push(
        (
          await c.query<{ id: string }>(
            `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
             values ($1, $2, $2, 'biennium', true, $3) returning id`,
            [j.id, identifier, `${2025 + 2 * i}-01-01`],
          )
        ).rows[0]!.id,
      );
    }
    // Every chamber (and none) by every classification and stage, in alternating sessions, and
    // one removed bill, which no count includes.
    let n = 0;
    for (const chamber of ["lower", "upper", null])
      for (const classification of CLASSIFICATIONS)
        for (const stage of STAGES) {
          n += 1;
          await c.query(
            `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                                     classification, stage, introduced_on, last_action_on, content_hash, changed_at, removed_at)
             values ($1, $2, $3, 'HB', $4::int, 'HB ' || $4::int, 'A bill', $5::text[], $6, '2025-02-01', '2025-02-01',
                     '\\x00', now(), case when $4::int = 7 then now() end)`,
            [j.id, sessions[n % 2], chamber ? `${j.id}-${chamber}` : null, n, classification, stage],
          );
        }
  }
  // A is counted by the job; B, like a legislature added since its last run, is not.
  await countFacets(A.id);
});

afterAll(async () => {
  for (const j of [A, B]) {
    await c.query("delete from ml.bill_facet_counts where jurisdiction_id = $1", [j.id]);
    await c.query("delete from core.bills where jurisdiction_id = $1", [j.id]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [j.id]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [j.id]);
    await c.query("delete from core.jurisdictions where id = $1", [j.id]);
  }
  await c.end();
  await web.end();
});

const CHAMBERS = [null, "lower", "upper"] as const;
const TYPES = [[], ["bill"], ["resolution"], ["appointment"], ["bill", "resolution"], ["joint resolution", "appointment"]];
const STAGE_SETS = [[], ["introduced"], ["enacted"], ["introduced", "enacted"]];
const combos = (base: BillListFilters): BillListFilters[] =>
  CHAMBERS.flatMap((chamber) =>
    TYPES.flatMap((billTypes) => STAGE_SETS.map((stages) => ({ ...base, chamber, billTypes, stages }))),
  ).filter((f) => f.chamber || f.billTypes!.length || f.stages!.length);

describe("stored facet counts", () => {
  it("equal the rows a reader pages through, for every facet combination", async () => {
    const scopes: BillListFilters[] = [
      { abbrs: [A.abbr] },
      { abbrs: [B.abbr] },
      { abbrs: [A.abbr, B.abbr] },
      { abbrs: [A.abbr], session: SESSIONS[0] },
      { abbrs: [B.abbr], session: SESSIONS[1] },
    ];
    let compared = 0;
    for (const scope of scopes)
      for (const f of combos(scope)) {
        const rows = (await listBills(web, { ...f, limit: 1000 })).length;
        expect(await liveCount(web, f), JSON.stringify(f)).toBe(rows);
        expect(await countBills(web, f), JSON.stringify(f)).toBe(rows);
        compared += 1;
      }
    expect(compared).toBe(scopes.length * 71);
  });

  it("equal a live count with no legislature chosen", async () => {
    // One snapshot: other test files add bills to the shared database while this one runs.
    await web.query("begin isolation level repeatable read read only");
    try {
      for (const f of combos({})) expect(await countBills(web, f), JSON.stringify(f)).toBe(await liveCount(web, f));
    } finally {
      await web.query("rollback");
    }
  });

  it("read no bill of a counted legislature", async () => {
    for (const f of [
      ...combos({ abbrs: [A.abbr] }),
      ...combos({ abbrs: [A.abbr], session: SESSIONS[1] }),
    ]) {
      const seen: string[] = [];
      await countBills(recorder(web, seen), f);
      expect(seen.some((q) => q.includes("ml.bill_facet_counts")), JSON.stringify(f)).toBe(true);
      expect(seen.filter((q) => /core\.bills\b/.test(q)), JSON.stringify(f)).toEqual([]);
    }
  });

  it("count an uncounted legislature from its own bills only", async () => {
    const seen: string[] = [];
    await countBills(recorder(web, seen), { abbrs: [A.abbr, B.abbr], chamber: "upper", billTypes: ["bill"] });
    const live = seen.filter((q) => /core\.bills\b/.test(q));
    expect(live).toHaveLength(1);
    expect(live[0]).toMatch(/from \(select \* from core\.bills where jurisdiction_id = any\(\$1::text\[\]\) and removed_at is null offset 0\) b/);
  });

  it("leave a list with other filters to the live count", async () => {
    const f: BillListFilters = { abbrs: [A.abbr], chamber: "upper", from: "2025-01-01" };
    const seen: string[] = [];
    expect(await countBills(recorder(web, seen), f)).toBe((await listBills(web, { ...f, limit: 1000 })).length);
    expect(seen.some((q) => q.includes("ml.bill_facet_counts"))).toBe(false);
  });
});

describe("/bills", () => {
  const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);

  it("prints the stored total for chamber, type, and stage, with no live count", async () => {
    const f: BillListFilters = { abbrs: [A.abbr], chamber: "upper", billTypes: ["bill"], stages: ["enacted"] };
    const expected = await liveCount(web, f);
    expect(expected).toBeGreaterThan(0);
    totalSent.length = 0;
    const { default: Page } = await import("@/app/(public)/bills/(index)/page");
    const page = await html(
      Page({ searchParams: Promise.resolve({ state: A.abbr, chamber: "upper", type: "bill", stage: "enacted" }) }),
    );
    expect(page).toMatch(new RegExp(`Bills? 1(?: to ${expected})? of ${expected}\\.`));
    expect(totalSent.some((q) => q.includes("ml.bill_facet_counts"))).toBe(true);
    expect(totalSent.filter((q) => /core\.bills\b/.test(q))).toEqual([]);
  });
});
