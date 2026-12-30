// K-87 member pages (UI test 2026-11-25): a 0 that comes only from sponsor records not linked to
// members says "not loaded" (F-04, decision 0115), counts link to the bills behind them and a
// missing count is not 0 (Neon N-05), a former member's page says when the seat ended (N-16),
// the roll-call grid names each column as a party-suffixed link (N-14), the member page uses the
// page frame and /reps keeps its source line out of the metadata line (N-12), and empty panels
// on the member page cite the legislature's newest read (N-04).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { PageShell } from "@/components/PageShell";
import { VoteGridTable } from "@/components/VoteGridTable";
import { VoteRecord } from "@/components/VoteRecord";
import { directoryPage, parseDirectory } from "@/lib/data/directory";
import { memberById, sponsorsNotLoaded, type Member, type VoteGrid } from "@/lib/data/people";
import type { VoteRecord as RecordData } from "@/lib/data/voteRecord";
import { admin, tag, webClient } from "./fixtures";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

function member(over: Partial<Member>): Member {
  return {
    personId: "0190f0aa-0000-7000-8000-0000000000a1",
    name: "Anna Moreno",
    party: "Democratic",
    chamberId: "wa-lower",
    chamberName: "House of Representatives",
    jurisdictionId: "ocd-jurisdiction/country:us/state:wa/government",
    memberTitle: "Representative",
    kind: "lower",
    district: "15",
    seatLabel: null,
    title: null,
    imageUrl: null,
    contact: {},
    links: [],
    since: "2019-01-14",
    adapter: "wa-wslws",
    asOf: null,
    timeZone: "America/Los_Angeles",
    ...over,
  };
}

describe("the roll-call grid's column heads (N-14)", () => {
  it("links each member to their page with the party letter in the party color", () => {
    const grid: VoteGrid = {
      votes: [
        {
          voteId: "0190f0aa-0000-7000-8000-0000000000v1",
          votedOn: "2027-02-20",
          motion: "Final passage",
          billIdentifier: "HB 1",
          billPath: "/bills/wa/2027-2028/hb-1",
          chamberName: "House",
        },
      ] as VoteGrid["votes"],
      casts: new Map(),
      total: 1,
      skipped: 0,
      older: null,
      sources: [],
    };
    const html = renderToStaticMarkup(
      <VoteGridTable
        members={[
          member({}),
          member({ personId: "0190f0aa-0000-7000-8000-0000000000a2", name: "Cara Park", party: "Republican" }),
        ]}
        grid={grid}
      />,
    );
    const head = html.slice(html.indexOf("<thead>"), html.indexOf("</thead>"));
    expect(head).toContain('<a class="person-link" href="/people/0190f0aa-0000-7000-8000-0000000000a1">Anna Moreno</a>');
    expect(head).toContain('<span class="dem"> D</span>');
    expect(head).toContain('href="/people/0190f0aa-0000-7000-8000-0000000000a2">Cara Park</a>');
    expect(head).toContain('<span class="rep"> R</span>');
  });
});

describe("the page frame (N-12)", () => {
  it("puts a photo before the head's text and blocks under the metadata line, outside it", () => {
    const html = renderToStaticMarkup(
      <PageShell
        title="Anna Moreno"
        headClass="top"
        media={<span className="photo" />}
        meta="Democratic, District 15."
        below={<p className="source">As of now.</p>}
      />,
    );
    expect(html).toMatch(/<div class="head top"><span class="photo"><\/span><div><h1>Anna Moreno<\/h1>/);
    expect(html).toContain('<div class="meta">Democratic, District 15.</div><p class="source">As of now.</p>');
  });

  it("renders the member page through PageShell, with no hand-made frame", () => {
    const page = read("app/(public)/people/[id]/page.tsx");
    expect(page).toContain("<PageShell");
    expect(page).not.toContain('<main id="main"');
    expect(page).not.toContain("<Crumbs>");
  });

  it("keeps the /reps source line out of the metadata line", () => {
    const page = read("app/(public)/reps/(index)/page.tsx");
    const meta = page.slice(page.indexOf("meta={"), page.indexOf("below={"));
    expect(meta).not.toContain("SourceLine");
    expect(page).toContain('below={<SourceLine sources={[{ adapter: "census-tiger", asOf: data.mapsAsOf }]} timeZone={data.stateZone} />}');
  });
});

describe("member page copy and links (N-05, N-16, F-04)", () => {
  const page = read("app/(public)/people/[id]/page.tsx");
  const panel = read("components/PanelViews.tsx");

  it("says when a former member's seat ended", () => {
    for (const src of [page, panel]) expect(src).toContain("`Served from ${formatDate(m.since)} to ${formatDate(m.endDate)}.`");
  });

  it("calls the ideal point a voting spectrum score, and links each score", () => {
    expect(page).not.toContain("Ideal point");
    expect(page).toContain("Voting spectrum score in this chamber");
    // Each score's filter comes from SCORE_FILTERS (K-323, decision 0396); k323-links-names-inputs
    // checks the filters themselves.
    for (const score of ["missedVoteRate", "partyUnity", "idealPoint"]) expect(page).toContain(`scoreVotes(SCORE_FILTERS.${score})`);
  });

  it("says sponsor records are not loaded instead of no bills", () => {
    for (const src of [page, panel]) expect(src).toContain("Sponsor records are not loaded for this session yet.");
  });

  it("cites the newest read on each empty panel", () => {
    expect(page).toContain("<SourceLine sources={billSources} fallback={fallback} timeZone={m.timeZone} />");
    expect(page).toContain("<SourceLine sources={committeeSources} fallback={fallback} timeZone={m.timeZone} />");
    expect(page).toContain("fallback={fallback}\n        />");
    for (const s of ["committeeSources", "voteSources", "billSources"]) {
      expect(panel).toContain(`<SourceLine sources={${s}} fallback={lastRead} timeZone={m.timeZone} />`);
    }
  });

  it("links the cosponsored count to the cosponsored bills and never shows a missing count as 0", () => {
    const people = read("app/(public)/people/(index)/page.tsx");
    expect(people).toContain('{ sponsor: r.personId, role: "cosponsor" }');
    expect(people).not.toContain("r.cosponsored ?? 0");
    expect(people).toContain("Sponsors not loaded");
    expect(people).toContain("Sponsor records are not loaded for this session yet.");
  });
});

describe("an empty voting record (N-04)", () => {
  const session = { id: "0190f0aa-0000-7000-8000-000000000001", name: "2027-28 session", rollCalls: 0 };
  const data: RecordData = {
    sessions: [],
    session: null,
    stats: { total: 0, voted: 0, aye: 0, nay: 0, missed: 0, broke: 0 },
    counts: { all: 0, voted: 0, aye: 0, nay: 0, nv: 0, broke: 0 },
    rows: [],
    more: false,
    older: null,
    sources: [],
  };
  const render = (d: RecordData) =>
    renderToStaticMarkup(
      <VoteRecord
        data={d}
        query={{ session: null, filter: "all", q: "", before: null, start: 1 }}
        path="/people/x"
        href={() => "/people/x"}
        fallback={{ adapter: "wa-wslws", asOf: "2026-11-25T20:00:00Z" }}
      />,
    );

  it("cites the legislature's newest read when there are no roll calls", () => {
    const html = render(data);
    expect(html).toContain("No roll calls are recorded for this legislator yet.");
    expect(html).toMatch(/<p class="source">As of [^<]*, from Washington Legislative Web Services\.<\/p>/);
  });

  it("cites it too when a filter leaves no rows", () => {
    const html = render({ ...data, sessions: [session], session, counts: { ...data.counts, all: 0 } });
    expect(html).toContain('<p class="source">As of ');
  });
});

describe("sponsor records not loaded (F-04, decision 0115)", () => {
  const t = tag();
  const nt = t.replace(/[0-9]/g, (d) => "ghijklmnop"[Number(d)]!);
  // Loaded: the newest session's bill names a member. Not loaded: the newest session's bills name
  // no member, though an older session's did. Empty: no bills at all.
  const loaded = { jid: `ocd-jurisdiction/country:us/state:k87a-${t}/government`, abbr: `a${t.slice(0, 6)}`, ch: `k87-${t}-a` };
  const unloaded = { jid: `ocd-jurisdiction/country:us/state:k87b-${t}/government`, abbr: `b${t.slice(0, 6)}`, ch: `k87-${t}-b` };
  const empty = { jid: `ocd-jurisdiction/country:us/state:k87c-${t}/government`, abbr: `c${t.slice(0, 6)}`, ch: `k87-${t}-c` };
  const ids: Record<string, string> = {};
  let web: Client;

  beforeAll(async () => {
    web = await webClient();
    const c = await admin();
    try {
      for (const [i, l] of [loaded, unloaded, empty].entries()) {
        await c.query(
          `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
           values ($1, 'state', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
          [l.jid, `K87 state ${i} ${t}`, l.abbr],
        );
        await c.query(
          `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
           values ($1, $2, 'lower', 'House of Representatives', 'Representative', 98)`,
          [l.ch, l.jid],
        );
      }
      const session = async (jid: string, identifier: string, start: string | null) =>
        (
          await c.query<{ id: string }>(
            `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
             values ($1, $2, $2, 'biennium', true, $3) returning id`,
            [jid, identifier, start],
          )
        ).rows[0]!.id;
      const bill = async (jid: string, sessionId: string, n: number) =>
        (
          await c.query<{ id: string }>(
            `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage,
                                     content_hash, changed_at)
             values ($1, $2, 'HB', $3, $4, 'A bill', 'introduced', '\\x00', now()) returning id`,
            [jid, sessionId, n, `HB ${n}`],
          )
        ).rows[0]!.id;
      const person = async (key: string, ch: string, start: string, end: string | null = null) => {
        ids[key] = (
          await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [
            `${key} ${nt}`,
          ])
        ).rows[0]!.id;
        await c.query(
          `insert into core.person_roles (person_id, chamber_id, party, start_date, end_date, end_reason)
           values ($1, $2, 'Democratic', $3, $4, $5)`,
          [ids[key], ch, start, end, end ? "term_end" : null],
        );
      };
      await person("Amy Sponsor", loaded.ch, "2021-01-11");
      await person("Abe Quiet", loaded.ch, "2021-01-11");
      await person("Bea Old", unloaded.ch, "2021-01-11");
      await person("Bo Unmatched", unloaded.ch, "2021-01-11");
      await person("Bill Former", unloaded.ch, "2015-01-12", "2019-01-14");
      const a = await session(loaded.jid, "2027-2028", "2027-01-11");
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'Sponsor', 'primary', 1)`,
        [await bill(loaded.jid, a, 1), ids["Amy Sponsor"]],
      );
      const bOld = await session(unloaded.jid, "2025-2026", "2025-01-13");
      // Undated, as the Washington feed writes a new biennium: still newer than the dated one.
      const bNew = await session(unloaded.jid, "2027-2028", null);
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'Old', 'primary', 1)`,
        [await bill(unloaded.jid, bOld, 1), ids["Bea Old"]],
      );
      // The newest session's sponsor names matched no member.
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, null, 'Unmatched', 'primary', 1)`,
        [await bill(unloaded.jid, bNew, 2)],
      );
      await session(empty.jid, "2027-2028", "2027-01-11");
      // The member activity job's counts, as kestrel_ml.members would write them.
      await c.query(
        `insert into ml.member_activity (person_id, listed_role_id, current, sponsored, cosponsored, computed_at)
         select x.person_id, r.id, r.end_date is null, x.sponsored, 0, '2026-11-20 12:00Z'
           from unnest($1::uuid[], $2::int[]) x(person_id, sponsored)
           join core.person_roles r on r.person_id = x.person_id`,
        [
          [ids["Amy Sponsor"], ids["Abe Quiet"], ids["Bea Old"], ids["Bo Unmatched"]],
          [1, 0, 1, 0],
        ],
      );
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await web?.end();
    const c = await admin();
    try {
      const jids = [loaded.jid, unloaded.jid, empty.jid];
      await c.query("delete from ml.member_activity where person_id = any($1::uuid[])", [Object.values(ids)]);
      await c.query("delete from core.bills where jurisdiction_id = any($1)", [jids]);
      await c.query("delete from core.person_roles where person_id = any($1::uuid[])", [Object.values(ids)]);
      await c.query("delete from core.people where id = any($1::uuid[])", [Object.values(ids)]);
      await c.query("delete from core.sessions where jurisdiction_id = any($1)", [jids]);
      await c.query("delete from core.chambers where jurisdiction_id = any($1)", [jids]);
      await c.query("delete from core.jurisdictions where id = any($1)", [jids]);
    } finally {
      await c.end();
    }
  });

  it("names only the legislature whose newest session's sponsors match no member", async () => {
    expect([...(await sponsorsNotLoaded(web, [loaded.jid, unloaded.jid, empty.jid, unloaded.jid]))]).toEqual([unloaded.jid]);
    expect((await sponsorsNotLoaded(web, [])).size).toBe(0);
  });

  it("marks only a 0 from that legislature as not loaded on /people", async () => {
    const base = parseDirectory({});
    const flags = async (abbr: string) =>
      Object.fromEntries(
        (await directoryPage(web, { ...base, leg: [abbr] })).rows.map((r) => [r.name.replace(` ${nt}`, ""), r.sponsorsNotLoaded]),
      );
    expect(await flags(loaded.abbr)).toEqual({ "Abe Quiet": false, "Amy Sponsor": false });
    // A member with a real count keeps it; only the 0 is not real.
    expect(await flags(unloaded.abbr)).toEqual({ "Bea Old": false, "Bo Unmatched": true });
  });

  it("gives a former member's end date and the legislature on the profile", async () => {
    expect(await memberById(web, ids["Bill Former"]!)).toMatchObject({
      current: false,
      since: "2015-01-12",
      endDate: "2019-01-14",
      jurisdictionId: unloaded.jid,
    });
    expect(await memberById(web, ids["Bo Unmatched"]!)).toMatchObject({ current: true, endDate: null });
  });
});
