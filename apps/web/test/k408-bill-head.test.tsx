// K-408 (decision 0466): the bill page's head on one grid, each section head with its count on the
// heading's baseline, and every sticky block under the site header kept below it.
//
// The CSS tests read the whole stylesheet as the browser gets it. The page tests render the public
// bill page from the local database for one stand-in legislature (kind 'territory', an abbreviation
// no real legislature uses), as a reader with no session sees it.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { PageShell } from "@/components/PageShell";
import { admin, tag } from "./fixtures";
import { siteCss } from "./k377-css";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));

/** Every innermost rule as [selector, body], comments removed. */
function rules(css: string): [string, string][] {
  const bare = css.replace(/\/\*[\s\S]*?\*\//g, "");
  return [...bare.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => [m[1]!.trim(), m[2]!]);
}
const topOf = (body: string) => /(?:^|;)\s*top:\s*([^;]+)/.exec(body)?.[1]?.trim() ?? null;

describe("sticky blocks sit under the site header", () => {
  const css = siteCss();
  const sticky = rules(css).filter(([, body]) => /position:\s*sticky/.test(body) && topOf(body) !== null);

  // The bars that are the header themselves, and the two heads that stick inside their own scroll
  // box (the board's columns and the bill timeline's months), where the window's header is not.
  const OWN_TOP = new Set([".pub-nav", ".ws-bar", ".col h3", ".gantt-head"]);

  it("defines --sticky-top from the public header and the workspace bar", () => {
    expect(css).toMatch(/:root\s*\{\s*--sticky-top:\s*0px;\s*\}/);
    expect(css).toMatch(/html:has\(\.pub-nav\)\s*\{\s*--sticky-top:\s*57px;\s*\}/);
    // The workspace bar sticks only above 640 px, so it adds its height only there.
    expect(css).toMatch(/@media \(min-width: 641px\) \{ html:has\(\.ws-bar\) \{ --sticky-top: 56px; \} \}/);
  });

  it("uses the variable for every sticky block under the header, never top: 0", () => {
    const under = sticky.filter(([sel]) => !OWN_TOP.has(sel));
    expect(under.map(([sel]) => sel)).toEqual(
      expect.arrayContaining([".diff-bar", ".path-aside", 'html[data-page-loading] main[aria-busy="true"] > .sk-pin']),
    );
    for (const [sel, body] of under) expect(topOf(body), sel).toMatch(/var\(--sticky-top\)/);
  });

  it("keeps top: 0 only on the header bars and on heads inside their own scroll box", () => {
    for (const [sel, body] of sticky.filter(([s]) => OWN_TOP.has(s))) expect(topOf(body), sel).toBe("0");
    // Those boxes scroll themselves, so a header offset there would push the head down.
    expect(css).toMatch(/\.board \{[^}]*overflow-x: auto/);
    expect(css).toMatch(/\.gantt-scroll \{[^}]*overflow: auto/);
  });

  it("lets an in-page jump clear the header, and a change clear the compare bar too", () => {
    expect(css).toMatch(/html \{ scroll-padding-top: calc\(var\(--sticky-top\) \+ 16px\); \}/);
    expect(css).toMatch(/\.hunk \{[^}]*scroll-margin-top: var\(--diff-bar-h\)/);
    // The versions rail fits the window under the header.
    expect(css).toMatch(/\.path-aside \{[^}]*max-height: calc\(100vh - var\(--sticky-top\) - 48px\)/);
  });
});

describe("the bill head is one grid", () => {
  it("renders the line above, the title, the official title, and the source in one container", () => {
    const html = renderToStaticMarkup(
      <PageShell
        eyebrow={[<span key="no" className="bill-no">HB 7</span>, "2025-2026 Legislature"]}
        title="Concerning ferry fares"
        meta="An act relating to ferry fares."
        below={<p className="source">As of today, from the legislature.</p>}
        actions={<button className="btn">Track this bill</button>}
      />,
    );
    const head = /<div class="head"><div>([\s\S]*?)<\/div><div class="actions">/.exec(html);
    expect(head).not.toBeNull();
    const text = head![1]!;
    for (const part of ['<p class="meta eyebrow">', "<h1>Concerning ferry fares</h1>", '<div class="meta">', '<p class="source">']) {
      expect(text).toContain(part);
    }
  });

  it("puts the text on one left column and the actions on the title's baseline", () => {
    const css = siteCss();
    const scope = "main:has(.bill-page, .text-page) .head";
    // K-953: the actions take at most 60%, so nothing opened in them squeezes the title.
    expect(css).toContain(`${scope} { margin-top: 36px; display: grid; grid-template-columns: minmax(0, 1fr) fit-content(60%);`);
    expect(css).toContain(`${scope} > div:not(.actions) { display: contents; }`);
    expect(css).toContain(`${scope} > div:not(.actions) > * { grid-column: 1; }`);
    expect(css).toContain(`${scope} > div:not(.actions) > h1 { grid-row: 2; align-self: baseline; }`);
    expect(css).toMatch(/> \.actions \{ grid-column: 2; grid-row: 2; align-self: baseline;/);
    // At 1024 px and below (K-946) the one column holds the actions too, at the same left edge.
    expect(css).toMatch(/@media \(max-width: 1024px\) \{\s*main:has\(\.bill-page, \.text-page\) \.head \{ grid-template-columns: minmax\(0, 1fr\); \}/);
  });
});

const t = tag();
const AB = "qy";
const JID = `ocd-jurisdiction/test:k408-${t}/government`;
let billId = "";

beforeAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'territory', $2, $3, 'America/Chicago', 'Test Legislature')`,
      [JID, `K-408 ${t}`, AB],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       values ($1, $2, 'lower', 'House', 'Representative', 99)`,
      [`k408-${t}-lower`, JID],
    );
    const session = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
        [JID],
      )
    ).rows[0]!.id;
    billId = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                                 title, description, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', 7, 'HB 7', 'Concerning ferry fares', 'Sets the fares on state ferries.',
                 'in_committee', '2025-03-25', '2025-04-09', '\\x00', now()) returning id`,
        [JID, session, `k408-${t}-lower`],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash) values
       ($1, 1, '2025-03-25', $2, 'chamber', 'First reading, referred to Transportation.', '\\x01'),
       ($1, 2, '2025-04-09', $2, 'chamber', 'Public hearing.', '\\x02')`,
      [billId, `k408-${t}-lower`],
    );
    await c.query(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date) values
       ($1, 'v1', 'Original bill', 1, 'https://example.test/hb7.pdf', '2025-03-25')`,
      [billId],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    // A stored version queues an index_text job for its bill (decision 0448); remove the one made here.
    await c.query("delete from ingest.jobs where payload->>'bill_id' = $1", [billId]);
    for (const table of ["bill_actions", "bill_versions"]) {
      await c.query(`delete from core.${table} where bill_id = $1`, [billId]);
    }
    await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
  } finally {
    await c.end();
  }
});

describe("the bill page's section heads", () => {
  /** The section head whose h2 has `id`: its markup up to its closing tag. */
  const sectionHead = (markup: string, id: string) =>
    new RegExp(`<div class="section-head"><h2 id="${id}">[\\s\\S]*?</div>(?=<)`).exec(markup)?.[0] ?? "";

  it("puts each count in the section head itself, after the heading and before the source", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = renderToStaticMarkup(
      (await BillPage({
        params: Promise.resolve({ state: AB, session: "2025-2026", id: "hb-7" }),
        searchParams: Promise.resolve({}),
      })) as React.ReactElement,
    );
    expect(page).not.toContain("head-side");
    for (const [id, count] of [
      ["history-h", "2 actions"],
      ["text-h", "1 version"],
    ]) {
      const head = sectionHead(page, id!);
      // The heading, its count, and the source line are the head's own children, in that order.
      expect(head, id).toMatch(
        new RegExp(`^<div class="section-head"><h2 id="${id}">[^<]+</h2><span class="note head-count">${count}</span><p class="source">`),
      );
    }
    // A section with no rows has no count, and its source still sits in the head.
    expect(sectionHead(page, "votes-h")).toMatch(/^<div class="section-head"><h2 id="votes-h">Votes<\/h2><p class="source">/);
  });
});
