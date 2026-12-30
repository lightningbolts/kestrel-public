// K-940 item 3 (decision 0841): Copy briefing in the bulk bar, and Copy citation on statute pages.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { briefingHeading, formatBriefing, type BriefingRow } from "@/lib/briefing";
import { copyBriefing, type BriefingAnswer } from "@/lib/briefingCopy";
import { CopyCitationButton, formatCitation } from "@/components/CopyCitationButton";
import { hearingWords, briefingRows } from "@/lib/data/briefing";
import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { setPosition } from "@/lib/data/positions";
import { addClient } from "@/lib/data/members";
import { listItemsFor } from "@/lib/data/bills";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const ROWS: BriefingRow[] = [
  { identifier: "HB 1", title: "Concerning <tenants> & rent", status: "Passed the House", nextHearing: "Tue, Jan 12, 2027, 10:00 AM PST", position: "Support", url: "https://kestrel.example/bills/wa/2027-2028/hb-1" },
  { identifier: "HB 2", title: "Water rights", status: "Introduced", nextHearing: null, position: null, url: "https://kestrel.example/bills/wa/2027-2028/hb-2" },
];

describe("Copy briefing text", () => {
  const heading = briefingHeading(2, "Housing", "Dec 22, 2026, 9:00 AM");
  const { text, html } = formatBriefing(ROWS, heading);
  it("gives number, title, status, next hearing, position, and link on one line each", () => {
    const lines = text.split("\n");
    expect(lines[0]).toBe("2 bills from Housing, as of Dec 22, 2026, 9:00 AM. Source: Kestrel.");
    expect(lines[1]).toBe("HB 1, Concerning <tenants> & rent. Status: Passed the House. Next hearing: Tue, Jan 12, 2027, 10:00 AM PST. Position: Support. https://kestrel.example/bills/wa/2027-2028/hb-1");
    expect(lines[2]).toContain("Next hearing: none scheduled. Position: none set.");
  });
  it("writes the same facts as rich text, escaped, with the number as the link", () => {
    expect(html).toContain('<a href="https://kestrel.example/bills/wa/2027-2028/hb-1"><strong>HB 1</strong></a>');
    expect(html).toContain("Concerning &lt;tenants&gt; &amp; rent");
    expect(html).not.toContain("<tenants>");
    expect(html).toContain("Next hearing: none scheduled");
  });
  it("prints a hearing with no posted time as a date", () => {
    expect(hearingWords("2027-01-12T08:00:00Z", "America/Los_Angeles")).toBe("Tue, Jan 12, 2027");
    expect(hearingWords("2027-01-12T18:00:00Z", "America/Los_Angeles")).toMatch(/^Tue, Jan 12, 2027, 10:00 AM P[SD]T$/);
  });
});

describe("the clipboard write", () => {
  const ok: Promise<BriefingAnswer> = Promise.resolve({ rows: ROWS, list: "Housing", asOf: "2026-12-22T17:00:00Z" });
  class Item {
    constructor(public parts: Record<string, Promise<Blob> | Blob>) {}
  }
  it("writes text and html together", async () => {
    const written: Item[][] = [];
    const r = await copyBriefing(ok, { write: async (items) => void written.push(items as Item[]) }, Item);
    expect(r).toEqual({ ok: true, count: 2 });
    expect(Object.keys(written[0]![0]!.parts).sort()).toEqual(["text/html", "text/plain"]);
    expect(await (await written[0]![0]!.parts["text/plain"]!).text()).toContain("HB 1, Concerning");
  });
  it("falls back to plain text when a rich write is refused", async () => {
    let text = "";
    const r = await copyBriefing(ok, { write: async () => { throw new Error("no"); }, writeText: async (t) => void (text = t) }, Item);
    expect(r).toEqual({ ok: true, count: 2 });
    expect(text).toContain("2 bills from Housing");
  });
  it("says what went wrong and copies nothing when the rows cannot be read", async () => {
    const writeText = vi.fn();
    const r = await copyBriefing(Promise.resolve({ error: "Those bills are no longer on this list." }), { writeText }, undefined);
    expect(r).toEqual({ ok: false, message: "Those bills are no longer on this list." });
    expect(writeText).not.toHaveBeenCalled();
    expect(await copyBriefing(ok, null, undefined)).toMatchObject({ ok: false });
  });
});

describe("the bulk bar and the statute page", () => {
  it("draws Copy briefing in the bar only with scripts and a reader", () => {
    const bar = readFileSync(join(__dirname, "..", "components", "BulkBar.tsx"), "utf8");
    expect(bar).toContain("Copy briefing");
    expect(bar).toMatch(/scripted && briefing/);
    const page = readFileSync(join(__dirname, "..", "app", "w", "[ws]", "lists", "[id]", "page.tsx"), "utf8");
    expect(page).toContain("briefing={briefingAction.bind(null, ws.slug, list.id)}");
  });
  it("puts Copy citation on the statute page, naming the section, its date, its source, and the page", () => {
    const page = readFileSync(join(__dirname, "..", "app", "(public)", "law", "[state]", "[cite]", "page.tsx"), "utf8");
    expect(page).toContain("<CopyCitationButton citation={citation} />");
    const { text, html } = formatCitation({
      jurisdiction: "Washington", label: "RCW 49.60.030", title: "Freedom from discrimination", status: "Text as of Dec 1, 2026",
      source: "https://app.leg.wa.gov/RCW/default.aspx?cite=49.60.030", url: "https://kestrel.example/law/wa/RCW-49.60.030",
    });
    expect(text).toBe("Washington: RCW 49.60.030, Freedom from discrimination. Text as of Dec 1, 2026. Official source: https://app.leg.wa.gov/RCW/default.aspx?cite=49.60.030. Canonical: https://kestrel.example/law/wa/RCW-49.60.030");
    expect(html).toContain("<strong>RCW 49.60.030</strong>");
    const button = renderToStaticMarkup(
      <CopyCitationButton citation={{ jurisdiction: "Washington", label: "RCW 1.01.010", url: "https://x.test/y" }} />,
    );
    expect(button).toContain("Copy citation");
  });
});

const t = tag();
const slug = `k940b-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };

describe("the briefing read", () => {
  beforeAll(async () => {
    core = await makeCore(t);
    owner = await makeUser(t, "Owner");
    guest = await makeUser(t, "Guest");
    const wsId = await makeWorkspace(owner.id, slug, "Briefing firm");
    const client = await inWorkspace(owner.id, slug, (tx) => addClient(tx, "Acme"));
    await addMember(guest.id, wsId, "guest", client);
  });
  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from core.hearings where source_key like $1", [`k940b-${t}-%`]);
    } finally {
      await c.end();
    }
    await cleanup(t);
  });

  it("reads number, title, status, next hearing, position, and link for the ticked bills, in order", async () => {
    const list = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Housing", null));
    await inWorkspace(owner.id, slug, (tx) => addBills(tx, list, core.jurisdictionId, "HB 1, HB 2"));
    const c = await admin();
    try {
      const h = await c.query<{ id: string }>(
        `insert into core.hearings (jurisdiction_id, kind, starts_at, status, source_key, content_hash)
         values ($1, 'committee', now() + interval '3 days', 'scheduled', $2, '\\x00') returning id`,
        [core.jurisdictionId, `k940b-${t}-a`],
      );
      await c.query("insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing')", [h.rows[0]!.id, core.bills[0]!.id]);
      // A cancelled hearing and a past one never count as "next".
      await c.query(
        `insert into core.hearings (jurisdiction_id, kind, starts_at, status, source_key, content_hash)
         values ($1, 'committee', now() + interval '1 day', 'cancelled', $2, '\\x00')`,
        [core.jurisdictionId, `k940b-${t}-b`],
      );
    } finally {
      await c.end();
    }
    await inWorkspace(owner.id, slug, (tx) => setPosition(tx, core.bills[0]!.id, null, { grade: "support", reason: null, condition: null, draftId: null, tags: [], notes: null }));
    const rows = await inWorkspace(owner.id, slug, async (tx) => {
      const items = await tx.client.query<{ id: string; identifier: string }>(
        "select wi.id, b.identifier from app.watchlist_items wi join core.bills b on b.id = wi.bill_id where wi.watchlist_id = $1 order by b.base_number desc",
        [list],
      );
      expect(items.rows.map((r) => r.identifier)).toEqual(["HB 2", "HB 1"]);
      return briefingRows(tx, list, items.rows.map((r) => r.id));
    });
    expect(rows.map((r) => r.identifier)).toEqual(["HB 2", "HB 1"]);
    expect(rows[1]).toMatchObject({ title: "Concerning tenant protections", position: "Support", status: "Passed origin chamber" });
    expect(rows[1]!.nextHearing).toMatch(/^\w{3}, \w{3} \d+, \d{4}/);
    expect(rows[1]!.url).toMatch(/\/bills\/t[0-9a-f]+\/2027-2028\/hb-1$/);
    expect(rows[0]).toMatchObject({ nextHearing: null, position: null });
  });

  it("reads nothing for ids that are not on the list, and nothing for a client guest on a firm-wide list", async () => {
    const list = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Firmwide", null));
    await inWorkspace(owner.id, slug, (tx) => addBills(tx, list, core.jurisdictionId, "HB 3"));
    const id = (await inWorkspace(owner.id, slug, async (tx) => (await listItemsFor(tx, list, (await tx.client.query("select id from app.watchlist_items where watchlist_id = $1", [list])).rows.map((r) => r.id), false))[0]!.itemId));
    expect(await inWorkspace(owner.id, slug, (tx) => briefingRows(tx, list, ["00000000-0000-4000-8000-000000000000"]))).toEqual([]);
    expect(await inWorkspace(owner.id, slug, (tx) => briefingRows(tx, list, ["not-an-id"]))).toEqual([]);
    expect(await inWorkspace(guest.id, slug, (tx) => briefingRows(tx, list, [id]))).toEqual([]);
  });
});
