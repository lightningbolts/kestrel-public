// K-946: the live pages at 320, 375, 768 and 1440 px in light and dark, signed out and signed in.
// Seeds one Washington session with 24 bills, a hearing, a failed amendment vote, a bill text
// comparison, and a firm workspace with a list, a stale position, history, lobbying, and fiscal
// data; serves the production build against the run's database through a local Click Auth stand-in.
// Every page is captured as it loads, then with each <details> and menu opened one at a time, and
// each opened state asserts the h1 keeps a readable width, nothing scrolls sideways, and buttons on
// one row share one height. The images go to ~/kestrel-runs/shots/K-946/.
import { createServer, type Server } from "node:http";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import { addEntry } from "@/lib/data/lobbying";
import { readFields, setPosition } from "@/lib/data/positions";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "K-946");
const SHOTS = process.env.K946_SHOTS === "1";
const t = tag();
// Parallel workers seed the same Washington jurisdiction, and a bill number found in two sessions is
// "ambiguous" to the list's paste box, which would leave every list empty. Each run numbers its own bills.
const FIRST = 1001 + (parseInt(t.slice(0, 4), 16) % 370) * 24;
const slug = `k946-${t}`;
const NAME = `K-946 workspace ${t}`;
const sub = `user_Olive_${t}`;
const accounts = new Map<string, string>();
let auth: Server | null = null;
let server: NextServer | null = null;
let browser: Browser | null = null;
let base = "";
let owner: { id: string; email: string };
let clientId = "";
let listId = "";
let wsId = "";
let sessionId = "";
let sessionKey = "";
let wa = "";
let lower = "";
let upper = "";
const bills: { id: string; identifier: string }[] = [];
let voteId = "";
let personId = "";
// The test server's in-memory limiter allows one signed-in user 300 requests a minute, and a worker that
// walks many pages in a row passes that (the later pages came back as "Too many requests"). The product's
// limits stay as they are: each page visit signs in as the next of these workspace members instead.
const POOL = 16;
const pool: string[] = [];
let visits = 0;

const b = () => browser!;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

function cookieFor(subject: string): string {
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const exp = Math.floor(Date.now() / 1000) + 3600;
  const email = accounts.get(subject)!;
  const token = `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ sub: subject, email, exp, aud: "authenticated", role: "authenticated" })}.c2ln`;
  const session = { access_token: token, refresh_token: "r", expires_at: exp, expires_in: 3600, token_type: "bearer", user: { id: subject, email } };
  return `sb-localhost-auth-token=base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`;
}

async function setCookie(value: string): Promise<void> {
  const eq = value.indexOf("=");
  await b().send("Network.setCookie", { name: value.slice(0, eq), value: value.slice(eq + 1), url: base });
}

async function sql<T extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query(text, params)).rows as T[];
  } finally {
    await c.end();
  }
}

async function seed(): Promise<void> {
  const c = await admin();
  try {
    wa = (await c.query<{ id: string }>("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'")).rows[0]!.id;
    // Workers running in parallel seed at once: insert each chamber once, then read whichever row won.
    for (const [kind, name, title, seats] of [["lower", "House of Representatives", "Representative", 98], ["upper", "Senate", "Senator", 49]] as const) {
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values ($1, $2, $3, $4, $5, $6)
         on conflict do nothing`,
        [`k946-${t}-${kind}`, wa, kind, name, title, seats],
      );
    }
    const existing = await c.query<{ id: string; kind: string }>("select id, kind from core.chambers where jurisdiction_id = $1", [wa]);
    lower = existing.rows.find((r) => r.kind === "lower")!.id;
    upper = existing.rows.find((r) => r.kind === "upper")!.id;
    sessionKey = `2027-2028-${t}`;
    sessionId = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
         values ($1, $2, '2027-28 Regular Session', 'biennium', true, '2027-01-11', '2027-04-25') returning id`,
        [wa, sessionKey],
      )
    ).rows[0]!.id;
    const titles = [
      "Establish the uniform commercial building energy performance standards for Washington",
      "Concerning water rights and tribal consultation",
      ...Array.from({ length: 22 }, (_, i) => `Concerning test subject ${i + 3} and regional housing policies`),
    ];
    for (let i = 0; i < 24; i++) {
      const n = FIRST + i;
      const stage = ["in_committee", "passed_committee", "passed_origin", "in_second_chamber"][i % 4]!;
      const r = await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4, $5, $6, $7, '2027-01-12', $8, '\\x01', now() - interval '1 hour')
         returning id`,
        [wa, sessionId, lower, n, `HB ${n}`, titles[i], stage, `2027-02-${String(10 + (i % 10)).padStart(2, "0")}`],
      );
      const id = r.rows[0]!.id;
      bills.push({ id, identifier: `HB ${n}` });
      for (const [ord, d, desc, cls, chamber] of [
        [1, "2027-01-12", "First reading, referred to Housing.", "{introduction}", lower],
        [2, "2027-02-03", "Executive action taken; do pass.", "{committee-passage}", lower],
        [3, `2027-02-${String(10 + (i % 10)).padStart(2, "0")}`, "Third reading, passed; yeas, 57; nays, 40.", "{passage}", upper],
      ] as const) {
        await c.query(
          `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification, action_hash)
           values ($1, $2, $3, $4, 'chamber', $5, $6, decode(md5($7), 'hex'))`,
          [id, ord, d, chamber, desc, cls, `${t}-${n}-${ord}`],
        );
      }
    }
    // Fourteen sponsors on the first bill, so the bill page folds the rest under "Show all 14 sponsors".
    personId = (
      await c.query<{ id: string }>(
        "insert into core.people (ocd_person_id, full_name, sort_name) values ($1, 'Ada Byron', 'Byron, Ada') returning id",
        [`k946-${t}-ada`],
      )
    ).rows[0]!.id;
    await c.query(
      "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, entity) values ($1, $2, 'Ada Byron', 'primary', 1, 'person')",
      [bills[0]!.id, personId],
    );
    for (let i = 0; i < 13; i++) {
      const pid = (
        await c.query<{ id: string }>(
          "insert into core.people (ocd_person_id, full_name, sort_name) values ($1, $2, $3) returning id",
          [`k946-${t}-sp${i}`, `Sponsor ${i + 1}`, `Sponsor ${i + 1}`],
        )
      ).rows[0]!.id;
      await c.query(
        "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, entity) values ($1, $2, $3, 'cosponsor', $4, 'person')",
        [bills[0]!.id, pid, `Sponsor ${i + 1}`, i + 2],
      );
    }
    // A hearing in two days on the first bill.
    const h = (
      await c.query<{ id: string }>(
        `insert into core.hearings (jurisdiction_id, session_id, chamber_id, kind, starts_at, location, status, source_key, content_hash)
         values ($1, $2, $3, 'committee', now() + interval '2 days', 'House Hearing Room A', 'scheduled', $4, '\\x00') returning id`,
        [wa, sessionId, lower, `k946-${t}-hearing`],
      )
    ).rows[0]!.id;
    await c.query(
      "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing')",
      [h, bills[0]!.id],
    );
    // A failed amendment vote for the votes list ("Not adopted" beside its bar).
    voteId = (
      await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, reported_counts, counts_match, source_key)
         values ($1, $2, $3, '2026-12-15', 'Adopt amendment 12 to HB ${FIRST}', 'amendment', 'majority_elected', 'roll_call', 'fail', '{"aye": 2, "nay": 3}', true, $4) returning id`,
        [sessionId, lower, bills[0]!.id, `k946-${t}-vote`],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.vote_casts (vote_id, name_raw, position, party_at_vote, district_at_vote) values
       ($1, 'Moreno', 'aye', 'Democratic', '15'), ($1, 'Lee', 'aye', 'Democratic', '3'),
       ($1, 'Park', 'nay', 'Republican', '9'), ($1, 'Diaz', 'nay', 'Republican', '12'), ($1, 'Fox', 'nay', 'Republican', '7')`,
      [voteId],
    );
  } finally {
    await c.end();
  }

  owner = await makeUser(t, "Olive");
  wsId = await makeWorkspace(owner.id, slug, NAME);
  await sql("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
  clientId = await inWorkspace(owner.id, slug, (tx) => addClient(tx, "Cascade Growers Association"));
  listId = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Housing priorities", clientId));
  const added = await inWorkspace(owner.id, slug, (tx) =>
    addBills(tx, listId, wa, bills.map((x) => x.identifier).join(", ")),
  );
  // An empty list would let every workspace check pass without drawing a row.
  if (added.added.length !== bills.length) throw new Error(`the list took ${added.added.length} of ${bills.length} bills: ${JSON.stringify(added)}`);
  // v1 of the first bill, then a position against it, then v2 so the position is due for review.
  const v1 = (
    await sql<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, version_date, url, text_object_key, page_count)
       values ($1, 'k946-v1', 'Original', 1, '2027-01-12', 'https://example.test/hb1001-v1.pdf', 'text/k946-v1.txt', 2) returning id`,
      [bills[0]!.id],
    )
  )[0]!.id;
  await sql(
    `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end) values
     ($1, 1, 'Sec. 1.', 'new', 'The department may charge a fee for a building energy report.', 0, 58),
     ($1, 2, 'Sec. 2.', 'new', 'A person must apply to the department for a certificate.', 59, 116),
     ($1, 3, 'Sec. 3.', 'new', 'This act takes effect January 1, 2028.', 117, 152)`,
    [v1],
  );
  await inWorkspace(owner.id, slug, (tx) =>
    setPosition(
      tx,
      bills[0]!.id,
      clientId,
      readFields({ grade: "oppose_unless_amended", reason: "The standards are too costly for growers.", condition: "Phase in over three years." })!,
    ),
  );
  const v2 = (
    await sql<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, version_date, url, text_object_key, page_count)
       values ($1, 'k946-v2', 'Substitute', 2, '2027-02-10', 'https://example.test/hb1001-v2.pdf', 'text/k946-v2.txt', 3) returning id`,
      [bills[0]!.id],
    )
  )[0]!.id;
  await sql(
    `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end) values
     ($1, 1, 'Sec. 1.', 'amend', 'The department shall not charge a fee for a building energy report.', 0, 61),
     ($1, 2, 'Sec. 2.', 'amend', 'A person may apply online to the department for a certificate.', 62, 116),
     ($1, 3, 'Sec. 3.', 'amend', 'This act takes effect July 1, 2028.', 117, 146),
     ($1, 4, 'Sec. 4.', 'new', 'The department may adopt rules to carry out this chapter.', 147, 201)`,
    [v2],
  );
  await sql(
    `insert into core.bill_version_diffs (from_version_id, to_version_id, diff_version, words_added, words_removed, hunks, created_at) values ($1, $2, '1', 12, 8, $3::jsonb, now())`,
    [
      v1,
      v2,
      JSON.stringify([
        { segments: [["=", "Sec. 1. The department "], ["-", "may charge"], ["+", "shall not charge"], ["=", " a fee for a building energy report."]], old_at: [1, 3], new_at: [1, 3] },
        { segments: [["=", "Sec. 2. A person "], ["-", "must apply"], ["+", "may apply online"], ["=", " to the department for a certificate."]], old_at: [1, 12], new_at: [1, 12] },
        { segments: [["=", "Sec. 3. This act takes effect "], ["-", "January 1, 2028"], ["+", "July 1, 2028"], ["=", "."]], old_at: [2, 4], new_at: [2, 4] },
        { segments: [["=", "Sec. 4. "], ["+", "The department may adopt rules to carry out this chapter."]], old_at: [2, 12], new_at: [2, 12] },
      ]),
    ],
  );
  // Workspace history, lobbying entry, and fiscal panels.
  await inWorkspace(owner.id, slug, (tx) =>
    tx.client.query(
      `insert into app.bill_views (workspace_id, user_id, bill_id, surface, viewed_at) values
       ($1, $2, $3, 'workspace', now() - interval '2 hours'),
       ($1, $2, $4, 'workspace', now() - interval '1 day'),
       ($1, $2, $5, 'workspace', now() - interval '2 days'),
       ($1, $2, $6, 'workspace', now() - interval '3 days')`,
      [tx.ws.id, tx.ws.userId, bills[0]!.id, bills[1]!.id, bills[2]!.id, bills[3]!.id],
    ),
  );
  for (let i = 0; i < POOL; i++) {
    const u = await makeUser(t, `Pool${i}`);
    accounts.set(`user_Pool${i}_${t}`, u.email);
    pool.push(`user_Pool${i}_${t}`);
    await sql("insert into app.memberships (user_id, workspace_id, role) values ($1, $2, 'owner')", [u.id, wsId]);
    // The same recently viewed bills as the owner, so Recently viewed and "Pick up where you left off" match.
    await sql(
      `insert into app.bill_views (workspace_id, user_id, bill_id, surface, viewed_at) values
       ($1, $2, $3, 'workspace', now() - interval '2 hours'), ($1, $2, $4, 'workspace', now() - interval '1 day'),
       ($1, $2, $5, 'workspace', now() - interval '2 days'), ($1, $2, $6, 'workspace', now() - interval '3 days')`,
      [wsId, u.id, bills[0]!.id, bills[1]!.id, bills[2]!.id, bills[3]!.id],
    );
  }
  const month = new Date().toISOString().slice(0, 7);
  await inWorkspace(owner.id, slug, (tx) =>
    addEntry(tx, {
      activityOn: `${month}-10`,
      lobbyistId: owner.id,
      clientId,
      contact: "Rep. Ada Byron",
      bill: bills[0]!.identifier,
      jurisdictionId: wa,
      subject: "Building energy standards",
      expenseKind: "compensation",
      amountCents: 18450,
      description: "Drafting help and a meeting at the House Hearing Room",
      place: "Olympia",
      attendees: "Ada Byron, Olive",
    }),
  );
  const src = JSON.stringify([{ adapter: "wa-ofm-fiscal-notes", as_of: "2026-12-20T18:00:00+00:00" }]);
  const lines = [
    { line: "total", biennium: "2027-29", label: "", amount: 251141, notes: ["1:3"], bill_ids: [bills[0]!.id] },
    { line: "fund", biennium: "2027-29", label: "General Fund-State 001-1", amount: 251141, notes: ["1:3"], bill_ids: [bills[0]!.id] },
    { line: "agency", biennium: "2027-29", label: "Department of Commerce", amount: 251141, notes: ["1:3"], bill_ids: [bills[0]!.id] },
    { line: "not_parsed", biennium: "", label: "", amount: null, notes: [], bill_ids: [bills[1]!.id] },
  ];
  await sql(
    `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
     values ($1, null, 'fiscal', $2::jsonb, $3::jsonb, '2026-12-20T18:00:00+00:00')`,
    [wsId, JSON.stringify([{ scope: "workspace", lines }]), src],
  );
  await sql(
    `insert into core.fiscal_rollups (session_id, line, biennium, label, amount, note_count, bill_count, notes, bill_ids, computed_at)
     values ($1, 'total', '2027-29', '', 251141, 1, 1, '{1:3}', array[$2::uuid], '2026-12-20T18:00:00+00:00'),
            ($1, 'agency', '2027-29', 'Department of Commerce', 251141, 1, 1, '{1:3}', array[$2::uuid], '2026-12-20T18:00:00+00:00')`,
    [sessionId, bills[0]!.id],
  );
}

async function cleanupFixture(): Promise<void> {
  await cleanup(t);
  const c = await admin();
  try {
    await c.query("delete from core.hearings where source_key = $1", [`k946-${t}-hearing`]);
    await c.query("delete from core.votes where source_key = $1", [`k946-${t}-vote`]);
    if (sessionId) {
      // A lobbying entry names a bill, so it goes first; a run that left it behind also left Washington behind.
      await c.query("delete from app.lobby_activity where bill_id in (select id from core.bills where session_id = $1)", [sessionId]);
      await c.query("delete from core.bills where session_id = $1", [sessionId]);
      await c.query("delete from core.people where ocd_person_id like $1", [`k946-${t}-%`]);
    }
    if (sessionId) await c.query("delete from core.sessions where id = $1", [sessionId]);
    // Workers running in parallel share the first worker's chamber, so each removes any k946 chamber
    // that nothing references any more; the last worker to finish takes it.
    await c.query(
      `delete from core.chambers c where c.id like 'k946-%'
         and not exists (select 1 from core.bills b where b.origin_chamber_id = c.id)
         and not exists (select 1 from core.bill_actions a where a.chamber_id = c.id)
         and not exists (select 1 from core.votes v where v.chamber_id = c.id)
         and not exists (select 1 from core.hearings h where h.chamber_id = c.id)`,
    );
  } finally {
    await c.end();
  }
}

async function shot(name: string, width: number, viewportOnly = false): Promise<void> {
  const height = await b().evaluate<number>("Math.max(812, Math.ceil(document.documentElement.scrollHeight))");
  const h = viewportOnly ? 812 : Math.min(height, 12000);
  const r = await b().send<{ data: string }>("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: true,
    clip: { x: 0, y: viewportOnly ? await b().evaluate<number>("Math.max(0, window.scrollY)") : 0, width, height: h, scale: 1 },
  });
  writeFileSync(join(SHOT_DIR, name), Buffer.from(r.data, "base64"));
}

/** Whether this really is the page: a 200 answer, a heading with text, and no rate-limit refusal. */
async function pageCheck(label: string): Promise<string[]> {
  const seen = await b().evaluate<{ status: number; h1: string; body: string }>(`(() => {
    const nav = performance.getEntriesByType("navigation")[0];
    const h1 = [...document.querySelectorAll("h1")].find((h) => h.getClientRects().length > 0);
    return { status: nav ? nav.responseStatus : 0, h1: h1 ? h1.textContent.trim() : "", body: document.body ? document.body.innerText : "" };
  })()`);
  const issues: string[] = [];
  if (seen.status !== 200) issues.push(`${label}: response ${seen.status}, not 200`);
  if (!seen.h1) issues.push(`${label}: no h1 with text`);
  if (/Too many requests/i.test(seen.body)) issues.push(`${label}: the page says "Too many requests"`);
  return issues;
}

/**
 * The list page's bulk bar with a bill ticked: its box overlaps no filter control, no Saved views
 * block, and no column heading (nothing the bar floats over may be a control), and ticking moved
 * nothing (the table's place and the page's height are the same as before).
 */
async function bulkOverlaps(label: string, before: BulkPlace | null, width: number, rowInView: boolean): Promise<string[]> {
  const seen = await b().evaluate<{ error?: string; hits: string[]; inView: boolean; place: BulkPlace }>(`(() => {
    const bar = document.querySelector(".bulk-bar");
    const place = { height: document.documentElement.scrollHeight, table: Math.round(document.querySelector("[data-bulk-table]").getBoundingClientRect().top + scrollY) };
    if (!bar) return { error: "no bulk bar", hits: [], inView: false, place };
    const cs = getComputedStyle(bar);
    if (cs.visibility === "hidden" || cs.display === "none") return { error: "the bar is not shown with a bill ticked", hits: [], inView: false, place };
    const r = bar.getBoundingClientRect();
    const hit = (a) => Math.min(a.right, r.right) - Math.max(a.left, r.left) > 1 && Math.min(a.bottom, r.bottom) - Math.max(a.top, r.top) > 1;
    const hits = [];
    const things = document.querySelectorAll(".folder-tools :is(button, a, input, select, summary, textarea, .sel), .saved-views, table.bill-table thead th, .ws-bar");
    for (const e of things) {
      if (e.closest(".bulk-bar") || e.getClientRects().length === 0) continue;
      const b = e.getBoundingClientRect();
      if (b.width > 0 && b.height > 0 && hit(b)) hits.push((e.textContent || e.className).trim().replace(/\\s+/g, " ").slice(0, 24) + " (" + e.tagName.toLowerCase() + "." + String(e.className).trim().replace(/\\s+/g, ".") + ")");
    }
    return { hits, inView: r.top >= 0 && r.bottom <= innerHeight, place };
  })()`);
  const issues: string[] = [];
  if (seen.error) issues.push(`${label}: ${seen.error}`);
  for (const h of seen.hits) issues.push(`${label}: the open bulk bar covers ${h}`);
  // Above 640 px the bar floats at the foot of the window while a bill is ticked (decision 0817).
  if (rowInView && width > 640 && !seen.error && !seen.inView) issues.push(`${label}: the bar is not inside the window with the ticked bill in view`);
  if (before && (before.height !== seen.place.height || before.table !== seen.place.table)) {
    issues.push(`${label}: ticking a bill moved the page (height ${before.height} to ${seen.place.height}, table ${before.table} to ${seen.place.table})`);
  }
  return issues;
}

async function bulkPlace(): Promise<BulkPlace> {
  return b().evaluate<BulkPlace>(`({ height: document.documentElement.scrollHeight, table: Math.round(document.querySelector("[data-bulk-table]").getBoundingClientRect().top + scrollY) })`);
}

type BulkPlace = { height: number; table: number };
type Check = { issue: string };
async function layoutCheck(label: string): Promise<Check[]> {
  return b().evaluate<Check[]>(`(() => {
    const issues = [];
    const de = document.documentElement;
    const W = de.clientWidth;
    if (de.scrollWidth > W + 1) {
      const over = [...document.querySelectorAll("body *")].filter((e) => e.getClientRects().length > 0 && !e.closest("svg") && e.getBoundingClientRect().right > W + 1).slice(0, 6)
        .map((e) => e.tagName + "." + e.className + " " + Math.round(e.getBoundingClientRect().right));
      issues.push(${JSON.stringify(label)} + ": page scrolls sideways " + de.scrollWidth + " > " + W + " (" + over.join(", ") + ")");
    }
    const h1s = [...document.querySelectorAll("h1")].filter((h) => h.getClientRects().length > 0);
    for (const h of h1s) {
      const r = h.getBoundingClientRect();
      // The width rule catches a heading crushed into a narrow column. A heading on one line that is
      // narrow only because its text is short ("Dashboard" in a flex row) is not crushed.
      const lh = parseFloat(getComputedStyle(h).lineHeight) || parseFloat(getComputedStyle(h).fontSize) * 1.2;
      const oneLine = r.height < lh * 1.5;
      if ((r.width < Math.min(180, W * 0.45) && !oneLine) || r.right > W + 1) issues.push(${JSON.stringify(label)} + ": h1 width " + Math.round(r.width));
    }
    // Chrome still reports a box for a button inside a closed <details> (the sidebar's "Create list"),
    // though nobody can see or press it; only a closed details' own summary counts.
    const inClosedDetails = (e) => {
      for (let d = e.parentElement && e.parentElement.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) {
        if (!d.open && !(e.tagName === "SUMMARY" && e.parentElement === d)) return true;
      }
      return false;
    };
    // A button scrolled up under the opaque sticky top bar is hidden by it, not misaligned: its centre
    // is painted by the bar (scrollIntoView on an opened control moves the page content there).
    const underBar = (e) => {
      if (e.closest(".ws-bar, .pub-nav")) return false;
      const r = e.getBoundingClientRect();
      const top = document.elementFromPoint(Math.min(Math.max(r.left + r.width / 2, 0), W - 1), Math.max(r.top + r.height / 2, 0));
      return Boolean(top && top.closest(".ws-bar, .pub-nav"));
    };
    const btns = [...document.querySelectorAll(".btn, button.btn, summary.btn, a.btn")]
      .filter((e) => e.getClientRects().length > 0 && !e.classList.contains("link") && !e.closest(".toast") && !e.closest("[hidden]") && !inClosedDetails(e) && !underBar(e))
      .map((e) => ({ e, r: e.getBoundingClientRect() }))
      .filter((x) => x.r.height > 0 && x.r.width > 0);
    // A row is buttons side by side in one region. The folder tree, the top bar and the page body are
    // separate columns, so a tree button and a body button at the same height are not one row.
    const region = (e) => { const g = e.closest(".tree, .ws-bar, .pub-nav, .tree-close"); return g ? g.className : "body"; };
    const sorted = btns.map((x) => ({ ...x, mid: (x.r.top + x.r.bottom) / 2, region: region(x.e) })).sort((a, c) => a.mid - c.mid);
    const rows = [];
    for (const x of sorted) {
      const last = rows.filter((g) => g.region === x.region).pop();
      if (last && Math.abs(last.mid - x.mid) < 4) { last.items.push(x); last.mid = last.items.reduce((n, z) => n + (z.r.top + z.r.bottom) / 2, 0) / last.items.length; }
      else rows.push({ mid: x.mid, region: x.region, items: [x] });
    }
    for (const group of rows) {
      if (group.items.length < 2) continue;
      const hs = group.items.map((x) => x.r.height);
      if (Math.max(...hs) - Math.min(...hs) > 1.5) {
        issues.push(${JSON.stringify(label)} + ": button heights in one row " + group.items.map((x) => x.e.textContent.trim().slice(0, 18) + ":" + Math.round(x.r.height) + "@" + Math.round(x.r.left) + "," + Math.round(x.r.top) + " " + x.e.tagName.toLowerCase() + "." + String(x.e.className).trim().replace(/\\s+/g, ".")).join(", "));
      }
    }
    return issues;
  })()`);
}

async function openControls(pageName: string, width: number, theme: "light" | "dark"): Promise<void> {
  const all = () => b().evaluate<number>(`document.querySelectorAll("details > summary, button[aria-haspopup], .menu > summary, .pub-menu > summary, .pick > summary, .avatar-menu > summary").length`);
  const count = await all();
  let shotIndex = 0;
  for (let i = 0; i < count; i++) {
    // Close anything left open before opening the next control.
    await b().key("Escape");
    await b().evaluate(`(() => {
      document.body.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
      document.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
      for (const d of document.querySelectorAll("details[open]")) {
        const s = d.querySelector(":scope > summary");
        if (s) s.click(); else d.open = false;
      }
      return true;
    })()`);
    await wait(60);
    const opened = await b().evaluate<{ ok: boolean; label: string; inTable: boolean }>(`(() => {
      const all = [...document.querySelectorAll("details > summary, button[aria-haspopup], .menu > summary, .pub-menu > summary, .pick > summary, .avatar-menu > summary")];
      const el = all[${i}];
      if (!el || !el.getClientRects().length) return { ok: false, label: "", inTable: false };
      const label = (el.textContent || el.getAttribute("aria-label") || "menu").trim().replace(/\\s+/g, " ").slice(0, 40) || "menu";
      const inTable = Boolean(el.closest("tbody"));
      if (!inTable) el.scrollIntoView({ block: "center" });
      if (el.tagName === "SUMMARY" && el.parentElement && el.parentElement.tagName === "DETAILS") {
        if (!el.parentElement.open) el.click();
      } else {
        el.click();
      }
      return { ok: true, label, inTable };
    })()`);
    if (!opened.ok) continue;
    await wait(120);
    const issues = await layoutCheck(`${pageName} ${width} ${theme} open ${opened.label}`);
    expect.soft(issues, `${pageName} ${width} ${theme} open ${opened.label}`).toEqual([]);
    if (!opened.inTable) await shot(`${pageName}-${width}-${theme}-open${shotIndex}-${opened.label.replace(/[^a-z0-9]+/gi, "-").slice(0, 24)}.png`, width, true);
    shotIndex++;
  }
}

beforeAll(async () => {
  if (!SHOTS) return;
  mkdirSync(SHOT_DIR, { recursive: true });
  await seed();
  accounts.set(sub, owner.email);
  auth = createServer((req, res) => {
    const token = (req.headers.authorization ?? "").replace(/^Bearer /, "");
    let subject = "";
    try {
      subject = JSON.parse(Buffer.from(token.split(".")[1] ?? "", "base64url").toString()).sub ?? "";
    } catch {
      subject = "";
    }
    const email = accounts.get(subject);
    res.setHeader("content-type", "application/json");
    if (req.url?.startsWith("/auth/v1/user") && email) {
      res.end(JSON.stringify({ id: subject, aud: "authenticated", role: "authenticated", email, email_confirmed_at: "2026-01-01T00:00:00Z", user_metadata: {}, app_metadata: {} }));
      return;
    }
    res.statusCode = 401;
    res.end(JSON.stringify({ error: "unknown session" }));
  });
  await new Promise<void>((r) => auth!.listen(0, r));
  const authPort = (auth.address() as { port: number }).port;
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!, {
    CLICK_SUPABASE_URL: `http://localhost:${authPort}`,
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k946-local",
  });
  base = server.base;
  browser = await launch();
}, 900_000);

afterAll(async () => {
  if (!SHOTS) return;
  browser?.close();
  server?.stop();
  auth?.close();
  await cleanupFixture();
});

// 18 pages at four widths in two themes take about 20 minutes, so CI runs k946-browser.test.tsx and this
// pass runs on request: K946_SHOTS=1.
describe.skipIf(!SHOTS)("the K-946 live pages", () => {
  const publicPages: [string, () => string][] = [
    ["home", () => "/"],
    ["bills", () => "/bills?state=wa&from=2027-01-01&to=2027-02-28"],
    ["bill", () => `/bills/wa/${sessionKey}/hb-${FIRST}`],
    ["text-hash", () => `/bills/wa/${sessionKey}/hb-${FIRST}/text#change-3`],
    ["compare", () => `/compare?bills=${bills[0]!.id},${bills[1]!.id}`],
    ["votes", () => `/votes?state=wa&from=2026-12-01&to=2026-12-31`],
    ["hearings", () => `/hearings?state=wa`],
  ];
  const workspacePages: [string, () => string][] = [
    ["ws-activity", () => `/w/${slug}`],
    ["ws-table", () => `/w/${slug}?view=table`],
    ["ws-board", () => `/w/${slug}?view=board`],
    ["ws-timeline", () => `/w/${slug}?view=timeline`],
    ["ws-list", () => `/w/${slug}/lists/${listId}?view=table`],
    ["ws-bill", () => `/w/${slug}/bills/${bills[0]!.id}`],
    ["ws-attention", () => `/w/${slug}/attention`],
    ["ws-history", () => `/w/${slug}/history`],
    ["ws-lobbying", () => `/w/${slug}/lobbying`],
    ["ws-insights", () => `/w/${slug}/insights`],
    ["ws-fiscal", () => `/w/${slug}/insights/fiscal`],
  ];
  const widths = process.env.K946_WIDTH ? [Number(process.env.K946_WIDTH)] : [320, 375, 768, 1440];
  const themes = ["light", "dark"] as const;

  it("captures public and workspace pages, checks opened controls, and passes the hash and layout checks", async () => {
    const only = process.env.K946_PAGE ? new Set(process.env.K946_PAGE.split(",")) : null;
    for (const [name, path] of [...publicPages, ...workspacePages].filter(([n]) => !only || only.has(n))) {
      for (const theme of themes) {
        for (const width of widths) {
          const signed = name.startsWith("ws-");
          if (signed) await setCookie(cookieFor(pool[visits++ % POOL]!));
          else await b().send("Network.clearBrowserCookies");
          await b().open("about:blank", { width, theme, reduceMotion: true });
          await b().open(`${base}${path()}`, { width, theme, reduceMotion: true });
          await wait(250);
          if (name === "text-hash") await b().until(`!!document.querySelector(".diff-pos")`, 10_000);
          const label = `${name} ${width} ${theme}`;
          if (signed) {
            // Without this a refused session passes every check on the sign-in page.
            const seen = await b().evaluate<string>(`location.pathname + " " + (document.querySelector("h1")?.textContent ?? "")`);
            expect.soft(seen, label).toContain(`/w/${slug}`);
            expect.soft(seen, label).not.toContain("Sign in");
          }
          expect.soft(await pageCheck(label), label).toEqual([]);
          const issues = await layoutCheck(label);
          expect.soft(issues, label).toEqual([]);
          if (name === "text-hash") {
            const counter = await b().evaluate<string>(`document.querySelector(".diff-pos")?.textContent ?? ""`);
            expect.soft(counter).toContain("Change 3 of");
          }
          await shot(`${name}-${width}-${theme}.png`, width);
          if (name === "ws-list") {
            const tick = (on: boolean) =>
              b().evaluate(`(() => { const box = document.querySelector("input[data-bulk-row]"); if (box && box.checked !== ${on}) box.click(); return true; })()`);
            // State A: ticked where the page opens (the table is below the fold, so the bar is out of sight).
            const placed = await bulkPlace();
            await tick(true);
            await wait(150);
            expect.soft(await layoutCheck(`${name} ${width} ${theme} bulk`), `${name} ${width} ${theme} bulk`).toEqual([]);
            expect.soft(await bulkOverlaps(`${name} ${width} ${theme} bulk`, placed, width, false), `${name} ${width} ${theme} bulk`).toEqual([]);
            await shot(`${name}-${width}-${theme}-bulk.png`, width);
            await tick(false);
            await wait(80);
            // State B: the first row scrolled to the middle of the window first, as a reader must to tick it.
            await b().evaluate(`(() => { document.querySelector("input[data-bulk-row]").closest("tr").scrollIntoView({ block: "center" }); return true; })()`);
            await wait(100);
            const placedB = await bulkPlace();
            await tick(true);
            await wait(150);
            expect.soft(await bulkOverlaps(`${name} ${width} ${theme} bulk, row in view`, placedB, width, true), `${name} ${width} ${theme} bulk, row in view`).toEqual([]);
            await shot(`${name}-${width}-${theme}-bulk-scrolled.png`, width, true);
            await tick(false);
            await wait(80);
          }
          if (width === 1440 || width === 375) await openControls(name, width, theme);
        }
      }
    }
  }, 1_200_000);
});
