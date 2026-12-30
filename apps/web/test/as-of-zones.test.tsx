// Source lines in each legislature's own zone, and "Not current" per source (UI test 2026-11-25,
// N-03, F-26, N-09; docs/decisions/0114-source-times-and-stale-sources.md).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { PanelSource } from "@/components/Dashboard";
import { SummaryPanel } from "@/components/DashboardPanels";
import { LegislatureTable } from "@/components/NationalMap";
import { behindFor, StatePanel } from "@/components/map/KestrelMap";
import { SourceLine } from "@/components/SourceLine";
import { legislatures, type Legislature, type Panel } from "@/lib/data/dashboards";
import { memberById } from "@/lib/data/people";
import { committeeById } from "@/lib/data/public";
import { directoryPage, parseDirectory } from "@/lib/data/directory";
import { ACROSS_LEGISLATURES_ZONE, sharedZone } from "@/lib/format";
import { NotCurrent } from "@/components/NotCurrent";
import { behindAmong } from "@/lib/sources";
import { admin, tag, webClient } from "./fixtures";

const EAST = "America/New_York";

/** The words a reader sees, without the markup. */
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'");

describe("the zone of a source line", () => {
  it("uses one legislature's zone, and Washington's for rows from several, even in one zone", () => {
    const us = { legislature: "us", timeZone: EAST };
    // Many rows from one legislature: its own zone.
    expect(sharedZone([us, us, null, { legislature: null, timeZone: "America/Chicago" }])).toBe(EAST);
    // Two legislatures that share a zone are still several (Ohio and Pennsylvania).
    expect(sharedZone([{ legislature: "oh", timeZone: EAST }, { legislature: "pa", timeZone: EAST }])).toBe(
      ACROSS_LEGISLATURES_ZONE,
    );
    expect(sharedZone([us, { legislature: "tx", timeZone: "America/Chicago" }])).toBe(ACROSS_LEGISLATURES_ZONE);
    expect(sharedZone([])).toBe("America/Los_Angeles");
    expect(sharedZone([{ legislature: "us", timeZone: null }])).toBe(ACROSS_LEGISLATURES_ZONE);
  });

  it("prints a Congress source line in Eastern time", () => {
    const html = renderToStaticMarkup(
      <SourceLine sources={[{ adapter: "govinfo-billstatus", asOf: "2026-11-25T14:05:00Z" }]} timeZone={EAST} />,
    );
    expect(html).toContain("As of Nov 25, 2026, 9:05 AM EST, from govinfo.");
  });

  it("prints a dashboard panel's sources and count time in its legislature's zone", () => {
    const panel = {
      sources: [{ adapter: "govinfo-billstatus", asOf: "2026-11-25T14:05:00Z" }],
      computedAt: new Date("2026-11-25T15:00:00Z"),
      timeZone: EAST,
    } as unknown as Panel;
    expect(renderToStaticMarkup(<PanelSource panel={panel} />)).toContain(
      "<span>As of Nov 25, 2026, 9:05 AM EST, from govinfo. </span>Counted Nov 25, 2026, 10:00 AM EST.",
    );
  });
});

describe("not current, per source", () => {
  const behind = [
    { adapter: "us-votes", lastSuccess: "2026-11-24T23:00:00Z" },
    { adapter: "openstates", lastSuccess: null },
  ];

  it("names each behind source with its own last read, in one phrase", () => {
    expect(renderToStaticMarkup(<NotCurrent behind={[]} timeZone={EAST} />)).toBe("");
    expect(text(renderToStaticMarkup(<NotCurrent behind={behind} timeZone={EAST} />))).toBe(
      "Not current: House Clerk and Senate roll calls, last read Nov 24, 2026, 6:00 PM EST; Open States, no successful read on record.",
    );
  });

  it("counts only the sources a line cites", () => {
    expect(behindAmong(behind, [{ adapter: "govinfo-billstatus" }, { adapter: "us-votes" }])).toEqual([behind[0]]);
    expect(behindAmong(behind, [{ adapter: "govinfo-billstatus" }])).toEqual([]);
    expect(behindAmong(undefined, [{ adapter: "us-votes" }])).toEqual([]);
  });

  const congress: Legislature = {
    abbr: "us",
    reasons: {},
    name: "United States",
    title: "Congress",
    kind: "federal",
    sessionName: "119th Congress",
    computedAt: new Date("2026-11-25T15:00:00Z"),
    sources: [
      { adapter: "govinfo-billstatus", asOf: "2026-11-25T14:05:00Z" },
      { adapter: "us-votes", asOf: "2026-11-24T23:00:00Z" },
    ],
    timeZone: EAST,
    notCurrent: [{ adapter: "us-votes", lastSuccess: "2026-11-24T23:00:00Z" }],
    figures: {},
    chambers: [],
    makeup: {
      computedAt: new Date("2026-11-25T15:00:00Z"),
      sources: [{ adapter: "congress-legislators", asOf: "2026-11-25T12:00:00Z" }],
      notCurrent: [],
    },
    representation: {},
    senators: [],
  };

  it("the dashboards table names the behind source and its time beside the newest read", () => {
    const html = renderToStaticMarkup(<LegislatureTable rows={[congress]} sort="name" dir="asc" />);
    const bills = text(html.match(/<tr data-abbr="us">([\s\S]*?)<\/tr>/)![1]!);
    const seats = text(html.match(/<tr data-seats-abbr="us">([\s\S]*?)<\/tr>/)![1]!);
    expect(bills).toContain(
      "Not current: House Clerk and Senate roll calls, last read Nov 24, 2026, 6:00 PM EST. govinfo, as of Nov 25, 2026, 9:05 AM EST",
    );
    expect(html).toContain('<strong class="not-current">Not current: ');
    expect(bills).not.toContain("PST");
    // The seats view cites the roster, which is current.
    expect(seats).not.toContain("Not current");
    expect(seats).toContain("The congress-legislators project, as of Nov 25, 2026, 7:00 AM EST");
  });

  it("the state page uses the same phrase, for its own sources only", () => {
    const panel = (notCurrent: unknown[]) =>
      ({
        panel: "summary",
        sources: congress.sources,
        computedAt: congress.computedAt,
        timeZone: EAST,
        facts: { notCurrent },
        figures: [],
      }) as unknown as Panel;
    const html = renderToStaticMarkup(
      <SummaryPanel
        panel={panel([...congress.notCurrent, { adapter: "wa-governor-eo", lastSuccess: null }])}
        chambers={[]}
      />,
    );
    const line = html.match(/<p class="source" data-not-current="">([\s\S]*?)<\/p>/)?.[1] ?? "";
    expect(text(line)).toBe("Not current: House Clerk and Senate roll calls, last read Nov 24, 2026, 6:00 PM EST.");
    expect(html).not.toContain("Out of date");
    expect(html).not.toContain("Governor");
    const fresh = renderToStaticMarkup(
      <SummaryPanel panel={panel([{ adapter: "wa-governor-eo", lastSuccess: null }])} chambers={[]} />,
    );
    expect(fresh).not.toContain("Not current");
  });

  // Bills behind, roster current.
  const oregon: Legislature = {
    ...congress,
    abbr: "or",
    name: "Oregon",
    notCurrent: [{ adapter: "openstates", lastSuccess: "2026-11-20T18:00:00Z" }],
    makeup: {
      computedAt: new Date("2026-11-25T15:00:00Z"),
      sources: [{ adapter: "openstates-people", asOf: "2026-11-25T12:00:00Z" }],
      notCurrent: [],
    },
  };

  it("the map's seat modes read the roster's freshness, its bill modes the bills'", () => {
    expect(behindFor(oregon, "legislators")).toEqual([]);
    expect(behindFor(oregon, "representation")).toEqual([]);
    expect(behindFor(oregon, "bills")).toEqual(oregon.notCurrent);
    const rosterBehind = { ...oregon, makeup: { ...oregon.makeup!, notCurrent: [{ adapter: "openstates-people", lastSuccess: null }] } };
    expect(behindFor(rosterBehind, "legislators")).toEqual(rosterBehind.makeup.notCurrent);
  });

  it("the map's state panel in Legislators mode marks the roster by the roster and the bills by the bills", () => {
    const html = renderToStaticMarkup(<StatePanel l={oregon} mode="legislators" chamber="lower" />);
    expect(html).not.toContain('data-not-current="roster"');
    // The bill figures still say their own source is behind, beside the figures.
    const bills = html.match(/<p class="not-current" data-not-current="bills">([\s\S]*?)<\/p>/)?.[1] ?? "";
    expect(text(bills)).toBe("Not current: Open States, last read Nov 20, 2026, 1:00 PM EST.");
    expect(html.indexOf('data-not-current="bills"')).toBeLessThan(html.indexOf("kmap-figures"));
    // The roster's own read is named.
    expect(text(html)).toContain("as of Nov 25, 2026, 7:00 AM EST");
    const roster = renderToStaticMarkup(
      <StatePanel
        l={{ ...oregon, notCurrent: [], makeup: { ...oregon.makeup!, notCurrent: [{ adapter: "openstates-people", lastSuccess: null }] } }}
        mode="legislators"
        chamber="lower"
      />,
    );
    expect(roster).toContain('data-not-current="roster"');
    expect(roster).not.toContain('data-not-current="bills"');
    // In a bill mode the roster is not cited.
    expect(renderToStaticMarkup(<StatePanel l={oregon} mode="bills" chamber="lower" />)).not.toContain(
      'data-not-current="roster"',
    );
  });
});

describe("the legislature's zone, read with the rows", () => {
  const t = tag();
  const jid = `ocd-jurisdiction/test:k87z-${t}/government`;
  const abbr = `z${t}`;
  const chamber = `k87z-${t}-lower`;
  let committeeId: string;
  let personId: string;
  let web: Client;

  beforeAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'territory', $2, $3, $4, 'Test Legislature')`,
        [jid, `Test ${t}`, abbr, EAST],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1, $2, 'lower', 'House of Representatives', 'Representative', 10)`,
        [chamber, jid],
      );
      committeeId = (
        await c.query<{ id: string }>(
          `insert into core.committees (jurisdiction_id, chamber_id, name, kind, classification)
           values ($1, $2, $3, 'fiscal', 'committee') returning id`,
          [jid, chamber, `Finance ${t}`],
        )
      ).rows[0]!.id;
      personId = (
        await c.query<{ id: string }>(
          `insert into core.people (full_name, sort_name) values ($1, $1) returning id`,
          [`Pat Test k${t}`],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Democratic', '2025-01-03')`,
        [personId, chamber],
      );
      // The job lists every adapter behind for the legislature; the summary panel reads only
      // openstates, so the governor's order list must not mark it.
      await c.query(
        `insert into ml.dashboard_panels (scope, panel, jurisdiction_id, computed_at, sources, facts)
         values ($1, 'summary', $2, '2026-11-25 15:00Z', $3, $4)`,
        [
          abbr,
          jid,
          JSON.stringify([{ adapter: "openstates", asOf: "2026-11-25T14:00:00Z" }]),
          JSON.stringify({
            notCurrent: [
              { adapter: "wa-governor-eo", lastSuccess: "2026-11-01T00:00:00Z" },
              { adapter: "openstates", lastSuccess: "2026-11-25T14:00:00Z" },
            ],
          }),
        ],
      );
    } finally {
      await c.end();
    }
    web = await webClient();
  });

  afterAll(async () => {
    await web?.end();
    const c = await admin();
    try {
      await c.query("delete from ml.dashboard_panels where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.person_roles where person_id = $1", [personId]);
      await c.query("delete from core.people where id = $1", [personId]);
      await c.query("delete from core.committees where id = $1", [committeeId]);
      await c.query("delete from core.chambers where id = $1", [chamber]);
      await c.query("delete from core.jurisdictions where id = $1", [jid]);
    } finally {
      await c.end();
    }
  });

  it("committees and members carry their legislature's zone", async () => {
    expect((await committeeById(web, committeeId))?.timeZone).toBe(EAST);
    expect((await memberById(web, personId))?.timeZone).toBe(EAST);
  });

  it("the directory carries each member's legislature zone, for a name search with no filter", async () => {
    // The k keeps the tag a name word: an all-digit tag (about 1 run in 40) is read as a district number.
    const page = await directoryPage(web, parseDirectory({ q: `Pat Test k${t}` }));
    expect(page.legs).toEqual([]);
    expect(page.rows.map((r) => [r.abbr, r.timeZone])).toEqual([[abbr, EAST]]);
    expect(sharedZone(page.rows.map((r) => ({ legislature: r.abbr, timeZone: r.timeZone })))).toBe(EAST);
  });

  it("the national list carries each legislature's zone and only the behind sources it cites", async () => {
    const { states } = await legislatures(web);
    const row = states.find((l) => l.abbr === abbr)!;
    expect(row.timeZone).toBe(EAST);
    expect(row.notCurrent).toEqual([{ adapter: "openstates", lastSuccess: "2026-11-25T14:00:00Z" }]);
  });
});

// Components that hand a zone to a source line. A call in a page or component that leaves the zone
// out prints Washington's time on another legislature's page (N-03).
const ZONED = [
  "SourceLine",
  "VotePanel",
  "VersionDiff",
  "VoteRecord",
  "BillText",
  "PlainSummaryBox",
  "DetailedSummaryBox",
  "RelatedBillsBox",
  "PolicySpread",
  "SynthesisBox",
  "LengthPanel",
  "SummaryLengthsBox",
];

/** The opening tag of each `<name ...>` call, braces matched so an arrow or a `>` inside an
 * attribute's expression does not end it. */
function openingTags(text: string, name: string): string[] {
  const out: string[] = [];
  for (const m of text.matchAll(new RegExp(`<${name}\\b`, "g"))) {
    let depth = 0;
    let i = m.index! + m[0].length;
    for (; i < text.length; i++) {
      const ch = text[i];
      if (ch === "{") depth++;
      else if (ch === "}") depth--;
      else if (ch === ">" && depth === 0) break;
    }
    out.push(text.slice(m.index!, i + 1));
  }
  return out;
}

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx$/.test(name) && !/\.test\.tsx$/.test(name) ? [path] : [];
  });
}

describe("every source line states its zone", () => {
  it("passes timeZone on every call in app/ and components/", () => {
    const root = fileURLToPath(new URL("../", import.meta.url));
    const missing: string[] = [];
    for (const file of [...sources(join(root, "app")), ...sources(join(root, "components"))]) {
      const text = readFileSync(file, "utf8");
      for (const name of ZONED) {
        for (const tagText of openingTags(text, name)) {
          if (!/\btimeZone=/.test(tagText)) missing.push(`${file.slice(root.length)}: <${name}`);
        }
      }
    }
    expect(missing).toEqual([]);
  });
});
