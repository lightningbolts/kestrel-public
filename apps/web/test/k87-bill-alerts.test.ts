// K-87 (F-36, decision 0128): a member's own alert on a list or on one tracked bill, stored as
// app.alert_rules rows the dispatcher already matches ({"watchlists": [id]} and {"bills": [id]}).
// Core rows come from the shared fixtures, written as the superuser; app rows go through the web
// app's own code, so row-level security applies.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { addBills, createList, removeItem } from "@/lib/data/lists";
import {
  BILL_ALERT_CHANNELS,
  BILL_EVENT_KEYS,
  billAlert,
  billAlerts,
  billAlertSummary,
  billSettingOf,
  DEFAULT_BILL_EVENTS,
  listAlerts,
  saveBillAlert,
} from "@/lib/data/billAlerts";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `alerts-${t}`;
const freeSlug = `alerts-free-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let wsId: string;
let listId: string;
let freeList: string;

type RuleRow = { userId: string; channel: string; eventTypes: string[]; paused: boolean; cadence: string; scope: unknown };

async function rulesOf(userId: string, workspaceId: string): Promise<RuleRow[]> {
  const c = await admin();
  try {
    return (
      await c.query<RuleRow>(
        `select user_id as "userId", channel, event_types as "eventTypes", paused_at is not null as paused, cadence, scope
           from app.alert_rules where user_id = $1 and workspace_id = $2 order by channel, scope::text`,
        [userId, workspaceId],
      )
    ).rows;
  } finally {
    await c.end();
  }
}

async function auditCount(workspaceId: string): Promise<number> {
  const c = await admin();
  try {
    const r = await c.query<{ n: number }>(
      "select count(*)::int as n from app.audit_log where workspace_id = $1 and action like 'alert_rule.%'",
      [workspaceId],
    );
    return r.rows[0]!.n;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  editor = await makeUser(t, "Eddie");
  wsId = await makeWorkspace(owner.id, slug, "Alerts firm");
  const freeId = await makeWorkspace(owner.id, freeSlug, "Alerts free");
  await addMember(editor.id, wsId, "editor");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'advocate' where id = $1", [wsId]);
    await c.query("update app.workspaces set plan = 'public' where id = $1", [freeId]);
  } finally {
    await c.end();
  }
  listId = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Housing", null));
  await inWorkspace(owner.id, slug, (tx) => addBills(tx, listId, core.jurisdictionId, core.bills[0]!.identifier));
  freeList = await inWorkspace(owner.id, freeSlug, (tx) => createList(tx, "Watchlist", null));
}, 30_000);

afterAll(async () => cleanup(t), 30_000);

describe("list alerts", () => {
  it("lists every open list with the default setting, off, until one is saved", async () => {
    const rows = await inWorkspace(owner.id, slug, (tx) => listAlerts(tx));
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ listId, name: "Housing", billCount: 1, saved: false, on: false, channels: ["in_app"] });
    expect(rows[0]!.types).toEqual(DEFAULT_BILL_EVENTS);
  });

  it("stores one instant rule per channel, scoped to the list, audited", async () => {
    const before = await auditCount(wsId);
    const saved = await inWorkspace(owner.id, slug, (tx) =>
      saveBillAlert(tx, { kind: "list", id: listId }, { on: true, types: ["vote.recorded", "stage.changed"], channels: ["in_app", "email"] }),
    );
    // The alert bell reads in-app deliveries, so In Kestrel is a channel again (decision 0132).
    expect(BILL_ALERT_CHANNELS).toEqual(["in_app", "email"]);
    expect(saved).toEqual({ on: true, types: ["stage.changed", "vote.recorded"], channels: ["in_app", "email"] });
    const rules = await rulesOf(owner.id, wsId);
    expect(rules.map((r) => r.channel).sort()).toEqual(["email", "in_app"]);
    for (const r of rules) {
      expect(r.scope).toEqual({ watchlists: [listId] });
      expect(r.cadence).toBe("instant");
      expect(r.paused).toBe(false);
      expect(r.eventTypes).toEqual(["stage.changed", "vote.recorded"]);
    }
    expect(await auditCount(wsId)).toBe(before + 2);
    expect(billAlertSummary(saved)).toBe("activity (2 chosen), in Kestrel and by email");
  });

  it("turns off by pausing, keeps the choices, and empties a channel taken off", async () => {
    await inWorkspace(owner.id, slug, (tx) =>
      saveBillAlert(tx, { kind: "list", id: listId }, { on: true, types: ["vote.recorded"], channels: ["email"] }),
    );
    let rules = await rulesOf(owner.id, wsId);
    expect(rules.find((r) => r.channel === "in_app")!.eventTypes).toEqual([]);
    const off = await inWorkspace(owner.id, slug, (tx) =>
      saveBillAlert(tx, { kind: "list", id: listId }, { on: false, types: ["vote.recorded"], channels: ["email"] }),
    );
    expect(off).toEqual({ on: false, types: ["vote.recorded"], channels: ["email"] });
    expect(billAlertSummary(off)).toBe("off");
    rules = await rulesOf(owner.id, wsId);
    expect(rules.every((r) => r.paused)).toBe(true);
  });

  it("refuses an alert that is on with nothing chosen", async () => {
    await expect(
      inWorkspace(owner.id, slug, (tx) => saveBillAlert(tx, { kind: "list", id: listId }, { on: true, types: [], channels: ["email"] })),
    ).rejects.toThrow(/Pick at least one kind of activity/);
  });

  it("is each member's own: another member sees the default and cannot read the rule", async () => {
    const rows = await inWorkspace(editor.id, slug, (tx) => listAlerts(tx));
    expect(rows[0]).toMatchObject({ saved: false, on: false });
    const seen = await inWorkspace(editor.id, slug, async (tx) =>
      (await tx.client.query("select 1 from app.alert_rules where workspace_id = $1 and user_id = $2", [wsId, owner.id])).rowCount,
    );
    expect(seen).toBe(0);
  });

  it("offers In Kestrel only on the Free plan", async () => {
    const saved = await inWorkspace(owner.id, freeSlug, (tx) =>
      saveBillAlert(tx, { kind: "list", id: freeList }, { on: true, types: ["vote.recorded"], channels: ["in_app", "email"] }),
    );
    expect(saved.channels).toEqual(["in_app"]);
    await expect(
      inWorkspace(owner.id, freeSlug, (tx) =>
        saveBillAlert(tx, { kind: "list", id: freeList }, { on: true, types: ["vote.recorded"], channels: ["email"] }),
      ),
    ).rejects.toThrow(/Pick at least one kind of activity/);
  });

  it("refuses a list from another workspace", async () => {
    await expect(
      inWorkspace(owner.id, slug, (tx) => saveBillAlert(tx, { kind: "list", id: freeList }, { on: true, types: ["vote.recorded"], channels: ["email"] })),
    ).rejects.toThrow("That list is archived or you cannot see it.");
  });
});

describe("bill alerts", () => {
  it("refuses a bill the workspace does not track", async () => {
    await expect(
      inWorkspace(owner.id, slug, (tx) =>
        saveBillAlert(tx, { kind: "bill", id: core.bills[1]!.id }, { on: true, types: ["vote.recorded"], channels: ["email"] }),
      ),
    ).rejects.toThrow("This workspace does not track that bill.");
  });

  it("stores a rule scoped to the one bill and lists it under Bills", async () => {
    const bill = core.bills[0]!;
    expect(await inWorkspace(owner.id, slug, (tx) => billAlert(tx, { kind: "bill", id: bill.id }))).toMatchObject({ on: false });
    await inWorkspace(owner.id, slug, (tx) =>
      saveBillAlert(tx, { kind: "bill", id: bill.id }, { on: true, types: ["hearing.scheduled"], channels: ["email"] }),
    );
    const rules = (await rulesOf(owner.id, wsId)).filter((r) => JSON.stringify(r.scope).includes("bills"));
    expect(rules).toEqual([
      { userId: owner.id, channel: "email", eventTypes: ["hearing.scheduled"], paused: false, cadence: "instant", scope: { bills: [bill.id] } },
    ]);
    const listed = await inWorkspace(owner.id, slug, (tx) => billAlerts(tx));
    expect(listed).toEqual([
      expect.objectContaining({ billId: bill.id, identifier: bill.identifier, tracked: true, on: true, types: ["hearing.scheduled"] }),
    ]);
    expect(await inWorkspace(editor.id, slug, (tx) => billAlerts(tx))).toEqual([]);
  });

  it("keeps an alert that is on listed and removable after the bill leaves its last list", async () => {
    const bill = core.bills[0]!;
    const c = await admin();
    let itemId: string;
    try {
      itemId = (
        await c.query<{ id: string }>("select id from app.watchlist_items where workspace_id = $1 and bill_id = $2", [wsId, bill.id])
      ).rows[0]!.id;
    } finally {
      await c.end();
    }
    expect(await inWorkspace(owner.id, slug, (tx) => removeItem(tx, itemId))).toBe(true);
    const listed = await inWorkspace(owner.id, slug, (tx) => billAlerts(tx));
    expect(listed).toEqual([expect.objectContaining({ billId: bill.id, tracked: false, on: true })]);
    // It cannot be turned on again while untracked, but it can be turned off.
    await expect(
      inWorkspace(owner.id, slug, (tx) =>
        saveBillAlert(tx, { kind: "bill", id: bill.id }, { on: true, types: ["vote.recorded"], channels: ["email"] }),
      ),
    ).rejects.toThrow("This workspace does not track that bill.");
    const off = await inWorkspace(owner.id, slug, (tx) =>
      saveBillAlert(tx, { kind: "bill", id: bill.id }, { on: false, types: ["hearing.scheduled"], channels: ["email"] }),
    );
    expect(off.on).toBe(false);
    const rules = (await rulesOf(owner.id, wsId)).filter((r) => JSON.stringify(r.scope).includes("bills"));
    expect(rules.every((r) => r.paused)).toBe(true);
    // Once off, the untracked bill leaves the list.
    expect(await inWorkspace(owner.id, slug, (tx) => billAlerts(tx))).toEqual([]);
  });
});

describe("settings from rule rows", () => {
  it("ignores Slack rows and rows with no event types", () => {
    expect(
      billSettingOf([
        { channel: "slack", eventTypes: ["vote.recorded"], paused: false },
        { channel: "email", eventTypes: [], paused: false },
        { channel: "in_app", eventTypes: ["stage.changed"], paused: false },
        { channel: "email", eventTypes: ["vote.recorded"], paused: true },
      ]),
    ).toEqual({ on: true, types: ["stage.changed", "vote.recorded"], channels: ["in_app"] });
  });
});

/** Every Python file under a directory. */
function pyFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? pyFiles(p) : p.endsWith(".py") ? [p] : [];
  });
}

describe("offered event types", () => {
  it("are all types the normalizer emits, so no choice is dead", () => {
    const src = pyFiles(join(__dirname, "../../../services/ingest/src/kestrel_ingest"))
      .map((f) => readFileSync(f, "utf8"))
      .join("\n");
    const emitted = new Set<string>();
    for (const m of src.matchAll(/Event\(\s*"([a-z_]+\.[a-z_]+)"/g)) emitted.add(m[1]!);
    // pipeline/commit.py writes bill.enacted and bill.vetoed as Event(f"bill.{t.to_stage}", ...).
    if (/Event\(f"bill\.\{t\.to_stage\}"/.test(src)) {
      const ends = src.match(/t\.to_stage in \{([^}]*)\}/)?.[1] ?? "";
      for (const m of ends.matchAll(/"([a-z_]+)"/g)) emitted.add(`bill.${m[1]}`);
    }
    // K-94 (#162) emits fiscal_note.added through pipeline/commit.py once it merges.
    const pending = new Set(["fiscal_note.added"]);
    expect(emitted.has("stage.changed")).toBe(true);
    expect(BILL_EVENT_KEYS.filter((t) => !emitted.has(t) && !pending.has(t))).toEqual([]);
    expect(BILL_EVENT_KEYS).not.toContain("amendment.changed");
  });
});
