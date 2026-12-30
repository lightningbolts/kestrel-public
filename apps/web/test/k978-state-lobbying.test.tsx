// K-978 (decision 0875): every page and tool that shows lobbying is right for Colorado, Illinois and
// Texas. The rows are K-959's recorded fixtures through the real loader and the real rollup
// (k978-state-setup.ts), beside k972's Washington, federal and Oregon rows. Expected figures are
// worked out from the base rows, never from the rollup. Every check names its own organization, bill
// or place, so rows of other tests do not matter.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { Client } from "pg";
import { STATES_DB } from "./k978-state-setup";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${STATES_DB}`;

vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/lobbying",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));

const stateId = (abbr: string) => `ocd-jurisdiction/country:us/state:${abbr}/government`;
const text = (html: string) =>
  html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/\s+/g, " ");
type Search = Record<string, string>;

let db: Client;
const ids = {} as Record<"both" | "tx" | "il" | "coFiler" | "txFiler" | "ilFiler" | "coBill" | "txBill" | "waBill", string>;
let coStated: { orgId: string; name: string; billId: string; position: string; words: string };

async function page(load: () => Promise<{ default: (p: never) => unknown }>, props: object): Promise<string> {
  const mod = await load();
  return renderToStaticMarkup((await mod.default(props as never)) as React.ReactElement);
}
const overview = (sp: Search) => page(() => import("@/app/(public)/lobbying/page") as never, { searchParams: Promise.resolve(sp) });
const orgPage = (id: string) => page(() => import("@/app/(public)/lobbying/orgs/[id]/page") as never, { params: Promise.resolve({ id }), searchParams: Promise.resolve({}) });
const filerPage = (id: string) => page(() => import("@/app/(public)/lobbying/lobbyists/[id]/page") as never, { params: Promise.resolve({ id }), searchParams: Promise.resolve({}) });
const one = async <T extends object>(sql: string, params: unknown[] = []) => (await db.query<T>(sql, params)).rows[0]!;

beforeAll(async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-23T18:00:00Z") });
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${STATES_DB}` });
  await db.connect();
  const top = async (abbr: string) =>
    (await one<{ id: string }>("select org_id as id from core.lobby_org_periods where jurisdiction_id = $1 and period_start = '2026-01-01' order by spend_low desc nulls last, name limit 1", [stateId(abbr)])).id;
  const filer = async (abbr: string) =>
    (await one<{ key: string }>("select filer_key as key from core.lobby_reports where jurisdiction_id = $1 and org_id is not null and period_start >= '2026-01-01' group by 1 order by count(*) desc, 1 limit 1", [stateId(abbr)])).key;
  ids.tx = await top("tx");
  ids.il = await top("il");
  ids.coFiler = await filer("co");
  ids.txFiler = await filer("tx");
  ids.ilFiler = await filer("il");
  ids.both = (await one<{ id: string }>("select org_id as id from core.lobby_reports where source_key = 'k978:wa'")).id;
  const bill = async (abbr: string) =>
    (
      await one<{ id: string }>(
        `with r as (insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version) values ('openstates', $1, 'backfill', 'succeeded', 't') returning id),
              s as (insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date) values ($1, '2978', '2978', 'regular', true, '2025-01-10')
                    on conflict (jurisdiction_id, identifier) do update set name = excluded.name returning id)
         insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at, last_run_id)
         select $1, s.id, 'HB', 978, 'HB 978', 'A bill', 'introduced', 'x', now(), r.id from r, s returning id`,
        [stateId(abbr)],
      )
    ).id;
  ids.txBill = await bill("tx");
  ids.waBill = await bill("wa");
  // A Colorado report's stated position on a bill Kestrel holds, straight from the base rows.
  coStated = await one<typeof coStated>(
    `select r.org_id as "orgId", o.name, b.id as "billId", p->>'position' as position, p->>'as_written' as words
       from core.lobby_reports r cross join jsonb_array_elements(r.positions) p
       join core.orgs o on o.id = r.org_id
       join core.sessions s on s.jurisdiction_id = r.jurisdiction_id and s.identifier = p->>'session'
       join core.bills b on b.session_id = s.id and b.bill_type = p->>'type' and b.base_number = (p->>'number')::int
      where p->>'position' = 'support' and r.period_start >= '2026-01-01'
        and not exists (select 1 from core.lobby_reports r2 cross join jsonb_array_elements(r2.positions) p2
                         where r2.org_id = r.org_id and p2->>'session' = p->>'session' and p2->>'type' = p->>'type'
                           and p2->>'number' = p->>'number' and p2->>'position' <> 'support')
      order by r.source_key, b.id limit 1`,
  );
  ids.coBill = coStated.billId;
}, 60_000);
afterAll(async () => {
  vi.useRealTimers();
  await db?.end();
});

describe("amounts", () => {
  it("writes a range as its two ends, open or not, and never a midpoint or $0 for nothing", async () => {
    const { amountWords, amountNote, amountKind } = await import("@/lib/data/lobbyingLabels");
    expect(amountWords({ exact: null, low: 10_000, high: 24_999.99 })).toBe("$10,000 to $24,999");
    expect(amountWords({ exact: null, low: 1_144_330, high: null })).toBe("$1,144,330 or more");
    expect(amountWords({ exact: null, low: 0, high: 0 })).toBe("$0");
    expect(amountWords({ exact: 0 })).toBe("$0");
    expect(amountWords({ exact: null, low: null, high: null })).toBe("Not reported");
    expect(amountNote({ exact: null }, 3)).toBe("3 reports gave no amount.");
    expect(amountNote({ exact: null }, 0)).toContain("lobbying firm's own reports");
    expect(amountNote({ exact: 5 }, 0)).toBeNull();
    expect(amountNote({ exact: null }, null)).toBeNull();
    expect(amountKind([])).toBeNull();
    expect(amountKind([{ spend: null, spendLow: null, reports: 2, noAmount: 2 }])).toBe("none");
    expect(amountKind([{ spend: null, spendLow: null, reports: 2, noAmount: null }])).toBe("exact");
  });

  it("names places Washington first, shortened after a few", async () => {
    const { placeList } = await import("@/lib/data/lobbyingLabels");
    const p = (abbr: string, name: string) => ({ abbr, name });
    expect(placeList([p("co", "Colorado")])).toBe("Colorado");
    expect(placeList([p("us", "United States"), p("co", "Colorado"), p("wa", "Washington")])).toBe("Washington, Congress and Colorado");
    expect(placeList([p("tx", "Texas"), p("il", "Illinois"), p("us", "United States"), p("co", "Colorado"), p("wa", "Washington")])).toBe("Washington, Congress, Colorado and 2 more");
  });
});

describe("the overview", () => {
  it("shows Texas's total as a range, its list by the low end, and no change table", async () => {
    const base = await one<{ low: string; high: string; missing: number; orgs: number }>(
      `select sum(compensation_low) as low, sum(compensation_high) as high, count(*) filter (where compensation_low is null)::int as missing, count(distinct org_id)::int as orgs
         from core.lobby_reports where jurisdiction_id = $1 and period_start >= '2026-01-01' and removed_at is null`,
      [stateId("tx")],
    );
    const { amountWords } = await import("@/lib/data/lobbyingLabels");
    const html = await overview({ j: "tx", period: "2026" });
    const words = text(html);
    expect(words).toContain(amountWords({ exact: null, low: Number(base.low), high: Number(base.high) }));
    expect(words).toContain(`${base.missing} report gave no amount.`);
    expect(words).toContain("reported in ranges");
    expect(words).toContain(`${base.orgs} organizations reported lobbying in Texas in 2026`);
    expect(words).not.toContain("What changed");
    expect(words).not.toContain("Bills named in reports");
    expect(words).toContain("can be added or changed until Dec 31, 2026");
    expect(words).toContain("Texas Ethics Commission");
    const { withPublic } = await import("@/lib/data/public");
    const { readOverview } = await import("@/lib/data/lobbyingPublic");
    const read = () => withPublic((c) => readOverview(c, { place: "tx", period: "2026-01-01", q: null, issue: null, page: 1 }, "2026-12-23"));
    const a = (await read())!;
    const lows = a.spenders.map((s) => s.spend ?? s.spendLow);
    expect(lows).toEqual([...lows].sort((x, y) => (y ?? -1) - (x ?? -1)));
    expect(lows.at(-1)).toBeNull(); // the one that gave no amount comes last, not as $0
    expect((await read())!.spenders.map((s) => s.orgId)).toEqual(a.spenders.map((s) => s.orgId));
  });

  it("reads a state's issue whatever its capitals, and filters by it", async () => {
    const { withPublic } = await import("@/lib/data/public");
    const { readOverview } = await import("@/lib/data/lobbyingPublic");
    const read = (issue: string | null) => withPublic((c) => readOverview(c, { place: "wa", period: "2025-01-01", q: null, issue, page: 1 }, "2026-12-23"));
    const issue = (await read(null))!.period!.issues[0]!.code;
    const as = (await read(issue))!;
    expect(as.total).toBeGreaterThan(0);
    for (const spelled of [issue.toUpperCase(), issue.toLowerCase()]) expect((await read(spelled))!.spenders).toEqual(as.spenders);
    expect((await read("No such issue"))!.total).toBe(0);
  });

  it("says Illinois is registrations only and leaves the amounts out", async () => {
    const html = await overview({ j: "il", period: "2026" });
    const words = text(html);
    expect(words).toContain("Registrations only");
    expect(words).toContain("It gives no amounts paid.");
    expect(words).toContain("registered lobbyists in Illinois in 2026");
    expect(words).not.toMatch(/Spending|\$|Not reported|What changed|Largest spenders|Bills named/);
    expect(html).not.toContain('name="issue"');
  });

  it("shows Colorado's exact total with what is left out of it", async () => {
    const words = text(await overview({ j: "co", period: "2026" }));
    const base = await one<{ spend: string }>(
      `select sum(coalesce(case when passed_through then 0 else compensation end, 0) + coalesce(expenses, 0)) as spend
         from core.lobby_reports where jurisdiction_id = $1 and period_start >= '2026-01-01' and removed_at is null`,
      [stateId("co")],
    );
    const { money } = await import("@/lib/data/lobbyingLabels");
    expect(words).toContain(money(Number(base.spend)));
    expect(words).toContain("Pay from a lobbying firm to its own people is not counted");
    expect(words).toContain("What changed");
    expect(words).toContain("Colorado Secretary of State");
    expect(words).toMatch(/reports gave no amount/);
  });

  it("keeps Washington's and Congress's words", async () => {
    const wa = text(await overview({ period: "2025" }));
    expect(wa).toContain("Largest spenders");
    expect(wa).not.toMatch(/gave no amount|Registrations only|not counted: the clients/);
    expect(text(await overview({ j: "us", period: "2025-q1" }))).toContain("Spent on lobbying, each dollar once");
  });

  it("downloads low and high ends apart, no amount column for registrations, and Washington as before", async () => {
    const { GET } = await import("@/app/(public)/lobbying/csv/route");
    const get = async (q: string) => (await (await GET(new Request(`http://k.test/lobbying/csv?${q}`))).text()).split("\r\n");
    const tx = await get("j=tx&period=2026");
    expect(tx[0]).toBe("Organization,Kestrel page,Period,\"Spending, low end\",\"Spending, high end\",Reports with no amount,Counted from,Reports,Lobbyists or firms");
    expect(tx[1]).toMatch(/,2026,\d+\.\d\d,(\d+\.\d\d|or more),\d+,/);
    expect((await get("j=il&period=2026"))[0]).toBe("Organization,Kestrel page,Period,Reports,Lobbyists or firms");
    expect((await get("period=2025"))[0]).toBe("Organization,Kestrel page,Period,Spending,Counted from,Reports,Lobbyists or firms,Bills");
  });
});

describe("an organization and a lobbyist", () => {
  it("shows one organization in two places, each under its own name, never added", async () => {
    const html = await orgPage(ids.both);
    const words = text(html);
    expect(words).toContain("Washington, by year");
    expect(words).toContain("Colorado, by year");
    expect(words).toContain("Figures from Washington and Colorado measure different things, so they are never added together.");
    expect(words).toContain("A position is shown as Colorado's reports state it.");
    expect(html).toMatch(/pos-support|pos-oppose|Monitoring|Amending/);
    expect(words).toContain("As written");
    expect(words).not.toContain("Not added up yet");
  });

  it("shows Texas ranges and Illinois registrations on their organizations' pages", async () => {
    const tx = text(await orgPage(ids.tx));
    expect(tx).toMatch(/\$[\d,]+ (to \$[\d,]+|or more)/);
    expect(tx).not.toContain("Not reported");
    // Its source names no bill, so the page never hints that a report could have named one.
    expect(tx).toContain("Lobbying reports in Texas do not name bills.");
    expect(tx).not.toMatch(/No report names a bill|name 0 bills/);
    const il = text(await orgPage(ids.il));
    expect(il).toContain("Registrations over time");
    expect(il).not.toContain("Spending over time");
    expect(il).toContain("Registrations only");
    expect(il).not.toMatch(/\$|Not reported|Counted from/);
  });

  it("names the state on a lobbyist's page, with its kind of amounts", async () => {
    const co = text(await filerPage(ids.coFiler));
    expect(co).toContain("Colorado lobbyist or firm");
    expect(co).toContain("Colorado Secretary of State");
    const tx = text(await filerPage(ids.txFiler));
    expect(tx).toContain("Texas lobbyist or firm");
    expect(tx).toContain("Lobbying reports in Texas do not name bills");
    expect(tx).toMatch(/\$[\d,]+/);
    const il = text(await filerPage(ids.ilFiler));
    expect(il).toContain("Illinois lobbyist or firm");
    expect(il).toContain("Registrations only");
    expect(il).not.toMatch(/\$|Not reported|Compensation/);
  });
});

describe("a bill's Lobbying section", () => {
  const read = async (id: string) => {
    const { GET } = await import("@/app/(public)/lobbying/bills/[id]/route");
    const r = await GET(new Request(`http://k.test/lobbying/bills/${id}`), { params: Promise.resolve({ id }) });
    return { status: r.status, cache: r.headers.get("cache-control"), body: await r.json() };
  };

  it("gives a Colorado bill its organizations, positions, source and read time", async () => {
    const { body, cache } = await read(ids.coBill);
    expect(body).toMatchObject({ place: "co", placeName: "Colorado", adapter: "co-sos-lobby" });
    expect(body.readAt).toBeTruthy();
    expect(cache).toContain("public");
    const mine = body.orgs.find((o: { orgId: string }) => o.orgId === coStated.orgId);
    expect(mine.positions.map((p: { position: string }) => p.position)).toEqual(["support"]);
    expect(mine.positions[0].words).toContain(coStated.words);
    const { BillLobbyingTable } = await import("@/components/lobbying/BillLobbying");
    const html = renderToStaticMarkup(<BillLobbyingTable place="co" data={body} />);
    expect(html).toContain('<b class="pos-support">Supporting</b>');
    expect(html).toContain(coStated.words);
  });

  it("says nothing for a state whose source names no bill, and tells the page so", async () => {
    const { body, cache } = await read(ids.txBill);
    expect(body.place).toBeNull();
    expect(cache).toBe("no-store");
    const { withPublic } = await import("@/lib/data/public");
    const { billDetail } = await import("@/lib/data/bills");
    const named = (id: string) => withPublic(async (client) => (await billDetail({ client } as never, id))?.lobbyNamed);
    expect(await named(ids.coBill)).toBe(true);
    expect(await named(ids.txBill)).toBe(false);
    const { BillLobbying } = await import("@/components/lobbying/BillLobbying");
    expect(renderToStaticMarkup(<BillLobbying billId={ids.txBill} abbr="tx" named={false} />)).toBe("");
    expect(renderToStaticMarkup(<BillLobbying billId={ids.coBill} abbr="co" named />)).toContain("Lobbying");
    expect(renderToStaticMarkup(<BillLobbying billId={ids.waBill} abbr="wa" />)).toContain("Lobbying");
  });

  it("never shows a position for a Washington bill, whose reports state none", async () => {
    expect((await read(ids.waBill)).body).toMatchObject({ place: "wa", orgs: [] });
  });
});

describe("search", () => {
  it("says where an organization and a lobbyist report, in one statement", async () => {
    const { withPublic } = await import("@/lib/data/public");
    const { searchLobbying } = await import("@/lib/data/lobbyingPublic");
    const { name } = await one<{ name: string }>("select name from core.lobby_org_summaries where org_id = $1", [ids.both]);
    let asked = 0;
    const found = await withPublic((client) =>
      searchLobbying({ query: (...a: unknown[]) => ((asked += 1), (client.query as (...b: unknown[]) => unknown)(...a)) } as never, name, 8),
    );
    expect(asked).toBe(1);
    expect(found.find((r) => r.id === ids.both)?.context).toBe("Lobbying in Washington and Colorado");
    const filer = await one<{ name: string }>("select name from core.lobby_filer_summaries where filer_key = $1", [ids.txFiler]);
    const rows = await withPublic((client) => searchLobbying(client, filer.name, 8));
    expect(rows.find((r) => r.id === ids.txFiler)?.context).toBe("Texas lobbyist or firm");
  });
});

describe("connections", () => {
  const graph = async (kind: string, id: string) => {
    const { withPublic } = await import("@/lib/data/public");
    const { loadConnectionsGraph } = await import("@/lib/data/connections");
    return (await withPublic((client) => loadConnectionsGraph(client, kind as never, id)))!;
  };

  it("names Colorado, its source and the stated position around a bill", async () => {
    const g = await graph("bill", ids.coBill);
    const edge = g.edges.find((e) => e.kind === "lobbied" && [e.from, e.to].includes(`organization:${coStated.orgId}`))!;
    expect(edge.label).toMatch(/^Lobbied in Colorado: \d+ filings?, latest 2026\. Reported as supporting$/);
    expect(edge).toMatchObject({ stated: "Supporting", position: "pro" });
    expect(edge.proof?.label).toContain("Colorado");
    expect(g.nodes.filter((n) => n.kind === "lobbyist").every((n) => n.sublabel === "Colorado lobbyist or firm")).toBe(true);
    expect(g.sources?.some((s) => s.adapter === "co-sos-lobby")).toBe(true);
  });

  it("keeps an organization of two places one item that names both", async () => {
    const g = await graph("organization", ids.both);
    expect(g.center.sublabel).toContain("in Washington and Colorado");
    const keys = g.nodes.map((n) => n.key);
    expect(new Set(keys).size).toBe(keys.length);
    const kinds = g.nodes.filter((n) => n.kind === "lobbyist").map((n) => n.sublabel);
    expect(kinds).toContain("Washington lobbyist or firm");
    expect(kinds).toContain("Colorado lobbyist or firm");
  });

  it("puts no amount on a Texas or Illinois edge, and does not claim an order by amount without one", async () => {
    for (const id of [ids.tx, ids.il]) {
      const g = await graph("organization", id);
      expect(g.edges.length).toBeGreaterThan(0);
      expect(JSON.stringify(g.edges)).not.toMatch(/\$|amount|weight":[2-9]\d{3}/);
    }
    const il = await graph("organization", ids.il);
    expect(JSON.stringify(il.more ?? [])).not.toContain("by amount");
  });
});

describe("Ask, the MCP tool and follows", () => {
  it("returns a range as two figures, no amount as a note, and positions as stated", async () => {
    const { withPublic } = await import("@/lib/data/public");
    const { findLobbying } = await import("@/lib/data/lookups");
    const none = { client: null, filer: null, billId: null, issue: null, periodFrom: null, periodTo: null };
    const [tx] = await withPublic((c) => findLobbying(c, { ...none, client: ids.tx }, 1));
    expect(tx).toMatchObject({ jurisdiction: "Texas", compensation: null });
    expect(Number(tx!.compensationLow)).toBeGreaterThan(0);
    const co = await withPublic((c) => findLobbying(c, { ...none, billId: ids.coBill }, 50));
    expect(co.some((r) => r.positions.some((p) => p.as_written === coStated.words))).toBe(true);
    const { getOrganization } = await import("@/lib/mcp/ruleTools");
    const org = (await withPublic((c) => getOrganization(c, ids.tx)))!;
    expect(org.periods[0]).toMatchObject({ place: "Texas", spend: null });
    expect(Number(org.periods[0].spend_low)).toBeGreaterThan(0);
  });

  it("lets a state's lobbyist be followed and says no alert only where the state is not read", async () => {
    const { parseTarget, alertsWait } = await import("@/lib/follow/kinds");
    const { describeTarget } = await import("@/lib/data/ruleFollows");
    const { withPublic } = await import("@/lib/data/public");
    const ref = parseTarget("lobbyist", ids.coFiler)!;
    expect(ref).toEqual({ kind: "lobbyist", target: ids.coFiler });
    // K-1098: Colorado's scheduled loads alert now. Kentucky's schedule is off, so it still sends none.
    expect(alertsWait(ref)).toBe(false);
    expect(alertsWait({ kind: "lobbyist", target: "ky-12" })).toBe(true);
    expect(alertsWait({ kind: "lobbyist", target: "pdc-12" })).toBe(false);
    expect((await withPublic((c) => describeTarget(c, ref)))?.path).toBe(`/lobbying/lobbyists/${ids.coFiler}`);
    expect(parseTarget("lobbyist", "colorado-12")).toBeNull();
  });
});
