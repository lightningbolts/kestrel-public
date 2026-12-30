// K-430 (decision 0500): every web transaction has a statement ceiling, set local by the one
// shared helper, so a slow read fails as the page's error instead of holding a pooled connection.
// The ceiling ends with the transaction, so the next request on the same connection starts clean.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, readPublic, STATEMENT_TIMEOUT } from "@/lib/db";
import { webClient } from "./fixtures";

let shared: Client;

beforeAll(async () => {
  shared = await webClient();
});

afterAll(async () => {
  await shared?.end();
});

const sessionTimeout = async () =>
  (await shared.query<{ v: string }>("select current_setting('statement_timeout') as v")).rows[0]!.v;

describe("the web role's statement timeout", () => {
  it("is 5 s, local to each transaction", async () => {
    expect(STATEMENT_TIMEOUT).toBe("5s");
    const before = await sessionTimeout();
    const inside = await readPublic<{ v: string }>("select current_setting('statement_timeout') as v", [], {
      client: shared,
    });
    expect(inside[0]!.v).toBe("5s");
    expect(await sessionTimeout()).toBe(before);
  });

  it("applies to a signed-in user's transaction too", async () => {
    const v = await asUser(
      null,
      async (_db, client) => (await client.query<{ v: string }>("select current_setting('statement_timeout') as v")).rows[0]!.v,
      { client: shared },
    );
    expect(v).toBe("5s");
  });

  it("stops a slow read within the ceiling with a timeout error, and the connection stays usable", async () => {
    const before = await sessionTimeout();
    const started = Date.now();
    const error = await readPublic("select pg_sleep(30)", [], { client: shared }).then(
      () => null,
      (e: unknown) => e as { code?: string; message?: string },
    );
    const took = Date.now() - started;
    // 57014 is query_canceled: the page's loader throws, and the route's error boundary shows it.
    expect(error?.code).toBe("57014");
    expect(error?.message).toMatch(/statement timeout/);
    expect(took).toBeGreaterThanOrEqual(4900);
    expect(took).toBeLessThan(8000);
    // The helper rolled back: no transaction is open, and the next request reads normally.
    expect(await sessionTimeout()).toBe(before);
    const next = await readPublic<{ one: number; user: string }>(
      "select 1 as one, current_setting('app.user_id', true) as user",
      [],
      { client: shared },
    );
    expect(next).toEqual([{ one: 1, user: "" }]);
    const status = await shared.query<{ open: boolean }>("select now() <> statement_timestamp() as open");
    expect(status.rows[0]!.open).toBe(false);
  }, 15_000);

  it("lets a read set a longer local ceiling for itself", async () => {
    const v = await readPublic<{ v: string }>("select set_config('statement_timeout', '10s', true) as v", [], {
      client: shared,
    });
    expect(v[0]!.v).toBe("10s");
    expect(await sessionTimeout()).not.toBe("10s");
  });
});
