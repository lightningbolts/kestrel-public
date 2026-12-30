// K-1233, decision 1001: a rule code and its parts in the four views, counted by register filings.
import type { Client } from "pg";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/rules",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/headers", () => ({ cookies: () => ({ get: () => undefined }), headers: async () => new Headers() }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));

import { GET } from "@/app/api/rules/[state]/children/route";
import RuleStatePage from "@/app/(public)/rules/[state]/page";
import RuleNodePage from "@/app/(public)/rules/[state]/[cite]/page";
import { loadRuleViews, ruleSubtree } from "@/lib/data/ruleViews";
import { PUBLIC_ROUTES, isPublic } from "@/lib/route";
import { ruleViewHref, shadeBin } from "@/lib/statutes/views";
import { admin, tag } from "./fixtures";

const t = tag();
const J = `ocd-jurisdiction/test:k1233-${t}/government`;
// Two-letter codes no legislature has, as an address needs.
const ABBR = "qv";
const CODE = "k1233web";
let c: Client;
let filingId: string;
const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);
const root = (q: Record<string, string> = {}) => html(RuleStatePage({ params: Promise.resolve({ state: ABBR }), searchParams: Promise.resolve(q) }));
const part = (cite: string, q: Record<string, string> = {}) =>
  html(RuleNodePage({ params: Promise.resolve({ state: ABBR, cite }), searchParams: Promise.resolve(q) }));
const kids = async (query: string, state = ABBR) => {
  const res = await GET(new Request(`https://kestrel.example/api/rules/${state}/children?${query}`), { params: Promise.resolve({ state }) });
  return { status: res.status, body: await res.json() };
};

async function wipe() {
  await c.query("delete from core.rule_activity where code = $1", [CODE]);
  await c.query("delete from core.rule_filings where jurisdiction_id = $1", [J]);
  await c.query("delete from core.rule_nodes where code = $1", [CODE]);
  await c.query("delete from core.rule_codes where code = $1", [CODE]);
  await c.query("delete from core.jurisdictions where id = $1", [J]);
}

beforeAll(async () => {
  c = await admin();
  await wipe();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'city', 'Testville', $2, 'America/Los_Angeles', 'Test Legislature')`,
    [J, ABBR],
  );
  await c.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url)
     values ($1, $2, 'Test Rules', 'TR', 'k1233', 'America/Los_Angeles', 'https://example.test/')`,
    [CODE, J],
  );
  const nodes: [string, string, string | null, number, number, number, string][] = [
    ["TR 1", "title", null, 0, 3, 2, "current"],
    ["TR 2", "title", null, 0, 1, 1, "current"],
    ["TR 1-10", "chapter", "TR 1", 1, 2, 2, "current"],
    ["TR 1-20", "chapter", "TR 1", 1, 1, 1, "current"],
    ["TR 2-10", "chapter", "TR 2", 1, 1, 1, "current"],
    ["TR 1-10-005", "section", "TR 1-10", 2, 0, 0, "current"],
    ["TR 1-10-010", "section", "TR 1-10", 2, 0, 0, "repealed"],
    ["TR 1-20-005", "section", "TR 1-20", 2, 0, 0, "current"],
    ["TR 2-10-005", "section", "TR 2-10", 2, 0, 0, "current"],
  ];
  for (const [cite, level, parent, depth, sections, children, status] of nodes) {
    await c.query(
      `insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, heading, status, disposition, source_url, official_url, depth, section_count, child_count)
       values ($1, $2, $3, $4, $2, $5, $6, $7, 'https://example.test/', 'https://example.test/', $8, $9, $10)`,
      [CODE, cite, level, parent, `Heading of ${cite}`, status, status === "repealed" ? "Repealed by order 7." : null, depth, sections, children],
    );
  }
  filingId = (
    await c.query<{ id: string }>(
      `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, title, filed_on, source_url, source_key, content_hash)
       values ($1, '26-01-001', 'final', 'PERMANENT RULES', 'A test filing', '2026-01-05', 'https://example.test/', $2, '\\x00') returning id`,
      [J, `k1233:${t}`],
    )
  ).rows[0]!.id;
  await c.query("insert into core.rule_filing_sections (filing_id, code, cite, action) values ($1, $2, 'TR 1-10-005', 'amends'), ($1, $2, 'TR 2-10-005', 'mentions')", [filingId, CODE]);
});
afterAll(async () => {
  await wipe();
  await c.end();
});

describe("before the filings are counted", () => {
  it("says so instead of showing a zero as a fact", async () => {
    expect((await loadRuleViews(c, CODE, null, "outline")).ready).toBe(false);
  });
});

describe("the views", () => {
  beforeAll(async () => {
    for (const [cite, n] of [["", 41], ["TR 1", 41], ["TR 1-10", 40], ["TR 1-20", 3], ["TR 1-10-005", 40]] as const) {
      await c.query("insert into core.rule_activity (code, cite, filings, last_filed_on) values ($1, $2, $3, '2026-01-05')", [CODE, cite, n]);
    }
  });

  it("open the code as an outline that leads with each citation, its sections, and its filings", async () => {
    const page = await root();
    for (const view of ["treemap", "icicle", "web"]) expect(page).toContain(`href="/rules/${ABBR}?view=${view}"`);
    expect(page).toContain('<span class="bill-no">TR 1</span> Heading of TR 1</a>');
    expect(page).toContain(`href="${ruleViewHref(ABBR, "TR 1", "outline")}#rule-filings"`);
    expect(page).toContain("41 filings");
    expect(page).toContain("on file add, amend, or repeal the TR.");
    expect(page).not.toMatch(/\d bills?\b/);
  });

  it("shade the treemap by filings in their own steps, and link each block to the part in the same view", async () => {
    const page = await root({ view: "treemap" });
    expect(page).toContain("shaded by filings");
    expect(page).toContain("20 to 99 filings");
    expect(page).toContain(`${ruleViewHref(ABBR, "TR 1", "treemap")}"`);
    expect(page).toContain("List every part (2)");
    expect(page).not.toContain("this session");
    expect([0, 1, 4, 5, 20, 100].map((n) => shadeBin(n, "rules"))).toEqual([0, 1, 1, 2, 3, 4]);
  });

  it("draw a title's icicle two levels deep, and use one color under 20 filings", async () => {
    const page = await part("TR-1", { view: "icicle" });
    expect(page).toContain("shaded by filings");
    expect(page).toContain("TR 1-10-005");
    const few = await part("TR-2", { view: "treemap" });
    expect(few).toContain("Fewer than 20 filings on file change this part");
    expect(few).toContain("No filing on file adds, amends, or repeals TR 2.");
  });

  it("keep a repealed section's note in the outline, and give a section its text and no views", async () => {
    expect(await part("TR-1-10")).toContain("repealed: Repealed by order 7.");
    const section = await part("TR-1-10-005");
    expect(section).not.toContain("View of the code");
    expect(section).toContain('id="rule-text"');
  });

  it("give the web each filing with the parts it changes and those above them, and no mention", async () => {
    const { filings } = await loadRuleViews(c, CODE, null, "web");
    expect(filings.map((x) => ({ ...x, cites: [...x.cites].sort() }))).toEqual([
      { id: filingId, identifier: "26-01-001", title: "A test filing", path: `/rules/filings/${filingId}`, cites: ["TR 1", "TR 1-10", "TR 1-10-005"] },
    ]);
    expect((await loadRuleViews(c, CODE, "TR 1", "web")).filings).toHaveLength(1);
    expect((await loadRuleViews(c, CODE, "TR 2", "web")).filings).toHaveLength(0);
  });

  it("read at most the rows asked for below the page's part, in code order", async () => {
    expect((await ruleSubtree(c, CODE, null)).rows.map((r) => r.cite)).toEqual(["TR 1-10", "TR 1-20", "TR 2-10"]);
    const cut = await ruleSubtree(c, CODE, null, 2);
    expect([cut.capped, cut.rows.map((r) => r.cite)]).toEqual([true, ["TR 1-10", "TR 1-20"]]);
  });
});

describe("the web's children", () => {
  it("answers for one part and for many, publicly", async () => {
    expect(PUBLIC_ROUTES).toContain("/api/rules/[state]/children");
    expect(isPublic(GET)).toBe(true);
    const one = await kids("cite=TR+1");
    expect(one.body.nodes.map((n: { cite: string; word: string; bills: number }) => [n.cite, n.word, n.bills])).toEqual([["TR 1-10", "chapter", 40], ["TR 1-20", "chapter", 3]]);
    const many = await kids("cites=TR+1,TR+2");
    expect(Object.keys(many.body.byParent)).toEqual(["TR 1", "TR 2"]);
    expect((await kids("cite=")).status).toBe(404);
    expect((await kids("cite=TR+1", "zq")).status).toBe(404);
  });
});
