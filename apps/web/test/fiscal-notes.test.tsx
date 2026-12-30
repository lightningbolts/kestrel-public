// Fiscal notes on the bill and text pages (spec section 18, design spec section 11, decision 0112):
// the newest OFM package of each thing costed, its agency notes as a table of cost by biennium and
// account with FTEs and local impact, and "Not parsed" with the link when a note did not parse.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { FiscalNotes, NOTE_UNREADABLE, packageHeading, showsFiscal } from "@/components/FiscalNotes";
import {
  FISCAL_ADAPTER,
  fiscalEmpty,
  fiscalNotesForBill,
  fiscalRead,
  fiscalTable,
  formatDollars,
  type FiscalPackage,
} from "@/lib/data/fiscalNotes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let web: Client;
let runId = 0;
let versionId = "";
// Package ids are OFM's own integers and unique across the table; parallel test files pick apart.
const base = 900_000_000 + Math.floor(Math.random() * 90_000_000);
const ids = { partial: base, final: base + 1, amendment: base + 2, removed: base + 3, pending: base + 4, failed: base + 5, state: base + 6 };
const pdf = (id: number) => `https://fnspublic.ofm.wa.gov/FNSPublicSearch/GetPDF?packageID=${id}`;

beforeAll(async () => {
  core = await makeCore(t);
  web = await webClient();
  const c = await admin();
  try {
    const bill = core.bills[0]!.id;
    versionId = (await c.query<{ id: string }>("select id from core.bill_versions where bill_id = $1", [bill])).rows[0]!.id;
    runId = (
      await c.query<{ id: number }>(
        `insert into ingest.runs (adapter, kind, status, finished_at, code_version)
         values ($1, 'live', 'succeeded', '2027-02-10 20:00+00', 'test') returning id`,
        [FISCAL_ADAPTER],
      )
    ).rows[0]!.id;
    const pkg = (id: number, status: string, on: string, opts: { amendment?: string; removed?: boolean; parse?: string; key?: string } = {}) =>
      c.query(
        `insert into core.fiscal_note_packages (package_id, bill_id, version_id, version_key, proposed, amendment, status,
                                                title, published_on, source_url, content_hash, changed_at, removed_at,
                                                parse_status, last_run_id)
         values ($1, $2, $3, $4, false, $5, $6, 'Tenant protections', $7, $8, '\\x00', now(), $9, $10, $11)`,
        [id, bill, opts.key ? null : versionId, opts.key ?? "1-v1", opts.amendment ?? null, status, on, pdf(id), opts.removed ? new Date() : null, opts.parse ?? "parsed", runId],
      );
    // A key with no stored version (opts.key) is named by OFM's key.
    // The Final package replaces the Partial one for the same version; a later removed one is not shown.
    await pkg(ids.partial, "partial", "2027-01-20");
    await pkg(ids.final, "final", "2027-01-25");
    await pkg(ids.removed, "revised", "2027-02-01", { removed: true });
    await pkg(ids.amendment, "final", "2027-02-05", { amendment: "AMH CS H2077.1" });
    await pkg(ids.pending, "partial", "2027-02-06", { key: "1-S", parse: "pending" });
    await pkg(ids.failed, "final", "2027-01-15", { key: "1-S2", parse: "failed" });
    const note = (pkgId: number, page: number, agency: string, fields: Record<string, unknown>) =>
      c.query(
        `insert into core.fiscal_notes (bill_id, version_id, agency, published_on, amounts, fte, local_impact, source_url,
                                        parse_status, package_id, page, form, impact)
         values ($1, $2, $3, '2027-01-25', $4, $5, $6, $7, $8, $9, $10, 'state', $11)`,
        [bill, versionId, agency, JSON.stringify(fields.amounts ?? {}), fields.fte ?? null, fields.local ?? null,
         `${pdf(pkgId)}#page=${page}`, fields.parse ?? "parsed", pkgId, page, fields.impact ?? "estimated"],
      );
    await note(ids.final, 9, "Office of Financial Management", { impact: "none" });
    await note(ids.final, 3, "Department of Commerce", {
      amounts: {
        "2027-29": { "General Fund-State 001-1": -93741000, "General Fund-Federal 001-2": 86000 },
        "2029-31": { "General Fund-State 001-1": 131836 },
      },
      fte: "9.70",
      local: false,
    });
    await note(ids.final, 12, "Local Government", { parse: "needs_review", impact: null, local: true });
    await note(ids.partial, 3, "Department of Commerce", { amounts: { "2027-29": { "General Fund-State 001-1": 1 } } });
    // Another legislature's note (decision 0301): one note, no printed date, linked to its HTML page.
    const wy = "https://wyoleg.gov/2025/Fiscal/HB0003.pdf";
    await c.query(
      `insert into core.fiscal_note_packages (package_id, bill_id, version_key, proposed, status, title, published_on,
                                              source_url, content_hash, changed_at, first_seen_at, parse_status, source, source_key)
       values ($1, $2, '25LSO-0057, 1.0', false, 'published', 'Legislative Service Office', null, $3, '\\x00', now(),
               '2027-02-03 18:00+00', 'parsed', 'wy-lso', $4)`,
      [ids.state, core.bills[2]!.id, wy, `t/${base}`],
    );
    await c.query(
      `insert into core.fiscal_notes (bill_id, agency, published_on, amounts, source_url, parse_status, package_id, page, form, impact)
       values ($1, 'Legislative Service Office', '2027-02-03', $2, $3, 'parsed', $4, 1, 'state', 'estimated')`,
      [core.bills[2]!.id, JSON.stringify({ "FY 2026": { "GAME & FISH FUND": 4876 } }), wy, ids.state],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.fiscal_note_packages where package_id = any($1::int[])", [Object.values(ids)]);
    await c.query("delete from ingest.runs where id = $1", [runId]);
  } finally {
    await c.end();
  }
  await web?.end();
  await cleanup(t);
});

describe("fiscal notes on a bill (spec section 18)", () => {
  let packages: FiscalPackage[] = [];
  beforeAll(async () => {
    packages = await fiscalNotesForBill({ client: web }, core.bills[0]!.id);
  });

  it("shows the newest package of each thing costed, newest first, never a removed one", () => {
    expect(packages.map((p) => p.packageId)).toEqual([ids.pending, ids.amendment, ids.final, ids.failed]);
    expect(packages.map(packageHeading)).toEqual([
      "Partial fiscal note on 1-S",
      "Final fiscal note on amendment AMH CS H2077.1",
      "Final fiscal note on Original",
      "Final fiscal note on 1-S2",
    ]);
    // OFM gives a proposed substitute's draft name as its amendment; it is still a proposed substitute.
    expect(packageHeading({ status: "final", proposed: true, amendment: "H-1234.1", versionLabel: "1-S" })).toBe(
      "Final fiscal note on proposed substitute",
    );
    const final = packages[2]!;
    expect([final.publishedOn, final.adapter, new Date(final.asOf!).toISOString()]).toEqual([
      "2027-01-25",
      FISCAL_ADAPTER,
      "2027-02-10T20:00:00.000Z",
    ]);
  });

  it("reads each package's notes in page order, with FTEs as a number", () => {
    const notes = packages[2]!.notes;
    expect(notes.map((n) => [n.agency, n.parsed])).toEqual([
      ["Department of Commerce", true],
      ["Office of Financial Management", true],
      ["Local Government", false],
    ]);
    expect(notes[0]!.fte).toBe(9.7);
    expect(notes[2]!.sourceUrl).toBe(`${pdf(ids.final)}#page=12`);
  });

  it("lays out a table by biennium and account, with totals", () => {
    const table = fiscalTable(packages[2]!.notes[0]!.amounts);
    expect(table.bienniums).toEqual(["2027-29", "2029-31"]);
    expect(table.accounts).toEqual(["General Fund-State 001-1", "General Fund-Federal 001-2"]);
    expect([table.total("2027-29"), table.cell("General Fund-Federal 001-2", "2029-31")]).toEqual([-93655000, 0]);
    expect([formatDollars(251141), formatDollars(-93741000)]).toEqual(["$251,141", "−$93,741,000"]);
  });

  it("renders the notes, Not parsed with its link, and the source", () => {
    const html = renderToStaticMarkup(
      <FiscalNotes packages={packages} timeZone="America/Los_Angeles" empty="none" fallback={null} />,
    );
    expect(html).toContain("Final fiscal note on Original");
    expect(html).toContain("FTE staff years (2027-29): 9.7");
    expect(html).toContain("No local government impact");
    expect(html).toContain("No fiscal impact");
    expect(html).toContain("A minus sign indicates savings.");
    expect(html).toContain("Total");
    expect(html).toContain(`${NOTE_UNREADABLE.replaceAll("'", "&#x27;")} <a href="${pdf(ids.final)}#page=12"`);
    expect(html).toContain("Queued: figures not extracted yet.");
    expect(html).toContain("Not parsed: this package could not be read reliably.");
    expect(html).toContain("from the Office of Financial Management fiscal note system");
    // Four packages: the newest open, the other three folded under their own lines.
    expect(html.match(/<details class="fn-pkg"/g)).toHaveLength(3);
    expect(html).not.toContain("Show all 4 fiscal notes");
  });

  it("says so when there is none, citing OFM's newest read", async () => {
    expect(await fiscalNotesForBill({ client: web }, core.bills[1]!.id)).toEqual([]);
    const read = await fiscalRead({ client: web });
    expect(read?.adapter).toBe(FISCAL_ADAPTER);
    const html = renderToStaticMarkup(
      <FiscalNotes packages={[]} timeZone="America/Los_Angeles" empty="OFM has not published a fiscal note for this bill." fallback={read} />,
    );
    expect(html).toContain("OFM has not published a fiscal note for this bill.");
    expect(html).toContain("Office of Financial Management");
    expect(showsFiscal("wa", [])).toBe(true);
    expect(showsFiscal("or", [])).toBe(false);
    expect(showsFiscal("or", packages)).toBe(true);
  });

  it("is on the bill page and, for the version read, the text page", () => {
    const dir = join(__dirname, "..", "app/(public)/bills/[state]/[session]/[id]");
    const bill = readFileSync(join(dir, "page.tsx"), "utf8");
    // The page's five trailing reads share one connection (K-930), so the call also names it.
    expect(bill).toContain("loadBillFiscal(shared.bill.id, trailing)");
    expect(bill).toContain("<h2>Fiscal note</h2>");
    const text = readFileSync(join(dir, "text/page.tsx"), "utf8");
    expect(text).toContain("fiscal.packages.filter((p) => p.versionId === textData.shown?.id)");
    expect(text).toContain("No fiscal note on this version. Other versions of this bill have fiscal notes.");
    expect(text).toContain("p.versionId !== null && p.versionId !== textData.shown?.id");
  });
});

describe("another legislature's fiscal notes (decision 0301)", () => {
  it("shows the note with its version, first-seen day, and official link", async () => {
    const packages = await fiscalNotesForBill({ client: web }, core.bills[2]!.id);
    expect(packages.map((p) => [p.packageId, p.source, p.publishedOn, p.firstSeen])).toEqual([
      [ids.state, "wy-lso", null, "2027-02-03"],
    ]);
    expect(packageHeading(packages[0]!)).toBe("Fiscal note: 25LSO-0057, 1.0");
    const html = renderToStaticMarkup(<FiscalNotes packages={packages} timeZone="America/Denver" empty="none" fallback={null} />);
    expect(html).toContain("First seen");
    expect(html).toContain("GAME &amp; FISH FUND");
    expect(html).toContain("$4,876");
    expect(html).toContain("View official note");
    expect(html).toContain("Table shows cost only; see the official note for revenue.");
    expect(html).not.toContain("OFM");
  });

  it("shows a CBO estimate as a link, never as a failed parse", async () => {
    const [base] = await fiscalNotesForBill({ client: web }, core.bills[2]!.id);
    const cbo = {
      ...base!,
      source: "us-cbo",
      parseStatus: "link_only" as const,
      versionLabel: "As ordered reported by the House Committee on the Budget on September 16, 2026",
      sourceUrl: "https://www.cbo.gov/publication/62871",
      notes: [],
    };
    expect(packageHeading(cbo)).toBe(
      "CBO cost estimate: As ordered reported by the House Committee on the Budget on September 16, 2026",
    );
    const html = renderToStaticMarkup(<FiscalNotes packages={[cbo]} timeZone="America/New_York" empty="none" fallback={null} />);
    expect(html).toContain('href="https://www.cbo.gov/publication/62871"');
    expect(html).toContain("View official note");
    expect(html).not.toContain("Not parsed");
    // K-319: "has not published" only once Kestrel has read the CBO links (decision 0392).
    expect(fiscalEmpty("us", "United States", { asOf: "2026-11-30T12:00:00Z" })).toBe(
      "The Congressional Budget Office has not published a cost estimate for this bill.",
    );
  });

  it("says plainly what each legislature publishes when a bill has no note", () => {
    expect(fiscalEmpty("tx", "Texas", { asOf: "2026-11-30T12:00:00Z" })).toBe("Texas's Legislative Budget Board (LBB) has not published a fiscal note for this bill.");
    expect(fiscalEmpty("NY", "New York")).toBe("New York does not publish fiscal notes.");
    expect(fiscalEmpty("ok", "Oklahoma")).toBe(
      "Oklahoma's legislative website restricts automated access, so Kestrel cannot show its fiscal notes.",
    );
    expect(fiscalEmpty("or", "Oregon")).toBe("Kestrel does not track Oregon fiscal notes yet.");
  });

  it("is on every bill page, with the legislature's own empty line", () => {
    const bill = readFileSync(join(__dirname, "..", "app/(public)/bills/[state]/[session]/[id]/page.tsx"), "utf8");
    expect(bill).toContain("fiscalEmpty(bill.abbr, bill.jurisdictionName, fiscal.read)");
    expect(bill).not.toContain("showsFiscal(");
  });
});
