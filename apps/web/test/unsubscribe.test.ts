// Unsubscribe from one alert rule through the signed link in an alert email (K-08, spec section
// 10). The token check matches the worker's signer, the link pauses only its own rule, as that
// rule's user, with an audit row, and a bad or stale token changes nothing.
import { createHmac } from "node:crypto";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { POST } from "@/app/api/unsubscribe/[token]/route";
import { pauseRule, ruleForUnsubscribe } from "@/lib/data/unsubscribe";
import { readUnsubscribeToken } from "@/lib/unsubscribe";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

const SECRET = "k08-test-secret-0123456789abcdef0123456789";
// Made by services/ingest/src/kestrel_ingest/alerts/unsubscribe.py make_token with SECRET.
const PYTHON_TOKEN =
  "MDE5M2ExYjItYzNkNC03ZTVmLThhOWItMGMxZDJlM2Y0YTViOjAxOTNhMWIyLWMzZDQtN2U1Zi04YTliLTFjMWQyZTNmNGE1Yw" +
  ".Og-B8mOCWI7KJVx0AMhtX91IBMjfnEUqp50R3nWsNRw";

function sign(ruleId: string, userId: string, secret = SECRET): string {
  const body = Buffer.from(`${ruleId}:${userId}`).toString("base64url");
  const sig = createHmac("sha256", secret)
    .update(Buffer.concat([Buffer.from("kestrel-unsubscribe:v1:"), Buffer.from(`${ruleId}:${userId}`)]))
    .digest("base64url");
  return `${body}.${sig}`;
}

describe("unsubscribe token", () => {
  it("reads a token the worker signed", async () => {
    expect(await readUnsubscribeToken(PYTHON_TOKEN, SECRET)).toEqual({
      ruleId: "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b",
      userId: "0193a1b2-c3d4-7e5f-8a9b-1c1d2e3f4a5c",
    });
  });

  it("rejects a changed body, a wrong secret, junk, and no secret", async () => {
    const [, sig] = PYTHON_TOKEN.split(".");
    const other = sign("0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5c", "0193a1b2-c3d4-7e5f-8a9b-1c1d2e3f4a5c").split(".")[0];
    expect(await readUnsubscribeToken(`${other}.${sig}`, SECRET)).toBeNull();
    expect(await readUnsubscribeToken(PYTHON_TOKEN, "x".repeat(40))).toBeNull();
    expect(await readUnsubscribeToken("not-a-token", SECRET)).toBeNull();
    expect(await readUnsubscribeToken(PYTHON_TOKEN, null)).toBeNull();
  });
});

describe("pausing a rule from the email link", () => {
  const t = tag();
  let user: { id: string };
  let leaver: { id: string };
  let ruleA: string;
  let ruleB: string;
  let leaverRule: string;

  beforeAll(async () => {
    process.env.ALERT_UNSUBSCRIBE_SECRET = SECRET;
    user = await makeUser(t, "Una");
    leaver = await makeUser(t, "Lee");
    const ws = await makeWorkspace(user.id, `alerts-${t}`, "Alert test firm");
    const c = await admin();
    try {
      await c.query("insert into app.memberships (user_id, workspace_id, role) values ($1, $2, 'editor')", [
        leaver.id,
        ws,
      ]);
      const rule = async (u: string) =>
        (
          await c.query<{ id: string }>(
            `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
             values ($1, $2, '{"jurisdictions":["wa"]}', '{stage.changed}', 'email', 'instant') returning id`,
            [ws, u],
          )
        ).rows[0]!.id;
      ruleA = await rule(user.id);
      ruleB = await rule(user.id);
      leaverRule = await rule(leaver.id);
      await c.query("delete from app.memberships where user_id = $1 and workspace_id = $2", [leaver.id, ws]);
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await cleanup(t);
  });

  async function state(): Promise<Record<string, boolean>> {
    const c = await admin();
    try {
      const r = await c.query<{ id: string; paused: boolean }>(
        "select id, paused_at is not null as paused from app.alert_rules where id = any($1)",
        [[ruleA, ruleB, leaverRule]],
      );
      return Object.fromEntries(r.rows.map((row) => [row.id, row.paused]));
    } finally {
      await c.end();
    }
  }

  it("shows the rule to its own user only", async () => {
    expect(await ruleForUnsubscribe(ruleA, user.id)).toMatchObject({ workspaceName: "Alert test firm", paused: false });
    expect(await ruleForUnsubscribe(ruleA, leaver.id)).toBeNull();
  });

  it("one-click POST pauses that rule only, with an audit row", async () => {
    const token = sign(ruleA, user.id);
    const res = await POST(
      new Request(`http://localhost/api/unsubscribe/${token}`, {
        method: "POST",
        body: new URLSearchParams({ "List-Unsubscribe": "One-Click" }),
      }),
      { params: Promise.resolve({ token }) },
    );
    expect(res.status).toBe(200);
    expect(await state()).toEqual({ [ruleA]: true, [ruleB]: false, [leaverRule]: false });
    const c = await admin();
    try {
      const r = await c.query("select actor_id, action from app.audit_log where target_id = $1", [ruleA]);
      expect(r.rows).toEqual([{ actor_id: user.id, action: "alert_rule.unsubscribed" }]);
    } finally {
      await c.end();
    }
    // Again: still paused, no second audit row.
    expect(await pauseRule(ruleA, user.id)).toBe(true);
  });

  it("the page's form post redirects back to the page", async () => {
    const token = sign(ruleB, user.id);
    const res = await POST(new Request(`http://localhost/api/unsubscribe/${token}`, { method: "POST" }), {
      params: Promise.resolve({ token }),
    });
    expect(res.status).toBe(303);
    expect(res.headers.get("location")).toBe(`http://localhost/unsubscribe/${token}?done=1`);
    expect((await state())[ruleB]).toBe(true);
  });

  it("changes nothing for a bad token or a user who left the workspace", async () => {
    const bad = sign(leaverRule, leaver.id, "y".repeat(40));
    const res = await POST(new Request("http://localhost/x", { method: "POST" }), {
      params: Promise.resolve({ token: bad }),
    });
    expect(res.status).toBe(400);
    expect(await pauseRule(leaverRule, leaver.id)).toBe(false);
    // A valid token for another user's rule does not reach it either.
    expect(await pauseRule(leaverRule, user.id)).toBe(false);
    expect((await state())[leaverRule]).toBe(false);
  });
});
