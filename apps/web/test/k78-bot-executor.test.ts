// K-78: the bot executor against the local database. An unknown sender and an ambiguous bill get
// their replies with nothing written; the same external message id runs once; ESSB 5001 and
// SB 5001 are one bill (rule 6); each intent runs as the matched member through lib/db; the
// model fallback runs only under the daily limit.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { addClient } from "@/lib/data/members";
import type { ParseModel } from "@/lib/bot/command-parser";
import {
  BOT_REPORT_NAME,
  botAllowed,
  COULD_NOT_READ,
  handleMessage,
  NOT_ON_PLAN,
  UNKNOWN_SENDER,
  type Inbound,
} from "@/lib/bot/executor";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag } from "./fixtures";

const t = tag();
// Bill numbers no other test file uses, so a mention with no state still fits one bill.
const N = 90000 + (parseInt(t, 16) % 9000);
const M = N + 1;
const OTHER_J = `ocd-jurisdiction/test:k78-${t}/government`;
let dana: { id: string; email: string };
let vic: { id: string; email: string };
let omar: { id: string; email: string };
let ws: string;
let sb: string; // WA SB N in the test biennium
let hbOld: string; // WA HB M, 2091-92
let hbNew: string; // WA HB M, 2093-94
const sessions: string[] = [];
let n = 0;

function msg(sender: { email: string }, text: string, extra: Partial<Inbound> = {}): Inbound {
  n += 1;
  return { channel: "email", sender: sender.email, messageId: `<k78-${t}-${n}@k09.test>`, text, ...extra };
}

async function query<R extends object>(text: string, params: unknown[] = []): Promise<R[]> {
  const c: Client = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}

async function count(table: string): Promise<number> {
  return (await query<{ n: number }>(`select count(*)::int as n from app.${table} where workspace_id = $1`, [ws]))[0]!.n;
}

async function link(u: { id: string; email: string }, slug: string) {
  await inWorkspace(u.id, slug, (tx) =>
    tx.client.query(
      `insert into app.channel_identities (workspace_id, user_id, provider, external_id, verified_at)
       values ($1, $2, 'email', lower($3), now())`,
      [tx.ws.id, u.id, u.email],
    ),
  );
}

beforeAll(async () => {
  // HB 2 "Concerning water rights" in a test legislature (test/fixtures.ts).
  await makeCore(t);
  dana = await makeUser(t, "Dana");
  vic = await makeUser(t, "Vic");
  omar = await makeUser(t, "Omar");
  ws = await makeWorkspace(dana.id, `bot-${t}`, "Bot firm");
  await makeWorkspace(omar.id, `omar-${t}`, "Omar free");
  await makeWorkspace(omar.id, `omar2-${t}`, "Omar team");
  await addMember(vic.id, ws, "viewer");
  await query("update app.workspaces set plan = 'team' where slug in ($1, $2)", [`bot-${t}`, `omar2-${t}`]);
  await inWorkspace(dana.id, `bot-${t}`, (tx) => addClient(tx, "Acme Health"));
  await link(dana, `bot-${t}`);
  await link(vic, `bot-${t}`);
  await link(omar, `omar-${t}`);
  await link(omar, `omar2-${t}`);

  // Washington comes from test/shared-fixtures-setup.ts; this file never creates or deletes it.
  const wa = (await query<{ id: string }>("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'"))[0]!.id;
  const session = async (identifier: string, start: string) => {
    const id = (
      await query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, $2, $3, 'biennium', true, $4) returning id`,
        [wa, identifier, `${identifier} session`, start],
      )
    )[0]!.id;
    sessions.push(id);
    return id;
  };
  const bill = async (sessionId: string, type: string, num: number, identifier: string, title: string) =>
    (
      await query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage,
                                 introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, $4, $5, $6, 'in_committee', '2093-01-12', '2093-01-20', '\\x00', now()) returning id`,
        [wa, sessionId, type, num, identifier, title],
      )
    )[0]!.id;
  const s91 = await session(`2091-2092`, "2091-01-12");
  const s93 = await session(`2093-2094`, "2093-01-12");
  sb = await bill(s93, "SB", N, `ESSB ${N}`, "Concerning nurse staffing");
  hbOld = await bill(s91, "HB", M, `HB ${M}`, "Concerning ferries (old)");
  hbNew = await bill(s93, "HB", M, `HB ${M}`, "Concerning ferries");
  await query(
    `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
     values ($1, 1, '2093-01-20', 'wa-upper', 'committee', 'Public hearing in the Health Committee.', '\\x01')`,
    [sb],
  );
  const vote = await query<{ id: string }>(
    `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                             record_kind, result, reported_counts, counts_match, source_key)
     values ($1, 'wa-upper', $2, '2093-02-10', 'Final passage', 'passage', 'majority_elected', 'roll_call',
             'pass', '{"aye": 2, "nay": 1}', true, $3) returning id`,
    [s93, sb, `k78-${t}-vote`],
  );
  await query(
    `insert into core.vote_casts (vote_id, name_raw, position) values ($1, 'Moreno', 'aye'), ($1, 'Lee', 'aye'), ($1, 'Fox', 'nay')`,
    [vote[0]!.id],
  );

  // A second legislature with its own HB 2, so "HB 2" alone fits two bills.
  await query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'city', $2, $3, 'America/Chicago', 'Other Legislature')`,
    [OTHER_J, `Other ${t}`, `u${t}`],
  );
  const os = (
    await query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2096', '2096 session', 'regular', true, '2096-01-04') returning id`,
      [OTHER_J],
    )
  )[0]!.id;
  await query(
    `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
     values ($1, $2, 'HB', 2, 'HB 2', 'Concerning other water', 'introduced', '\\x00', now())`,
    [OTHER_J, os],
  );
});

afterAll(async () => {
  await query(
    `delete from ingest.jobs where kind = 'render_report' and dedupe_key in
       (select 'render_report:' || id from app.report_runs where workspace_id = $1)`,
    [ws],
  );
  await cleanup(t);
  await query("delete from core.votes where session_id = any($1::uuid[])", [sessions]);
  await query("delete from core.bills where session_id = any($1::uuid[])", [sessions]);
  await query("delete from core.sessions where id = any($1::uuid[])", [sessions]);
  await query("delete from core.bills where jurisdiction_id = $1", [OTHER_J]);
  await query("delete from core.sessions where jurisdiction_id = $1", [OTHER_J]);
  await query("delete from core.jurisdictions where id = $1", [OTHER_J]);
});

describe("senders", () => {
  it("answers an unknown sender and writes nothing", async () => {
    const before = await query<{ n: number }>("select count(*)::int as n from app.bot_messages");
    const reply = await handleMessage(msg({ email: `stranger-${t}@else.test` }, "Track ESSB " + N));
    expect(reply).toEqual({ outcome: "unknown_sender", text: UNKNOWN_SENDER });
    expect((await query<{ n: number }>("select count(*)::int as n from app.bot_messages"))[0]!.n).toBe(before[0]!.n);
    expect(await count("watchlist_items")).toBe(0);
  });

  it("asks a sender in two workspaces to name one, then runs in the named one", async () => {
    const ask = await handleMessage(msg(omar, "report"));
    expect(ask.outcome).toBe("choose_workspace");
    expect(ask.text).toContain("Omar free");
    expect(ask.text).toContain("Omar team");
    const free = await handleMessage(msg(omar, "report", { workspace: "Omar free" }));
    expect(free).toMatchObject({ outcome: "unauthorized", text: NOT_ON_PLAN });
  });

  it("offers email on every paid plan and Slack on Team and Firm (decision 0090, question 3)", () => {
    expect(botAllowed("public", "email")).toBe(false);
    expect(botAllowed("advocate", "email")).toBe(true);
    expect(botAllowed("advocate", "slack")).toBe(false);
    expect(botAllowed("team", "slack")).toBe(true);
  });
});

describe("intents", () => {
  it("tracks a bill once, and a replayed message id runs once", async () => {
    const m = msg(dana, `Please track ESSB ${N}.`);
    const first = await handleMessage(m);
    expect(first.outcome).toBe("success");
    expect(first.text).toContain(`Added ESSB ${N} (Washington`);
    const again = await handleMessage({ ...m });
    expect(again).toEqual({ outcome: "replay", text: null });
    expect(await count("watchlist_items")).toBe(1);
    const rows = await query<{ status: string; parser: string; raw: string }>(
      "select status, parser, raw_input as raw from app.bot_messages where external_message_id = $1",
      [m.messageId],
    );
    expect(rows).toEqual([{ status: "success", parser: "regex", raw: `Please track ESSB ${N}.` }]);
  });

  it("reads ESSB and SB as one bill (rule 6)", async () => {
    const a = await handleMessage(msg(dana, `brief SB ${N}`));
    const b = await handleMessage(msg(dana, `brief ESSB ${N}`));
    expect(a.outcome).toBe("success");
    expect(a.text).toContain(`/w/bot-${t}/bills/${sb}`);
    expect(b.text).toContain(`/w/bot-${t}/bills/${sb}`);
    expect(a.text).toContain("Last action: ");
    expect(a.text).toContain("Public hearing in the Health Committee.");
  });

  it("asks which bill when a mention with no state fits two, and writes nothing", async () => {
    const before = await count("watchlist_items");
    const reply = await handleMessage(msg(dana, "track HB 2"));
    expect(reply.outcome).toBe("ambiguous");
    expect(reply.text).toContain("HB 2 could be any of these");
    // Other test files' legislatures may add choices; the newest session is listed first.
    expect(reply.text).toContain(`HB 2 (Other ${t}, 2096 session): Concerning other water`);
    expect(await count("watchlist_items")).toBe(before);
    expect(await count("audit_log")).toBeGreaterThan(0);
    const [row] = await query<{ status: string }>("select status from app.bot_messages where workspace_id = $1 and raw_input = 'track HB 2'", [ws]);
    expect(row!.status).toBe("ambiguous");
  });

  it("takes the newest session unless the message names one; HB of two bienniums are two bills", async () => {
    const latest = await handleMessage(msg(dana, `brief WA HB ${M}`));
    expect(latest.text).toContain(hbNew);
    const old = await handleMessage(msg(dana, `brief WA HB ${M} 2091`));
    expect(old.text).toContain(hbOld);
    expect(old.text).toContain("Concerning ferries (old)");
  });

  it("saves a note and a position for a client", async () => {
    const reply = await handleMessage(
      msg(dana, `Note on SB ${N}: Spoke with the chair, moving Thursday.\nPosition: support if amended for Acme Health because the rate cap is too low`),
    );
    expect(reply.outcome).toBe("success");
    expect(reply.text).toContain("position set to support if amended for Acme Health");
    const notes = await query<{ body: string; client: string }>(
      "select n.body, c.name as client from app.notes n join app.clients c on c.id = n.client_id where n.workspace_id = $1",
      [ws],
    );
    expect(notes).toEqual([{ body: "Spoke with the chair, moving Thursday.", client: "Acme Health" }]);
    const pos = await query<{ grade: string; reason: string }>(
      "select grade, reason from app.positions where workspace_id = $1 and bill_id = $2",
      [ws, sb],
    );
    expect(pos).toEqual([{ grade: "support_if_amended", reason: "the rate cap is too low" }]);
    const brief = await handleMessage(msg(dana, `brief SB ${N}`));
    expect(brief.text).toContain("Team position: Acme Health: Support if amended");
  });

  it("turns on an alert for the events named", async () => {
    const reply = await handleMessage(msg(dana, `Alert me when SB ${N} gets a hearing.`));
    expect(reply.outcome).toBe("success");
    const rules = await query<{ channel: string; types: string[]; paused: boolean }>(
      `select channel, event_types as types, paused_at is not null as paused from app.alert_rules
        where workspace_id = $1 and user_id = $2 order by channel`,
      [ws, dana.id],
    );
    expect(rules).toEqual([
      { channel: "email", types: ["hearing.scheduled", "hearing.changed"], paused: false },
      { channel: "in_app", types: ["hearing.scheduled", "hearing.changed"], paused: false },
    ]);
  });

  it("refuses an alert on a bill no list tracks, with nothing written", async () => {
    const reply = await handleMessage(msg(dana, `alert WA HB ${M}`));
    expect(reply.outcome).toBe("failed");
    expect(reply.text).toContain("Track it first");
    expect((await query("select 1 from app.alert_rules where workspace_id = $1 and scope = $2::jsonb", [ws, JSON.stringify({ bills: [hbNew] })])).length).toBe(0);
  });

  it("lists roll calls with Aye and Nay", async () => {
    const reply = await handleMessage(msg(dana, `How did the Senate vote on SB ${N}?`));
    expect(reply.outcome).toBe("success");
    expect(reply.text).toContain("Final passage: Passed, 2 Aye, 1 Nay.");
    expect(reply.text).not.toMatch(/\b(?:Yes|No|Yea)\b/);
  });

  it("queues the past 7 days report through the K-16 report job", async () => {
    const reply = await handleMessage(msg(dana, "Please send me this week's report."));
    expect(reply.outcome).toBe("success");
    const runs = await query<{ name: string; kind: string }>(
      "select r.name, r.kind from app.report_runs x join app.reports r on r.id = x.report_id where x.workspace_id = $1",
      [ws],
    );
    expect(runs).toEqual([{ name: BOT_REPORT_NAME, kind: "weekly_activity" }]);
  });

  it("refuses a viewer's write as unauthorized, with nothing written", async () => {
    const before = await count("watchlist_items");
    const reply = await handleMessage(msg(vic, `track WA HB ${M}`));
    expect(reply.outcome).toBe("unauthorized");
    expect(await count("watchlist_items")).toBe(before);
    const ok = await handleMessage(msg(vic, `votes SB ${N}`));
    expect(ok.outcome).toBe("success");
  });

  it("answers could not read, never a guess, for a message nothing reads", async () => {
    const reply = await handleMessage(msg(dana, "Thanks!"));
    expect(reply).toMatchObject({ outcome: "failed", text: COULD_NOT_READ });
  });
});

describe("the model fallback", () => {
  it("reads only what the regex cannot, and stops at the daily limit", async () => {
    let calls = 0;
    const model: ParseModel = {
      name: "fake",
      async read() {
        calls += 1;
        return { intent: "votes", bills: [{ identifier: `SB ${N}`, state: "wa", session: "" }], note: "", position: "", events: [] };
      },
    };
    const regex = await handleMessage(msg(dana, `votes SB ${N}`), { model, modelDailyLimit: 1 });
    expect(regex.outcome).toBe("success");
    expect(calls).toBe(0);
    const first = await handleMessage(msg(dana, `Who supported SB ${N} on the floor?`), { model, modelDailyLimit: 1 });
    expect(first.outcome).toBe("success");
    expect(first.text).toContain("2 Aye, 1 Nay");
    expect(calls).toBe(1);
    const second = await handleMessage(msg(dana, `And who opposed SB ${N} on the floor?`), { model, modelDailyLimit: 1 });
    expect(second).toMatchObject({ outcome: "failed", text: COULD_NOT_READ });
    expect(calls).toBe(1);
    const parsers = await query<{ parser: string }>(
      "select parser from app.bot_messages where user_id = $1 and raw_input like '%on the floor?' order by received_at",
      [dana.id],
    );
    expect(parsers.map((p) => p.parser)).toEqual(["model", "none"]);
  });

  it("treats a model error as unreadable", async () => {
    const model: ParseModel = {
      name: "down",
      async read() {
        throw new Error("503");
      },
    };
    const reply = await handleMessage(msg(dana, `Who wrote SB ${N} originally?`), { model });
    expect(reply).toMatchObject({ outcome: "failed", text: COULD_NOT_READ });
  });
});
