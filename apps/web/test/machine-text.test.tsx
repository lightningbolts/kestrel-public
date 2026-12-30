// K-54: the detailed summary and related bills boxes on the public bill page (decision 0065).
// Core rows are written as the superuser, standing in for the text worker; the reads go through
// the web role (withPublic), which may only select them.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DetailedSummaryBox, RELATED_SHOWN, RelatedBillsBox } from "@/components/MachineText";
import { detailBody, detailedSummary, relatedBills } from "@/lib/data/machineText";
import { withPublic } from "@/lib/data/public";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
const versions: string[] = [];

const BODY = {
  overview: "Requires landlords to serve notice by certified mail.",
  changes: ["Notice must go by certified mail."],
  affected: ["Landlords", "Tenants"],
  money: [],
  dates: ["Takes effect July 1."],
  sections: [{ section: "Sec. 1", cite: "RCW 59.12.040", change: "Adds the mail rule." }],
};

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  const [b1, b2, b3] = core.bills.map((b) => b.id);
  for (const [i, bill] of [b1, b1, b2, b3].entries()) {
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date,
                                       text_sha256, text_object_key)
       values ($1, $2, $3, $4, $5, '2027-01-15', '\\x00', $6) returning id`,
      [bill, `k54-${t}-${i}`, i === 1 ? "Substitute" : "Original", 20 + i, `https://example.test/${t}/${i}.pdf`, `text/${t}-${i}.txt`],
    );
    versions.push(r.rows[0]!.id);
  }
  // The older version has an older summary; the page shows the newest version's.
  await c.query(
    `insert into core.detailed_summaries (version_id, prompt_version, model, body, input_chars, text_chars) values
       ($1, 'k54-v1', 'fake-model', $3, 100, 100),
       ($2, 'k54-v1', 'fake-model', $4, 100, 250)`,
    [versions[0], versions[1], JSON.stringify({ ...BODY, overview: "The original." }), JSON.stringify(BODY)],
  );
  await c.query(
    `insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank, similarity, version_id,
                                     related_version_id, method)
     values ($1, $2, true, 1, 0.82, $4, $5, 'k54-minhash-v1'), ($1, $3, true, 2, 0.31, $4, $6, 'k54-minhash-v1')`,
    [b1, b2, b3, versions[1], versions[2], versions[3]],
  );
});

afterAll(async () => {
  await c.end();
  await cleanup(t);
});

describe("detailed summary", () => {
  it("reads the newest version's summary through the web role", async () => {
    const s = await withPublic((client) => detailedSummary({ client }, core.bills[0]!.id));
    expect(s!.versionId).toBe(versions[1]);
    expect(s!.versionLabel).toBe("Substitute");
    expect(s!.body.overview).toBe(BODY.overview);
    expect(await withPublic((client) => detailedSummary({ client }, core.bills[1]!.id))).toBeNull();
  });

  it("renders the overview, the folded parts, the machine-written label, and the source", async () => {
    const s = await withPublic((client) => detailedSummary({ client }, core.bills[0]!.id));
    const html = renderToStaticMarkup(<DetailedSummaryBox summary={s!} />);
    expect(html).toContain("<strong>Machine-written.</strong> Describes Substitute, Jan 15, 2027.");
    expect(html).toMatch(/Covers the first \d+% of this version/);
    expect(html).toContain(BODY.overview);
    expect(html).toMatch(/<details class="more"><summary>Show details \(what it changes, who it affects/);
    expect(html).toContain("<h3>Who it affects</h3>");
    expect(html).not.toContain("<h3>Fiscal impact</h3>"); // an empty part is left out
    expect(html).toContain("<strong>Sec. 1</strong> (RCW 59.12.040): Adds the mail rule.");
    expect(html).toContain("Machine-written summaries can miss or misstate details.");
    expect(html).toMatch(/As of .*, from Kestrel&#x27;s detailed summary job, from the bill text\./);
  });

  it("drops a stored body with no overview and fills missing lists", () => {
    expect(detailBody({ changes: ["x"] })).toBeNull();
    expect(detailBody(JSON.stringify({ overview: "Does a thing.", sections: [{ section: "Sec. 2" }] }))).toEqual({
      overview: "Does a thing.",
      changes: [],
      affected: [],
      money: [],
      dates: [],
      sections: [],
    });
  });
});

describe("related bills", () => {
  it("lists them in rank order with their links, and nothing for a bill without a list", async () => {
    const related = await withPublic((client) => relatedBills({ client }, core.bills[0]!.id));
    expect(related.map((r) => [r.identifier, r.rank, r.similarity])).toEqual([
      ["HB 2", 1, 0.82],
      ["HB 3", 2, 0.31],
    ]);
    expect(related[0]!.href).toBe(`/bills/${core.abbr}/2027-2028/hb-2`);
    const html = renderToStaticMarkup(<RelatedBillsBox related={related} jurisdictionName="Test" />);
    expect(html).toContain("<h3>Related bills</h3>");
    expect(html).toContain("<strong>Machine-matched.</strong>");
    expect(html).toContain("<h4>In Test</h4>");
    expect(html).not.toContain("Other legislatures");
    expect(html).toContain(`<a class="bill-no" href="/bills/${core.abbr}/2027-2028/hb-2">HB 2</a>`);
    expect(html).toContain("82% shared text");
    expect(html).toMatch(/As of .*, from Kestrel&#x27;s comparison of stored bill text\./);

    const none = await withPublic((client) => relatedBills({ client }, core.bills[2]!.id));
    expect(none).toEqual([]);
    expect(renderToStaticMarkup(<RelatedBillsBox related={none} jurisdictionName="Test" />)).toBe("");
  });

  it("folds a long group and names the state of a bill elsewhere", () => {
    const base = {
      title: "A bill",
      jurisdictionName: "Oregon",
      abbr: "or",
      sessionName: "2027 Regular",
      similarity: 0.5,
      computedAt: new Date("2027-02-01T12:00:00Z"),
      sameJurisdiction: false,
    };
    const many = Array.from({ length: RELATED_SHOWN + 2 }, (_, i) => ({
      ...base,
      billId: `b${i}`,
      identifier: `SB ${i}`,
      rank: i + 1,
      href: `/bills/or/2027R1/sb-${i}`,
    }));
    const html = renderToStaticMarkup(<RelatedBillsBox related={many} jurisdictionName="Test" />);
    expect(html).toContain("<h4>Other legislatures</h4>");
    expect(html).toContain(">OR SB 0</a>");
    expect(html).toContain(`<summary>Show all ${RELATED_SHOWN + 2} bills</summary>`);
  });
});
