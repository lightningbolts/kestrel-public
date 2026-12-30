// K-751 (decision 0717): every stored state cite has its own law page address. The old address
// named only the cite's last word, so two parts that share a word shared an address; the new one
// encodes the whole cite (after the code's own prefix) into a reversible path segment. An old
// address still resolves through the tail index and its page permanently redirects to the new
// one, keeping the query. Washington and the U.S. Code addresses do not move. Core rows are
// written as the superuser, standing in for the normalizer; reads go through kestrel_web.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  permanentRedirect: (to: string) => {
    throw new Error(`permanentRedirect ${to}`);
  },
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/headers", () => ({ cookies: () => ({ get: () => undefined }) }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => null,
}));

import StatutePage from "@/app/(public)/law/[state]/[cite]/page";
import { codeFor, resolveCite, statutePath, type Code } from "@/lib/data/statutes";
import { loadCodes } from "@/lib/data/statuteCodes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
let web: Client;
let code: Code;
let caCode: Code;

const TAX = "N.Y. Tax Law";
const PUB = "N.Y. Pub. Auth. Law";
const CAL_BUS = "Cal. Bus. & Prof. Code § 1";
const CAL_PEN = "Cal. Penal Code § 1";
const ME1 = "Me. Rev. Stat. tit. 1, § 1";
const ME2 = "Me. Rev. Stat. tit. 2, § 1";
const MA1 = "Mass. Gen. Laws ch. 1, § 1";
const MA2 = "Mass. Gen. Laws ch. 2, § 1";
const DE1 = "Del. Code Ann. tit. 1, ch. 1";
const DE2 = "Del. Code Ann. tit. 2, ch. 1";
// Every character the brief names, and a space, a dot, and a dash for good measure.
const ODD = "Odd_ / & § , % cite-a.b";

const CITES = [TAX, PUB, CAL_BUS, CAL_PEN, ME1, ME2, MA1, MA2, DE1, DE2, ODD];

const slugOf = (path: string) => path.slice(path.lastIndexOf("/") + 1);
const params = (state: string, cite: string) => ({ params: Promise.resolve({ state, cite }) });
const search = (q: Record<string, string> = {}) => ({ searchParams: Promise.resolve(q) });

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  web = await webClient();
  const j = core.jurisdictionId;
  // Two codes share the one test jurisdiction, so each old address names a real code. The New
  // York code holds every cite, so the whole list is one state's tree. The addresses keep the
  // cite's own code prefix (decision 0717), because `statutePath` may run where the code row was
  // never read (a bill's text page).
  await c.query(
    `insert into core.statute_codes
       (abbr, jurisdiction_id, name, short, prefix, source, time_zone, home_url, slug_prefix,
        section_count, loaded_at)
     values ('ny', $1, 'New York Consolidated Laws', 'N.Y. Law', 'N.Y.', 'test-ny',
             'America/New_York', 'https://code.ny.test/', 'NY', $2, '2026-12-01T12:00:00Z'),
            ('ca', $1, 'California Codes', 'Cal. Code', 'Cal.', 'test-ca', 'America/Los_Angeles',
             'https://code.ca.test/', 'CA', $2, '2026-12-01T12:00:00Z')`,
    [j, CITES.length],
  );
  for (const [i, cite] of CITES.entries()) {
    await c.query(
      `insert into core.statute_nodes
         (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url)
       values ($1, $2, $3, null, $4, $5, 'https://x.test', 'https://x.test')`,
      [j, cite, i === 0 ? "chapter" : "section", String(i).padStart(4, "0"), cite],
    );
  }
  // A state's worth of rows, so the planner weighs the unique index against the children index
  // as it would in production (none of these ends in " 1" or "Law").
  await c.query(
    `insert into core.statute_nodes
       (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url)
     select $1, 'Filler ' || g || 'x', 'section', null, 'F' || g, null, 'https://x.test', 'https://x.test'
       from generate_series(1, 4000) g`,
    [j],
  );
  await c.query("analyze core.statute_nodes");
  await loadCodes();
  code = codeFor("ny")!;
  caCode = codeFor("ca")!;
});

afterAll(async () => {
  await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [core.jurisdictionId]);
  await c.query("delete from core.statute_codes where jurisdiction_id = $1", [core.jurisdictionId]);
  await c.end();
  await web.end();
  await cleanup(t);
});

describe("one address per stored state cite", () => {
  it("gives every cite a distinct address that resolves back to it", async () => {
    const paths = CITES.map((cite) => statutePath(code.abbr, cite));
    expect(new Set(paths).size).toBe(CITES.length);
    // The last word alone no longer decides the address: the two laws ending in "Law" differ.
    expect(paths[0]).toContain("-+N.Y._Tax_Law");
    expect(paths[1]).toContain("-+N.Y._Pub._Auth._Law");
    for (const [i, cite] of CITES.entries()) {
      expect([cite, await resolveCite(web, code, slugOf(paths[i]!))]).toEqual([cite, cite]);
    }
  });

  it("keeps the characters that would break a path exact", async () => {
    const path = statutePath(code.abbr, ODD);
    expect(path).toBe(`/law/ny/NY-+Odd~5F_~2F_~26_~C2~A7_~2C_~25_cite-a.b`);
    expect(await resolveCite(web, code, slugOf(path))).toBe(ODD);
  });

  it("finds a new address with one exact index probe, not a scan of the state", async () => {
    const sent: string[] = [];
    const hit = {
      query: async (text: string) => {
        sent.push(text);
        return { rows: [{ cite: TAX }] };
      },
    } as unknown as Client;
    const slug = slugOf(statutePath(code.abbr, TAX));
    expect(await resolveCite(hit, code, slug)).toBe(TAX);
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatch(/jurisdiction_id = \$1 and cite = \$2/);
    // No right-hand match and no tail expression: the unique (jurisdiction_id, cite) index.
    expect(sent[0]).not.toMatch(/right\(|split_part/);

    await c.query("begin");
    try {
      await c.query("set local enable_seqscan = off");
      await c.query("set local plan_cache_mode = force_generic_plan");
      await c.query(`prepare k751_lookup as ${sent[0]}`);
      const values = [code.jurisdictionId, TAX].map((v) => c.escapeLiteral(v)).join(", ");
      const { rows } = await c.query<{ "QUERY PLAN": string }>(
        `explain (costs off) execute k751_lookup(${values})`,
      );
      expect(rows.map((r) => r["QUERY PLAN"]).join("\n")).toMatch(
        /Index (Only )?Scan using statute_nodes_jurisdiction_id_cite_key/,
      );
    } finally {
      await c.query("rollback");
      await c.query("deallocate all");
    }
  });
});

describe("old tail addresses", () => {
  it("still resolves, and the page redirects to the new address with its query", async () => {
    for (const [old, oldCode] of [
      ["NY-Law", code],
      ["CA-1", caCode],
    ] as const) {
      const cite = await resolveCite(web, oldCode, old);
      expect(cite).not.toBeNull();
      const target = statutePath(oldCode.abbr, cite!);
      expect(target).not.toBe(`/law/${oldCode.abbr}/${old}`);
      await expect(
        StatutePage({
          ...params(oldCode.abbr, old),
          ...search({ view: "outline", session: "2027-2028", mine: "1" }),
        }),
      ).rejects.toThrow(
        `permanentRedirect ${target}?view=outline&session=2027-2028&mine=1`,
      );
    }
  });

  it("does not redirect a new-style address that resolves", async () => {
    const cite = TAX;
    const slug = slugOf(statutePath(code.abbr, cite));
    const page = await StatutePage({
      ...params(code.abbr, slug),
      ...search({ view: "outline" }),
    });
    // Rendering proves the page ran past the redirect check and produced its own markup.
    expect(renderToStaticMarkup(page)).toContain(TAX);

    // The slug prefix may be written in another case: it resolves, and it is still new-style.
    const loose = slug.replace(/^NY-/, "ny-");
    const loosePage = await StatutePage({
      ...params(code.abbr, loose),
      ...search(),
    });
    expect(renderToStaticMarkup(loosePage)).toContain(TAX);
  });
});

describe("the two built-in addresses", () => {
  it("leaves Washington and the U.S. Code byte for byte", () => {
    expect(statutePath("wa", "RCW 49.46.020")).toBe("/law/wa/RCW-49.46.020");
    expect(statutePath("wa", "RCW 49.46")).toBe("/law/wa/RCW-49.46");
    expect(statutePath("us", "42 U.S.C. 1983")).toBe("/law/us/42%20U.S.C.%201983");
    expect(statutePath("us", "1 U.S.C. ch. 1")).toBe("/law/us/1%20U.S.C.%20ch.%201");
  });
});
