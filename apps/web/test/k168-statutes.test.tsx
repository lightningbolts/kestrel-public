// K-168: the law pages' reads and the bill text's links to the law (decision 0599). Core rows are
// written as the superuser, standing in for the normalizer; reads go through the kestrel_web role,
// so the grants are tested too. The code under test is the RCW's, pointed at a test jurisdiction.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { SectionLaw } from "@/components/BillText";
import { CODES, citeParam, codeFor, statuteBills, statuteChildren, statuteNode, statutePath, statuteText } from "@/lib/data/statutes";
import { versionText } from "@/lib/data/versions";
import { PUBLIC_ROUTES } from "@/lib/route";
import { SITEMAP_PATHS } from "@/lib/site";
import { sourcePhrase } from "@/lib/sources";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
let web: Client;
let code: (typeof CODES)[string];

describe("cites and addresses", () => {
  it("reads a cite from the address, in any case, and nothing else", () => {
    expect(citeParam("RCW-49.46.020")).toBe("RCW 49.46.020");
    expect(citeParam("rcw-9a.36.011")).toBe("RCW 9A.36.011");
    expect(citeParam("RCW-49.46")).toBe("RCW 49.46");
    expect(citeParam("RCW-49")).toBe("RCW 49");
    expect(citeParam("RCW-82.04.2602")).toBe("RCW 82.04.2602");
    for (const bad of ["49.46.020", "RCW 49.46.020", "RCW-49.46.020.1", "RCW-abc", "RCW-49;drop", "WAC-1.2.3"]) {
      expect(citeParam(bad)).toBeNull();
    }
    expect(statutePath("wa", "RCW 49.46.020")).toBe("/law/wa/RCW-49.46.020");
  });

  it("knows Washington's code and no other yet", () => {
    expect(codeFor("wa")?.short).toBe("RCW");
    expect(codeFor("or")).toBeNull();
    expect(codeFor("constructor")).toBeNull();
  });

  it("lists the law pages as public, in the sitemap, with a named source", () => {
    expect(PUBLIC_ROUTES).toContain("/law/[state]");
    expect(PUBLIC_ROUTES).toContain("/law/[state]/[cite]");
    expect(SITEMAP_PATHS).toContain("/law/wa");
    expect(sourcePhrase("wa-rcw", null)).toContain("Code Reviser");
  });

  it("links each statute a bill section changes", () => {
    const html = renderToStaticMarkup(
      <SectionLaw
        statutes={[
          { cite: "RCW 49.46", kind: "adds", path: "/law/wa/RCW-49.46" },
          { cite: "RCW 49.46.020", kind: "amends", path: "/law/wa/RCW-49.46.020" },
        ]}
      />,
    );
    expect(html).toContain('href="/law/wa/RCW-49.46.020"');
    expect(html).toContain("Amends");
    expect(html).toContain("Adds a section to");
    expect(html).toContain("chapter 49.46 RCW");
  });
});

describe("reads", () => {
  beforeAll(async () => {
    core = await makeCore(t);
    code = { ...CODES.wa!, jurisdictionId: core.jurisdictionId };
    c = await admin();
    web = await webClient();
    const j = core.jurisdictionId;
    await c.query(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url) values
       ($1, 'RCW 49', 'title', null, '0049', 'LABOR REGULATIONS', 'https://x.test/49', 'https://app.leg.wa.gov/RCW/default.aspx?cite=49'),
       ($1, 'RCW 49.46', 'chapter', 'RCW 49', '0049.46', 'MINIMUM WAGE', 'https://x.test/49.46', 'https://app.leg.wa.gov/RCW/default.aspx?cite=49.46'),
       ($1, 'RCW 49.46.010', 'section', 'RCW 49.46', '0049.46.010', 'Definitions.', 'https://x.test/010', 'https://app.leg.wa.gov/RCW/default.aspx?cite=49.46.010'),
       ($1, 'RCW 49.46.020', 'section', 'RCW 49.46', '0049.46.020', 'Minimum hourly wage.', 'https://x.test/020', 'https://app.leg.wa.gov/RCW/default.aspx?cite=49.46.020')`,
      [j],
    );
    await c.query(
      `insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256, history) values
       ($1, 'RCW 49.46.020', 'Minimum hourly wage.', 'Old text.', '2026-11-01', 'https://x.test/020', '\\x01', '2019 c 236 s 2'),
       ($1, 'RCW 49.46.020', 'Minimum hourly wage.', '(1) Every employer shall pay.\n(2) The rate rises.', '2026-12-01', 'https://x.test/020', '\\x02', '2025 c 1 s 1; 2019 c 236 s 2')`,
      [j],
    );
    const sec = await c.query<{ id: string }>(
      `insert into core.bill_version_sections (version_id, ordinal, heading, amends_cite, change_kind, body, char_start, char_end) values
       ($1, 1, 'Sec. 1.', 'RCW 49.46.020', 'amend', 'Sec. 1. RCW 49.46.020 and 2019 c 236 s 2 are each amended to read as follows:', 0, 80),
       ($1, 2, 'NEW SECTION. Sec. 2.', null, 'new', 'NEW SECTION. Sec. 2. A new section is added to chapter 49.46 RCW to read as follows:', 80, 170)
       returning id`,
      [core.versionId],
    );
    const [s1, s2] = sec.rows.map((r) => r.id);
    await c.query(
      `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id) values
       ($1, 'RCW 49.46.020', 'amends', $2, $3, $4),
       ($1, 'RCW 49.46', 'adds', $2, $3, $5),
       ($1, 'RCW 49.99.999', 'amends', $2, $3, $4)`,
      [j, core.bills[0]!.id, core.versionId, s1, s2],
    );
    await c.query(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
       values ('wa-rcw', $1, 'live', 'succeeded', '2026-12-01T10:00:00Z', 'test')`,
      [j],
    );
  });

  afterAll(async () => {
    const j = core.jurisdictionId;
    await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [j]);
    await c.query("delete from core.statutes where jurisdiction_id = $1", [j]);
    await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [j]);
    await c.query("delete from ingest.runs where jurisdiction_id = $1", [j]);
    await c.end();
    await web.end();
    await cleanup(t);
  });

  it("walks the tree with its parents", async () => {
    const path = await statuteNode(web, code, "RCW 49.46.020");
    expect(path?.map((n) => n.cite)).toEqual(["RCW 49", "RCW 49.46", "RCW 49.46.020"]);
    expect(path?.at(-1)?.officialUrl).toBe("https://app.leg.wa.gov/RCW/default.aspx?cite=49.46.020");
    expect(await statuteNode(web, code, "RCW 1.01.010")).toBeNull();
  });

  it("lists children in code order with the bills under each", async () => {
    const titles = await statuteChildren(web, code, null);
    expect(titles.map((n) => [n.cite, n.children, n.bills])).toEqual([["RCW 49", 1, 1]]);
    const path = (await statuteNode(web, code, "RCW 49.46"))!;
    const sections = await statuteChildren(web, code, path.at(-1)!);
    expect(sections.map((n) => [n.cite, n.level, n.bills])).toEqual([
      ["RCW 49.46.010", "section", 0],
      ["RCW 49.46.020", "section", 1],
    ]);
  });

  it("prints the newest text and names the earlier ones", async () => {
    const { current, earlier } = await statuteText(web, code, "RCW 49.46.020");
    expect(current?.body).toBe("(1) Every employer shall pay.\n(2) The rate rises.");
    expect(current?.asOf).toBe("2026-12-01");
    expect(current?.history).toBe("2025 c 1 s 1; 2019 c 236 s 2");
    expect(earlier).toEqual(["2026-11-01"]);
  });

  it("lists the bills that change a section, a chapter, and a title", async () => {
    const node = async (cite: string) => (await statuteNode(web, code, cite))!.at(-1)!;
    const section = await statuteBills(web, code, await node("RCW 49.46.020"));
    expect(section.total).toBe(1);
    expect(section.rows[0]).toMatchObject({ identifier: "HB 1", kinds: ["amends"], versionLabel: "Original", heading: "Sec. 1.", sectionOrdinal: 1 });
    expect(section.rows[0]!.path).toBe(`/bills/${core.abbr}/2027-2028/hb-1`);
    const chapter = await statuteBills(web, code, await node("RCW 49.46"));
    expect(chapter.rows[0]!.kinds).toEqual(["amends", "adds"]);
    expect((await statuteBills(web, code, await node("RCW 49"))).total).toBe(1);
    expect((await statuteBills(web, code, await node("RCW 49.46.010"))).total).toBe(0);
  });

  it("gives each bill section its stored statutes, and only stored ones", async () => {
    const text = (await versionText({ client: web }, core.bills[0]!.id, core.versionId))!;
    const bySection = Object.fromEntries(text.sections.map((s) => [s.ordinal, s.statutes ?? []]));
    // RCW 49.99.999 has no stored node, so it gets no link.
    expect(bySection[1]).toEqual([{ cite: "RCW 49.46.020", kind: "amends", path: `/law/${core.abbr}/${core.abbr.toUpperCase()}-+RCW_49.46.020` }]);
    expect(bySection[2]).toEqual([{ cite: "RCW 49.46", kind: "adds", path: `/law/${core.abbr}/${core.abbr.toUpperCase()}-+RCW_49.46` }]);
  });
});
