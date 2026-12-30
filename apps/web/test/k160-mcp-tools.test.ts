// K-160 Done when: the MCP tools (decision 0157). Each tier lists and may call exactly its tools,
// and a plan error names the plan and links pricing. The daily cap stops the 101st free call and
// not a paid one. The global free switch stops free calls and leaves paid ones. Repeated free calls
// for one bill read the database once. Every tool keeps its cap and returns source and as_of, never
// source 'mock'. Tools run as the user: two users on one pooled connection never see each other's
// rows, two workspaces never return a row from the wrong one, and a client guest gets an error from
// every workspace tool.
import type { ClientBase, Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { decode, encode, sharedRead } from "@/lib/cache";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { callTool, handleMessage, userTier, type McpDeps } from "@/lib/mcp/server";
import { ALL_TOOLS, BILL_TOOLS, DAILY_CAP, pricingUrl, TEXT_CAP, type Tier } from "@/lib/mcp/tiers";
import { sliceText, type SharedRead } from "@/lib/mcp/tools";
import { kvUsage, type Usage } from "@/lib/mcp/usage";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

const t = tag();
const ORIGIN = "https://kestrel.test";
let core: Core;
let shared: Client;
type U = { id: string; email: string };
let free: U; // no paid workspace
let advocate: U; // an Advocate personal workspace
let team: U; // a Team workspace, and a member of a free one
let other: U; // a second Team workspace
let guest: U; // a client guest in team's workspace
let teamList: string;
let otherList: string;
let freeWsSlug: string;
let runId: string;

/** A shared read that keeps every value in memory and counts the database reads. */
function countingShared(): SharedRead & { reads: number } {
  const store = new Map<string, string>();
  const fn = (async <T>(key: readonly unknown[], read: (c: ClientBase) => Promise<T>) => {
    const k = JSON.stringify(key);
    const hit = store.get(k);
    if (hit !== undefined) return decode<T>(hit);
    fn.reads += 1;
    const value = await asUser(null, (_db, c) => read(c), { readOnly: true });
    store.set(k, encode(value));
    return decode<T>(store.get(k)!);
  }) as SharedRead & { reads: number };
  fn.reads = 0;
  return fn;
}

function deps(userId: string, over: Partial<McpDeps> = {}): McpDeps {
  return {
    userId,
    origin: ORIGIN,
    limiter: memoryMcpLimiter(),
    usage: kvUsage(memoryKV()),
    dbBusy: async () => false,
    shared: sharedRead,
    tierOf: (id) => userTier(id),
    ...over,
  };
}

type Result = { isError: boolean; content: { text: string }[]; structuredContent?: Record<string, unknown> };
const call = (d: McpDeps, name: string, args: Record<string, unknown> = {}) => callTool(d, name, args) as Promise<Result>;

async function setPlan(slug: string, plan: Tier) {
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = $1 where slug = $2", [plan, slug]);
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  [free, advocate, team, other, guest] = (await Promise.all(
    ["Fran", "Ada", "Tess", "Otto", "Gus"].map((n) => makeUser(t, n)),
  )) as [U, U, U, U, U];
  freeWsSlug = `fran-${t}`;
  await makeWorkspace(free.id, freeWsSlug, "Fran free");
  await makeWorkspace(advocate.id, `ada-${t}`, "Ada personal");
  const teamWs = await makeWorkspace(team.id, `tess-${t}`, "Tess firm");
  await makeWorkspace(other.id, `otto-${t}`, "Otto firm");
  await setPlan(`ada-${t}`, "advocate");
  await setPlan(`tess-${t}`, "team");
  await setPlan(`otto-${t}`, "team");
  // Tess also belongs to Fran's free workspace.
  const franWs = await asUser(free.id, async (_db, c) => (await c.query<{ id: string }>("select id from app.workspaces where slug = $1", [freeWsSlug])).rows[0]!.id);
  await addMember(team.id, franWs, "editor");
  await addMember(advocate.id, franWs, "viewer");
  let clientId = "";
  teamList = await inWorkspace(team.id, `tess-${t}`, async (tx) => {
    clientId = await addClient(tx, "Tenants Union");
    const id = await createList(tx, "Tess housing", null);
    await addBills(tx, id, core.jurisdictionId, "HB 1, HB 2");
    return id;
  });
  await addMember(guest.id, teamWs, "guest", clientId);
  otherList = await inWorkspace(other.id, `otto-${t}`, async (tx) => {
    const id = await createList(tx, "Otto water", null);
    await addBills(tx, id, core.jurisdictionId, "HB 3");
    return id;
  });
  const c = await admin();
  try {
    await c.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
       select $1, n, 'Sec. ' || n || '.', repeat('x', 4000), (n - 1) * 4000, n * 4000 from generate_series(1, 10) n`,
      [core.versionId],
    );
    runId = (
      await c.query<{ id: string }>(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
         values ('k160-test', $1, 'live', 'succeeded', 'test') returning id`,
        [core.jurisdictionId],
      )
    ).rows[0]!.id;
    for (const [i, b] of core.bills.entries()) {
      const k = await c.query<{ id: string }>(
        "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id",
        [b.id, `k160-${t}-${i}`],
      );
      await c.query(
        `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
         values ($1, $2, 'action.added', current_date, now(), '{}', $3)`,
        [k.rows[0]!.id, b.id, runId],
      );
    }
  } finally {
    await c.end();
  }
  shared = await webClient();
});

afterAll(async () => {
  await shared?.end();
  const c = await admin();
  try {
    await c.query("delete from core.bill_events where run_id in (select id from ingest.runs where adapter = 'k160-test' and jurisdiction_id = $1)", [core.jurisdictionId]);
    await c.query("delete from ingest.runs where adapter = 'k160-test' and jurisdiction_id = $1", [core.jurisdictionId]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

describe("tiers", () => {
  it("reads each user's highest plan, ignoring guest memberships", async () => {
    expect(await userTier(free.id)).toBe("public");
    expect(await userTier(advocate.id)).toBe("advocate");
    expect(await userTier(team.id)).toBe("team");
    expect(await userTier(guest.id)).toBe("public");
  });

  it("lists exactly each tier's tools", async () => {
    const names = async (u: U) => {
      const res = await handleMessage(deps(u.id), { jsonrpc: "2.0", id: 1, method: "tools/list" });
      return ((await res!.json()) as { result: { tools: { name: string }[] } }).result.tools.map((x) => x.name);
    };
    expect(await names(free)).toEqual([...BILL_TOOLS]);
    expect(await names(advocate)).toEqual([...ALL_TOOLS]);
    expect(await names(team)).toEqual([...ALL_TOOLS]);
  });

  it("refuses a free user's workspace tools with an error that names the plan and links pricing", async () => {
    for (const name of ["list_workspaces", "get_list", "recent_events"]) {
      const r = await call(deps(free.id), name, { workspace: freeWsSlug });
      expect(r.isError).toBe(true);
      expect(r.content[0]!.text).toContain("Advocate");
      expect(r.content[0]!.text).toContain(pricingUrl(ORIGIN));
    }
  });

  it("refuses a free workspace for a paid user, naming the plan", async () => {
    const r = await call(deps(team.id), "recent_events", { workspace: freeWsSlug });
    expect(r.isError).toBe(true);
    expect(r.content[0]!.text).toMatch(/free plan.*Team.*Advocate/);
    expect(r.content[0]!.text).toContain(pricingUrl(ORIGIN));
    const ws = await call(deps(team.id), "list_workspaces");
    const body = ws.structuredContent as { workspaces: { workspace: string }[]; not_open_to_assistants: { workspace: string }[] };
    expect(body.workspaces.map((w) => w.workspace)).toEqual([`tess-${t}`]);
    expect(body.not_open_to_assistants.map((w) => w.workspace)).toEqual([freeWsSlug]);
  });

  it("refuses an Advocate user's call on a free workspace, naming the plan", async () => {
    const r = await call(deps(advocate.id), "get_list", { workspace: freeWsSlug, list_id: teamList });
    expect(r.isError).toBe(true);
    expect(r.content[0]!.text).toMatch(/free plan.*Team/);
    expect(r.content[0]!.text).toContain(pricingUrl(ORIGIN));
  });

  it("lets Advocate read its own lists and events", async () => {
    const list = await inWorkspace(advocate.id, `ada-${t}`, async (tx) => {
      const id = await createList(tx, "Ada schools", null);
      await addBills(tx, id, core.jurisdictionId, "HB 3");
      return id;
    });
    const got = await call(deps(advocate.id), "get_list", { workspace: `ada-${t}`, list_id: list });
    expect(got.isError).toBe(false);
    expect((got.structuredContent!.bills as { identifier: string }[]).map((b) => b.identifier)).toEqual(["HB 3"]);
    const ev = await call(deps(advocate.id), "recent_events", { workspace: `ada-${t}` });
    expect((ev.structuredContent!.events as { identifier: string }[]).map((e) => e.identifier)).toEqual(["HB 3"]);
  });
});

describe("caps and the free switch", () => {
  it("refuses the 101st free call of the day, and not a paid one", async () => {
    const usage = kvUsage(memoryKV());
    const limiter = { allow: async () => true };
    const bill = core.bills[0]!.id;
    for (let i = 0; i < DAILY_CAP.public; i++) {
      await usage.record({ userId: free.id, tier: "public", tool: "get_bill", cached: true });
    }
    const r = await call(deps(free.id, { usage, limiter }), "get_bill", { bill_id: bill });
    expect(r.isError).toBe(true);
    expect(r.content[0]!.text).toContain("100");
    expect(r.content[0]!.text).toContain("Advocate");
    expect(r.content[0]!.text).toContain(pricingUrl(ORIGIN));
    for (let i = 0; i < DAILY_CAP.public; i++) {
      await usage.record({ userId: team.id, tier: "team", tool: "get_bill", cached: null });
    }
    expect((await call(deps(team.id, { usage, limiter }), "get_bill", { bill_id: bill })).isError).toBe(false);
  });

  it("stops free calls and not paid calls when the free switch trips", async () => {
    const bill = core.bills[0]!.id;
    const total: Usage = { ...kvUsage(memoryKV()), freeTotal: async () => 50_000 };
    expect((await call(deps(free.id, { usage: total }), "get_bill", { bill_id: bill })).content[0]!.text).toMatch(/free calls are paused/);
    expect((await call(deps(team.id, { usage: total }), "get_bill", { bill_id: bill })).isError).toBe(false);
    const busy = async () => true;
    expect((await call(deps(free.id, { dbBusy: busy }), "get_bill", { bill_id: bill })).content[0]!.text).toMatch(/free calls are paused/);
    expect((await call(deps(team.id, { dbBusy: busy }), "get_bill", { bill_id: bill })).isError).toBe(false);
  });

  it("holds free calls to 20 a minute and paid calls to 60", async () => {
    const limiter = memoryMcpLimiter(() => 1_000);
    const bill = core.bills[1]!.id;
    const s = countingShared();
    for (let i = 0; i < 20; i++) expect((await call(deps(free.id, { limiter, shared: s }), "get_bill", { bill_id: bill })).isError).toBe(false);
    expect((await call(deps(free.id, { limiter, shared: s }), "get_bill", { bill_id: bill })).content[0]!.text).toMatch(/20 a minute/);
    for (let i = 0; i < 60; i++) expect(await limiter.allow("paid", team.id)).toBe(true);
    expect(await limiter.allow("paid", team.id)).toBe(false);
  });

  it("reads the database once for repeated free calls on one bill, and counts the cache hits", async () => {
    const s = countingShared();
    const kv = memoryKV();
    const usage = kvUsage(kv);
    const bill = core.bills[0]!.id;
    for (let i = 0; i < 5; i++) {
      const r = await call(deps(free.id, { shared: s, usage }), "get_bill", { bill_id: bill });
      expect(r.isError).toBe(false);
    }
    expect(s.reads).toBe(1);
    const today = await usage.today();
    expect(today.byTier.public).toBe(5);
    expect(today.byTool.get_bill).toBe(5);
    expect(today.freeFromCache).toBe(4);
  });

  it("never reads a paid call through the shared cache", async () => {
    const s = countingShared();
    await call(deps(team.id, { shared: s }), "get_bill", { bill_id: core.bills[0]!.id });
    expect(s.reads).toBe(0);
  });
});

describe("results", () => {
  const sources = (r: Result) => {
    expect(r.isError, r.content[0]?.text).toBe(false);
    const body = r.structuredContent!;
    expect(typeof body.source).toBe("string");
    expect(body.source).not.toBe("mock");
    expect("as_of" in body).toBe(true);
    expect(JSON.stringify(body)).not.toMatch(/"source":"mock"/);
    return body;
  };

  it("every tool returns source and as_of and keeps its cap", async () => {
    const d = deps(team.id);
    const search = sources(await call(d, "search_bills", { query: "Concerning", limit: 500 }));
    expect(search.cap).toBe(25);
    expect((search.bills as unknown[]).length).toBeLessThanOrEqual(25);
    const bill = sources(await call(d, "get_bill", { bill_id: core.bills[0]!.id }));
    expect(bill.actions_cap).toBe(50);
    const text = sources(await call(d, "get_bill_text", { bill_id: core.bills[0]!.id, max_chars: 1_000_000 }));
    expect(text.cap).toBe(TEXT_CAP.paid);
    expect((text.text as string).length).toBeLessThanOrEqual(TEXT_CAP.paid);
    expect(text.next_start).toBe(TEXT_CAP.paid);
    const freeText = sources(await call(deps(free.id), "get_bill_text", { bill_id: core.bills[0]!.id }));
    expect((freeText.text as string).length).toBeLessThanOrEqual(TEXT_CAP.free);
    const vote = sources(await call(d, "get_vote", { vote_id: core.voteId }));
    expect(JSON.stringify(vote)).toContain('"Aye"');
    expect(JSON.stringify(vote)).toContain('"Nay"');
    expect(JSON.stringify(vote)).not.toMatch(/"Yes"|"No"/);
    sources(await call(d, "list_workspaces"));
    const list = sources(await call(d, "get_list", { workspace: `tess-${t}`, list_id: teamList }));
    expect(list.cap).toBe(200);
    const ev = sources(await call(d, "recent_events", { workspace: `tess-${t}`, limit: 1000, since: "2000-01-01" }));
    expect(ev.cap).toBe(100);
    expect(ev.days_back_cap).toBe(30);
  });
});

describe("bill text past a gap", () => {
  const sources = (r: Result) => {
    expect(r.isError, r.content[0]?.text).toBe(false);
    return r.structuredContent!;
  };

  it("starts a page in a stretch no section holds at the next section (K-457)", async () => {
    const c = await admin();
    let versionId = "";
    try {
      versionId = (
        await c.query<{ id: string }>(
          `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
           values ($1, $2, 'Gap', 90, 'https://example.test/gap') returning id`,
          [core.bills[1]!.id, `k457-${t}`],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
         values ($1, 1, 'Sec. 1.', 'Sec. 1. First.', 50000, 50014), ($1, 2, 'Sec. 2.', 'Sec. 2. Second.', 80000, 80015)`,
        [versionId],
      );
      const d = deps(team.id);
      const first = sources(await call(d, "get_bill_text", { bill_id: core.bills[1]!.id, version_id: versionId, max_chars: 100 }));
      expect(first.start).toBe(50000);
      expect((first.text as string).startsWith("Sec. 1. First.")).toBe(true);
      expect(first.next_start).toBe(50100);
      const second = sources(await call(d, "get_bill_text", { bill_id: core.bills[1]!.id, version_id: versionId, start: 50100, max_chars: 100 }));
      expect(second.start).toBe(80000);
      expect(second.text).toBe("Sec. 2. Second.");
      expect(second.next_start).toBeNull();
    } finally {
      if (versionId) await c.query("delete from core.bill_versions where id = $1", [versionId]);
      await c.end();
    }
  });
});

describe("bill text pages", () => {
  it("rebuilds the whole text across pages when sections leave gaps", () => {
    // Each section holds 3,999 characters of a 4,000-character range: the dropped newline is a gap.
    const sections = [0, 1, 2].map((n) => ({
      charStart: n * 4000,
      charEnd: (n + 1) * 4000,
      body: Array.from({ length: 3999 }, (_, i) => String.fromCharCode(65 + ((n * 3999 + i) % 26))).join(""),
    }));
    const whole = sections.map((s) => s.body + "\n").join("");
    const total = 12000;
    let start = 0;
    let rebuilt = "";
    while (start < total) {
      const end = Math.min(total, start + 2500);
      const page = sliceText(sections, start, end);
      expect(page.length).toBe(end - start);
      rebuilt += page;
      start = end;
    }
    expect(rebuilt).toBe(whole);
  });
});

describe("usage counts", () => {
  it("returns the result when the count cannot be written", async () => {
    const failing: Usage = { ...kvUsage(memoryKV()), record: async () => { throw new Error("429 Too Many Requests"); } };
    const r = await call(deps(team.id, { usage: failing }), "get_bill", { bill_id: core.bills[0]!.id });
    expect(r.isError, r.content[0]?.text).toBe(false);
  });
});

describe("row-level security", () => {
  it("two users on one pooled connection never see each other's rows", async () => {
    const tx = { client: shared };
    const a = await call(deps(team.id, { tx }), "list_workspaces");
    const b = await call(deps(other.id, { tx }), "list_workspaces");
    const listIds = (r: Result) =>
      (r.structuredContent!.workspaces as { lists: { list_id: string }[] }[]).flatMap((w) => w.lists.map((l) => l.list_id));
    expect(listIds(a)).toEqual([teamList]);
    expect(listIds(b)).toEqual([otherList]);
    const setting = await shared.query<{ v: string | null }>("select current_setting('app.user_id', true) as v");
    expect(setting.rows[0]?.v ?? "").toBe("");
  });

  it("never returns a row from the wrong workspace", async () => {
    // Tess names her own workspace with Otto's list id: no row comes back.
    const wrong = await call(deps(team.id), "get_list", { workspace: `tess-${t}`, list_id: otherList });
    expect(wrong.isError).toBe(true);
    // Tess names Otto's workspace: she is not a member.
    const notMine = await call(deps(team.id), "recent_events", { workspace: `otto-${t}` });
    expect(notMine.isError).toBe(true);
    expect(notMine.content[0]!.text).toMatch(/not a member/);
    const mine = await call(deps(team.id), "recent_events", { workspace: `tess-${t}` });
    expect((mine.structuredContent!.events as { identifier: string }[]).map((e) => e.identifier).sort()).toEqual(["HB 1", "HB 2"]);
  });

  it("gives a client guest an error from every workspace tool", async () => {
    // A guest in a Team workspace: a paid tier would list the tools, so test the tools as Team.
    const d = deps(guest.id, { tierOf: async () => "team" });
    const ws = await call(d, "list_workspaces");
    expect((ws.structuredContent!.workspaces as unknown[]).length).toBe(0);
    for (const [name, args] of [
      ["get_list", { workspace: `tess-${t}`, list_id: teamList }],
      ["recent_events", { workspace: `tess-${t}` }],
    ] as const) {
      const r = await call(d, name, args);
      expect(r.isError).toBe(true);
      expect(r.content[0]!.text).toMatch(/guests/);
    }
    // And as the guest they are: the free tier has no workspace tools at all.
    for (const name of ["list_workspaces", "get_list", "recent_events"]) {
      expect((await call(deps(guest.id), name, { workspace: `tess-${t}`, list_id: teamList })).isError).toBe(true);
    }
  });
});
