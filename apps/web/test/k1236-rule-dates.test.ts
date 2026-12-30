// K-1236: ruleDates starts from what a workspace follows instead of from every coming date. Its rows
// must equal those of the query it replaced, kept here verbatim (ORIGINAL), for each kind of follow
// alone and all together: a rulemaking and its other filings, an agency that files first or second, a
// chapter's own cite and its sections but not a chapter whose number only starts the same, a listed
// rulemaking, an archived list, and dates outside the window.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { archiveList, createList } from "@/lib/data/lists";
import { ruleDates } from "@/lib/data/ruleDates";
import { commentOperativeSql } from "@/lib/data/rules";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

const ORIGINAL = `with mine as (
       select kind, target from app.rule_follows where workspace_id = $1 and kind in ('rulemaking', 'chapter', 'agency')
       union
       select 'rulemaking', i.target from app.watchlist_rules i join app.watchlists w on w.id = i.watchlist_id
        where i.workspace_id = $1 and w.archived_at is null
     ),
     here as (select id, abbr, timezone, (now() at time zone timezone)::date as today from core.jurisdictions),
     dates as (
       select 'comments' as kind, f.id as filing_id, f.comments_close_on as on_date, null::time as at, null::text as place, 0 as ordinal
         from here h join core.rule_filings f on f.jurisdiction_id = h.id
          and f.comments_close_on between h.today - $4::int and h.today + $2::int
        where ${commentOperativeSql("f")}
       union all
       select 'hearing', f.id, x.held_on, x.starts_at, x.place, x.ordinal
         from core.rule_hearings x join core.rule_filings f on f.id = x.filing_id
         join here h on h.id = f.jurisdiction_id
        where x.held_on between h.today - $4::int and h.today + $3::int
     )
     select d.kind, f.id as "filingId", f.document_number as number,
            coalesce(f.title, 'Rule filing') as title, a.name as agency, h.abbr, h.timezone as "timeZone",
            d.on_date::text as "on", to_char(d.at, 'HH24:MI') as "time24", d.place, d.ordinal
       from dates d
       join core.rule_filings f on f.id = d.filing_id
       join here h on h.id = f.jurisdiction_id
       left join core.agencies a on a.id = f.agency_id
      where exists (
        select 1 from mine m
         where case m.kind
           when 'rulemaking' then exists (select 1 from core.rule_filings g
              where g.jurisdiction_id = split_part(m.target, '|', 1) and g.document_number = split_part(m.target, '|', 2)
                and (g.id = f.id or g.rulemaking_id = f.rulemaking_id))
           when 'agency' then f.agency_id::text = m.target or exists (select 1 from core.rule_filing_agencies fa
              where fa.filing_id = f.id and fa.agency_id::text = m.target)
           else exists (select 1 from core.rule_filing_sections s
              where s.filing_id = f.id and s.code = split_part(m.target, '|', 1)
                and (s.cite = split_part(m.target, '|', 2)
                  or starts_with(s.cite, case when split_part(m.target, '|', 2) like '% CFR part %'
                       then replace(split_part(m.target, '|', 2), ' CFR part ', ' CFR ') || '.'
                       else split_part(m.target, '|', 2) || '-' end)))
         end)
      order by d.on_date, d.at nulls first, f.document_number
      limit 200`;

const t = tag();
const slug = `k1236-${t}`;
const wac = `k${t}w`.toLowerCase();
const cfr = `k${t}c`.toLowerCase();
let user: { id: string };
let ws: string;
let wa: string;
let us: string;
const agencies: string[] = [];
const filings: Record<string, string> = {};

async function sql<R extends Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}
const one = async (text: string, params: unknown[] = []) => (await sql<{ id: string }>(text, params))[0]!.id;

/** Today where the filing's legislature is, as ruleDates counts it: in the evening there, the server's
 *  own date (UTC) is already tomorrow. */
const TODAY = "(select (now() at time zone timezone)::date from core.jurisdictions where id = $1)";
type Filing = { place?: string; agency?: number; also?: number; rm?: string; kind?: string; closes?: number; hears?: number; cites?: [string, string][] };
async function filing(name: string, f: Filing): Promise<void> {
  const doc = `${t}-${name}`;
  filings[name] = await one(
    `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, agency_id, rulemaking_id, title,
       filed_on, comments_close_on, source_url, source_key, content_hash)
     values ($1, $2, $3, 'x', $4, $5, $2, ${TODAY}, ${TODAY} + $6::int, 'https://example.test/f', $7, 'h') returning id`,
    [f.place ?? wa, doc, f.kind ?? "proposed", f.agency === undefined ? null : agencies[f.agency], f.rm ?? null, f.closes ?? null, `k1236:${doc}`],
  );
  if (f.also !== undefined)
    await sql("insert into core.rule_filing_agencies (filing_id, agency_id, ordinal) values ($1, $2, 1)", [filings[name], agencies[f.also]]);
  if (f.hears !== undefined)
    await sql(`insert into core.rule_hearings (filing_id, ordinal, held_on, starts_at, place) values ($2, 1, ${TODAY} + $3::int, '09:30', 'Lacey')`, [f.place ?? wa, filings[name], f.hears]);
  for (const [code, cite] of f.cites ?? [])
    await sql("insert into core.rule_filing_sections (filing_id, code, cite, action) values ($1, $2, $3, 'amends')", [filings[name], code, cite]);
}

beforeAll(async () => {
  user = await makeUser(t, "Owner");
  ws = await makeWorkspace(user.id, slug, "K1236");
  await sql("update app.workspaces set plan = 'firm' where id = $1", [ws]);
  wa = await one("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'");
  us = await one("select id from core.jurisdictions where abbr = 'us'");
  for (const n of [0, 1])
    agencies.push(await one("insert into core.agencies (jurisdiction_id, name, normalized_name) values ($1, $2, $2) returning id", [wa, `k1236 ${t} ${n}`]));
  for (const [code, place] of [[wac, wa], [cfr, us]])
    await sql(
      `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url)
       values ($1, $2, $1, $1, 'k1236', 'America/Los_Angeles', 'https://example.test')`,
      [code, place],
    );
  const rm = (key: string, stage = "proposed") =>
    one("insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage) values ($1, $2, $3, 'x', $4) returning id", [wa, `${t}-${key}`, agencies[1], stage]);
  const [live, withdrawn] = [await rm("live"), await rm("gone", "withdrawn")];
  await filing("first", { rm: live, closes: 3, hears: 4 });
  await filing("second", { rm: live, closes: 6, hears: 8 }); // its later deadline replaces the first's
  await filing("withdrawn", { rm: withdrawn, closes: 5, hears: 5 });
  await filing("alone", { closes: 2 });
  await filing("agency", { agency: 0, closes: 1, hears: 30 });
  await filing("joint", { agency: 1, also: 0, closes: 14 });
  await filing("late", { agency: 0, closes: 15, hears: 31 });
  await filing("past", { agency: 0, closes: -1, hears: -2 });
  await filing("pulled", { agency: 0, kind: "withdrawal", closes: 4 });
  await filing("chapter", { closes: 7, cites: [[wac, "WAC 16-104"]] });
  await filing("section", { hears: 9, closes: 9, cites: [[wac, "WAC 16-104-005"], [wac, "WAC 16-104-010"]] });
  await filing("near", { closes: 7, cites: [[wac, "WAC 16-1045-005"], [wac, "WAC 16-104.5"], [wac, "WAC 16-10"]] });
  await filing("part", { place: us, closes: 8, cites: [[cfr, "40 CFR 60.12"]] });
  await filing("partwhole", { place: us, closes: 8, cites: [[cfr, "40 CFR part 60"]] });
  await filing("partnear", { place: us, closes: 8, cites: [[cfr, "40 CFR 600.1"], [cfr, "40 CFR 60-1"], [wac, "40 CFR 60.12"]] });
  await filing("nobody", { closes: 5, hears: 5 });
});

afterAll(async () => {
  await cleanup(t);
  await sql("delete from core.rule_filings where id = any($1::uuid[])", [Object.values(filings)]);
  await sql("delete from core.rulemakings where key like $1", [`${t}-%`]);
  await sql("delete from core.agencies where id = any($1::uuid[])", [agencies]);
  await sql("delete from core.rule_codes where code = any($1)", [[wac, cfr]]);
});

const follow = (kind: string, target: string) =>
  sql("insert into app.rule_follows (workspace_id, kind, target, added_by) values ($1, $2, $3, $4)", [ws, kind, target, user.id]);
const clear = () => sql("delete from app.rule_follows where workspace_id = $1", [ws]);

const WINDOWS = [
  { deadlines: 14, hearings: 30 },
  { deadlines: 60, hearings: 60, back: 7 },
];
/** The rows of both queries, by filing; the numbers found in the page's own window. */
async function both(): Promise<string[]> {
  const shown: string[][] = [];
  for (const days of WINDOWS) {
    const [now, before] = await inWorkspace(user.id, slug, async (tx) => [
      (await ruleDates(tx, days)).rows.map(({ path, ...r }) => (expect(path).toContain(r.filingId), r)),
      (await tx.client.query(ORIGINAL, [tx.ws.id, days.deadlines, days.hearings, days.back ?? 0])).rows,
    ] as const);
    const order = (rows: object[]) => rows.map((r) => JSON.stringify(r)).sort();
    expect(order(now)).toEqual(order(before));
    expect(now.map((r) => r.on)).toEqual(before.map((r: { on: string }) => r.on));
    shown.push(now.map((r) => `${r.number.slice(t.length + 1)} ${r.kind}`).sort());
  }
  return shown[0]!;
}

describe("ruleDates", () => {
  it("finds nothing for a workspace that follows no rule", async () => {
    expect(await both()).toEqual([]);
  });

  const cases: [string, () => [string, string][], string[]][] = [
    ["a rulemaking, with its other filings", () => [["rulemaking", `${wa}|${t}-first`]], ["first hearing", "second comments", "second hearing"]],
    ["a filing in no rulemaking", () => [["rulemaking", `${wa}|${t}-alone`]], ["alone comments"]],
    ["a withdrawn rulemaking", () => [["rulemaking", `${wa}|${t}-withdrawn`]], ["withdrawn hearing"]],
    ["an agency", () => [["agency", agencies[0]!]], ["agency comments", "agency hearing", "joint comments"]],
    ["a state chapter", () => [["chapter", `${wac}|WAC 16-104`]], ["chapter comments", "section comments", "section hearing"]],
    ["a federal part", () => [["chapter", `${cfr}|40 CFR part 60`]], ["part comments", "partwhole comments"]],
  ];
  it.each(cases)("finds the same dates as before for %s", async (_name, follows, want) => {
    await clear();
    for (const [kind, target] of follows()) await follow(kind, target);
    expect(await both()).toEqual(want);
  });

  it("finds each date once when follows overlap", async () => {
    await clear();
    for (const [, follows] of cases) for (const [kind, target] of follows()) await follow(kind, target);
    expect(await both()).toEqual(cases.flatMap(([, , want]) => want).sort());
  });

  it("reads a listed rulemaking until its list is archived", async () => {
    await clear();
    const list = await inWorkspace(user.id, slug, (tx) => createList(tx, "Rules", null));
    await sql("insert into app.watchlist_rules (workspace_id, watchlist_id, target, added_by) values ($1, $2, $3, $4)", [ws, list, `${wa}|${t}-alone`, user.id]);
    expect(await both()).toEqual(["alone comments"]);
    await inWorkspace(user.id, slug, (tx) => archiveList(tx, list));
    expect(await both()).toEqual([]);
  });
});
