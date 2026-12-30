// K-574: a Congress bill links to the U.S. Code sections it changes, and a U.S. Code page links
// back to the bill. The SQL returns the cite and code abbreviation; one helper builds the address
// for both codes, so a U.S. Code cite is encoded exactly as statutePath writes it, and the RCW's
// dotted address stays the same.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { SectionLaw } from "@/components/BillText";
import { CODES, statuteBills, statuteNode, statutePath, statutePaths } from "@/lib/data/statutes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

describe("U.S. Code bill links", () => {
  it("builds a U.S. Code section's page address as statutePath does", () => {
    const link = statutePaths([{ cite: "42 U.S.C. 1983", kind: "amends", abbr: "us" }])[0]!;
    expect(link.path).toBe(statutePath("us", "42 U.S.C. 1983"));
    expect(link.path).toBe("/law/us/42%20U.S.C.%201983");
  });

  it("keeps the RCW's dotted address", () => {
    const link = statutePaths([{ cite: "RCW 49.46.020", kind: "amends", abbr: "wa" }])[0]!;
    expect(link.path).toBe(statutePath("wa", "RCW 49.46.020"));
    expect(link.path).toBe("/law/wa/RCW-49.46.020");
  });

  it("names a U.S. Code section, not RCW, above a Congress bill section", () => {
    const amends = statutePaths([{ cite: "42 U.S.C. 1983", kind: "amends", abbr: "us" }]);
    const html = renderToStaticMarkup(<SectionLaw statutes={amends} />);
    expect(html).toContain('href="/law/us/42%20U.S.C.%201983"');
    expect(html).toContain("42 U.S.C. 1983");
    expect(html).toContain("Amends");
    expect(html).not.toContain("RCW");
  });

  it("labels a new U.S. Code section without the RCW chapter wording", () => {
    const adds = statutePaths([{ cite: "5 U.S.C. 613", kind: "adds", abbr: "us" }]);
    const html = renderToStaticMarkup(<SectionLaw statutes={adds} />);
    expect(html).toContain('href="/law/us/5%20U.S.C.%20613"');
    expect(html).toContain("Adds a section");
    expect(html).not.toContain("RCW");
  });
});

describe("U.S. Code tree reads", () => {
  const t = tag();
  let core: Core;
  let c: Client;
  let web: Client;
  let code: (typeof CODES)[string];

  beforeAll(async () => {
    core = await makeCore(t);
    code = { ...CODES.us!, jurisdictionId: core.jurisdictionId };
    c = await admin();
    web = await webClient();
    const j = core.jurisdictionId;
    // The U.S. Code's cites do not nest by text ("5 U.S.C. ch. 6" is no prefix of "5 U.S.C.
    // 603"), so the chapter's bills come from the stored tree.
    await c.query(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url) values
       ($1, '5 U.S.C.', 'title', null, '0000000005', 'GOVERNMENT', 'https://x.test/5', 'https://uscode.house.gov/'),
       ($1, '5 U.S.C. ch. 6', 'chapter', '5 U.S.C.', '0000000005.6', 'THE CONGRESS', 'https://x.test/5/6', 'https://uscode.house.gov/'),
       ($1, '5 U.S.C. 603', 'section', '5 U.S.C. ch. 6', '0000000005.6.603', 'Powers', 'https://x.test/5/6/603', 'https://uscode.house.gov/'),
       ($1, '5 U.S.C. 3999', 'section', '5 U.S.C. ch. 6', '0000000005.6.3999', 'Other', 'https://x.test/5/6/3999', 'https://uscode.house.gov/')`,
      [j],
    );
    const section = await c.query<{ id: string }>(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', 'none', 'Section 603 of title 5, United States Code, is amended.', 0, 60)
       returning id`,
      [core.versionId],
    );
    await c.query(
      `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
       values ($1, '5 U.S.C. 603', 'amends', $2, $3, $4)`,
      [j, core.bills[0]!.id, core.versionId, section.rows[0]!.id],
    );
  });

  afterAll(async () => {
    const j = core.jurisdictionId;
    await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [j]);
    await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [j]);
    await c.end();
    await web.end();
    await cleanup(t);
  });

  it("lists a chapter's bills from a section under it and links the bill's own page", async () => {
    const chapter = (await statuteNode(web, code, "5 U.S.C. ch. 6"))!.at(-1)!;
    const bills = await statuteBills(web, code, chapter);
    expect(bills.total).toBe(1);
    expect(bills.rows[0]!.identifier).toBe("HB 1");
    expect(bills.rows[0]!.path).toBe(`/bills/${core.abbr}/2027-2028/hb-1`);
    // A section with no link of its own stays empty.
    const other = (await statuteNode(web, code, "5 U.S.C. 3999"))!.at(-1)!;
    expect((await statuteBills(web, code, other)).total).toBe(0);
  });
});
