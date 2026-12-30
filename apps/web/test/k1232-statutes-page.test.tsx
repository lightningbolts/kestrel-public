// K-1232, decision 1000: Statutes is a page of its own laid out as Rules is. It lists every code, then
// the newest bills that change the law, across every legislature or in one.
import type { Client } from "pg";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  permanentRedirect: (to: string) => {
    throw new Error(`permanentRedirect ${to}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/statutes",
  useSearchParams: () => new URLSearchParams(),
}));

import LawPage from "@/app/(public)/law/page";
import StatutesPage from "@/app/(public)/statutes/page";
import { newestCodeBills } from "@/lib/data/statutes";
import { loadStatutesFeed } from "@/lib/data/statutesFeed";
import { PUBLIC_ROUTES } from "@/lib/route";
import { SITEMAP_PATHS } from "@/lib/site";
import { parseStatutesFilters, statutesHref } from "@/lib/statutes/feed";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const UUID = "01900000-0000-7000-8000-000000000001";
const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);
const open = (q: Record<string, string> = {}) => html(StatutesPage({ searchParams: Promise.resolve(q) }));

describe("the page's address", () => {
  it("keeps only choices that can be read", () => {
    expect(parseStatutesFilters({})).toEqual({ state: null, session: null, q: "", after: null, start: 1 });
    expect(parseStatutesFilters({ state: "TX", session: "89R", after: UUID, n: "51" })).toEqual({ state: "tx", session: "89R", q: "", after: UUID, start: 51 });
    // A session belongs to one legislature, and "all" is no legislature.
    expect(parseStatutesFilters({ state: "all", session: "89R" })).toMatchObject({ state: null, session: null });
    expect(parseStatutesFilters({ state: "<b>", after: "x", n: "51" })).toMatchObject({ state: null, after: null, start: 1 });
  });

  it("writes a choice from the first page, and a page with its row number", () => {
    const f = { state: "tx", session: "89R", q: "" };
    expect(statutesHref(f)).toBe("/statutes?state=tx&session=89R");
    expect(statutesHref(f, { after: UUID, n: 51 })).toBe(`/statutes?state=tx&session=89R&after=${UUID}&n=51`);
    expect(statutesHref({ state: null, session: null, q: "" })).toBe("/statutes");
  });

  it("is public and in the sitemap, and the old search address leads to it", async () => {
    expect(PUBLIC_ROUTES).toContain("/statutes");
    expect(SITEMAP_PATHS).toContain("/statutes");
    await expect(LawPage({ searchParams: Promise.resolve({ q: "water rights" }) })).rejects.toThrow("permanentRedirect /statutes?q=water+rights");
  });
});

describe("the page", () => {
  const t = tag();
  let c: Client;
  let core: Core;
  // A two-letter abbreviation no legislature has, as an address needs.
  const abbr = "qz";
  beforeAll(async () => {
    c = await admin();
    core = await makeCore(t);
    const j = core.jurisdictionId;
    await c.query("update core.jurisdictions set abbr = $2 where id = $1", [j, abbr]);
    await c.query(
      `insert into core.statute_codes (jurisdiction_id, abbr, name, short, prefix, source, time_zone, home_url, slug_prefix, section_count, loaded_at)
       values ($1, $2, 'K1232 Test Code', 'K1232 Code', 'Z', 'k1232', 'America/New_York', 'https://example.test/', 'Z', 3, now())`,
      [j, abbr],
    );
    const s = await c.query<{ id: string }>(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', 'amend', 'Sec. 1.', 0, 7) returning id`,
      [core.versionId],
    );
    await c.query(
      `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id) values ($1, 'Z 1.2', 'amends', $2, $3, $4)`,
      [j, core.bills[0]!.id, core.versionId, s.rows[0]!.id],
    );
    await c.query("insert into core.statute_code_bills (jurisdiction_id, bill_id, session_id) select jurisdiction_id, id, session_id from core.bills where id = $1", [core.bills[0]!.id]);
    // The newest action on file, so the bill leads the list across legislatures.
    await c.query("update core.bills set last_action_on = '2099-01-01' where id = $1", [core.bills[0]!.id]);
  });
  afterAll(async () => {
    for (const table of ["statute_code_bills", "statute_bill_links", "statute_codes"]) {
      await c.query(`delete from core.${table} where jurisdiction_id = $1`, [core.jurisdictionId]);
    }
    await c.end();
    await cleanup(t);
  });

  it("lists the newest bills across legislatures, each once, naming its legislature", async () => {
    const rows = await newestCodeBills(c, 500);
    expect(rows[0]).toMatchObject({ billId: core.bills[0]!.id, kinds: ["amends"], cites: ["Z 1.2"] });
    expect(rows[0]!.abbr.toLowerCase()).toBe(abbr);
    expect(new Set(rows.map((r) => r.billId)).size).toBe(rows.length);
    // A bill that changes no code is not in the list.
    expect(rows.some((r) => r.billId === core.bills[1]!.id)).toBe(false);
    expect((await newestCodeBills(c, 500, core.bills[0]!.id)).some((r) => r.billId === core.bills[0]!.id)).toBe(false);
  });

  it("counts one legislature's bills and not all of them", async () => {
    expect(await loadStatutesFeed(c, { state: null, session: null, after: null })).toMatchObject({ code: null, total: null });
    expect(await loadStatutesFeed(c, { state: abbr, session: null, after: null })).toMatchObject({ code: { abbr }, total: 1, more: false });
  });

  it("shows the codes, then the bills, with a menu of every legislature", async () => {
    const page = await open();
    expect(page).toContain("All legislatures");
    expect(page.indexOf('id="statute-codes-h"')).toBeLessThan(page.indexOf('id="statute-bills-h"'));
    expect(page).toContain(`href="/law/${abbr}"`);
    // The bill names its legislature under its number.
    expect(page).toContain(`<div class="note">Test ${t}</div>`);
  });

  it("leads from one legislature to its code and each of its four views", async () => {
    const page = await open({ state: abbr });
    expect(page).toContain("1 bill changes the K1232 Test Code.");
    for (const view of ["treemap", "icicle", "outline", "web"]) expect(page).toContain(`/law/${abbr}?view=${view}`);
    expect(page).toContain("All sessions");
    expect(page).not.toContain(`<div class="note">Test ${t}</div>`);
  });

  it("says so for a legislature with no code, and for a search with no match", async () => {
    expect(await open({ state: "zq" })).toContain("Kestrel has not loaded a full code for That legislature yet.");
    expect(await open({ q: "qqzzxx" })).toContain("No code or section matches.");
  });
});
