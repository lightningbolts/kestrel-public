// K-325 (decision 0398): the heaviest public pages load faster with the same output. Each check
// here pins one of the costs the 2026-11-30 review found, so it cannot come back unnoticed.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { memoryKV, type KV } from "@/lib/mcp/kv";
import { kvUsage } from "@/lib/mcp/usage";
import { mapStates } from "@/lib/map/mapStates";
import type { Figure, Legislature, SummaryMeasure } from "@/lib/data/dashboards";
import { sizerLabels } from "@/lib/selSizer";
import { MenuSelect } from "@/components/MenuSelect";
import { SeatChart, svgUnits } from "@/components/SeatChart";
import type { Seat } from "@/lib/seats";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const read = (p: string) => readFileSync(join(WEB, p), "utf8");

// ----- /health: one batched KV read ------------------------------------------------------------

/** A KV namespace that counts its reads: single-key gets and bulk gets apart. */
function countingKV(): KV & { single: number; bulk: number; keys: number } {
  const inner = memoryKV(() => Date.parse("2026-11-30T15:00:00Z"));
  const kv = {
    single: 0,
    bulk: 0,
    keys: 0,
    get: ((key: string | string[], options?: never) => {
      if (!Array.isArray(key)) {
        kv.single += 1;
        return inner.get(key, options);
      }
      kv.bulk += 1;
      kv.keys += key.length;
      return inner.get(key, options);
    }) as KV["get"],
    put: inner.put,
    delete: inner.delete,
    list: inner.list,
  };
  return kv;
}

describe("/health data loading", () => {
  it("reads every MCP total in one batched KV call", async () => {
    const kv = countingKV();
    const now = () => Date.parse("2026-11-30T15:00:00Z");
    const usage = kvUsage(kv, now);
    await usage.record({ userId: "u1", tier: "public", tool: "get_bill", cached: true });
    await usage.record({ userId: "u2", tier: "team", tool: "get_list", cached: null });
    kv.single = 0;
    kv.bulk = 0;
    kv.keys = 0;
    const today = await usage.today();
    expect(kv.bulk).toBe(1);
    expect(kv.single).toBe(0);
    expect(kv.keys).toBeLessThanOrEqual(100);
    // 4 tiers x 8 shards + every tool x 2 shards + free_cached x 8 shards = 92 today (K-944 added four tools).
    expect(kv.keys).toBe(92);
    // The batched read sums the same shards the one-at-a-time read did.
    expect(today.byTier).toEqual({ public: 1, advocate: 0, team: 1, firm: 0 });
    expect(today.byTool.get_bill).toBe(1);
    expect(today.byTool.get_list).toBe(1);
    expect(today.freeCalls).toBe(1);
    expect(today.freeFromCache).toBe(1);
  });

  it("reads the free total in one call too", async () => {
    const kv = countingKV();
    await kvUsage(kv).freeTotal();
    expect(kv).toMatchObject({ bulk: 1, single: 0, keys: 8 });
  });

  it("refuses a bulk read over the Workers limit, as the binding does", async () => {
    await expect(memoryKV().get(Array.from({ length: 101 }, (_, i) => `k${i}`))).rejects.toThrow(/at most 100/);
  });

  it("reads the adapter table and the MCP counts at once", () => {
    const page = read("app/health/page.tsx");
    expect(page).toMatch(/Promise\.all\(\[\s*readHealth\(\)/);
  });
});

// ----- Member page: no recent-votes read ---------------------------------------------------------

const calls = vi.hoisted(() => ({ recentVotes: 0 }));
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<typeof import("@/lib/cache")>()),
  sharedRead: (_key: unknown, fn: (c: unknown) => unknown) => fn({ query: async () => ({ rows: [] }) }),
}));
vi.mock("@/lib/data/people", async (orig) => ({
  ...(await orig<typeof import("@/lib/data/people")>()),
  memberById: async () => ({ id: "p", jurisdictionId: "j" }),
  committeesFor: async () => new Map(),
  sourcesFor: async () => [],
  scoresFor: async () => null,
  sponsoredBills: async () => [],
  countSponsoredBills: async () => 3,
  sponsorsNotLoaded: async () => new Set(),
  recentVotes: async () => {
    calls.recentVotes += 1;
    return [];
  },
}));
vi.mock("@/lib/data/public", async (orig) => ({
  ...(await orig<typeof import("@/lib/data/public")>()),
  latestRead: async () => null,
  withPublic: (fn: (c: unknown) => unknown) => fn({ query: async () => ({ rows: [] }) }),
}));

describe("member page", () => {
  it("loadPerson makes no recentVotes call; only the side panel's own read does", async () => {
    const { loadPerson, loadPersonVotes } = await import("@/lib/data/pageLoads");
    const data = await loadPerson("0190a1b2-c3d4-7e5f-8a9b-000000000001", null);
    expect(data).not.toBeNull();
    expect(calls.recentVotes).toBe(0);
    expect(data).not.toHaveProperty("votes");
    await loadPersonVotes("0190a1b2-c3d4-7e5f-8a9b-000000000001", "j");
    expect(calls.recentVotes).toBe(1);
  });
});

// ----- Vote page: one read of the vote -----------------------------------------------------------

function sources(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) out.push(...sources(p));
    else if (/\.(ts|tsx)$/.test(name)) out.push(p);
  }
  return out;
}

describe("vote page", () => {
  it("has at most one voteById, and the page reads the vote once through its head", () => {
    const defs = ["lib", "app", "components"]
      .flatMap((d) => sources(join(WEB, d)))
      .filter((p) => /(function|const)\s+voteById\b/.test(readFileSync(p, "utf8")));
    expect(defs.length).toBeLessThanOrEqual(1);
    const loads = read("lib/data/pageLoads.ts");
    const body = loads.slice(loads.indexOf("export const loadVotePage"), loads.indexOf("export const loadPersonSurvivor"));
    expect(body).toContain("publicVotePage(");
    expect(body).not.toContain("voteById(");
  });
});

// ----- Dashboards: the map's props stay small ----------------------------------------------------

const MEASURES: SummaryMeasure[] = [
  "introduced",
  "enacted",
  "enactment_rate",
  "acted_7d",
  "actions_per_week",
  "median_days",
  "multi_sponsor",
  "bipartisan_share",
  "top_topic",
];

let n = 0;
const uuid = () => `0190a1b2-c3d4-7e5f-8a9b-${String(++n).padStart(12, "0")}`;
const figure = (measure: Figure["measure"], value: number, grp = "*", chamberId: string | null = null): Figure => ({
  id: uuid(),
  chamberId,
  grp,
  label: measure === "top_topic" ? "Health and Human Services" : grp === "*" ? "All" : grp,
  measure,
  value,
  kind: "bills",
  ord: 0,
});
const src = (adapter: string) => ({ adapter, asOf: "2026-11-30T14:05:11.123456+00:00" });

/** A legislature as full as production's: every summary figure, two chambers of three parties,
 * two senators, three sources, and one source behind. */
function fullLegislature(i: number): Legislature {
  const abbr = `s${i}`;
  const chamber = (side: string) => ({
    id: `${abbr}-${side}`,
    name: side === "lower" ? "House of Representatives" : "Senate",
    majority: "Democratic",
    seats: ["Democratic", "Republican", "Independent"].map((p) => figure("seats", 40, p, `${abbr}-${side}`)),
  });
  return {
    abbr,
    name: `State ${i}`,
    title: `State ${i} Legislature`,
    kind: "state",
    sessionName: "2025-2026 Regular Session",
    computedAt: new Date("2026-11-30T14:00:00Z"),
    sources: [src("openstates"), src("legiscan_bulk"), src("wa_leg")],
    timeZone: "America/Los_Angeles",
    notCurrent: [{ adapter: "openstates", asOf: "2026-11-29T01:00:00Z", targetSeconds: 86400 } as never],
    reasons: { median_days: "too_few" as never },
    figures: Object.fromEntries(MEASURES.map((m) => [m, { ...figure(m, 1234.5), bills: 1234 }])),
    chambers: [chamber("lower"), chamber("upper")],
    makeup: { computedAt: new Date("2026-11-30T14:00:00Z"), sources: [src("openstates")], notCurrent: [] },
    representation: { lower: figure("residents_per_seat", 98765), upper: figure("residents_per_seat", 197530) },
    senators: [0, 1].map((k) => ({ id: uuid(), name: `Senator ${k}`, party: "Democratic", seat: `Class ${k + 1}`, source: src("congress") })),
  };
}

/**
 * The /dashboards map's props for 56 full legislatures (50 states, D.C., and the territories), as
 * JSON. Measured on this fixture on 2026-11-30: 233,187 bytes for the whole rows, 164,489 for the
 * map's copy (decision 0398). The budget leaves about 6% for growth.
 */
const MAP_PROPS_BUDGET = 175_000;

describe("/dashboards map props", () => {
  const states = Array.from({ length: 56 }, (_, i) => fullLegislature(i));
  const full = JSON.stringify(states).length;
  const trimmed = JSON.stringify(mapStates(states)).length;

  it("stay under the byte budget, and well under the whole rows", () => {
    expect(trimmed).toBeLessThan(MAP_PROPS_BUDGET);
    expect(trimmed).toBeLessThan(full * 0.75);
  });

  it("keep every value the map draws", () => {
    const [m] = mapStates([states[0]!]);
    const l = states[0]!;
    expect(m!.figures.introduced).toEqual({ id: l.figures.introduced!.id, measure: "introduced", value: 1234.5, bills: 1234 });
    expect(m!.figures.top_topic?.label).toBe("Health and Human Services");
    expect(m!.chambers[0]!.seats.map((s) => s.grp)).toEqual(["Democratic", "Republican", "Independent"]);
    expect(m!.chambers[0]!.seats.map((s) => s.value)).toEqual([40, 40, 40]);
    expect(m!.senators).toBe(l.senators);
    expect(m!.makeup).toBe(l.makeup);
    expect(m).not.toHaveProperty("title");
    expect(m!.sessionName).toBe(l.sessionName);
  });

  it("are what the index page passes to the map", () => {
    // The page names the map's copy so the tables can share its objects (K-415, decision 0473).
    const page = read("app/(public)/dashboards/(index)/page.tsx");
    // The law counts (K-594) ride with the same map objects, so the tables still share them.
    expect(page).toContain("const shown = mapStates(states, law);");
    expect(page).toContain("states={shown}");
  });
});

// ----- Dense lists do not prefetch every row ---------------------------------------------------

describe("prefetch on dense lists", () => {
  it("is off on every row link of /bills, /people, and the dashboards tables", () => {
    expect(read("app/(public)/bills/(index)/page.tsx")).toContain('<Link className="bill-no" href={b.path} prefetch={false}>');
    const people = read("app/(public)/people/(index)/page.tsx");
    expect(people).toContain("suffixDistrict(r)} prefetch={false} />");
    // The committee link also carries its name style (K-335), so the check is on the attribute.
    expect(people).toContain('<Link className="person-link" href={`/committees/${c.committeeId}`} prefetch={false}>');
    expect(read("components/NationalMap.tsx")).not.toMatch(/<Link href=\{`\/dashboards\/\$\{l\.abbr\}`\}>/);
    expect(read("app/(public)/dashboards/(index)/page.tsx")).toContain("prefetch={false}>{m.name}</Link>");
    expect(read("components/Dashboard.tsx")).toContain('<Link className="fig" href={figureHref(f.id)} prefetch={false}>');
  });

  it("drops the unused data-figure attribute", () => {
    expect(read("components/Dashboard.tsx")).not.toContain("data-figure");
  });
});

// ----- One dashboard names the legislatures without loading their panels ------------------------

describe("/dashboards/[scope]", () => {
  it("reads the legislature names, not every legislature's panels", () => {
    const page = read("app/(public)/dashboards/[scope]/page.tsx");
    expect(page).toContain('sharedRead(["legislature-names"], (client) => legislatureNames(client))');
    expect(page).not.toMatch(/\blegislatures\(client\)/);
  });
});

// ----- Small costs ---------------------------------------------------------------------------------

describe("select sizer", () => {
  it("renders only the few longest labels, in their own order", () => {
    expect(sizerLabels(["All", "Appropriations and Ways and Means", "Housing", "Rules", "Transportation", "Ag"])).toEqual([
      "Appropriations and Ways and Means",
      "Housing",
      "Transportation",
    ]);
    expect(sizerLabels(["Choose", "A", "A"])).toEqual(["Choose", "A"]);
  });

  it("sends 3 hidden labels for a menu of 300 committees, not 301", () => {
    const options = Array.from({ length: 300 }, (_, i) => ({ value: `c${i}`, label: `Committee ${i}` }));
    const html = renderToStaticMarkup(<MenuSelect name="c" label="Committee" options={options} defaultValue="c5" />);
    const sizer = html.slice(html.indexOf('class="sel-sizer"'), html.indexOf("</button>"));
    expect(sizer.match(/<span aria-hidden="true">/g)).toHaveLength(3);
    expect(sizer).toContain('<span class="sel-current">Committee 5</span>');
  });
});

describe("seat chart", () => {
  it("prints each seat's place to two decimals, with no float drift", () => {
    const seats: Seat[] = Array.from({ length: 49 }, (_, i) => ({
      key: `k${i}`,
      personId: null,
      name: `Member ${i}`,
      party: i % 2 ? "Democratic" : "Republican",
      district: String(i + 1),
      title: "Rep.",
      position: "aye",
      brokeWithParty: false,
      committeeKind: null,
      tenureYears: null,
      termYears: null,
      unity: null,
      onCommittee: null,
      chair: false,
    }));
    const html = renderToStaticMarkup(<SeatChart seats={seats} mode="party" label="House" />);
    const numbers = [...html.matchAll(/\s(?:cx|cy|r|stroke-width)="([^"]+)"/g)].map((m) => m[1]!);
    expect(numbers.length).toBeGreaterThan(49 * 3);
    for (const v of numbers) expect(v).toMatch(/^-?\d+(\.\d{1,2})?$/);
    expect(svgUnits(-0.0001)).toBe(0);
    expect(Object.is(svgUnits(-0.001), -0)).toBe(false);
  });
});

describe("fonts", () => {
  it("come from next/font, with no stylesheet from another host", () => {
    const layout = read("app/layout.tsx");
    expect(layout).toContain('from "next/font/google"');
    expect(layout).not.toContain("fonts.googleapis.com");
    const css = siteCss();
    expect(css).toContain('--sans: var(--font-sans, "DM Sans")');
  });
});
