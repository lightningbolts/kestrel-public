// K-1026 (decision 0897): the site search against real rows. Rule citations and register filing
// numbers, code sections beside filings, lobbying issues, Kestrel's own pages, the group order, the
// statute heading probe's planner-proof form, one lost group leaving the others (and saying so), and
// the number of statements one search sends.
import { existsSync } from "node:fs";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import type { Client, ClientBase } from "pg";
import { admin, holdRulesIndex, tag, webClient } from "./fixtures";
import { searchAll } from "@/lib/data/search";
import { filingNumber, ruleCites, ruleSearch, splitRuleRows } from "@/lib/data/rulesSearch";
import { searchLobbying } from "@/lib/data/lobbyingPublic";
import { statuteItems } from "@/lib/data/statuteSearch";
import { pageItems, resultHref, SITE_PAGES, type SearchGroup } from "@/lib/search";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { SeeAll } from "@/components/SearchDialog";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/" }));

const t = tag();
const WA = "ocd-jurisdiction/country:us/state:wa/government";
const US = "ocd-jurisdiction/country:us/government";
const WCODE = `k1026w${t}`;
const CCODE = `k1026c${t}`;
const LOBBY_J = `ocd-jurisdiction/test:k1026-${t}/government`;
const LOBBY_ABBR = `q${t.slice(0, 1)}`;
const WORD = `zorbex${t}`;
/** A word 420 older filings hold in their summaries and one new filing in its title. */
const OLDWORD = `quillon${t}`;
const DOCS: [string, string, string][] = [
  [WA, "26-24-076", "Minimum wage and overtime rules"],
  [WA, "26-24-081", "Grain inspection fees"],
  [US, "2026-25505", "Air quality standards for new sources"],
  ...[1, 2, 3, 4, 5, 6].map((n): [string, string, string] => [WA, `26-25-${100 + n}`, `${WORD} filing number ${n}`]),
];
const STATUTE = "RCW 99.26.010";
const ORG = "01900000-0000-7000-8000-00000001026a";

let c: Client;
let web: Client;
let run: string;

const group = (groups: SearchGroup[], kind: SearchGroup["kind"]) => groups.find((g) => g.kind === kind)?.items ?? [];

/** A read inside a read-only transaction on the web role's connection. */
async function withTx<T>(read: (client: ClientBase) => Promise<T>): Promise<T> {
  await web.query("begin read only");
  try {
    return await read(web);
  } finally {
    await web.query("rollback");
  }
}

/** searchAll inside a read-only transaction, as the route runs it. */
async function search(q: string, client: ClientBase = web): Promise<SearchGroup[]> {
  await web.query("begin read only");
  try {
    return await searchAll(client, q);
  } finally {
    await web.query("rollback");
  }
}

beforeAll(async () => {
  c = await admin();
  await holdRulesIndex(c);
  web = await webClient();
  run = (
    await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
       values ('wa-wac', $1, 'live', 'succeeded', now(), 'test') returning id`,
      [WA],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url) values
       ($1, $3, 'Washington Administrative Code', 'WAC', 'wa-wac', 'America/Los_Angeles', 'https://app.leg.wa.gov/wac/'),
       ($2, $4, 'Code of Federal Regulations', 'CFR', 'us-cfr', 'America/New_York', 'https://www.ecfr.gov/')`,
    [WCODE, CCODE, WA, US],
  );
  const node = (code: string, cite: string, level: string, heading: string) =>
    c.query(
      `insert into core.rule_nodes (code, cite, level, sort_key, heading, source_url, official_url, last_run_id)
       values ($1, $2, $3, $2, $4, 'https://example.test/', 'https://example.test/', $5)`,
      [code, cite, level, heading, run],
    );
  await node(WCODE, "WAC 296-128", "chapter", "Minimum wages");
  await node(WCODE, "WAC 296-128-010", "section", "Definitions");
  await node(WCODE, "WAC 296-128-0100", "section", "A later section");
  await node(WCODE, `WAC 296-129-${t.slice(0, 3)}`, "section", `${WORD} pay rules`);
  await node(CCODE, "40 CFR part 60", "chapter", "Standards of performance for new stationary sources");
  await node(CCODE, "40 CFR 60.1", "section", "Applicability");
  await node(CCODE, "40 CFR part 600", "chapter", "Fuel economy");
  // "40 CFR 6": part 6 and its sections, beside parts 60 and 61 that only share the digit.
  await node(CCODE, "40 CFR part 6", "chapter", "Procedures for implementing NEPA");
  await node(CCODE, "40 CFR 6.1", "section", "Purpose");
  await node(CCODE, "40 CFR part 61", "chapter", "Hazardous air pollutants");
  await node(CCODE, "40 CFR 61.01", "section", "Lists of pollutants");
  await node(CCODE, "29 CFR 13.5", "section", "Notice");
  await node(CCODE, "9 CFR part 99 subpt. B", "chapter", "Subpart B");
  for (const [jid, doc, title] of DOCS) {
    await c.query(
      `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, title, filed_on, published_on,
                                      source_url, source_key, content_hash, last_run_id)
       values ($1, $2, 'proposed', 'PROPOSED RULES', $3, '2026-12-01', '2026-12-16', 'https://example.test/', $4,
               decode('00', 'hex'), $5)`,
      [jid, doc, title, `k1026-${t}:${doc}`, run],
    );
  }
  // K-1026 review: 420 older filings match a word only in their summaries; one new filing has it in
  // its title and is written last, so the table's own order puts it after them.
  await c.query(
    `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, title, summary, filed_on, published_on,
                                    source_url, source_key, content_hash, last_run_id)
     select $1, 'k1026-' || $2 || '-' || n, 'notice', 'Notice', 'Older notice ' || n, 'This notice mentions ' || $3 || ' once.',
            '2019-01-01'::date + n, '2019-01-01'::date + n, 'https://example.test/', 'k1026-' || $2 || ':old-' || n, decode('00', 'hex'), $4
       from generate_series(1, 420) n`,
    [US, t, OLDWORD, run],
  );
  await c.query(
    `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, title, filed_on, published_on,
                                    source_url, source_key, content_hash, last_run_id)
     values ($1, 'k1026-' || $2 || '-new', 'proposed', 'Proposed rule', $3, '2026-12-20', '2026-12-20', 'https://example.test/',
             'k1026-' || $2 || ':new', decode('00', 'hex'), $4)`,
    [US, t, `New ${OLDWORD} limits`, run],
  );
  await c.query(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth)
     values ($1, $2, 'section', null, $2, $3, 'https://example.test/', 'https://example.test/', 0)`,
    [WA, STATUTE, `Aircraft ${WORD} assembly`],
  );
  // A lobbying place of this file's own, with a stored issue list and one organization.
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'city', 'Testland', $2, 'America/Los_Angeles', 'Test Legislature')`,
    [LOBBY_J, LOBBY_ABBR],
  );
  await c.query(`insert into core.lobby_sources (jurisdiction_id, adapter, read_at) values ($1, 'test', now())`, [LOBBY_J]);
  const issues = (label: string) => JSON.stringify([{ code: "ZTX", label, reports: 9, orgs: 3 }, { code: "HLT", label: "Health", reports: 4 }]);
  await c.query(
    `insert into core.lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, reports, orgs, filers, bills, issues)
     values ($1, '2025-01-01', '2025-12-31', 1, 1, 1, 0, $2::jsonb), ($1, '2026-01-01', '2026-12-31', 1, 1, 1, 0, $3::jsonb)`,
    [LOBBY_J, issues("Old label"), issues(`Taxation of ${WORD}s`)],
  );
  await c.query(
    `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count)
     values ($1, $2, array[$3], '2026-01-01', '2026-01-01', 3, 0)`,
    [ORG, `${WORD} Holdings`, LOBBY_J],
  );
}, 180_000);

afterAll(async () => {
  await c.query(`delete from core.rule_filings where source_key like $1`, [`k1026-${t}:%`]);
  await c.query(`delete from core.rule_nodes where code = any($1::text[])`, [[WCODE, CCODE]]);
  await c.query(`delete from core.rule_codes where code = any($1::text[])`, [[WCODE, CCODE]]);
  await c.query(`delete from core.statute_nodes where jurisdiction_id = $1 and cite = $2`, [WA, STATUTE]);
  await c.query(`delete from core.lobby_org_summaries where org_id = $1`, [ORG]);
  await c.query(`delete from core.lobby_jurisdiction_periods where jurisdiction_id = $1`, [LOBBY_J]);
  await c.query(`delete from core.lobby_sources where jurisdiction_id = $1`, [LOBBY_J]);
  await c.query(`delete from core.jurisdictions where id = $1`, [LOBBY_J]);
  await c.query(`delete from ingest.runs where id = $1`, [run]);
  await web?.end();
  await c?.end();
});

describe("rule citations (3c)", () => {
  it("reads WAC and CFR citations as stored", () => {
    expect(ruleCites("296-128-010")).toEqual({ exact: ["wac 296-128-010"], children: ["wac 296-128-010-"], broad: ["wac 296-128-010"] });
    expect(ruleCites("40 CFR 60").exact).toEqual(["40 cfr part 60"]);
    // A part's own children are space- or dot-delimited; "part 6" as a bare prefix would take part 60.
    expect(ruleCites("40 CFR part 60")).toEqual({ exact: ["40 cfr part 60"], children: ["40 cfr part 60 ", "40 cfr 60."], broad: [] });
    expect(ruleCites("40 CFR 6")).toEqual({ exact: ["40 cfr part 6"], children: ["40 cfr part 6 ", "40 cfr 6."], broad: ["40 cfr 6"] });
    expect(ruleCites("40 CFR")).toEqual({ exact: ["40 cfr"], children: ["40 cfr "], broad: [] });
    expect(ruleCites("29 CFR 13.5").exact).toEqual(["29 cfr 13.5"]);
    // No index serves a cite by its end, so a title-less section is not read as one.
    expect(ruleCites("CFR 13.5")).toEqual({ exact: [], children: [], broad: [] });
  });

  it.each([
    ["296-128-010", "/rules/wa/WAC-296-128-010"],
    ["WAC 296-128-010", "/rules/wa/WAC-296-128-010"],
    ["40 CFR 60", "/rules/us/40-CFR-part-60"],
    ["40 cfr part 60", "/rules/us/40-CFR-part-60"],
    ["29 CFR 13.5", "/rules/us/29-CFR-13.5"],
  ])("puts the exact code citation first for %s", async (q, href) => {
    const rules = group(await search(q), "rules");
    expect(rules[0]?.href).toBe(href);
  });

  it("ranks part 6 and its own sections ahead of parts that only share the digit (40 CFR 6)", async () => {
    const numbers = group(await search("40 CFR 6"), "rules").map((r) => r.number);
    expect(numbers[0]).toBe("40 CFR part 6");
    expect(numbers.indexOf("40 CFR 6.1")).toBe(1);
    for (const other of ["40 CFR part 60", "40 CFR part 61", "40 CFR part 600"]) {
      if (numbers.includes(other)) expect(numbers.indexOf(other)).toBeGreaterThan(1);
    }
  });

  it("bounds every node and filing probe before it ranks (no sort of every match)", async () => {
    const sqls: string[] = [];
    const spy = { query: (sql: string, params?: unknown[]) => (sqls.push(sql), web.query(sql, params)) } as unknown as ClientBase;
    for (const q of ["WAC", "40 CFR", "wa", "rules"]) await ruleSearch(spy, q, 6);
    for (const sql of sqls) {
      const from = sql.search(/\bc as \(/);
      expect(from).toBeGreaterThan(-1);
      const arms = sql.slice(from + 6, sql.indexOf("best as")).split(" union all ");
      for (const arm of arms) {
        // The exact cite is an equality probe; every other arm stops at a limit, and a cite walk
        // reads rule_nodes_cite in its own order.
        if (/lower\(n\.cite\) = any/.test(arm)) continue;
        expect(arm).toMatch(/limit \$\d+\)/);
        if (/lower\(n\.cite\) like/.test(arm)) expect(arm).toContain("order by lower(n.cite) using ~<~");
        // A heading probe is ordered, so the planner costs every match and never starts a sequential
        // scan that expects to stop early (388 ms for "WAC" on 240,550 rows without it).
        if (/n\.heading/.test(arm)) expect(arm).toContain("order by n.sort_key");
        // A whole-table filing probe runs only when the newest filings hold too few matches.
        if (/from core\.rule_filings\b/.test(arm) && !/document_number = \$/.test(arm)) expect(arm).toContain("(select count(*) from recent");
      }
    }
  });

  it("reads a word of two letters as a whole word, never a prefix", async () => {
    const sqls: { sql: string; params: unknown[] }[] = [];
    const spy = { query: (sql: string, params: unknown[] = []) => (sqls.push({ sql, params }), web.query(sql, params)) } as unknown as ClientBase;
    await ruleSearch(spy, "wa", 6);
    expect(sqls.flatMap((x) => x.params).filter((p) => typeof p === "string" && p.includes("wa:*"))).toEqual([]);
  });

  it("finds a part with a subpart from its start", async () => {
    const rules = group(await search("9 CFR part 99"), "rules");
    expect(rules.some((r) => r.number === "9 CFR part 99 subpt. B")).toBe(true);
  });
});

describe("register filings (3d)", () => {
  it("names the number's own tokens in the document number's weight", () => {
    expect(filingNumber("WSR 26-24-076")).toEqual({ number: "26-24-076", tsquery: "'26':A & '-24':A & '-076':*A" });
    expect(filingNumber("2026-25505")?.tsquery).toBe("'2026':A & '-25505':*A");
    expect(filingNumber("minimum wage")).toBeNull();
  });

  it.each(["WSR 26-24-076", "26-24-076"])("puts filing 26-24-076 first for %s", async (q) => {
    expect(group(await search(q), "rules")[0]?.number).toBe("26-24-076");
  });

  it("lists an issue's filings for WSR 26-24", async () => {
    const numbers = group(await search("WSR 26-24"), "rules").map((r) => r.number);
    expect(numbers).toEqual(expect.arrayContaining(["26-24-076", "26-24-081"]));
  });

  it("finds a Federal Register document number", async () => {
    expect(group(await search("2026-25505"), "rules")[0]?.number).toBe("2026-25505");
  });

  it("lets the text index decide, not the whole phrase", async () => {
    // "overtime minimum" never appears as written in the filing's title.
    expect(group(await search("overtime minimum"), "rules").some((r) => r.number === "26-24-076")).toBe(true);
  });

  it("takes the newest filings, whatever the table's order (K-1026 review)", async () => {
    const found = await withTx((cl) => ruleSearch(cl, OLDWORD, 6));
    expect(found.items[0]?.title).toBe(`New ${OLDWORD} limits`);
    // Then the newest of the older ones, in date order.
    expect(found.items.slice(1, 3).map((i) => i.title)).toEqual(["Older notice 420", "Older notice 419"]);
    // The rules list can show the same filings, in their own jurisdiction.
    expect(found.more).toBe(`/rules?state=us&title=${OLDWORD}`);
  });

  it("links no rules list for a number the list cannot find", async () => {
    expect((await withTx((cl) => ruleSearch(cl, "WSR 26-24-076", 6))).more).toBeNull();
  });

  it("shows code sections beside filings when both match", async () => {
    expect(splitRuleRows(6, 1, 6)).toEqual({ filings: 5, nodes: 1 });
    expect(splitRuleRows(6, 6, 6)).toEqual({ filings: 3, nodes: 3 });
    expect(splitRuleRows(1, 6, 6)).toEqual({ filings: 1, nodes: 5 });
    const rules = group(await search(WORD), "rules");
    expect(rules.length).toBe(6);
    expect(rules.some((r) => r.href.startsWith("/rules/filings/"))).toBe(true);
    expect(rules.some((r) => r.href.startsWith("/rules/wa/WAC-296-129"))).toBe(true);
  });
});

describe("lobbying (3e, 3h)", () => {
  it("offers a stored issue on the lobbying page", async () => {
    const lobbying = group(await search(`taxation of ${WORD}`), "lobbying");
    // The issue was read from the newest period (2026), so the link names it: the page's own
    // default can be an older, complete period without it.
    expect(lobbying[0]).toMatchObject({ title: `Taxation of ${WORD}s`, href: `/lobbying?j=${LOBBY_ABBR}&period=2026&issue=ZTX` });
    // Only the newest period's labels count.
    expect(group(await search("Old label"), "lobbying").some((i) => i.href.includes(`j=${LOBBY_ABBR}&`))).toBe(false);
  });

  it("reads nothing for fewer than three letters: the name indexes need a trigram", async () => {
    let asked = 0;
    const spy = { query: (...a: unknown[]) => ((asked += 1), (web.query as (...b: unknown[]) => unknown)(...a)) } as unknown as ClientBase;
    expect(await searchLobbying(spy, "wa", 5)).toEqual([]);
    expect(asked).toBe(0);
  });

  it("links the lobbying list only to a list that shows the match again", async () => {
    const issue = (await search(`taxation of ${WORD}`)).find((g) => g.kind === "lobbying");
    expect(issue?.more).toBe(`/lobbying?j=${LOBBY_ABBR}&period=2026&issue=ZTX`);
    // An organization that has a reporting period opens that place and period, named like the text.
    await c.query(
      `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, basis, reports, filers, bills)
       values ($1, $2, '2025-01-01', '2025-12-31', $3, 'state-reports', 1, 1, 0)`,
      [ORG, LOBBY_J, `${WORD} Holdings`],
    );
    try {
      const rows = await withTx((cl) => searchLobbying(cl, `${WORD} hold`, 5));
      expect(rows.find((r) => r.kind === "org")?.listHref).toBe(`/lobbying?j=${LOBBY_ABBR}&period=2025&q=${WORD}+hold`);
    } finally {
      await c.query(`delete from core.lobby_org_periods where org_id = $1`, [ORG]);
    }
    // A group with no such list has no link.
    const html = renderToStaticMarkup(
      createElement(SeeAll, { state: { q: "x" }, groups: [{ kind: "lobbying", label: "Lobbying", items: [{ kind: "lobbying", id: "f", href: "/", title: "x", context: "" }] }], onClose: () => undefined }),
    );
    expect(html).not.toContain("/lobbying");
  });

  it("puts Lobbying straight after Bills for an organization whose name starts with the text", async () => {
    const kinds = (await search(WORD)).map((g) => g.kind);
    expect(kinds.filter((k) => k !== "bills")[0]).toBe("lobbying");
    expect(kinds.indexOf("lobbying")).toBeLessThan(kinds.indexOf("rules"));
  });

  it("keeps Lobbying last otherwise", async () => {
    const kinds = (await search(`${WORD} filing`)).map((g) => g.kind);
    if (kinds.includes("lobbying")) expect(kinds.at(-1)).toBe("lobbying");
  });
});

describe("pages (3f)", () => {
  it("links only pages that exist", () => {
    const app = join(__dirname, "..", "app");
    for (const p of SITE_PAGES) {
      expect(existsSync(join(app, "(public)", p.href, "page.tsx")) || existsSync(join(app, "(public)", p.href, "(index)", "page.tsx")), p.href).toBe(true);
      if (p.workspacePath) expect(existsSync(join(app, "w", "[ws]", p.workspacePath, "page.tsx")), p.workspacePath).toBe(true);
    }
  });

  it("matches a name or a plain word at a word start", () => {
    expect(pageItems("lobby").items.map((i) => i.id)).toContain("lobbying");
    expect(pageItems("regulations").items.map((i) => i.id)).toEqual(["rules"]);
    expect(pageItems("obbying").items).toEqual([]);
    expect(pageItems("statutes and codes")).toMatchObject({ exact: true, items: [{ id: "law" }] });
  });

  it("links the workspace's own version where one exists", () => {
    const topics = pageItems("topic comparison").items[0]!;
    expect(resultHref(topics, "/w/acme")).toBe("/w/acme/insights/topics");
    expect(resultHref(pageItems("connections").items[0]!, "/w/acme")).toBe("/connections");
  });

  it("comes after Bills, and first for a page's exact name", async () => {
    const exact = await search("Connections");
    expect(exact[0]?.kind).toBe("pages");
    const kinds = (await search("hearings")).map((g) => g.kind);
    expect(kinds).toContain("pages");
    expect(kinds.indexOf("pages")).toBe(kinds.includes("bills") ? kinds.indexOf("bills") + 1 : 0);
  });
});

describe("see-all links (3g)", () => {
  it("adds Lobbying and puts every link on one wrapping row", () => {
    const kinds: SearchGroup["kind"][] = ["bills", "legislators", "statutes", "orders", "rules", "lobbying"];
    const more: Partial<Record<SearchGroup["kind"], string>> = { rules: "/rules?state=us&title=boeing%20co", lobbying: "/lobbying?j=us&period=2026-q3&q=boeing+co" };
    const groups = kinds.map((kind): SearchGroup => ({ kind, label: kind, items: [{ kind, id: "1", href: "/", title: "x", context: "" }], ...(more[kind] ? { more: more[kind] } : {}) }));
    const html = renderToStaticMarkup(createElement(SeeAll, { state: { q: "boeing co" }, groups, onClose: () => undefined }));
    expect(html.match(/<p /g)).toHaveLength(1);
    expect(html).toContain('class="search-note search-more"');
    expect(html).toContain('href="/lobbying?j=us&amp;period=2026-q3&amp;q=boeing+co"');
    expect(html.match(/<a /g)).toHaveLength(6);
  });
});

describe("statutes (3a)", () => {
  it("reads heading matches from a materialized CTE with no limit inside, so a rare word uses the heading index (K-1226)", async () => {
    const sqls: string[] = [];
    const spy = { query: (sql: string, params?: unknown[]) => (sqls.push(sql), web.query(sql, params)) } as unknown as ClientBase;
    for (const state of [undefined, "wa"]) {
      sqls.length = 0;
      const found = await statuteItems(spy, `aircraft ${WORD}`, state);
      expect(found.some((i) => i.number === STATUTE)).toBe(true);
      const hits = sqls.at(-1)!;
      const heads = /with heads as materialized \(([\s\S]*?)\n {5}\),/.exec(hits)?.[1];
      expect(heads).toContain("to_tsvector('simple', heading) @@ to_tsquery('simple', $4)");
      // A limit in the same select makes the planner read every section to find a rare word.
      expect(heads).not.toMatch(/\blimit\b/);
      expect(hits).toMatch(/from heads limit \$3\)/);
    }
  });

  it("still finds a section by its number, which reads no headings", async () => {
    const sqls: string[] = [];
    const spy = { query: (sql: string, params?: unknown[]) => (sqls.push(sql), web.query(sql, params)) } as unknown as ClientBase;
    const found = await statuteItems(spy, STATUTE.split(" ")[1]!);
    expect(found.some((i) => i.number === STATUTE)).toBe(true);
    expect(sqls.at(-1)).not.toContain("heads");
  });
});

describe("groups on one connection (3b)", () => {
  /** A client that counts what it sends and can make one group's statement fail on the server. */
  function counting(fail?: RegExp) {
    const sent: string[] = [];
    const client = {
      query: (sql: string, params?: unknown[]) => {
        sent.push(sql);
        return web.query(fail?.test(sql) ? "select 1 / 0" : sql, fail?.test(sql) ? undefined : params);
      },
    } as unknown as ClientBase;
    return { sent, client };
  }

  it("loses only the failed group, and names it without the query", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => undefined);
    try {
      const { client } = counting(/core\.statute_nodes/);
      const groups = await search(WORD, client);
      expect(group(groups, "statutes")).toEqual([]);
      expect(group(groups, "rules").length).toBeGreaterThan(0);
      expect(group(groups, "lobbying").length).toBeGreaterThan(0);
      const logged = errors.mock.calls.map((a) => a.join(" "));
      expect(logged).toEqual([expect.stringContaining("search_statutes")]);
      expect(logged[0]).not.toMatch(/select|statute_nodes/i);
    } finally {
      errors.mockRestore();
    }
  });

  it("sends one savepoint statement per group that reads, with the last release in it", async () => {
    const { sent, client } = counting();
    await search(WORD, client);
    const saves = sent.filter((s) => /savepoint/.test(s));
    // No release goes out on its own: it rides with the next group's savepoint.
    expect(sent.filter((s) => /^release savepoint \w+$/.test(s))).toEqual([]);
    expect(saves[0]).toMatch(/^savepoint search_\w+$/);
    for (const s of saves.slice(1)) expect(s).toMatch(/^release savepoint search_\w+; savepoint search_\w+$/);
    // Every savepoint is followed by its group's own read before the next one.
    sent.forEach((s, i) => {
      if (/savepoint/.test(s)) expect(sent[i + 1] ?? "").not.toMatch(/savepoint/);
    });
    // For this text: the timeout, then bills, people, committees, orders, statutes (codes and
    // nodes), rules (filings and nodes), agencies and lobbying: 8 groups' savepoints and 10 reads,
    // where the old savepoint, read, release took 8 more.
    // Votes and hearings send nothing when no bill or committee matched, so they cost nothing.
    expect(saves.length).toBe(8);
    expect(sent.length).toBe(1 + saves.length + 10);
  });
});
