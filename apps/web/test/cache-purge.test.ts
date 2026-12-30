// Purge on events (decision 0036): only a current, correctly signed request names events, and an
// event resolves to its bill, its roll calls, and the people who sponsored it or voted on it.
import { createHmac } from "node:crypto";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { MAX_EVENTS, MAX_SKEW_SECONDS, readPurgeRequest, tagsForEvents } from "@/lib/cache-purge";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const SECRET = "s".repeat(40);
const NOW = 1_800_000_000;

function sign(body: string, t: number = NOW, secret: string = SECRET): string {
  const v1 = createHmac("sha256", secret).update(`kestrel-cache-purge:v1:${t}.${body}`).digest("hex");
  return `t=${t},v1=${v1}`;
}

describe("purge request signature", () => {
  const body = JSON.stringify({ events: [3, 1, 3] });

  it("accepts a current signature and dedupes the events", async () => {
    expect(await readPurgeRequest(sign(body), body, SECRET, NOW)).toEqual([3, 1]);
  });

  it("accepts a signature within the allowed clock skew", async () => {
    expect(await readPurgeRequest(sign(body, NOW - MAX_SKEW_SECONDS), body, SECRET, NOW)).toEqual([3, 1]);
  });

  it("refuses an old signature, so a captured request cannot be replayed later", async () => {
    expect(await readPurgeRequest(sign(body, NOW - MAX_SKEW_SECONDS - 1), body, SECRET, NOW)).toBeNull();
  });

  it("refuses a wrong secret, a changed body, or no header", async () => {
    expect(await readPurgeRequest(sign(body, NOW, "x".repeat(40)), body, SECRET, NOW)).toBeNull();
    expect(await readPurgeRequest(sign(body), JSON.stringify({ events: [4] }), SECRET, NOW)).toBeNull();
    expect(await readPurgeRequest(null, body, SECRET, NOW)).toBeNull();
    expect(await readPurgeRequest("t=1800000000,v1=zz", body, SECRET, NOW)).toBeNull();
  });

  it("refuses everything when no secret is set", async () => {
    expect(await readPurgeRequest(sign(body), body, null, NOW)).toBeNull();
  });

  it("refuses bad event lists even when signed", async () => {
    for (const bad of [{ events: "1" }, { events: [0] }, { events: [1.5] }, { events: [-2] }, { nope: [] }]) {
      const b = JSON.stringify(bad);
      expect(await readPurgeRequest(sign(b), b, SECRET, NOW)).toBeNull();
    }
    const many = JSON.stringify({ events: Array.from({ length: MAX_EVENTS + 1 }, (_, i) => i + 1) });
    expect(await readPurgeRequest(sign(many), many, SECRET, NOW)).toBeNull();
  });
});

describe("tags for events", () => {
  const t = tag();
  let core: Core;
  let web: Client;
  let eventId: number;
  let personId: string;

  beforeAll(async () => {
    core = await makeCore(t);
    web = await webClient();
    const c = await admin();
    try {
      const b1 = core.bills[0]!.id;
      eventId = Number(
        (await c.query<{ id: string }>("select id from core.event_keys where bill_id = $1", [b1])).rows[0]!.id,
      );
      personId = (
        await c.query<{ id: string }>(
          "insert into core.people (full_name, sort_name) values ($1, $1) returning id",
          [`Moreno ${t}`],
        )
      ).rows[0]!.id;
      await c.query(
        "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'Moreno', 'primary', 1)",
        [b1, personId],
      );
      await c.query("update core.vote_casts set person_id = $2 where vote_id = $1 and name_raw = 'Moreno'", [
        core.voteId,
        personId,
      ]);
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await web?.end();
    const c = await admin();
    try {
      await c.query("delete from core.bill_sponsors where person_id = $1", [personId]);
      await c.query("update core.vote_casts set person_id = null where person_id = $1", [personId]);
      await c.query("delete from core.people where id = $1", [personId]);
    } finally {
      await c.end();
    }
    await cleanup(t);
  });

  it("names the bill, its roll call, and its sponsor and voter once", async () => {
    expect(await tagsForEvents(web, [eventId])).toEqual(
      [`bill:${core.bills[0]!.id}`, `person:${personId}`, `vote:${core.voteId}`].sort(),
    );
  });

  it("names nothing for unknown events", async () => {
    expect(await tagsForEvents(web, [])).toEqual([]);
    expect(await tagsForEvents(web, [9_000_000_000_000])).toEqual([]);
  });
});
