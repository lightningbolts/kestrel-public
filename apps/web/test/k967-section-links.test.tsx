// K-967 (decision 0866): the public bill page's one line of section links under the stage track.
// Every linked section is on the page, every target id exists, a section that is absent is not
// linked, and the links are plain flow rather than a sticky bar. A bill with every optional section
// links all of them for Washington and Congress, and the desktop open row only applies where the
// browser supports ::details-content; otherwise the disclosure stays visible and usable at every width.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { admin, tag } from "./fixtures";
import { US_ID, WA_ID } from "./shared-fixtures-setup";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));

const t = tag();
const AB = "qv";
const JID = `ocd-jurisdiction/test:k967-${t}/government`;
let billId = "";

type RichBill = {
  abbr: string;
  jurisdictionId: string;
  sessionId: string;
  session: string;
  chamberId: string;
  billId: string;
  versionId: string;
  hearingId: string;
  statuteNodeId: string;
  baseNumber: number;
};
const rich: RichBill[] = [];

async function seedRichBill(
  c: Client,
  opts: {
    abbr: string;
    jurisdictionId: string;
    chamberId: string | null;
    baseNumber: number;
    title: string;
    cite: string;
  },
): Promise<RichBill> {
  let chamberId = opts.chamberId;
  if (!chamberId) {
    chamberId = `k967-${t}-${opts.abbr}-upper`;
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       values ($1, $2, 'upper', 'Senate', 'Senator', 60)`,
      [chamberId, opts.jurisdictionId],
    );
  }
  const session = `2095-2096-${opts.abbr}-${t}`;
  const sessionId = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
       values ($1, $2, '2095-96 Regular Session', 'biennium', true, '2095-01-11', '2095-04-25') returning id`,
      [opts.jurisdictionId, session],
    )
  ).rows[0]!.id;
  const bill = (
    await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                               title, description, subjects, classification, stage, introduced_on, last_action_on,
                               content_hash, changed_at)
       values ($1, $2, $3, 'SB', $4::int, 'SB ' || $4::int, $5, $6, $7, array['bill'], 'passed_committee',
               '2095-01-15', '2095-02-20', '\\x00', now()) returning id`,
      [
        opts.jurisdictionId,
        sessionId,
        chamberId,
        opts.baseNumber,
        opts.title,
        "Requires the agency to publish an annual report.",
        ["Health care", "Prescription drugs"],
      ],
    )
  ).rows[0]!.id;
  const versionId = (
    await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date)
       values ($1, $2, 'Original bill', 1, $3, '2095-01-15') returning id`,
      [bill, `k967-${t}-${opts.abbr}-v1`, `https://example.test/k967-${opts.abbr}-${t}.pdf`],
    )
  ).rows[0]!.id;
  const sectionId = (
    await c.query<{ id: string }>(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', 'amend', 'Text.', 0, 5) returning id`,
      [versionId],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.summaries (version_id, style, prompt_version, model, body, created_at)
     values ($1, 'plain', 'k967-test', 'test-model', 'Requires an annual report.', now())`,
    [versionId],
  );
  await c.query(
    `insert into core.detailed_summaries (version_id, prompt_version, model, body, input_chars, text_chars)
     values ($1, 'k967-test', 'test-model', $2::jsonb, 10, 10)`,
    [
      versionId,
      JSON.stringify({
        overview: "A detailed machine summary of this bill.",
        changes: ["Requires a report."],
        affected: ["Agencies."],
        money: [],
        dates: [],
        sections: [],
      }),
    ],
  );
  const statuteNodeId = (
    await c.query<{ id: string }>(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url)
       values ($1, $2, 'section', $2, 'A section', 'https://example.test/s', 'https://example.test/s') returning id`,
      [opts.jurisdictionId, opts.cite],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
     values ($1, $2, 'amends', $3, $4, $5)`,
    [opts.jurisdictionId, opts.cite, bill, versionId, sectionId],
  );
  const hearingId = (
    await c.query<{ id: string }>(
      `insert into core.hearings (jurisdiction_id, session_id, chamber_id, kind, starts_at, status, source_key, content_hash)
       values ($1, $2, $3, 'committee', now() + interval '7 days', 'scheduled', $4, '\\x00') returning id`,
      [opts.jurisdictionId, sessionId, chamberId, `k967-${opts.abbr}-${t}-hearing`],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind)
     values ($1, 1, $2, 'public_hearing')`,
    [hearingId, bill],
  );
  const out: RichBill = {
    abbr: opts.abbr,
    jurisdictionId: opts.jurisdictionId,
    sessionId,
    session,
    chamberId,
    billId: bill,
    versionId,
    hearingId,
    statuteNodeId,
    baseNumber: opts.baseNumber,
  };
  rich.push(out);
  return out;
}

beforeAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'territory', $2, $3, 'America/Chicago', 'Test Legislature')`,
      [JID, `K-967 ${t}`, AB],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       values ($1, $2, 'lower', 'House', 'Representative', 99)`,
      [`k967-${t}-lower`, JID],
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
        [JID, session, `k967-${t}-lower`],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash) values
       ($1, 1, '2025-03-25', $2, 'chamber', 'First reading, referred to Transportation.', '\\x01'),
       ($1, 2, '2025-04-09', $2, 'chamber', 'Public hearing.', '\\x02')`,
      [billId, `k967-${t}-lower`],
    );
    await c.query(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date) values
       ($1, 'v1', 'Original bill', 1, 'https://example.test/hb7.pdf', '2025-03-25')`,
      [billId],
    );

    // Two bills that have every optional section, one Washington and one Congress.
    const code = (parseInt(t.slice(0, 4), 16) % 80000) + 1000;
    const wa = await seedRichBill(c, {
      abbr: "wa",
      jurisdictionId: WA_ID,
      chamberId: "wa-upper",
      baseNumber: 8301,
      title: "Concerning prescription drug coverage",
      cite: `RCW 47.60.${code}`,
    });
    const us = await seedRichBill(c, {
      abbr: "us",
      jurisdictionId: US_ID,
      chamberId: null,
      baseNumber: 8302,
      title: "Concerning federal prescription drug coverage",
      cite: `52 U.S.C. ${code}`,
    });
    // Connections and a policy spread in the other legislature, for both bills.
    await c.query(
      `insert into core.bill_relations (bill_id, related_bill_id, kind, source)
       values ($1, $2, 'companion', 'k967-test')`,
      [wa.billId, us.billId],
    );
    await c.query(
      `insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank, similarity,
                                       version_id, related_version_id, method, computed_at)
       values ($1, $2, false, 1, 0.8, $3, $4, 'k967-test', now()),
              ($2, $1, false, 1, 0.8, $4, $3, 'k967-test', now())`,
      [wa.billId, us.billId, wa.versionId, us.versionId],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    if (rich.length > 0) {
      const billIds = rich.map((r) => r.billId);
      await c.query("delete from core.related_bills where bill_id = any($1::uuid[])", [billIds]);
      await c.query(
        "delete from core.bill_relations where bill_id = any($1::uuid[]) or related_bill_id = any($1::uuid[])",
        [billIds],
      );
      await c.query("delete from core.hearings where id = any($1::uuid[])", [rich.map((r) => r.hearingId)]);
      await c.query("delete from core.bills where id = any($1::uuid[])", [billIds]);
      await c.query("delete from core.statute_nodes where id = any($1::uuid[])", [rich.map((r) => r.statuteNodeId)]);
      await c.query("delete from core.sessions where id = any($1::uuid[])", [rich.map((r) => r.sessionId)]);
      for (const abbr of ["us"]) {
        const r = rich.find((x) => x.abbr === abbr && x.chamberId === `k967-${t}-${abbr}-upper`);
        if (r) await c.query("delete from core.chambers where id = $1", [r.chamberId]);
      }
    }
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

function linksOf(page: string): { id: string; label: string }[] {
  const nav = /<nav class="jump-links bill-jump" aria-label="Sections on this page">([\s\S]*?)<\/nav>/.exec(page)?.[1] ?? "";
  return [...nav.matchAll(/<a href="#([^"]+)">([^<]+)<\/a>/g)].map((m) => ({ id: m[1]!, label: m[2]! }));
}

describe("the bill page's section links", () => {
  it("links only to sections present and gives each link a target", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = renderToStaticMarkup(
      (await BillPage({
        params: Promise.resolve({ state: AB, session: "2025-2026", id: "hb-7" }),
        searchParams: Promise.resolve({}),
      })) as React.ReactElement,
    );
    const links = linksOf(page);
    expect(links.length).toBeGreaterThan(0);
    // The same links twice: an open row, and a closed native disclosure that works without scripts.
    // CSS shows one of the two at any width.
    const row = /<nav class="jump-links bill-jump-row" aria-label="Sections on this page">([\s\S]*?)<\/nav>/.exec(page)?.[1];
    const folded = /<nav class="jump-links bill-jump" aria-label="Sections on this page">([\s\S]*?)<\/nav>/.exec(page)?.[1];
    expect(row).toBeTruthy();
    expect(row).toBe(folded);
    expect(page.match(/<details class="bill-jump-fold">/g)).toHaveLength(1);
    expect(page).not.toContain('<details class="bill-jump-fold" open');
    expect(page).toContain('<details class="bill-jump-fold"><summary>Sections on this page</summary><nav class="jump-links bill-jump"');
    expect(page.match(/<nav class="jump-links bill-jump"/g)).toHaveLength(1);
    expect(page.match(/href="#does-h"/g)).toHaveLength(2);
    expect(links.map((l) => l.label)).toEqual(
      expect.arrayContaining(["What it does", "Where it stands", "Votes", "History", "Bill text", "Fiscal note", "Who signed in"]),
    );
    for (const l of links) expect(page, l.label).toContain(`id="${l.id}"`);
    // Absent sections (no graph, no hearings, no summary, another state) are not linked.
    for (const label of ["Connections", "Hearings", "Plain-English summary", "Detailed summary", "Lobbying", "Rules"]) {
      expect(links.map((l) => l.label), label).not.toContain(label);
    }
  });

  it("links Lobbying wherever the legislature's lobbying source names bills", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const c = await admin();
    try {
      await c.query(
        `insert into core.lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, reports, orgs, filers, bills)
         values ($1, '2025-01-01', '2025-12-31', 1, 1, 1, 1)`,
        [JID],
      );
      const page = renderToStaticMarkup(
        (await BillPage({
          params: Promise.resolve({ state: AB, session: "2025-2026", id: "hb-7" }),
          searchParams: Promise.resolve({}),
        })) as React.ReactElement,
      );
      expect(linksOf(page).find((l) => l.label === "Lobbying")?.id).toBe("lobbying");
      expect(page).toContain('id="lobbying"');
    } finally {
      await c.query("delete from core.lobby_jurisdiction_periods where jurisdiction_id = $1", [JID]);
      await c.end();
    }
  });

  it("links every optional section a Washington and a Congress bill have, and each target exists", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const everyOptional = [
      "Plain-English summary",
      "Code sections",
      "Ask AI",
      "Detailed summary",
      "Where this policy spread",
      "Connections",
      "Hearings",
      "Lobbying",
    ];
    for (const r of rich) {
      const page = renderToStaticMarkup(
        (await BillPage({
          params: Promise.resolve({ state: r.abbr, session: r.session, id: `sb-${r.baseNumber}` }),
          searchParams: Promise.resolve({}),
        })) as React.ReactElement,
      );
      const links = linksOf(page);
      expect(links.map((l) => l.label), r.abbr).toEqual(expect.arrayContaining(everyOptional));
      for (const l of links) expect(page, `${r.abbr} ${l.label}`).toContain(`id="${l.id}"`);
      expect(links.find((l) => l.label === "Lobbying")?.id).toBe("lobbying");
      expect(links.find((l) => l.label === "Connections")?.id).toBe("connections");
      expect(links.find((l) => l.label === "Where this policy spread")?.id).toBe("spread");
      expect(links.find((l) => l.label === "Code sections")?.id).toBe("code-changes");
      expect(links.find((l) => l.label === "Plain-English summary")?.id).toBe("summary");
      expect(links.find((l) => l.label === "Detailed summary")?.id).toBe("detailed-summary");
      expect(links.find((l) => l.label === "Hearings")?.id).toBe("hearings");
      expect(links.find((l) => l.label === "Ask AI")?.id).toBe("ask-ai");
    }
  });

  it("sits in plain flow under the stage track, never sticky", () => {
    const css = readFileSync(join(__dirname, "../app/styles/bills.css"), "utf8");
    expect(css).toMatch(/\.jump-links\.bill-jump-row \{ margin: 24px 0 0; \}/);
    expect(css).toMatch(/\.bill-jump-fold \{ display: none; margin: 24px 0 0;/);
    expect(css).not.toMatch(/\.bill-jump(-fold|-row)?\s*\{[^}]*position:\s*sticky/);
    expect(css).toContain(".bill-page > .stage-track + .bill-jump-row + .bill-jump-fold + .bands");
  });

  it("is an open row on wide screens and the site's own disclosure below 901 px, one at a time", () => {
    const css = readFileSync(join(__dirname, "../app/styles/bills.css"), "utf8");
    const start = css.indexOf("/* K-967: the section links");
    const end = css.indexOf("/* The bill list", start);
    const fold = css.slice(start, end);
    const phone = fold.indexOf("@media (max-width: 900px) {");
    expect(phone).toBeGreaterThan(-1);
    // Wide: the row shows and the disclosure is out of the page, for the eye and for a screen reader.
    expect(fold.slice(0, phone)).toMatch(/\.bill-jump-fold \{ display: none;/);
    expect(fold.slice(0, phone)).not.toMatch(/\.bill-jump-row \{[^}]*display:\s*none/);
    // Phone: the other way round.
    expect(fold.slice(phone)).toMatch(
      /^@media \(max-width: 900px\) \{\s*\.jump-links\.bill-jump-row \{ display: none; \}\s*\.bill-jump-fold \{ display: block; \}\s*\}/,
    );
    // The links open with the site's drop, and no rule styles the details' own content box (decision 0525).
    expect(fold).toContain(".bill-jump-fold[open] > .bill-jump { animation: drop 120ms var(--ease); }");
    expect(fold).not.toContain("::details-content");
    expect(fold).not.toMatch(/position:\s*sticky/);
  });
});
