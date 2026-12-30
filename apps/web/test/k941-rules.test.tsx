// K-941 (decision 0842): the rules pages render from seeded rows; junk ids 404 with no read; a
// jurisdiction with no rules loaded says so; open and closed comment periods turn on the Pacific
// calendar day, not UTC; statute and bill pages link both ways; search finds rules and agencies;
// calendar links serve ICS; and every page uses at most three shared-read lookups.
import type { Client } from "pg";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const rec = vi.hoisted(() => ({ keys: [] as unknown[][] }));
vi.mock("@/lib/cache", async (orig) => {
  const actual = await orig<typeof import("@/lib/cache")>();
  return {
    ...actual,
    sharedRead: ((key: readonly unknown[], read: (c: unknown) => Promise<unknown>, opts?: unknown) => {
      rec.keys.push([...key]);
      return (actual.sharedRead as (...a: unknown[]) => Promise<unknown>)(key, read, opts);
    }) as typeof actual.sharedRead,
  };
});
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  permanentRedirect: (to: string) => {
    throw new Error(`permanentRedirect ${to}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/rules",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/headers", () => ({ cookies: () => ({ get: () => undefined }), headers: async () => new Headers() }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

import RulesIndexPage from "@/app/(public)/rules/page";
import RuleStatePage from "@/app/(public)/rules/[state]/page";
import RuleNodePage from "@/app/(public)/rules/[state]/[cite]/page";
import RuleFilingPage, { generateMetadata as filingMetadata } from "@/app/(public)/rules/filings/[id]/page";
import RuleAgencyPage from "@/app/(public)/rules/agencies/[id]/page";
import { GET as BillRulesApi } from "@/app/(public)/rules/api/bill/[id]/route";
import { GET as RuleIcs } from "@/app/(public)/rules/filings/[id]/ics/route";
import StatutePage from "@/app/(public)/law/[state]/[cite]/page";
import { RulesForBill } from "@/components/rules/RulesForBill";
import { RuleText, SectionsChangedTable } from "@/components/rules/RuleParts";
import { searchAll } from "@/lib/data/search";
import { loadRulesIndex, queryFilings } from "@/lib/data/rules";
import { statutePath } from "@/lib/data/statutes";
import { ruleItems } from "@/lib/data/rulesSearch";
import { isPublic, isPublicPath, PUBLIC_ROUTES } from "@/lib/route";
import {
  buildRuleIcs,
  zonedTimeToUtc,
} from "@/lib/data/rulesIcs";
import {
  commentState,
  FILING_KINDS,
  isIncompleteRuleCode,
  kindInfo,
  kindShowsCode,
  localDay,
  naturalAgencyName,
  parseRuleCiteSlug,
  parseRulesFilters,
  ruleCiteSlug,
  rulePath,
} from "@/lib/data/rulesKinds";
import { admin, cleanup, tag, webClient, holdRulesIndex, RULES_INDEX_WAIT } from "./fixtures";

const t = tag();
const UUID = "01900000-0000-7000-8000-00000000f001";
const UNKNOWN_UUID = "01900000-0000-7000-8000-00000000ffff";
const STATUTE_CITE = "RCW 99.25.030";
const WA = "ocd-jurisdiction/country:us/state:wa/government";
// No other file may use this code. Browser tests pick j, q, x, y or z and a chance letter, and one of
// them once held "zy", which this was, so the delete below was refused (K-1054).
const RANDOM_ABBR = "bz";

type SP = Record<string, string | string[] | undefined>;
const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);
const sp = (q: SP = {}) => ({ searchParams: Promise.resolve(q) });
const params = <T,>(p: T) => ({ params: Promise.resolve(p) });

let c: Client;
let web: Client;
let runWac: string;
let runWsr: string;
let ag1: string;
let ag2: string;
let rm1: string;
let f1: string;
let f2: string;
let f3: string;
let f4: string;
let billId: string;
let sessionId: string;
let billPath: string;
let noneJurId: string;

const DOCS = ["26-13-106", "26-24-057", "26-24-033", "26-24-035"];

function setNow(iso: string) {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(iso));
}

beforeAll(async () => {
  c = await admin();
  await holdRulesIndex(c);
  web = await webClient();
  // Recover from an older failed run of this file.
  await c.query(
    `delete from core.rule_filings where jurisdiction_id = $1 and document_number = any($2::text[])`,
    [WA, DOCS],
  );
  await c.query(`delete from core.rule_texts where code = 'wac'`);
  await c.query(`delete from core.rule_statute_refs where code = 'wac'`);
  await c.query(`delete from core.rule_filing_sections where code = 'wac'`);
  await c.query(`delete from core.rule_nodes where code = 'wac'`);
  await c.query(`delete from core.rule_codes where code = 'wac'`);
  await c.query(
    `delete from core.agencies where jurisdiction_id = $1
        and normalized_name in ('department of agriculture', 'department of health')`,
    [WA],
  );
  await c.query(`delete from core.rule_statute_refs where statute_jurisdiction_id = $1 and statute_cite = $2`, [WA, STATUTE_CITE]);
  await c.query(`delete from core.statute_nodes where jurisdiction_id = $1 and cite = $2`, [WA, STATUTE_CITE]);
  await c.query(`delete from core.jurisdictions where abbr = $1`, [RANDOM_ABBR]);

  await c.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url, section_count, loaded_at)
     values ('wac', $1, 'Washington Administrative Code', 'WAC', 'wa-wac', 'America/Los_Angeles',
             'https://app.leg.wa.gov/wac/', 2, '2026-12-22T10:00:00Z')`,
    [WA],
  );
  runWac = (
    await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
       values ('wa-wac', $1, 'live', 'succeeded', '2026-12-22T10:00:00Z', 'test') returning id`,
      [WA],
    )
  ).rows[0]!.id;
  runWsr = (
    await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
       values ('wa-wsr', $1, 'live', 'succeeded', '2026-12-22T11:00:00Z', 'test') returning id`,
      [WA],
    )
  ).rows[0]!.id;
  ag1 = (
    await c.query<{ id: string }>(
      `insert into core.agencies (jurisdiction_id, name, normalized_name, code_titles, source_url, last_run_id)
       values ($1, 'Agriculture, Department of', 'department of agriculture', '{16}',
               'https://agr.wa.gov/rules', $2) returning id`,
      [WA, runWsr],
    )
  ).rows[0]!.id;
  ag2 = (
    await c.query<{ id: string }>(
      `insert into core.agencies (jurisdiction_id, name, normalized_name, code_titles, source_url, last_run_id)
       values ($1, 'Health, Department of', 'department of health', '{246}', null, $2) returning id`,
      [WA, runWsr],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, heading, status, disposition,
                                  source_url, official_url, depth, section_count, child_count, last_run_id)
     values
       ('wac', 'WAC 16', 'title', null, '0016', 'AGRICULTURE, DEPARTMENT OF', 'current', null,
        'https://app.leg.wa.gov/wac/default.aspx?cite=16', 'https://app.leg.wa.gov/wac/default.aspx?cite=16', 0, 2, 1, $1),
       ('wac', 'WAC 16-104', 'chapter', 'WAC 16', '0016-0104', 'SHELL EGGS—STANDARDS, GRADES AND WEIGHT CLASSES', 'current', null,
        'https://app.leg.wa.gov/wac/default.aspx?cite=16-104', 'https://app.leg.wa.gov/wac/default.aspx?cite=16-104', 1, 2, 2, $1),
       ('wac', 'WAC 16-104-150', 'section', 'WAC 16-104', '0016-0104-150', 'Terms descriptive of the air cell.', 'current', null,
        'https://app.leg.wa.gov/wac/default.aspx?cite=16-104-150', 'https://app.leg.wa.gov/wac/default.aspx?cite=16-104-150', 2, 0, 0, $1),
       ('wac', 'WAC 16-104-140', 'section', 'WAC 16-104', '0016-0104-140', 'Terms descriptive of the shell.', 'repealed',
        'Repealed by WSR 26-24-033, filed 11/23/26, effective 12/24/26.',
        'https://app.leg.wa.gov/wac/default.aspx?cite=16-104-140', 'https://app.leg.wa.gov/wac/default.aspx?cite=16-104-140', 2, 0, 0, $1)`,
    [runWac],
  );
  await c.query(
    `insert into core.rule_texts (code, cite, title, body, history, as_of, url, sha256, last_run_id)
     values ('wac', 'WAC 16-104-150', 'Terms descriptive of the air cell.',
             'The air cell is the space between the shell membranes.\n\nAuthority: RCW 99.25.030.',
             'Amended by WSR 26-24-033, filed 11/23/26, effective 12/24/26.',
             '2026-12-22', 'https://app.leg.wa.gov/wac/default.aspx?cite=16-104-150', decode('01','hex'), $1),
            ('wac', 'WAC 16-104-150', 'Terms descriptive of the air cell.',
             'The air cell is the space between the shell membranes.',
             null, '2025-01-01', 'https://app.leg.wa.gov/wac/default.aspx?cite=16-104-150', decode('00','hex'), $1),
            ('wac', 'WAC 16-104-140', 'Terms descriptive of the shell.', 'Old text.', null,
             '2024-01-01', 'https://app.leg.wa.gov/wac/default.aspx?cite=16-104-140', decode('02','hex'), $1)`,
    [runWac],
  );
  await c.query(
    `insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id, statute_cite, kind)
     values ('wac', 'WAC 16-104-150', $1, $2, 'authority')`,
    [WA, STATUTE_CITE],
  );
  await c.query(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth)
     values ($1, $2, 'section', null, '0099.0025.0030', 'Grape pest authority.', 'https://app.leg.wa.gov/rcw/99.25.030', 'https://app.leg.wa.gov/rcw/99.25.030', 0)`,
    [WA, STATUTE_CITE],
  );
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ('ocd-jurisdiction/test:k941none/government', 'city', 'Zz Ruleless', $1, 'America/Los_Angeles', 'None')`,
    [RANDOM_ABBR],
  );
  noneJurId = (await c.query<{ id: string }>("select id from core.jurisdictions where abbr = $1", [RANDOM_ABBR])).rows[0]!.id;

  sessionId = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, $2, $3, 'biennium', true, '2026-01-12') returning id`,
      [WA, `k941-${t}`, `Test session ${t}`],
    )
  ).rows[0]!.id;
  const bill = await c.query<{ id: string; identifier: string; bill_type: string; base_number: number }>(
    `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage,
                             introduced_on, content_hash, changed_at)
     values ($1, $2, 'HB', 941, 'HB 941', 'Concerning grape pest quarantines', 'introduced',
             '2026-01-12', decode('00','hex'), now()) returning id, identifier, bill_type, base_number`,
    [WA, sessionId],
  );
  billId = bill.rows[0]!.id;
  billPath = `/bills/wa/${`k941-${t}`}/hb-941`;

  rm1 = (
    await c.query<{ id: string }>(
      `insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage, stage_on, next_kind, next_on,
                                     first_filed_on, filing_count, last_run_id)
       values ($1, '26-13-106', $2, 'Chapter 16-483 WAC, Grape pest quarantine.', 'final', '2026-12-20',
               'effective', '2027-01-20', '2026-10-01', 3, $3) returning id`,
      [WA, ag1, runWsr],
    )
  ).rows[0]!.id;
  const filing = async (
    doc: string,
    kind: string,
    sourceKind: string,
    agency: string,
    rulemaking: string | null,
    title: string,
    summary: string | null,
    filed: string,
    published: string | null,
    comments: string | null,
    effective: string | null,
    prior: string[],
  ) =>
    (
      await c.query<{ id: string }>(
        `insert into core.rule_filings (jurisdiction_id, document_number, issue, kind, source_kind, agency_id,
              rulemaking_id, title, summary, filed_on, published_on, comments_close_on, effective_on,
              prior_numbers, source_url, source_key, content_hash, changed_at, last_run_id)
         values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::date, $11::date, $12::date, $13::date,
                 $14::text[], $15, $16, decode('00','hex'), now(), $17) returning id`,
        [
          WA,
          doc,
          published ? published.slice(0, 4).slice(2) + "-" + doc.split("-")[1] : null,
          kind,
          sourceKind,
          agency,
          rulemaking,
          title,
          summary,
          filed,
          published,
          comments,
          effective,
          prior,
          `https://lawfilesext.leg.wa.gov/law/wsr/2026/24/${doc}.htm`,
          `wa-wsr:${doc}`,
          runWsr,
        ],
      )
    ).rows[0]!.id;
  f1 = await filing(
    "26-13-106",
    "preproposal",
    "PREPROPOSAL STATEMENT OF INQUIRY",
    ag1,
    rm1,
    "Chapter 16-483 WAC, Grape pest quarantine.",
    "The department is considering a quarantine for grape pests.",
    "2026-10-01",
    "2026-10-07",
    null,
    null,
    [],
  );
  f2 = await filing(
    "26-24-057",
    "proposed",
    "PROPOSED RULES",
    ag1,
    rm1,
    "Chapter 16-483 WAC, Grape pest quarantine.",
    "Xiphinema index (dagger nematode) is a pest of grapes.",
    "2026-11-24",
    "2026-12-16",
    "2026-12-22",
    null,
    ["26-13-106"],
  );
  f3 = await filing(
    "26-24-033",
    "final",
    "PERMANENT RULES",
    ag1,
    rm1,
    "Chapter 16-483 WAC, Grape pest quarantine.",
    "The department adopts the quarantine.",
    "2026-12-20",
    "2026-12-16",
    null,
    "2027-01-20",
    ["26-24-057"],
  );
  f4 = await filing(
    "26-24-035",
    "expedited",
    "EXPEDITED RULES",
    ag2,
    null,
    "Expedited cost update.",
    "An expedited update to clinic fees.",
    "2026-11-20",
    "2026-11-20",
    "2026-12-21",
    null,
    [],
  );
  await c.query(
    `update core.rule_filings set intended_adoption_on = '2027-01-13' where id = $1`,
    [f2],
  );
  await c.query(
    `update core.rule_filings set issue = '26-24' where id = any($1::uuid[])`,
    [[f2, f3, f4]],
  );
  await c.query(
    `update core.rule_filings set issue = '26-13' where id = $1`,
    [f1],
  );
  await c.query(
    `insert into core.rule_filing_statutes (filing_id, jurisdiction_id, cite, kind, statute_node_id)
     values ($1, $2, $3, 'authority', (select id from core.statute_nodes where jurisdiction_id = $2 and cite = $3)),
            ($1, $2, 'RCW 99.25', 'implements', null)`,
    [f2, WA, STATUTE_CITE],
  );
  await c.query(
    `insert into core.rule_filing_sections (filing_id, code, cite, action, caption)
     values ($1, 'wac', 'WAC 16-104-150', 'amends', 'Terms descriptive of the air cell.'),
            ($1, 'wac', 'WAC 16-104-005', 'adds', 'New section.')`,
    [f2],
  );
  await c.query(
    `insert into core.rule_filing_sections (filing_id, code, cite, action, caption)
     values ($1, 'wac', 'WAC 16-104-150', 'amends', 'Terms descriptive of the air cell.'),
            ($1, 'wac', 'WAC 16-104-140', 'repeals', 'Terms descriptive of the shell.')`,
    [f3],
  );
  await c.query(
    `insert into core.rule_hearings (filing_id, ordinal, held_on, starts_at, place, link)
     values ($1, 1, '2026-12-22', '10:00', 'via Microsoft Teams conference call',
             'https://teams.microsoft.com/meet/2975729097237153')`,
    [f2],
  );
  await c.query(
    `insert into core.rule_filing_bills (filing_id, bill_id, cited, how)
     values ($1, $2, 'HB 941 (chapter 18, Laws of 2026)', 'session_law')`,
    [f2, billId],
  );
}, RULES_INDEX_WAIT);

afterAll(async () => {
  await c.query(`delete from core.rule_filings where jurisdiction_id = $1 and document_number = any($2::text[])`, [WA, DOCS]);
  await c.query(`delete from core.rulemakings where jurisdiction_id = $1 and key = '26-13-106'`, [WA]);
  await c.query(`delete from core.rule_texts where code = 'wac'`);
  await c.query(`delete from core.rule_statute_refs where code = 'wac'`);
  await c.query(`delete from core.rule_filing_sections where code = 'wac'`);
  await c.query(`delete from core.rule_nodes where code = 'wac'`);
  await c.query(`delete from core.rule_codes where code = 'wac'`);
  await c.query(`delete from core.agencies where id = any($1::uuid[])`, [[ag1, ag2]]);
  await c.query(`delete from core.rule_events where run_id = any($1::bigint[])`, [[runWac, runWsr]]);
  await c.query(`delete from ingest.runs where id = any($1::bigint[])`, [[runWac, runWsr]]);
  await c.query(`delete from core.rule_statute_refs where statute_jurisdiction_id = $1 and statute_cite = $2`, [WA, STATUTE_CITE]);
  await c.query(`delete from core.statute_nodes where jurisdiction_id = $1 and cite = $2`, [WA, STATUTE_CITE]);
  await c.query(`delete from core.rule_filing_bills where bill_id = $1`, [billId]);
  await c.query(`delete from core.bills where id = $1`, [billId]);
  await c.query(`delete from core.sessions where id = $1`, [sessionId]);
  await c.query(`delete from core.jurisdictions where id = $1`, [noneJurId]);
  await c.end();
  await web.end();
  await cleanup(t);
});

beforeEach(() => {
  rec.keys.length = 0;
  setNow("2026-12-23T02:00:00Z"); // Dec 22, 6:00 PM in Washington
});
afterEach(() => {
  vi.useRealTimers();
});

function section(markup: string, id: string): string {
  const from = markup.indexOf(`id="${id}"`);
  if (from < 0) return "";
  const end = markup.indexOf("<section", from + 10);
  return markup.slice(from, end < 0 ? markup.length : end);
}

describe("rule helpers and the Pacific date boundary", () => {
  it("names Washington's kinds with plain definitions", () => {
    expect(kindInfo("preproposal").code).toBe("CR-101");
    expect(kindInfo("proposed").code).toBe("CR-102");
    expect(kindInfo("final").code).toBe("CR-103");
    expect(kindInfo("expedited").code).toBe("CR-105");
    expect(kindInfo("emergency").code).toBe("CR-103E");
    for (const k of FILING_KINDS) {
      expect(kindInfo(k).label.length).toBeGreaterThan(4);
      expect(kindInfo(k).definition.length).toBeGreaterThan(20);
    }
  });

  it("uses federal action text without doubling the kind code", () => {
    expect(kindShowsCode("proposed", "wa", "Proposed rule.")).toBe(true);
    expect(kindShowsCode("proposed", "us", "Proposed rule.")).toBe(false);
    expect(kindShowsCode("final", "us", "Final rules and official interpretations.")).toBe(false);
    expect(kindShowsCode("withdrawal", "us", "Notice of withdrawal of proposed rule.")).toBe(true);
    expect(kindShowsCode("notice", "us", "Proposed interagency guidance.")).toBe(true);
  });

  it("turns the day at midnight Pacific, not UTC", () => {
    expect(localDay("America/Los_Angeles", new Date("2026-12-23T02:00:00Z"))).toBe("2026-12-22");
    expect(localDay("America/Los_Angeles", new Date("2026-12-23T08:30:00Z"))).toBe("2026-12-23");
    expect(commentState("2026-12-22", "2026-12-22")).toBe("open");
    expect(commentState("2026-12-22", "2026-12-23")).toBe("closed");
    expect(commentState(null, "2026-12-23")).toBe("none");
  });

  it("parses cite slugs and drops junk filters before they name a read", () => {
    expect(parseRuleCiteSlug("WAC-16-104-150")).toBe("WAC 16-104-150");
    expect(parseRuleCiteSlug("WAC 16-104-150")).toBe("WAC 16-104-150");
    expect(parseRuleCiteSlug("../../etc")).toBeNull();
    expect(parseRuleCiteSlug("WAC-")).toBeNull();
    expect(parseRuleCiteSlug("3-else")).toBeNull();
    expect(parseRuleCiteSlug("3-CFR-..")).toBeNull();
    expect(rulePath("wa", "WAC 16-104-150")).toBe("/rules/wa/WAC-16-104-150");
    const parsed = parseRulesFilters({
      state: "wa",
      agency: "not-a-uuid",
      stage: "nonsense",
      title: "  Grape   pest ",
      date: "2026-13-45",
    });
    expect(parsed.filters).toMatchObject({ state: "wa", agency: null, stage: null, title: "Grape pest", date: null });
    expect(parsed.errors.length).toBe(3);
  });

  it("round-trips the recorded CFR citations and links filing sections with the same encoder", () => {
    const cites = [
      "3 CFR",
      "3 CFR ch. I",
      "3 CFR part 100",
      "3 CFR part 101",
      "3 CFR part 102",
      "3 CFR part 103-199",
      "3 CFR 100.1",
      "3 CFR 101.1",
      "3 CFR 101.2",
      "3 CFR 101.4",
      "3 CFR 101.5",
      "3 CFR 101.6",
      "3 CFR 101.7",
      "3 CFR 101.8",
      "3 CFR 102.101",
      "3 CFR 102.102",
      "3 CFR 102.103",
      "3 CFR 102.104-102.109",
      "3 CFR 102.110",
      "3 CFR 102.111",
      "3 CFR 102.112-102.129",
      "3 CFR 102.130",
      "3 CFR 102.131-102.139",
      "3 CFR 102.140",
      "3 CFR 102.141-102.148",
      "3 CFR 102.149",
      "3 CFR 102.150",
      "3 CFR 102.151",
      "3 CFR 102.152-102.159",
      "3 CFR 102.160",
      "3 CFR 102.161-102.169",
      "3 CFR 102.170",
      "3 CFR 102.171-102.999",
    ];
    for (const cite of cites) {
      const slug = ruleCiteSlug(cite);
      expect(parseRuleCiteSlug(slug), cite).toBe(cite);
      expect(parseRuleCiteSlug(rulePath("us", cite).split("/").pop()!), cite).toBe(cite);
      expect(parseRuleCiteSlug(cite), cite).toBe(cite);
    }
    expect(rulePath("us", "3 CFR")).toBe("/rules/us/3-CFR");
    expect(rulePath("us", "3 CFR part 100")).toBe("/rules/us/3-CFR-part-100");
    expect(rulePath("us", "3 CFR 102.104-102.109")).toBe("/rules/us/3-CFR-102.104-102.109");
    const table = renderToStaticMarkup(
      <SectionsChangedTable
        filingId="f"
        abbr="us"
        sections={[
          {
            code: "cfr",
            short: "CFR",
            cite: "3 CFR part 100",
            action: "amends",
            caption: null,
            heading: "Standards of conduct",
            nodeExists: true,
          },
        ]}
      />,
    );
    expect(table).toContain('href="/rules/us/3-CFR-part-100"');
  });

  it("puts agency names in natural order only for the X, Department/Board/Office of shape", () => {
    expect(naturalAgencyName("Agriculture, Department of")).toBe("Department of Agriculture");
    expect(naturalAgencyName("Accountancy, Board of")).toBe("Board of Accountancy");
    expect(naturalAgencyName("Code Reviser, Office of the")).toBe("Office of the Code Reviser");
    expect(naturalAgencyName("Actuary, Office of the State")).toBe("Office of the State Actuary");
    expect(naturalAgencyName("Board of Osteopathic Medicine and Surgery")).toBe("Board of Osteopathic Medicine and Surgery");
    expect(naturalAgencyName("Geographic Names, Board on")).toBe("Geographic Names, Board on");
    expect(naturalAgencyName("Social and Health Services, Department of (General Provisions)")).toBe(
      "Department of Social and Health Services (General Provisions)",
    );
  });

  it("draws a section's paragraphs and tables as separate readable blocks", () => {
    const body = [
      "The air cell is the space between the shell membranes.",
      "Authority: RCW 99.25.030.",
      "Parameter | Class A | Class B",
      "Turbidity | 2 NTU | 5 NTU",
    ].join("\n");
    const page = renderToStaticMarkup(<RuleText body={body} />);
    expect(page).toContain("<p>The air cell is the space between the shell membranes.</p>");
    expect(page).toContain("<p>Authority: RCW 99.25.030.</p>");
    expect(page).toContain('<table class="t rules-text-table">');
    expect(page).toContain("<td>Parameter</td><td>Class A</td><td>Class B</td>");
    expect(page).toContain("<td>Turbidity</td><td>2 NTU</td><td>5 NTU</td>");
    expect(page).not.toContain("\\n");
  });

  it("builds calendar files for a hearing time and an all-day deadline", () => {
    expect(zonedTimeToUtc("2026-12-22", "10:00", "America/Los_Angeles").toISOString()).toBe("2026-12-22T18:00:00.000Z");
    const body = buildRuleIcs(
      { uid: "rule-comments-1", title: "Comments close", day: "2026-12-22", timeZone: "America/Los_Angeles" },
      { now: new Date("2026-12-01T00:00:00Z") },
    );
    expect(body).toContain("DTSTART;VALUE=DATE:20261222");
    expect(body).toContain("DTEND;VALUE=DATE:20261223");
    expect(body).toContain("UID:rule-comments-1@kestrel");
  });
});

describe("the rules index", () => {
  it("shows open comment periods, upcoming hearings, new filings, and source lines from seeded rows", async () => {
    const page = await html(RulesIndexPage(sp({ state: "wa" })));
    expect(rec.keys).toHaveLength(1);
    expect(rec.keys[0]![0]).toBe("rules-index");
    expect(page).toContain("Washington");
    expect(page).toContain("CR-101");
    expect(page).toContain("CR-102");
    const open = section(page, "open-comments");
    expect(open).toContain("26-24-057");
    expect(open).toContain("Dec 22, 2026");
    expect(open).not.toContain("26-24-035");
    expect(open).toContain("/rules/filings/" + f2 + "/ics?kind=comments");
    const hearings = section(page, "rule-hearings");
    expect(hearings).toContain("26-24-057");
    expect(hearings).toContain("10:00 AM");
    expect(hearings).toContain("via Microsoft Teams conference call");
    expect(hearings).toContain("/rules/filings/" + f2 + "/ics?kind=hearing&amp;n=1");
    const filings = section(page, "new-filings");
    for (const doc of DOCS) expect(filings).toContain(doc);
    expect(page).toContain("State Register files");
    expect(page).toContain("WAC files");
    expect(page).toContain("As of Dec 22, 2026");
  });

  it("closes a comment period once the Pacific calendar day has passed", async () => {
    vi.setSystemTime(new Date("2026-12-23T08:30:00Z")); // Dec 23, 12:30 AM in Washington
    const page = await html(RulesIndexPage(sp({ state: "wa" })));
    const open = section(page, "open-comments");
    expect(open).toContain("No open comment periods for Washington.");
    expect(open).not.toContain("Today");
    expect(open).not.toContain("2026-12-23");
  });

  it("puts agency, stage, title, and date filters in the address and applies them", async () => {
    const byAgency = await html(RulesIndexPage(sp({ state: "wa", agency: ag2 })));
    const filingsAgency = section(byAgency, "new-filings");
    expect(filingsAgency).toContain("26-24-035");
    expect(filingsAgency).not.toContain("26-24-057");
    expect(byAgency).toContain(`<option value="${ag2}" selected="">Department of Health</option>`);

    const byStage = await html(RulesIndexPage(sp({ state: "wa", stage: "proposed" })));
    expect(section(byStage, "new-filings")).toContain("26-24-057");
    expect(section(byStage, "new-filings")).not.toContain("26-24-035");

    const byTitle = await html(RulesIndexPage(sp({ state: "wa", title: "Grape pest" })));
    expect(section(byTitle, "new-filings")).toContain("26-24-057");
    expect(section(byTitle, "new-filings")).not.toContain("26-24-035");

    const byDate = await html(RulesIndexPage(sp({ state: "wa", date: "2026-10-01" })));
    expect(section(byDate, "new-filings")).toContain("26-13-106");
    expect(section(byDate, "new-filings")).not.toContain("26-24-057");
    for (const page of [byAgency, byStage, byTitle, byDate]) {
      expect(page.length).toBeGreaterThan(100);
      expect(rec.keys.every((k) => k[0] === "rules-index")).toBe(true);
    }
  });

  it("uses the generated filing search vector and the indexed filing order", async () => {
    const sqls: string[] = [];
    const fake = {
      query: async (sql: string) => {
        sqls.push(sql);
        return { rows: [] };
      },
    } as unknown as Parameters<typeof queryFilings>[0];
    await queryFilings(fake, WA, { state: "wa", agency: null, stage: null, title: "Grape pest", date: null, bill: null, page: 1 });
    const sql = sqls[0] ?? "";
    expect(sql).toContain("f.search @@ to_tsquery('english',");
    expect(sql).not.toContain("coalesce(f.title, '')");
    expect(sql).not.toContain("coalesce(f.summary, '')");
    expect(sql).toContain(
      "order by f.filed_on desc nulls last, f.published_on desc nulls last, f.document_number desc",
    );
  });

  it("says a jurisdiction with no rules loaded has none, and ignores junk query values", async () => {
    rec.keys.length = 0;
    const page = await html(RulesIndexPage(sp({ state: RANDOM_ABBR })));
    expect(page).toContain("has not loaded rules for Zz Ruleless yet");
    expect(rec.keys).toHaveLength(1);
    rec.keys.length = 0;
    const unknown = await html(RulesIndexPage(sp({ state: "vx" })));
    expect(unknown).toContain("does not cover that jurisdiction yet");
    const junk = await html(RulesIndexPage(sp({ state: "wa", agency: "bad", stage: "nope", date: "2026-99-99" })));
    expect(junk).toContain("is not a valid id");
    expect(rec.keys.every((k) => !k.includes("bad") && !k.includes("nope") && !k.includes("2026-99-99"))).toBe(true);
  });
});

describe("the code tree and section pages", () => {
  it("lists titles for a state and says when a jurisdiction has no rules loaded", async () => {
    const state = await html(RuleStatePage(params({ state: "wa" })));
    expect(rec.keys).toEqual([["rules-state", "wa"], ["rule-views", "wac", "", "outline"]]);
    expect(state).toContain("Washington Administrative Code");
    expect(state).toContain('href="/rules/wa/WAC-16"');
    expect(state).toContain("Department of Agriculture");
    expect(state).not.toContain("Today");
    const empty = await html(RuleStatePage(params({ state: RANDOM_ABBR })));
    expect(empty).toContain("has not loaded rules for Zz Ruleless yet");
    await expect(RuleStatePage(params({ state: "not-a-state" }))).rejects.toThrow("notFound");
    await expect(RuleStatePage(params({ state: "vx" }))).rejects.toThrow("notFound");
  });

  it("says that Washington's rules are incomplete, and only Washington's (K-1043)", async () => {
    expect(isIncompleteRuleCode("wac")).toBe(true);
    expect(isIncompleteRuleCode("cfr")).toBe(false);
    const root = await html(RuleStatePage(params({ state: "wa" })));
    expect(root).toContain("This copy is incomplete: some chapters are missing.");
    const list = await html(RulesIndexPage(sp({ state: "wa" })));
    expect(list.match(/Incomplete: some chapters are missing\./g)).toHaveLength(1);
  });

  it("renders a title, a chapter, and a section with text, history, authority, and filings", async () => {
    const title = await html(RuleNodePage({ ...params({ state: "wa", cite: "WAC-16" }), ...sp() }));
    expect(title).toContain('href="/rules/wa/WAC-16-104"');
    const chapter = await html(RuleNodePage({ ...params({ state: "wa", cite: "WAC-16-104" }), ...sp() }));
    expect(chapter).toContain('href="/rules/wa/WAC-16-104-150"');
    expect(chapter).toContain('href="/rules/wa/WAC-16-104-140"');
    expect(chapter).toContain("Repealed by WSR 26-24-033");
    const sectionPage = await html(RuleNodePage({ ...params({ state: "wa", cite: "WAC-16-104-150" }), ...sp() }));
    expect(sectionPage).toContain("The air cell is the space between the shell membranes.");
    expect(sectionPage).toContain("Amended by WSR 26-24-033");
    expect(sectionPage).toContain(`/law/wa/RCW-99.25.030`);
    expect(sectionPage).toContain(`/rules/filings/${f2}`);
    expect(sectionPage).toContain(`/rules/filings/${f3}`);
    expect(sectionPage).toContain("CR-102");
    expect(sectionPage).toContain("WAC files");
  });

  it("404s junk and unknown rule cites with no read for a junk one", async () => {
    for (const cite of ["not a cite", "WAC-", "../../etc"]) {
      rec.keys.length = 0;
      await expect(RuleNodePage({ ...params({ state: "wa", cite }), ...sp() })).rejects.toThrow("notFound");
      expect(rec.keys).toEqual([]);
    }
    rec.keys.length = 0;
    await expect(RuleNodePage({ ...params({ state: "wa", cite: "WAC-99-999" }), ...sp() })).rejects.toThrow("notFound");
    expect(rec.keys).toHaveLength(1);
  });
});

describe("a filing page, its comments, and its calendar", () => {
  it("renders the stage line, summary, open deadline, hearing, sections, authority, and bills", async () => {
    const page = await html(RuleFilingPage(params({ id: f2 })));
    expect(rec.keys).toHaveLength(1);
    expect(page).toContain("CR-101");
    expect(page).toContain("CR-102");
    expect(page).toContain("CR-103");
    expect(page).toContain("Oct 1, 2026");
    expect(page).toContain("Nov 24, 2026");
    expect(page).toContain("Dec 20, 2026");
    expect(page).toContain("Xiphinema index (dagger nematode) is a pest of grapes.");
    expect(page).toContain("Comments close Dec 22, 2026");
    expect(page).toContain("https://lawfilesext.leg.wa.gov/law/wsr/2026/24/26-24-057.htm");
    expect(page).toContain("10:00 AM");
    expect(page).toContain("via Microsoft Teams conference call");
    expect(page).toContain(`/rules/filings/${f2}/ics?kind=hearing&amp;n=1`);
    expect(page).toContain(`/rules/filings/${f2}/ics?kind=comments`);
    expect(page).toContain('href="/rules/wa/WAC-16-104-150"');
    expect(page).toContain('href="/law/wa/RCW-99.25.030"');
    expect(page).toContain(`href="${billPath}"`);
    expect(page).toContain("State Register files");
  });

  it("turns from open to closed at the Pacific midnight boundary", async () => {
    const open = await html(RuleFilingPage(params({ id: f2 })));
    expect(open).toContain("Comments close Dec 22, 2026");
    vi.setSystemTime(new Date("2026-12-23T08:30:00Z"));
    const closed = await html(RuleFilingPage(params({ id: f2 })));
    expect(closed).toContain("Comments closed Dec 22, 2026");
    expect(closed).not.toContain("Comments close Dec 22, 2026");
    const closedEarlier = await html(RuleFilingPage(params({ id: f4 })));
    expect(closedEarlier).toContain("Comments closed Dec 21, 2026");
  });

  it("404s a junk or unknown filing id; junk reads nothing", async () => {
    rec.keys.length = 0;
    await expect(RuleFilingPage(params({ id: "not-a-uuid" }))).rejects.toThrow("notFound");
    expect(rec.keys).toEqual([]);
    rec.keys.length = 0;
    await expect(RuleFilingPage(params({ id: UNKNOWN_UUID }))).rejects.toThrow("notFound");
    expect(rec.keys).toHaveLength(1);
  });

  it("serves a calendar file for the deadline and the hearing, and 404s junk", async () => {
    const comments = await RuleIcs(new Request(`https://k.test/rules/filings/${f2}/ics?kind=comments`), params({ id: f2 }));
    expect(comments.status).toBe(200);
    expect(comments.headers.get("content-type")).toContain("text/calendar");
    const body = await comments.text();
    expect(body).toContain("DTSTART;VALUE=DATE:20261222");
    expect(body).toContain(`UID:rule-comments-${f2}@kestrel`);
    expect(body).toContain("SUMMARY:Comments close:");
    const hearing = await RuleIcs(new Request(`https://k.test/rules/filings/${f2}/ics?kind=hearing&n=1`), params({ id: f2 }));
    expect(hearing.status).toBe(200);
    const hbody = await hearing.text();
    expect(hbody).toContain("DTSTART:20261222T180000Z");
    expect(hbody).toContain(`UID:rule-hearing-${f2}-1@kestrel`);
    const junk = await RuleIcs(new Request("https://k.test/rules/filings/bad/ics"), params({ id: "bad" }));
    expect(junk.status).toBe(404);
    const missing = await RuleIcs(new Request(`https://k.test/rules/filings/${UNKNOWN_UUID}/ics`), params({ id: UNKNOWN_UUID }));
    expect(missing.status).toBe(404);
    expect(isPublic(RuleIcs)).toBe(true);
  });
});

describe("operative comment periods across a rulemaking", () => {
  const docs = ["K941-SUP-1", "K941-SUP-2", "K941-WD-1", "K941-WD-2"];
  const rmKeys = ["k941-sup", "k941-wd"];
  let sup1: string;
  let sup2: string;
  let wd1: string;
  let wd2: string;

  beforeAll(async () => {
    await c.query(`delete from core.rule_filings where document_number = any($1::text[])`, [docs]);
    await c.query(`delete from core.rulemakings where key = any($1::text[])`, [rmKeys]);
    const rm = async (key: string, stage: string, nextOn: string | null) =>
      (
        await c.query<{ id: string }>(
          `insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage, stage_on,
               next_kind, next_on, first_filed_on, filing_count, last_run_id)
           values ($1, $2, $3, 'Rulemaking comment test', $4, '2026-12-20',
                   $5, $6::date, '2026-10-01', 2, $7) returning id`,
          [WA, key, ag2, stage, nextOn ? "comments_close" : null, nextOn, runWsr],
        )
      ).rows[0]!.id;
    const supRm = await rm("k941-sup", "proposed", "2027-01-19");
    const wdRm = await rm("k941-wd", "withdrawn", null);
    const insert = async (
      doc: string,
      kind: string,
      rulemaking: string,
      title: string,
      filed: string,
      published: string,
      comments: string | null,
      prior: string[],
    ) =>
      (
        await c.query<{ id: string }>(
          `insert into core.rule_filings (jurisdiction_id, document_number, issue, kind, source_kind,
               agency_id, rulemaking_id, title, summary, filed_on, published_on, comments_close_on,
               prior_numbers, source_url, source_key, content_hash, changed_at, last_run_id)
           values ($1, $2, '26-24', $3, 'PROPOSED RULES', $4, $5, $6, 'A comment period test.',
                   $7::date, $8::date, $9::date, $10::text[], 'https://lawfilesext.leg.wa.gov/test',
                   $11, decode('00','hex'), now(), $12) returning id`,
          [WA, doc, kind, ag2, rulemaking, title, filed, published, comments, prior, `wa-wsr:${doc}`, runWsr],
        )
      ).rows[0]!.id;
    sup1 = await insert("K941-SUP-1", "proposed", supRm, "Superseded proposal.", "2026-12-01", "2026-12-02", "2027-01-04", []);
    sup2 = await insert("K941-SUP-2", "proposed", supRm, "Extension of comment period.", "2026-12-20", "2026-12-21", "2027-01-19", ["K941-SUP-1"]);
    wd1 = await insert("K941-WD-1", "proposed", wdRm, "Withdrawn proposal.", "2026-10-01", "2026-10-07", "2027-02-01", []);
    wd2 = await insert("K941-WD-2", "withdrawal", wdRm, "Withdrawal of proposal.", "2026-11-10", "2026-11-20", null, ["K941-WD-1"]);
  });

  afterAll(async () => {
    await c.query(`delete from core.rule_filings where document_number = any($1::text[])`, [docs]);
    await c.query(`delete from core.rulemakings where key = any($1::text[])`, [rmKeys]);
  });

  it("shows only the operative deadline in listings and filing details", async () => {
    const page = await html(RulesIndexPage(sp({ state: "wa" })));
    const open = section(page, "open-comments");
    expect(open).toContain("K941-SUP-2");
    expect(open).not.toContain("K941-SUP-1");
    expect(open).not.toContain("K941-WD-1");
    const filings = section(page, "new-filings");
    expect(filings).toContain("K941-SUP-1");
    expect(filings).not.toContain('Comments close <span class="nowrap">Jan 4, 2027</span>');
    expect(filings).toContain('Comments close <span class="nowrap">Jan 19, 2027</span>');

    const extension = await html(RuleFilingPage(params({ id: sup2 })));
    expect(extension).toContain("Comments close Jan 19, 2027");
    expect(extension).toContain(`/rules/filings/${sup2}/ics?kind=comments`);

    const replaced = await html(RuleFilingPage(params({ id: sup1 })));
    expect(replaced).not.toContain("Comments close Jan 4, 2027");
    expect(replaced).not.toContain("Comments closed Jan 4, 2027");
    expect(replaced).toContain("K941-SUP-2");
    expect(replaced).not.toContain(`/rules/filings/${sup1}/ics?kind=comments`);

    const withdrawn = await html(RuleFilingPage(params({ id: wd1 })));
    expect(withdrawn).not.toContain("Comments close Feb 1, 2027");
    expect(withdrawn).not.toContain("Comments closed Feb 1, 2027");
    expect(withdrawn.toLowerCase()).toContain("withdraw");
    expect(withdrawn).not.toContain(`/rules/filings/${wd1}/ics?kind=comments`);
    expect(await html(RuleFilingPage(params({ id: wd2 })))).toContain("K941-WD-2");
  });

  it("serves the calendar file only for the operative comment deadline", async () => {
    const ok = await RuleIcs(new Request(`https://k.test/rules/filings/${sup2}/ics?kind=comments`), params({ id: sup2 }));
    expect(ok.status).toBe(200);
    expect(await ok.text()).toContain("DTSTART;VALUE=DATE:20270119");
    for (const id of [sup1, wd1, wd2]) {
      const no = await RuleIcs(new Request(`https://k.test/rules/filings/${id}/ics?kind=comments`), params({ id }));
      expect(no.status).toBe(404);
    }
  });
});

describe("an agency page", () => {
  it("renders the agency, its titles, and its filings", async () => {
    const page = await html(RuleAgencyPage(params({ id: ag1 })));
    expect(rec.keys).toHaveLength(1);
    expect(page).toContain("Department of Agriculture");
    expect(page).not.toContain("Today");
    expect(page).toContain('href="/rules/wa/WAC-16"');
    expect(page).toContain(`/rules/filings/${f2}`);
    expect(page).toContain("Open comment periods");
    expect(page).toContain("State Register files");
    const health = await html(RuleAgencyPage(params({ id: ag2 })));
    expect(health).toContain("Expedited cost update.");
  });

  it("404s junk and unknown agency ids", async () => {
    rec.keys.length = 0;
    await expect(RuleAgencyPage(params({ id: "123" }))).rejects.toThrow("notFound");
    expect(rec.keys).toEqual([]);
    rec.keys.length = 0;
    await expect(RuleAgencyPage(params({ id: UNKNOWN_UUID }))).rejects.toThrow("notFound");
    expect(rec.keys).toHaveLength(1);
  });
});

describe("links both ways and search", () => {
  it("puts a Rules section on a statute page without a fourth lookup", async () => {
    const page = await html(StatutePage({ ...params({ state: "wa", cite: "RCW-99.25.030" }), ...sp() }));
    // The rules come with the bills that name the section, in one entry (K-1052): no lookup is
    // theirs alone. The part and its links are asked for together, so the page waits no longer.
    expect(rec.keys.map((k) => k[0]).filter((k) => k !== "law-codes-v1")).toEqual(["law-head-1", "law-base", "law-linked"]);
    expect(page).toContain('id="rules"');
    expect(page).toContain(`href="/rules/wa/WAC-16-104-150"`);
    expect(page).toContain(`href="/rules/filings/${f2}"`);
  });

  it("puts a deferred Rules section on a bill page and serves its filings from the public route", async () => {
    // Nothing until a rulemaking is found: a heading that came and went would move the page.
    expect(renderToStaticMarkup(<RulesForBill billId={billId} />)).toBe("");
    const res = await BillRulesApi(new Request(`https://k.test/rules/api/bill/${billId}`), params({ id: billId }));
    expect(res.status).toBe(200);
    const body = (await res.json()) as { rows: { id: string; documentNumber: string }[]; source: string };
    expect(body.rows.map((r) => r.id)).toContain(f2);
    expect(body.rows[0]!.documentNumber).toBe("26-24-057");
    expect(body.source).toContain("State Register files");
    expect(isPublic(BillRulesApi)).toBe(true);
    const junk = await BillRulesApi(new Request("https://k.test/rules/api/bill/x"), params({ id: "x" }));
    expect(junk.status).toBe(404);
    const empty = await BillRulesApi(
      new Request(`https://k.test/rules/api/bill/${UNKNOWN_UUID}`),
      params({ id: UNKNOWN_UUID }),
    );
    expect(empty.status).toBe(200);
    expect(((await empty.json()) as { rows: unknown[] }).rows).toEqual([]);
  });

  it("searches code nodes with the indexed citation prefix and heading full-text expression", async () => {
    const sqls: string[] = [];
    const fake = {
      query: async (sql: string) => {
        sqls.push(sql);
        return { rows: [] };
      },
    } as unknown as Parameters<typeof ruleItems>[0];
    await ruleItems(fake, "WAC 16-104", 6);
    const nodeSql = sqls[1] ?? "";
    expect(nodeSql).toContain("lower(n.cite) like");
    expect(nodeSql).toContain("to_tsvector('simple', coalesce(n.heading, ''))");
    expect(nodeSql).not.toMatch(/n\.cite\s+ilike/i);
    expect(nodeSql).not.toMatch(/coalesce\(n\.heading, ''\)\s+ilike/i);
    // K-1026 review: each cite probe walks rule_nodes_cite in its own order and stops at a limit;
    // the few candidates are ranked after (exact, children, prefix, heading).
    expect(nodeSql).toMatch(/lower\(n\.cite\) like \$\d+\s+order by lower\(n\.cite\) using ~<~ limit/);
  });

  it("finds rule filings, code nodes, and agencies in the global search", async () => {
    const byTitle = await searchAll(web, "Grape pest quarantine");
    expect(byTitle.find((g) => g.kind === "rules")?.items.some((i) => i.href === `/rules/filings/${f2}`)).toBe(true);
    const byCite = await searchAll(web, "WAC 16-104-150");
    expect(byCite.find((g) => g.kind === "rules")?.items.some((i) => i.href === "/rules/wa/WAC-16-104-150")).toBe(true);
    const byHeading = await searchAll(web, "air cell");
    expect(byHeading.find((g) => g.kind === "rules")?.items.some((i) => i.href === "/rules/wa/WAC-16-104-150")).toBe(true);
    const byAgency = await searchAll(web, "department of agriculture");
    expect(byAgency.find((g) => g.kind === "agencies")?.items.some((i) => i.href === `/rules/agencies/${ag1}`)).toBe(true);
  });
});

describe("federal rules pages", () => {
  const US = "ocd-jurisdiction/country:us/government";
  // Only this file's own rows are ever deleted: other files keep federal rows at the same time.
  const FED_DOCS = ["2026-24660", "2026-25981", "2026-23122", "2026-23123", "2026-24344", "2026-23416"];
  const FED_KEYS = ["3076-AA32", "1557-AF58", "0563-AC75", "1557-ZA18"];
  const FED_AGENCIES = [
    "comptroller of the currency", "treasury department", "federal reserve system",
    "consumer financial protection bureau", "federal deposit insurance corporation",
    "national credit union administration", "federal mediation and conciliation service",
  ];
  let runCfr: string;
  let runFr: string;
  let rmUs: string;
  let rmJoint: string;
  let rmWd: string;
  let rmNotice: string;
  let agTreasury: string;
  let agOcc: string;
  let agFed: string;
  let agCfpb: string;
  let agFdic: string;
  let agNcua: string;
  let agFmcs: string;
  let fed1: string;
  let fed2: string;
  let fedWdPrior: string;
  let fedWithdraw: string;
  let fedJoint: string;
  let fedNotice: string;

  beforeAll(async () => {
    await c.query(`delete from core.rule_filings where jurisdiction_id = $1 and document_number = any($2::text[])`, [US, FED_DOCS]);
    await c.query(`delete from core.rulemakings where jurisdiction_id = $1 and key = any($2::text[])`, [US, FED_KEYS]);
    await c.query(`delete from core.rule_texts where code = 'cfr'`);
    await c.query(`delete from core.rule_statute_refs where code = 'cfr'`);
    await c.query(`delete from core.rule_filing_sections where code = 'cfr'`);
    await c.query(`delete from core.rule_nodes where code = 'cfr'`);
    await c.query(`delete from core.rule_codes where code = 'cfr'`);
    await c.query(`delete from core.agencies where jurisdiction_id = $1 and normalized_name = any($2::text[])`, [US, FED_AGENCIES]);
    await c.query(`delete from core.statute_nodes where jurisdiction_id = $1 and cite = '5 U.S.C. 7301'`, [US]);
    runCfr = (
      await c.query<{ id: string }>(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
         values ('us-cfr', $1, 'backfill', 'succeeded', '2026-12-22T09:00:00Z', 'test') returning id`,
        [US],
      )
    ).rows[0]!.id;
    runFr = (
      await c.query<{ id: string }>(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
         values ('us-fr', $1, 'backfill', 'succeeded', '2026-12-22T10:00:00Z', 'test') returning id`,
        [US],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url, section_count, loaded_at)
       values ('cfr', $1, 'Code of Federal Regulations', 'CFR', 'us-cfr', 'America/New_York',
               'https://www.ecfr.gov/', 1, '2026-12-22T09:00:00Z')`,
      [US],
    );
    await c.query(
      `insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, heading, status, disposition,
                                    source_url, official_url, depth, section_count, child_count, last_run_id)
       values
         ('cfr', '3 CFR', 'title', null, '00000003', 'The President', 'current', null,
          'https://www.govinfo.gov/bulkdata/ECFR/title-3/ECFR-title3.xml',
          'https://www.ecfr.gov/current/title-3', 0, 1, 1, $1),
         ('cfr', '3 CFR ch. I', 'chapter', '3 CFR', '00000003-00000001', 'EXECUTIVE OFFICE OF THE PRESIDENT', 'current', null,
          'https://www.govinfo.gov/bulkdata/ECFR/title-3/ECFR-title3.xml',
          'https://www.ecfr.gov/current/title-3/chapter-I', 1, 1, 1, $1),
         ('cfr', '3 CFR part 100', 'chapter', '3 CFR ch. I', '00000003-00000001-00000100', 'STANDARDS OF CONDUCT', 'current', null,
          'https://www.govinfo.gov/bulkdata/ECFR/title-3/ECFR-title3.xml',
          'https://www.ecfr.gov/current/title-3/chapter-I/part-100', 2, 1, 1, $1),
         ('cfr', '3 CFR 100.1', 'section', '3 CFR part 100', '00000003-00000001-00000100-00000001',
          'Ethical conduct standards and financial disclosure regulations.', 'current', null,
          'https://www.govinfo.gov/bulkdata/ECFR/title-3/ECFR-title3.xml',
          'https://www.ecfr.gov/current/title-3/chapter-I/part-100/section-100.1', 3, 0, 0, $1)`,
      [runCfr],
    );
    await c.query(
      `insert into core.rule_texts (code, cite, title, body, history, as_of, url, sha256, last_run_id)
       values ('cfr', '3 CFR 100.1', 'Ethical conduct standards and financial disclosure regulations.',
               'Employees of the Executive Office of the President are subject to the standards.',
               null, '2026-12-22', 'https://www.govinfo.gov/bulkdata/ECFR/title-3/ECFR-title3.xml',
               decode('0a','hex'), $1)`,
      [runCfr],
    );
    await c.query(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth)
       values ($1, '5 U.S.C. 7301', 'section', null, '0005.7301', 'Regulations', 'https://uscode.house.gov/',
               'https://uscode.house.gov/', 0)`,
      [US],
    );
    await c.query(
      `insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id, statute_cite, kind)
       values ('cfr', '3 CFR part 100', $1, '5 U.S.C. 7301', 'authority')`,
      [US],
    );
    const agency = async (name: string, normalized: string, parent: string | null = null) =>
      (
        await c.query<{ id: string }>(
          `insert into core.agencies (jurisdiction_id, name, normalized_name, parent_id, code_titles, source_url, last_run_id)
           values ($1, $2, $3, $4, '{}', null, $5) returning id`,
          [US, name, normalized, parent, runFr],
        )
      ).rows[0]!.id;
    agTreasury = await agency("Treasury Department", "treasury department");
    agOcc = await agency("Comptroller of the Currency", "comptroller of the currency", agTreasury);
    agFed = await agency("Federal Reserve System", "federal reserve system");
    agCfpb = await agency("Consumer Financial Protection Bureau", "consumer financial protection bureau");
    agFdic = await agency("Federal Deposit Insurance Corporation", "federal deposit insurance corporation");
    agNcua = await agency("National Credit Union Administration", "national credit union administration");
    agFmcs = await agency("Federal Mediation and Conciliation Service", "federal mediation and conciliation service");
    const rmk = async (key: string, agencyId: string, stage: string, nextKind: string | null, nextOn: string | null, first: string, count: number) =>
      (
        await c.query<{ id: string }>(
          `insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage, stage_on,
               next_kind, next_on, first_filed_on, filing_count, last_run_id)
           values ($1, $2, $3, 'Federal rulemaking', $4, $5::date, $6, $7::date, $8::date, $9, $10) returning id`,
          [US, key, agencyId, stage, first, nextKind, nextOn, first, count, runFr],
        )
      ).rows[0]!.id;
    rmUs = await rmk("3076-AA32", agFmcs, "proposed", "comments_close", "2027-01-19", "2026-12-04", 2);
    rmJoint = await rmk("1557-AF58", agOcc, "final", "effective", "2027-01-01", "2026-11-30", 1);
    rmWd = await rmk("0563-AC75", agFmcs, "withdrawn", null, null, "2026-10-01", 2);
    rmNotice = await rmk("1557-ZA18", agOcc, "proposed", "comments_close", "2026-12-16", "2026-11-18", 1);
    const filing = async (
      doc: string,
      kind: string,
      action: string,
      rulemaking: string,
      agencyId: string,
      title: string,
      filed: string,
      comments: string | null,
      effective: string | null,
      rins: string[],
    ) =>
      (
        await c.query<{ id: string }>(
          `insert into core.rule_filings (jurisdiction_id, document_number, issue, kind, source_kind, action,
               agency_id, rulemaking_id, title, summary, filed_on, published_on, comments_close_on,
               effective_on, regulation_id_numbers, docket_ids, prior_numbers, source_url, source_key,
               content_hash, changed_at, last_run_id)
           values ($1, $2, null, $3, $4, $5, $6, $7, $8, 'Federal summary.', $9::date, $9::date,
                   $10::date, $11::date, $12::text[], '{}', '{}', $13, $14, decode('00','hex'), now(), $15)
           returning id`,
          [US, doc, kind, kind === "notice" ? "Notice" : "Rule", action, agencyId, rulemaking, title, filed, comments,
           effective, rins, `https://www.federalregister.gov/documents/${doc}`, `us-fr:${doc}`, runFr],
        )
      ).rows[0]!.id;
    fed1 = await filing("2026-24660", "proposed", "Proposed rule.", rmUs, agFmcs, "Federal Sector Labor Arbitration",
      "2026-12-04", "2027-01-04", null, ["3076-AA32"]);
    fed2 = await filing("2026-25981", "proposed", "Proposed rule; correction and extension of comment period.",
      rmUs, agFmcs, "Federal Sector Labor Arbitration; Correction and Extension of Comment Period",
      "2026-12-22", "2027-01-19", null, ["3076-AA32"]);
    fedWdPrior = await filing("2026-23122", "proposed", "Proposed rule.", rmWd, agFmcs,
      "Common Crop Insurance Regulations", "2026-10-01", "2027-03-01", null, ["0563-AC75"]);
    fedWithdraw = await filing("2026-23123", "withdrawal", "Notice of withdrawal of proposed rule.", rmWd, agFmcs,
      "Common Crop Insurance Regulations; Apple Crop Insurance Provisions; Withdrawal", "2026-11-13", null, null,
      ["0563-AC75"]);
    fedJoint = await filing("2026-24344", "final", "Final rules and official interpretations.", rmJoint, agOcc,
      "Appraisals for Higher-Priced Mortgage Loans Exemption Threshold", "2026-11-30", null, "2027-01-01",
      ["1557-AF58", "7100-AH35"]);
    fedNotice = await filing("2026-23416", "notice",
      "Proposed interagency guidance and request for comment; extension of comment period.", rmNotice, agOcc,
      "Proposed Third-Party Risk Management Guidance; Extension of Comment Period", "2026-11-18", "2026-12-16",
      null, ["1557-ZA18"]);
    for (const [filingId, agencyIds] of [
      [fedJoint, [agTreasury, agOcc, agFed, agCfpb]],
      [fedNotice, [agTreasury, agOcc, agFed, agFdic, agNcua]],
    ] as const) {
      await c.query(
        `insert into core.rule_filing_agencies (filing_id, agency_id, ordinal)
         select $1, a.id, a.ordinal from unnest($2::uuid[]) with ordinality a(id, ordinal)`,
        [filingId, [...agencyIds]],
      );
    }
    await c.query(
      `insert into core.rule_filing_sections (filing_id, code, cite, action, caption)
       values ($1, 'cfr', '3 CFR part 100', 'amends', null),
              ($2, 'cfr', '3 CFR part 100', 'amends', null)`,
      [fed1, fed2],
    );
  });

  afterAll(async () => {
    await c.query(`delete from core.rule_filings where jurisdiction_id = $1 and document_number = any($2::text[])`, [US, FED_DOCS]);
    await c.query(`delete from core.rulemakings where jurisdiction_id = $1 and key = any($2::text[])`, [US, FED_KEYS]);
    await c.query(`delete from core.rule_texts where code = 'cfr'`);
    await c.query(`delete from core.rule_statute_refs where code = 'cfr'`);
    await c.query(`delete from core.rule_filing_sections where code = 'cfr'`);
    await c.query(`delete from core.rule_nodes where code = 'cfr'`);
    await c.query(`delete from core.rule_codes where code = 'cfr'`);
    await c.query(`delete from core.agencies where jurisdiction_id = $1 and normalized_name = any($2::text[])`, [US, FED_AGENCIES]);
    await c.query(`delete from core.statute_nodes where jurisdiction_id = $1 and cite = '5 U.S.C. 7301'`, [US]);
    await c.query(`delete from ingest.runs where id = any($1::bigint[])`, [[runCfr, runFr]]);
  });

  it("links CFR titles, parts, and sections with inherited authority and part filings", async () => {
    const title = await html(RuleNodePage({ ...params({ state: "us", cite: "3-CFR" }), ...sp() }));
    expect(title).toContain('href="/rules/us/3-CFR-ch.-I"');
    expect(title).toContain("5 U.S.C. 7301");
    expect(title).toContain(`/rules/filings/${fed2}`);

    const part = await html(RuleNodePage({ ...params({ state: "us", cite: "3-CFR-part-100" }), ...sp() }));
    expect(part).toContain("Part 3 CFR part 100");
    expect(part).not.toContain("Chapter 3 CFR part 100");
    expect(part).toContain(`href="${statutePath("us", "5 U.S.C. 7301")}"`);
    expect(part).toContain(`/rules/filings/${fed1}`);
    expect(part).toContain(`/rules/filings/${fed2}`);
    expect(part).toContain('href="/rules/us/3-CFR-100.1"');

    const section = await html(RuleNodePage({ ...params({ state: "us", cite: "3-CFR-100.1" }), ...sp() }));
    expect(section).toContain("Employees of the Executive Office of the President");
    expect(section).toContain(`href="${statutePath("us", "5 U.S.C. 7301")}"`);
    expect(section).toContain(`/rules/filings/${fed1}`);
    expect(section).toContain(`/rules/filings/${fed2}`);
    expect(section).toContain('href="/rules/us/3-CFR-part-100"');
    expect(section).toContain("<b>Proposed rule; correction and extension of comment period.</b>");
    expect(section).not.toContain("No authorizing statutes are on record");
    expect(section).not.toContain("No rule filings on file change this section");
  });

  it("includes joint federal filings under every named agency and counts filings once", async () => {
    const filtered = await html(RulesIndexPage(sp({ state: "us", agency: agFed })));
    const filings = section(filtered, "new-filings");
    expect(filings).toContain("2026-24344");
    expect(filings).toContain("2026-23416");
    expect(filings).not.toContain("2026-24660");
    const agencyPage = await html(RuleAgencyPage(params({ id: agFed })));
    expect(agencyPage).toContain("Federal Reserve System");
    expect(agencyPage).toContain("2026-24344");
    expect(agencyPage).toContain("2026-23416");
    const cfpb = await html(RuleAgencyPage(params({ id: agCfpb })));
    expect(cfpb).toContain("2026-24344");
    const data = await loadRulesIndex(c, { state: "us", agency: null, stage: null, title: "", date: null, bill: null, page: 1 });
    const count = (id: string) => data.agencies.find((a) => a.id === id)?.filings;
    expect(count(agFed)).toBe(2);
    expect(count(agOcc)).toBe(2);
    expect(count(agCfpb)).toBe(1);
    expect(count(agTreasury)).toBe(2);
  });

  it("keys date-dependent rules caches by the jurisdiction's local day", async () => {
    vi.setSystemTime(new Date("2026-12-23T07:59:00Z")); // Dec 22, 11:59 PM Pacific
    await html(RulesIndexPage(sp({ state: "wa" })));
    const waBefore = rec.keys.at(-1)!;
    expect(waBefore.join("|")).toContain("2026-12-22");
    vi.setSystemTime(new Date("2026-12-23T08:00:00Z")); // Dec 23, 12:00 AM Pacific
    await html(RulesIndexPage(sp({ state: "wa" })));
    const waAfter = rec.keys.at(-1)!;
    expect(waAfter.join("|")).toContain("2026-12-23");
    expect(waAfter).not.toEqual(waBefore);

    vi.setSystemTime(new Date("2026-12-23T04:59:00Z")); // Dec 22, 11:59 PM Eastern
    await html(RulesIndexPage(sp({ state: "us" })));
    const usBefore = rec.keys.at(-1)!;
    expect(usBefore.join("|")).toContain("2026-12-22");
    vi.setSystemTime(new Date("2026-12-23T05:00:00Z")); // Dec 23, 12:00 AM Eastern
    await html(RulesIndexPage(sp({ state: "us" })));
    const usAfter = rec.keys.at(-1)!;
    expect(usAfter.join("|")).toContain("2026-12-23");
    expect(usAfter).not.toEqual(usBefore);

    vi.setSystemTime(new Date("2026-12-23T07:59:00Z"));
    await html(RuleAgencyPage(params({ id: ag1 })));
    const agencyBefore = rec.keys.at(-1)!;
    vi.setSystemTime(new Date("2026-12-23T08:00:00Z"));
    await html(RuleAgencyPage(params({ id: ag1 })));
    const agencyAfter = rec.keys.at(-1)!;
    expect(agencyBefore.join("|")).toContain("2026-12-22");
    expect(agencyAfter.join("|")).toContain("2026-12-23");
    expect(agencyAfter).not.toEqual(agencyBefore);
  });

  it("uses federal sources, metadata, actions, and operative comment periods on federal pages", async () => {
    const page = await html(RuleFilingPage(params({ id: fedNotice })));
    expect(page).toContain("Federal Register 2026-23416");
    expect(page).not.toContain("Washington State Register");
    expect(page).not.toContain("Notice of public meeting");
    expect(page).toContain("Proposed interagency guidance and request for comment; extension of comment period.");
    expect(page).toContain("from the Federal Register");
    const meta = await filingMetadata(params({ id: fedNotice }));
    expect(String(meta.description)).toContain("Federal Register");
    expect(String(meta.description)).not.toContain("Washington State Register");

    const index = await html(RulesIndexPage(sp({ state: "us" })));
    expect(index).toContain("from the Federal Register");
    expect(index).not.toContain("Washington State Register");
    expect(index).not.toContain("Notice of public meeting");
    expect(index).toContain("Federal Register document kinds");
    expect(index).toContain("<b>Final rules and official interpretations.</b>");
    expect(index).not.toContain('<b>Final rule</b> <span class="rules-kind-name">Final rules');
    const open = section(index, "open-comments");
    expect(open).toContain("2026-25981");
    expect(open).not.toContain("2026-24660");
    expect(open).not.toContain("2026-23122");

    const sectionPage = await html(RuleNodePage({ ...params({ state: "us", cite: "3-CFR-100.1" }), ...sp() }));
    expect(sectionPage).toContain("from govinfo");
    expect(sectionPage).not.toContain("WAC files");
    expect(sectionPage).toContain("5 U.S.C. 7301");

    const extension = await html(RuleFilingPage(params({ id: fed2 })));
    expect(extension).toContain("Comments close Jan 19, 2027");
    const original = await html(RuleFilingPage(params({ id: fed1 })));
    expect(original).not.toContain("Comments close Jan 4, 2027");
    expect(original).toContain("2026-25981");
    const withdrawn = await html(RuleFilingPage(params({ id: fedWdPrior })));
    expect(withdrawn).not.toContain("Comments close Mar 1, 2027");
    expect(withdrawn.toLowerCase()).toContain("withdraw");
    const mandatoryWithdrawal = await html(RuleFilingPage(params({ id: fedWithdraw })));
    expect(mandatoryWithdrawal).toContain("Federal Register 2026-23123");

    const fedAgency = await html(RuleAgencyPage(params({ id: agFed })));
    expect(fedAgency).toContain("<b>Final rules and official interpretations.</b>");
    expect(fedAgency).not.toContain('<b>Final rule</b> <span class="rules-kind-name">Final rules');
  });
});

describe("public routes and lookup budget", () => {
  it("marks every rules page public and named in PUBLIC_ROUTES", async () => {
    for (const path of [
      "/rules",
      "/rules/[state]",
      "/rules/[state]/[cite]",
      "/rules/agencies/[id]",
      "/rules/api/bill/[id]",
      "/rules/filings/[id]",
      "/rules/filings/[id]/ics",
    ]) {
      expect(PUBLIC_ROUTES as readonly string[]).toContain(path);
      expect(isPublicPath(path.replace(/\[[^\]]+\]/g, "x"))).toBe(true);
    }
    for (const page of [RulesIndexPage, RuleStatePage, RuleNodePage, RuleFilingPage, RuleAgencyPage]) {
      expect(isPublic(page)).toBe(true);
    }
    expect(UUID).toBeTruthy();
  });
});
