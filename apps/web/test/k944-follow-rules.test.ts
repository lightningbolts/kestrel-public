// K-944 (decision 0845), as kestrel_web under row-level security: following and its alert, the
// shared Free allowance, workspace isolation and the client guest boundary, rulemakings on a list,
// the bell, the upcoming dates and calendar, and the four new tools.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { addListRule, followTarget, followedTargets, listRules, ruleAlert, saveRuleAlert, unfollowTarget, updateListRule, rulesFromListBills } from "@/lib/data/ruleFollows";
import { ruleDates } from "@/lib/data/ruleDates";
import { ruleEvents } from "@/lib/data/calendarFeed";
import { inboxWithUnread, markReadAndCount } from "@/lib/data/inbox";
import { archiveList, createList, restoreList } from "@/lib/data/lists";
import { alertHistory } from "@/lib/data/alertHistory";
import { addClient } from "@/lib/data/members";
import { TOOL_BY_NAME, type ToolContext } from "@/lib/mcp/tools";
import { parseTarget } from "@/lib/follow/kinds";
import { addMember, admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

const t = tag();
const slug = `k944-${t}`;
const freeSlug = `k944free-${t}`;
const theirSlug = `k944x-${t}`;
const DOC = `k944-${t}`;
let RM: string;
let rm: { kind: "rulemaking"; target: string };
let owner: { id: string };
let guest: { id: string };
let outsider: { id: string };
const ids = { ws: "", agency: "", filing: "", org: "", list: "", otherList: "", mine: "" };

async function sql<R extends Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}
const one = async (text: string, params: unknown[] = []) => (await sql<{ id: string }>(text, params))[0]!.id;

const own = <T>(fn: Parameters<typeof inWorkspace<T>>[2], user = owner.id, ws = slug) => inWorkspace(user, ws, fn);

beforeAll(async () => {
  owner = await makeUser(t, "Owner");
  guest = await makeUser(t, "Guest");
  outsider = await makeUser(t, "Outsider");
  ids.ws = await makeWorkspace(owner.id, slug, "Rules firm");
  await makeWorkspace(owner.id, freeSlug, "Free firm");
  await makeWorkspace(outsider.id, theirSlug, "Other firm");
  await sql("update app.workspaces set plan = 'firm' where slug in ($1, $2)", [slug, theirSlug]);
  ids.mine = await own((tx) => addClient(tx, "Mine"));
  const second = await own((tx) => addClient(tx, "Second"));
  await addMember(guest.id, ids.ws, "guest", ids.mine);
  ids.list = await own((tx) => createList(tx, "All", null));
  ids.otherList = await own((tx) => createList(tx, "Client", second));
  const wa = await one("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'");
  RM = `${wa}|${DOC}`;
  rm = { kind: "rulemaking", target: RM };
  ids.agency = await one(
    "insert into core.agencies (jurisdiction_id, name, normalized_name) values ($1, $2, $3) returning id",
    [wa, `Testing ${t}, Department of`, `department of testing ${t}`],
  );
  const rulemaking = await one(
    "insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage) values ($1, $2, $3, 'Water rights', 'proposed') returning id",
    [wa, DOC, ids.agency],
  );
  ids.filing = await one(
    `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, agency_id, rulemaking_id,
       title, filed_on, comments_close_on, source_url, source_key, content_hash)
     values ($1, $2, 'proposed', 'x', $3, $4, 'Water rights', current_date, current_date + 5,
       'https://example.test/f', $5, 'h') returning id`,
    [wa, DOC, ids.agency, rulemaking, `wa-wsr:${DOC}`],
  );
  await sql(
    "insert into core.rule_hearings (filing_id, ordinal, held_on, starts_at, place) values ($1, 1, current_date + 6, '09:30', 'Lacey')",
    [ids.filing],
  );
  ids.org = await one("insert into core.orgs (name, normalized_name) values ($1, $2) returning id", [`Acme ${t}`, `acme ${t}`]);
});

afterAll(async () => {
  await cleanup(t);
  await sql("delete from core.rule_hearings where filing_id = $1", [ids.filing]);
  await sql("delete from core.rule_filings where id = $1", [ids.filing]);
  await sql("delete from core.rulemakings where agency_id = $1", [ids.agency]);
  await sql("delete from core.agencies where id = $1", [ids.agency]);
  await sql("delete from core.orgs where id = $1", [ids.org]);
});

describe("following", () => {
  it("parses only well-formed targets", () => {
    expect(parseTarget("rulemaking", RM)).not.toBeNull();
    expect(parseTarget("org", "nope")).toBeNull();
    expect(parseTarget("lobbyist", "pdc-123")).not.toBeNull();
  });

  it("follows, starts an in-Kestrel alert, and saves the member's choices", async () => {
    const target = await own((t) => followTarget(t, rm));
    expect(target.label).toBe(`WSR ${DOC}: Water rights`);
    expect(target.path).toBe(`/rules/filings/${ids.filing}`);
    const first = await own((t) => ruleAlert(t, rm));
    expect(first).toMatchObject({ on: true, channels: ["in_app"], cadence: "instant" });
    const saved = await own((t) =>
      saveRuleAlert(t, rm, { on: true, events: ["rule.hearing"], channels: ["in_app", "email"], cadence: "daily" }),
    );
    expect(saved).toMatchObject({ events: ["rule.hearing"], channels: ["in_app", "email"], cadence: "daily" });
  });

  it("keeps follows and alerts inside their workspace", async () => {
    const seen = await own((t) => t.client.query("select 1 from app.rule_follows"), outsider.id, theirSlug);
    expect(seen.rowCount).toBe(0);
    const rules = await own((t) => t.client.query("select 1 from app.alert_rules"), outsider.id, theirSlug);
    expect(rules.rowCount).toBe(0);
    await expect(inWorkspace(outsider.id, slug, (t) => followTarget(t, rm))).rejects.toThrow();
  });

  it("counts followed rules and organizations with tracked bills on the Free plan, and keeps email paid", async () => {
    await own((t) => followTarget(t, { kind: "org", target: ids.org }), owner.id, freeSlug);
    await sql(
      `insert into app.rule_follows (workspace_id, kind, target, added_by)
       select w.id, 'agency', gen_random_uuid()::text, $2 from app.workspaces w, generate_series(1, 24) where w.slug = $1`,
      [freeSlug, owner.id],
    );
    await expect(own((t) => followTarget(t, rm), owner.id, freeSlug)).rejects.toThrow(/Free plan/);
    const saved = await own(
      (t) =>
        saveRuleAlert(t, { kind: "org", target: ids.org }, {
          on: true,
          events: ["org.filing"],
          channels: ["in_app", "email"],
          cadence: "instant",
        }),
      owner.id,
      freeSlug,
    );
    expect(saved.channels).toEqual(["in_app"]);
  });
});

describe("rulemakings on a list", () => {
  it("adds one with owner, position, and note", async () => {
    await own((t) => addListRule(t, ids.list, RM));
    const [row] = await own((t) => listRules(t, ids.list));
    await own((t) => updateListRule(t, row!.id, { assigneeId: owner.id, position: "oppose", note: "Ask about wells" }));
    const [after] = await own((t) => listRules(t, ids.list));
    expect(after).toMatchObject({ assigneeId: owner.id, position: "oppose", note: "Ask about wells" });
    expect(await own((t) => rulesFromListBills(t, ids.list))).toEqual([]);
  });

  it("shows a client guest only their own client's rulemakings", async () => {
    await own((t) => addListRule(t, ids.otherList, RM)); // another client's list
    const read = () => own((t) => t.client.query("select 1 from app.watchlist_rules where client_id is not null"), guest.id);
    expect((await read()).rowCount).toBe(0);
    const dates = await own((t) => ruleDates(t), guest.id);
    expect(dates.rows).toEqual([]);
    await expect(
      own((t) => saveRuleAlert(t, rm, { on: true, events: ["rule.filed"], channels: ["in_app"], cadence: "instant" }), guest.id),
    ).rejects.toThrow(/add it to a list|Follow this/);
    await sql("update app.watchlists set client_id = $1 where id = $2", [ids.mine, ids.otherList]);
    await sql("update app.watchlist_rules set client_id = $1 where watchlist_id = $2", [ids.mine, ids.otherList]);
    expect((await read()).rowCount).toBe(1);
    expect((await own((t) => ruleDates(t), guest.id)).rows.map((r) => r.kind)).toEqual(["comments", "hearing"]);
  });
});

describe("dates, calendar, and bell", () => {
  it("lists the deadline and hearing, and puts them in the calendar", async () => {
    const dates = await own((t) => ruleDates(t));
    expect(dates.rows.map((r) => [r.kind, r.number])).toEqual([
      ["comments", DOC],
      ["hearing", DOC],
    ]);
    const events = await own((t) => ruleEvents(t));
    expect(events.map((e) => [e.title, e.dateOnly])).toEqual([
      [`Comments close: ${DOC}`, true],
      [`Rule hearing: ${DOC}`, false],
    ]);
    await own((t) => unfollowTarget(t, rm));
    // Still on a list, so still shown.
    expect((await own((t) => ruleDates(t))).rows).toHaveLength(2);
  });

  it("shows a rule alert in the bell and marks it read", async () => {
    const rule = await sql<{ id: string }>("select id from app.alert_rules where workspace_id = $1 and channel = 'in_app' limit 1", [ids.ws]);
    await sql(
      `insert into app.rule_deliveries (workspace_id, rule_id, user_id, source, event_id, channel, title, detail, types, path, status, sent_at)
       values ($1, $2, $3, 'rule', 1, 'in_app', 'WSR 27-01-010: Water rights', 'Filed: proposed rule', '{rule.filed}', '/rules/filings/x', 'sent', now())`,
      [ids.ws, rule[0]!.id, owner.id],
    );
    const bell = await inboxWithUnread(owner.id);
    expect(bell.unread).toBe(1);
    expect(bell.items[0]).toMatchObject({ identifier: "WSR 27-01-010", text: "Filed: proposed rule", href: "/rules/filings/x" });
    expect((await inboxWithUnread(outsider.id)).items).toEqual([]);
    expect((await markReadAndCount(owner.id, bell.items[0]!.id)).unread).toBe(0);
  });
});

describe("the four tools", () => {
  const run = async (name: string, args: Record<string, unknown>) => {
    const ctx: ToolContext = {
      userId: owner.id,
      tier: "firm",
      origin: "https://kestrel.example",
      shared: (_key, read) => asUser(owner.id, (_db, client) => read(client)),
      cached: null,
    };
    return TOOL_BY_NAME.get(name)!.run(ctx, args);
  };

  it("finds and reads a rule with its source and read time", async () => {
    const found = await run("find_rules", { query: DOC, state: "wa", open_comments: true });
    expect(found.source).toBe("https://kestrel.example/rules");
    expect(found).toHaveProperty("as_of");
    expect((found as unknown as { rules: { document_number: string }[] }).rules.map((r) => r.document_number)).toEqual([DOC]);
    const one = await run("get_rule", { document_number: DOC, state: "wa" });
    expect(one.source).toBe(`https://kestrel.example/rules/filings/${ids.filing}`);
    expect((one as unknown as { hearings: unknown[] }).hearings).toHaveLength(1);
  });

  it("reads an organization and an agency by name", async () => {
    const org = await run("get_organization", { name: `Acme ${t}` });
    expect(org.source).toBe(`https://kestrel.example/lobbying/orgs/${ids.org}`);
    expect(org).toHaveProperty("as_of");
    const agency = await run("get_agency", { name: `Testing ${t}` });
    expect(agency.source).toBe(`https://kestrel.example/rules/agencies/${ids.agency}`);
    expect((agency as unknown as { open_comment_periods: unknown[] }).open_comment_periods).toHaveLength(1);
  });
});


// Outside review ----------------------------------------------------------------------------------

/** An alert rule on `target` for the user, and one in-Kestrel delivery from it. */
async function delivered(user: string, kind: string, target: string, event: number): Promise<void> {
  const rule = await one(
    `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
     values ($1, $2, jsonb_build_object('rule_kind', $3::text, 'rule_target', $4::text), '{rule.filed}', 'in_app', 'instant')
     returning id`,
    [ids.ws, user, kind, target],
  );
  await sql(
    `insert into app.rule_deliveries (workspace_id, rule_id, user_id, source, event_id, channel, title, detail, types, path, status, sent_at)
     values ($1, $2, $3, 'rule', $4, 'in_app', $5::text || ': x', 'd', '{rule.filed}', '/rules', 'sent', now())`,
    [ids.ws, rule, user, event, `${kind} ${event}`],
  );
}

describe("a member who becomes a client guest or leaves", () => {
  const titles = async (user: string) =>
    (await inboxWithUnread(user)).items.map((i) => i.identifier).sort();
  const direct = (user: string) =>
    asUser(user, async (_db, client) => (await client.query("select title from app.rule_deliveries")).rowCount);

  it("keeps only rulemakings on their own client's open lists, then nothing", async () => {
    const member = await makeUser(t, "Turned");
    await addMember(member.id, ids.ws, "editor");
    const theirList = await own((tx) => createList(tx, "Not mine", null));
    const elsewhere = `${RM.split("|")[0]}|${DOC}-other`;
    await sql(
      `insert into app.watchlist_rules (workspace_id, watchlist_id, target, added_by) values ($1, $2, $3, $4)`,
      [ids.ws, theirList, elsewhere, owner.id],
    );
    await delivered(member.id, "org", ids.org, 101);
    await delivered(member.id, "rulemaking", elsewhere, 102);
    await delivered(member.id, "rulemaking", RM, 103); // on the client's list since the test above
    expect((await titles(member.id)).length).toBe(3);

    await sql("update app.memberships set role = 'guest', client_id = $2 where user_id = $1", [member.id, ids.mine]);
    expect(await titles(member.id)).toEqual(["rulemaking 103"]);
    expect((await inboxWithUnread(member.id)).unread).toBe(1);
    expect(await direct(member.id)).toBe(1);
    const history = await own((tx) => alertHistory(tx, { before: null, ruleId: null, billId: null }), member.id);
    expect(history.map((h) => h.identifier)).toEqual(["rulemaking 103"]);

    await sql("update app.watchlists set archived_at = now() where id = $1", [ids.otherList]);
    expect(await direct(member.id)).toBe(0);
    await sql("update app.watchlists set archived_at = null where id = $1", [ids.otherList]);

    await sql("delete from app.memberships where user_id = $1", [member.id]);
    expect(await direct(member.id)).toBe(0);
    const marked = await asUser(member.id, async (_db, client) =>
      (await client.query("update app.rule_deliveries set read_at = now()")).rowCount,
    );
    expect(marked).toBe(0);
  });
});

describe("restoring an archived list", () => {
  it("counts its rulemakings against the Free plan", async () => {
    const free = `k944restore-${t}`;
    await makeWorkspace(owner.id, free, "Restore firm");
    const run = <T,>(fn: Parameters<typeof own<T>>[0]) => own(fn, owner.id, free);
    const list = await run((tx) => createList(tx, "Old", null));
    await run((tx) => addListRule(tx, list, RM));
    await run((tx) => archiveList(tx, list));
    await sql(
      `insert into app.rule_follows (workspace_id, kind, target, added_by)
       select w.id, 'agency', gen_random_uuid()::text, $2 from app.workspaces w, generate_series(1, 25) where w.slug = $1`,
      [free, owner.id],
    );
    await expect(run((tx) => restoreList(tx, list))).rejects.toThrow(/Free plan/);
    // Already followed: the list brings nothing new.
    await sql(
      `update app.rule_follows set kind = 'rulemaking', target = $2 where id in (
         select f.id from app.rule_follows f join app.workspaces w on w.id = f.workspace_id where w.slug = $1 limit 1)`,
      [free, RM],
    );
    expect(await run((tx) => restoreList(tx, list))).not.toBeNull();
  });
});

describe("saving an alert", () => {
  it("makes one rule per channel when two saves start together", async () => {
    const target = { kind: "org" as const, target: ids.org };
    const save = () =>
      own((tx) => saveRuleAlert(tx, target, { on: true, events: ["org.filing"], channels: ["email"], cadence: "instant" }));
    await own((tx) => followTarget(tx, target));
    await sql("delete from app.alert_rules where workspace_id = $1 and scope->>'rule_target' = $2", [ids.ws, ids.org]);
    const holder = await admin();
    try {
      await holder.query("select pg_advisory_lock(hashtext($1 || $2 || $3 || $4))", ["kestrel.rule-alert:", ids.ws, owner.id, ids.org]);
      const both = Promise.all([save(), save()]);
      await new Promise((done) => setTimeout(done, 700));
      await holder.query("select pg_advisory_unlock_all()");
      await both;
    } finally {
      await holder.end();
    }
    const rows = await sql("select channel from app.alert_rules where workspace_id = $1 and scope->>'rule_target' = $2 and channel = 'email'", [ids.ws, ids.org]);
    expect(rows).toHaveLength(1);
  });

  it("pauses a channel the member deselects", async () => {
    const target = { kind: "org" as const, target: ids.org };
    const save = (channels: ("in_app" | "email")[]) =>
      own((tx) => saveRuleAlert(tx, target, { on: true, events: ["org.filing"], channels, cadence: "daily" }));
    await save(["in_app", "email"]);
    expect(await save(["in_app"])).toMatchObject({ on: true, channels: ["in_app"] });
    const rows = await sql(
      `select channel, paused_at is not null as paused from app.alert_rules
        where workspace_id = $1 and scope->>'rule_target' = $2 order by channel`,
      [ids.ws, ids.org],
    );
    expect(rows).toEqual([{ channel: "email", paused: true }, { channel: "in_app", paused: false }]);
    expect(await save(["in_app", "email"])).toMatchObject({ channels: ["in_app", "email"] });
  });
});

describe("queries per page", () => {
  /** How many statements `work` sends in one transaction. */
  async function statements(slugOf: string, work: (tx: Parameters<Parameters<typeof own<unknown>>[0]>[0]) => Promise<unknown>) {
    return own(async (tx) => {
      let n = 0;
      const query = tx.client.query.bind(tx.client);
      const client = new Proxy(tx.client, {
        get: (on, key) =>
          key === "query" ? (...args: unknown[]) => (n++, (query as (...a: unknown[]) => unknown)(...args)) : Reflect.get(on, key),
      });
      await work({ ...tx, client });
      return n;
    }, owner.id, slugOf);
  }

  it("does not grow with the number of follows or listed rulemakings", async () => {
    const big = `k944big-${t}`;
    const ws = await makeWorkspace(owner.id, big, "Big firm");
    await sql("update app.workspaces set plan = 'firm' where id = $1", [ws]);
    const list = await own((tx) => createList(tx, "Rules", null), owner.id, big);
    await own((tx) => addListRule(tx, list, RM), owner.id, big);
    await own((tx) => followTarget(tx, { kind: "org", target: ids.org }), owner.id, big);
    const before = [await statements(big, followedTargets), await statements(big, (tx) => listRules(tx, list))];
    for (const ref of [rm, { kind: "agency" as const, target: ids.agency }]) {
      await own((tx) => followTarget(tx, ref), owner.id, big);
    }
    await sql(
      `insert into app.watchlist_rules (workspace_id, watchlist_id, target, added_by)
       select $1, $2, $3 || '-' || g, $4 from generate_series(1, 300) g`,
      [ws, list, RM, owner.id],
    );
    expect([await statements(big, followedTargets), await statements(big, (tx) => listRules(tx, list))]).toEqual(before);
    expect((await own((tx) => followedTargets(tx), owner.id, big)).map((f) => f.kind).sort()).toEqual(["agency", "org", "rulemaking"]);
    const listed = await own((tx) => listRules(tx, list), owner.id, big);
    expect(listed).toHaveLength(200);
    expect(listed.find((r) => r.target === RM)).toMatchObject({ label: `WSR ${DOC}: Water rights`, path: `/rules/filings/${ids.filing}` });
  });
});
