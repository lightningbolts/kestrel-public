// K-981 (decision 0876): a rule reminder from end to end. A final rule took effect on a day when
// nothing ran; the reminder job records it, the dispatcher matches it to the member who follows the
// rulemaking, and it is in their bell, counted as unread, once. Both jobs are the real Python code,
// each as its own database role.
import { execFileSync } from "node:child_process";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inboxWithUnread } from "@/lib/data/inbox";
import { followTarget, ruleAlert, saveRuleAlert } from "@/lib/data/ruleFollows";
import { admin, cleanup, inWorkspace, makeUser, makeWorkspace, tag } from "./fixtures";

const t = tag();
const slug = `k981-${t}`;
const DOC = `91-${t.slice(0, 2)}-${t.slice(2, 8)}`;
const REPO = path.resolve(__dirname, "../../..");
const DB = process.env.KESTREL_DB_NAME ?? "kestrel";
let user: { id: string };
let agency = "";

async function sql<R extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}

function runJobs(): void {
  const script = [
    "import sys, pg8000.dbapi",
    "from kestrel_ingest import follow_events",
    "from kestrel_ingest.alerts import rule_match",
    "def db(role): return pg8000.dbapi.connect(host='localhost', database=sys.argv[1], user=role, password=role)",
    "follow_events.record_due(db('kestrel_normalizer'))",
    "conn = db('kestrel_ingest')",
    "while rule_match.match_pending(conn): pass",
  ].join("\n");
  execFileSync("uv", ["run", "--project", path.join(REPO, "services/ingest"), "python", "-c", script, DB], {
    stdio: "pipe",
    timeout: 120_000,
  });
}

beforeAll(async () => {
  user = await makeUser(t, "Follower");
  await makeWorkspace(user.id, slug, "Reminders");
  const [wa] = await sql<{ id: string }>("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'");
  const [a] = await sql<{ id: string }>(
    "insert into core.agencies (jurisdiction_id, name, normalized_name) values ($1, $2, $3) returning id",
    [wa!.id, `Reminders ${t}, Department of`, `department of reminders ${t}`],
  );
  agency = a!.id;
  const [rm] = await sql<{ id: string }>(
    "insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage) values ($1, $2, $3, 'Water rights', 'final') returning id",
    [wa!.id, DOC, agency],
  );
  await sql(
    `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, agency_id, rulemaking_id,
       title, filed_on, effective_on, first_seen_at, source_url, source_key, content_hash)
     values ($1, $2, 'final', 'x', $3, $4, 'Water rights', current_date - 40,
       (now() at time zone 'America/Los_Angeles')::date - 1, now() - interval '30 days',
       'https://example.test/f', $5, 'h')`,
    [wa!.id, DOC, agency, rm!.id, `wa-wsr:${DOC}`],
  );
  const target = { kind: "rulemaking" as const, target: `${wa!.id}|${DOC}` };
  await inWorkspace(user.id, slug, async (tx) => {
    await followTarget(tx, target);
    await ruleAlert(tx, target);
    await saveRuleAlert(tx, target, { on: true, events: ["rule.effective"], channels: ["in_app"], cadence: "instant" });
  });
});

afterAll(async () => {
  await sql("delete from core.follow_events where subject = $1", [DOC]);
  await sql("delete from core.rule_filings where document_number = $1", [DOC]);
  await sql("delete from core.rulemakings where agency_id = $1", [agency]);
  await sql("delete from core.agencies where id = $1", [agency]);
  await cleanup(t);
});

describe("a rule reminder", () => {
  it("reaches the follower's bell once, a day late", async () => {
    expect((await inboxWithUnread(user.id)).items).toHaveLength(0);
    runJobs();
    runJobs();
    const { items, unread } = await inboxWithUnread(user.id);
    expect(items).toHaveLength(1);
    expect(unread).toBe(1);
    expect(items[0]).toMatchObject({ identifier: `WSR ${DOC}`, read: false });
    expect(items[0]!.text).toMatch(/^Takes effect [A-Z][a-z]{2} \d{1,2}, \d{4}$/);
    expect(items[0]!.href).toMatch(/^\/rules\/filings\//);
  });
});
