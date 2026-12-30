// K-634 (decision 0653): a member's own topic alerts, stored as app.alert_rules rows with the scope
// {"filter": {...}} that the dispatcher matches. Core rows come from the shared fixtures as the
// superuser; app rows go through the web app's own code, so row-level security applies.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  cleanDraft,
  previewTopicAlert,
  readTopicSentence,
  removeTopicAlert,
  saveTopicAlert,
  setTopicAlertOn,
  TOPIC_ALERT_LIMIT,
  TopicAlertRefused,
  topicAlerts,
  type TopicDraft,
} from "@/lib/data/topicAlerts";
import { fill, TOPIC_COPY } from "@/lib/topicAlertCopy";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `topics-${t}`;
const freeSlug = `topics-free-${t}`;
const word = `zq${t}`.replace(/[^a-z0-9]/g, "");
let core: Core;
let owner: { id: string };
let editor: { id: string };
let wsId: string;
let runId: string;

async function sql<T extends object>(text: string, params: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query<T>(text, params)).rows;
  } finally {
    await c.end();
  }
}

const draft = (over: Partial<TopicDraft> = {}): TopicDraft => ({
  said: `Bills about ${word}`,
  q: word,
  text: false,
  places: [],
  types: ["stage.changed", "bill.introduced"],
  channels: ["in_app", "email"],
  ...over,
});

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owner");
  editor = await makeUser(t, "Editor");
  wsId = await makeWorkspace(owner.id, slug, "Topic firm");
  await addMember(editor.id, wsId, "editor");
  await sql("update app.workspaces set plan = 'advocate' where id = $1", [wsId]);
  await makeWorkspace(owner.id, freeSlug, "Free firm");
  // One fixture bill is about the test's own word, and it moved today.
  const bill = core.bills[1]!.id;
  await sql("update core.bills set title = $2 where id = $1", [bill, `Concerning ${word} permits`]);
  const [run] = await sql<{ id: string }>(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
     values ('k629-test', $1, 'live', 'succeeded', 'test') returning id`,
    [core.jurisdictionId],
  );
  runId = run!.id;
  const [k] = await sql<{ id: string }>(
    "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'stage.changed', $2) returning id",
    [bill, `k629-${t}`],
  );
  await sql(
    `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
     values ($1, $2, 'stage.changed', current_date, now(), '{}', $3)`,
    [k!.id, bill, runId],
  );
});

afterAll(async () => {
  await sql("delete from core.bill_events where run_id = $1", [runId]);
  await sql("delete from ingest.runs where id = $1", [runId]);
  await cleanup(t);
});

describe("topic alerts (K-634)", () => {
  it("saves one row per channel with the filter scope, and lists it", async () => {
    const saved = await inWorkspace(owner.id, slug, (tx) => saveTopicAlert(tx, null, draft({ places: ["wa"], text: true })));
    expect(saved).toMatchObject({ on: true, q: word, text: true, places: ["wa"], channels: ["in_app", "email"] });
    const rows = await sql<{ channel: string; scope: { filter: Record<string, unknown> }; event_types: string[] }>(
      "select channel, scope, event_types from app.alert_rules where workspace_id = $1 and user_id = $2 order by channel",
      [wsId, owner.id],
    );
    expect(rows.map((r) => r.channel)).toEqual(["email", "in_app"]);
    expect(rows[0]!.scope.filter).toEqual({ key: saved.key, said: `Bills about ${word}`, q: word, text: true, jurisdictions: ["wa"] });
    expect(rows[0]!.event_types).toEqual(["bill.introduced", "stage.changed"]);
    const listed = await inWorkspace(owner.id, slug, (tx) => topicAlerts(tx));
    expect(listed).toEqual([saved]);
    const audits = await sql<{ n: number }>(
      "select count(*)::int as n from app.audit_log where workspace_id = $1 and action = 'alert_rule.create'",
      [wsId],
    );
    expect(audits[0]!.n).toBe(2);
  });

  it("each member sees only their own", async () => {
    expect(await inWorkspace(editor.id, slug, (tx) => topicAlerts(tx))).toEqual([]);
    const [mine] = await inWorkspace(owner.id, slug, (tx) => topicAlerts(tx));
    await expect(inWorkspace(editor.id, slug, (tx) => removeTopicAlert(tx, mine!.key))).rejects.toThrow(TopicAlertRefused);
    await expect(inWorkspace(editor.id, slug, (tx) => saveTopicAlert(tx, mine!.key, draft()))).rejects.toThrow(TopicAlertRefused);
  });

  it("edits in place, taking a channel off keeps its row with no activity", async () => {
    const [a] = await inWorkspace(owner.id, slug, (tx) => topicAlerts(tx));
    const saved = await inWorkspace(owner.id, slug, (tx) => saveTopicAlert(tx, a!.key, draft({ channels: ["in_app"], places: [] })));
    expect(saved).toMatchObject({ key: a!.key, channels: ["in_app"], places: [] });
    const rows = await sql<{ channel: string; n: number }>(
      "select channel, cardinality(event_types) as n from app.alert_rules where workspace_id = $1 and user_id = $2 order by channel",
      [wsId, owner.id],
    );
    expect(rows).toEqual([
      { channel: "email", n: 0 },
      { channel: "in_app", n: 2 },
    ]);
  });

  it("turns off and on, keeping the choices", async () => {
    const [a] = await inWorkspace(owner.id, slug, (tx) => topicAlerts(tx));
    const off = await inWorkspace(owner.id, slug, (tx) => setTopicAlertOn(tx, a!.key, false));
    expect(off).toMatchObject({ on: false, types: a!.types, channels: ["in_app"] });
    const on = await inWorkspace(owner.id, slug, (tx) => setTopicAlertOn(tx, a!.key, true));
    expect(on).toMatchObject({ on: true, types: a!.types });
  });

  it("previews by the same rule the dispatcher uses", async () => {
    const hit = await inWorkspace(owner.id, slug, (tx) => previewTopicAlert(tx, draft()));
    expect(hit.count).toBe(1);
    expect(hit.examples[0]).toMatchObject({ id: core.bills[1]!.id, identifier: "HB 2" });
    expect(hit.examples[0]!.href).toMatch(/^\/bills\/t[a-z0-9]+\/2027-2028\/hb-2$/);
    // Another state, other activity, or an excluded word: nothing.
    expect((await inWorkspace(owner.id, slug, (tx) => previewTopicAlert(tx, draft({ places: ["wa"] })))).count).toBe(0);
    expect((await inWorkspace(owner.id, slug, (tx) => previewTopicAlert(tx, draft({ types: ["vote.recorded"] })))).count).toBe(0);
    expect((await inWorkspace(owner.id, slug, (tx) => previewTopicAlert(tx, draft({ q: `${word} -permits` })))).count).toBe(0);
  });

  it("refuses an alert that could never match, and common words alone", async () => {
    expect(() => cleanDraft(draft({ q: " ", places: [] }), "advocate")).toThrow(TOPIC_COPY.errNoTopic);
    expect(() => cleanDraft(draft({ types: [] }), "advocate")).toThrow(TOPIC_COPY.errNoActivity);
    await expect(inWorkspace(owner.id, slug, (tx) => saveTopicAlert(tx, null, draft({ q: "the and of" })))).rejects.toThrow(
      TOPIC_COPY.errCommon,
    );
  });

  it("drops email and the after-enactment dates on the Free plan", async () => {
    const saved = await inWorkspace(owner.id, freeSlug, (tx) =>
      saveTopicAlert(tx, null, draft({ types: ["law.effective", "stage.changed"], channels: ["in_app", "email"] })),
    );
    expect(saved).toMatchObject({ types: ["stage.changed"], channels: ["in_app"] });
    await expect(
      inWorkspace(owner.id, freeSlug, (tx) => saveTopicAlert(tx, null, draft({ channels: ["email"] }))),
    ).rejects.toThrow(TOPIC_COPY.errNoChannel);
  });

  it("removes an alert without deleting its rows, and caps how many a member keeps", async () => {
    const [a] = await inWorkspace(owner.id, slug, (tx) => topicAlerts(tx));
    await inWorkspace(owner.id, slug, (tx) => removeTopicAlert(tx, a!.key));
    expect(await inWorkspace(owner.id, slug, (tx) => topicAlerts(tx))).toEqual([]);
    const kept = await sql<{ n: number; live: number }>(
      `select count(*)::int as n, count(*) filter (where paused_at is null or cardinality(event_types) > 0)::int as live
         from app.alert_rules where workspace_id = $1 and user_id = $2`,
      [wsId, owner.id],
    );
    expect(kept[0]).toEqual({ n: 2, live: 0 });
    await inWorkspace(owner.id, slug, async (tx) => {
      for (let i = 0; i < TOPIC_ALERT_LIMIT; i++) await saveTopicAlert(tx, null, draft({ q: `${word} n${i}`, channels: ["in_app"] }));
    });
    await expect(inWorkspace(owner.id, slug, (tx) => saveTopicAlert(tx, null, draft()))).rejects.toThrow(fill(TOPIC_COPY.errLimit, { limit: TOPIC_ALERT_LIMIT }));
  });

  it("a sentence read in the browser saves as read", async () => {
    const d = readTopicSentence(`Tell me when a bill about ${word} gets a hearing in Washington`);
    expect(d).toMatchObject({ q: word, places: ["wa"], types: ["hearing.scheduled", "hearing.changed"] });
  });
});
