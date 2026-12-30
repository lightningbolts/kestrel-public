// K-68 After enactment (spec section 18, B7; decision 0256): the bill page shows each date a session
// law states, "Not available" with the official link for a date that did not parse, and the vetoed
// sections struck through. The date alerts are an Advocate choice, dropped on the Free plan.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { AfterEnactment } from "@/components/AfterEnactment";
import { billEventAllowed, BILL_EVENT_KEYS, PAID_BILL_EVENTS } from "@/lib/billAlertKinds";
import { coverage, enactmentForBill, sectionsPhrase, type Enactment } from "@/lib/data/enactment";
import { eventText } from "@/lib/data/activity";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let web: Client;
let versionId = "";

beforeAll(async () => {
  core = await makeCore(t);
  web = await webClient();
  const c = await admin();
  try {
    const bill = core.bills[0]!.id;
    versionId = (await c.query<{ id: string }>("select id from core.bill_versions where bill_id = $1", [bill])).rows[0]!.id;
    await c.query(
      `insert into core.enactments (version_id, bill_id, parser_version, content_hash, approved_on, partial_veto, veto_message)
       values ($1, $2, 'k68-v1', '\\x00', '2026-03-30', true, 'I am returning herewith, without my approval as to Section 4.')`,
      [versionId, bill],
    );
    const date = (ordinal: number, kind: string, on: string | null, sections: number[], except: number[], cite: string, quote: string) =>
      c.query(
        `insert into core.enactment_dates (version_id, ordinal, bill_id, kind, on_date, sections, except_sections, cite, quote)
         values ($1, $2, $3, $4, $5, $6::smallint[], $7::smallint[], $8, $9)`,
        [versionId, ordinal, bill, kind, on, sections, except, cite, quote],
      );
    await date(1, "effective", "2026-06-11", [], [5], "Certificate of enrollment", "EFFECTIVE DATE: June 11, 2026");
    await date(2, "expires", "2035-06-30", [1, 2], [], "Sec. 1", "This section expires June 30, 2035.");
    await date(3, "contingent", null, [], [], "Sec. 7", "If specific funding ... is not provided by June 30, 2026, ... this act is null and void.");
    await c.query(
      `insert into core.vetoed_sections (version_id, section, bill_id, partial, heading, excerpt)
       values ($1, 4, $2, false, 'NEW SECTION. Sec. 4.', 'NEW SECTION. Sec. 4. A new section is added to chapter 43.330 RCW.')`,
      [versionId, bill],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.enactments where version_id = $1", [versionId]);
  } finally {
    await c.end();
  }
  await web?.end();
  await cleanup(t);
});

describe("after enactment on the bill page (B7)", () => {
  let e: Enactment | null = null;
  beforeAll(async () => {
    e = await enactmentForBill({ client: web }, core.bills[0]!.id);
  });

  it("reads the session law's dates in order, and nothing for a bill with none", async () => {
    expect(e).not.toBeNull();
    expect(e!.dates.map((d) => [d.kind, d.onDate, d.sections, d.exceptSections])).toEqual([
      ["effective", "2026-06-11", [], [5]],
      ["expires", "2035-06-30", [1, 2], []],
      ["contingent", null, [], []],
    ]);
    expect(e!.vetoed.map((v) => v.section)).toEqual([4]);
    expect(await enactmentForBill({ client: web }, core.bills[1]!.id)).toBeNull();
  });

  it("shows each date, Not available with the official link for one that did not parse, and the veto struck", () => {
    const html = renderToStaticMarkup(<AfterEnactment enactment={e!} timeZone="America/Los_Angeles" />);
    expect(html).toContain("Jun 11, 2026");
    expect(html).toContain("Takes effect: The act, except section 5");
    expect(html).toContain("Expires: Sections 1 and 2");
    expect(html).toContain("Not available");
    // "Not available" links to the official text (rules for part B).
    expect(html).toMatch(/Not available <span class="note">\(<a href="[^"]+"/);
    expect(html).toContain("<del>NEW SECTION. Sec. 4.");
    expect(html).toContain("with a partial veto");
    expect(html).toContain('class="source"');
  });

  it("says Not available when a session law states no date at all", () => {
    const html = renderToStaticMarkup(<AfterEnactment enactment={{ ...e!, dates: [], vetoed: [] }} />);
    expect(html).toContain("Effective date: Not available.");
  });

  it("words coverage plainly", () => {
    expect(sectionsPhrase([3])).toBe("section 3");
    expect(sectionsPhrase([1, 2, 7])).toBe("sections 1, 2, and 7");
    expect(coverage({ sections: [], exceptSections: [] })).toBe("The act");
  });
});

describe("date alerts (B7)", () => {
  it("are bill alert choices, on paid plans only", () => {
    for (const type of PAID_BILL_EVENTS) {
      expect(BILL_EVENT_KEYS).toContain(type);
      expect(billEventAllowed(type, "public")).toBe(false);
      expect(billEventAllowed(type, "advocate")).toBe(true);
    }
    expect(billEventAllowed("bill.enacted", "public")).toBe(true);
  });

  it("read plainly in the activity list", () => {
    expect(eventText({ type: "law.effective", dedupeKey: "enactment:2027-07-01", payload: {}, abbr: "wa" })).toBe(
      "The law, or part of it, takes effect",
    );
  });
});
