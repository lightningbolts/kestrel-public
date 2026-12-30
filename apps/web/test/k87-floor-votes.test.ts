// K-87 (UI test 2026-11-25, N-10; decision 0131): a public page of every floor roll call in one
// legislature, newest first, a page at a time, with a chamber filter.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { FLOOR_VOTES_PAGE, floorChambers, floorVotePage, parsePage } from "@/lib/data/floorVotes";
import { PUBLIC_ROUTES } from "@/lib/route";
import { skeletonFor } from "@/lib/page-loading";
import { SITEMAP_PATHS } from "@/lib/site";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let web: Client;
const extra: string[] = [];

beforeAll(async () => {
  core = await makeCore(t);
  web = await webClient();
  const c = await admin();
  try {
    const session = (await c.query<{ id: string }>("select session_id as id from core.votes where id = $1", [core.voteId])).rows[0]!.id;
    const add = async (chamber: string, bill: string | null, day: string, kind: string, key: string, result = "pass") => {
      const r = await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                 record_kind, result, source_key)
         values ($1, $2, $3, $4, $5, 'passage', 'majority_voting', $6, $7, $8) returning id`,
        [session, chamber, bill, day, `Motion ${key}`, kind, result, `k87fv-${t}-${key}`],
      );
      extra.push(r.rows[0]!.id);
      return r.rows[0]!.id;
    };
    const senate = await add(core.upper, core.bills[1]!.id, "2027-03-02", "roll_call", "senate", "fail");
    await c.query(
      `insert into core.vote_casts (vote_id, name_raw, position) values ($1, 'A', 'aye'), ($1, 'B', 'nay'), ($1, 'C', 'nay')`,
      [senate],
    );
    await add(core.lower, null, "2027-03-01", "roll_call", "nobill");
    // Not floor roll calls: a voice vote and a removed roll call stay off the page.
    await add(core.lower, core.bills[2]!.id, "2027-03-03", "voice", "voice");
    const gone = await add(core.lower, core.bills[2]!.id, "2027-03-04", "roll_call", "gone");
    await c.query("update core.votes set removed_at = now() where id = $1", [gone]);
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.vote_casts where vote_id = any($1::uuid[])", [extra]);
    await c.query("delete from core.votes where id = any($1::uuid[])", [extra]);
  } finally {
    await c.end();
  }
  await web?.end();
  await cleanup(t);
});

describe("every floor roll call (N-10)", () => {
  it("lists floor roll calls only, newest first, with counts from the casts", async () => {
    const r = await floorVotePage(web, core.jurisdictionId);
    expect(r.total).toBe(3);
    expect(r.rows.map((v) => v.motion)).toEqual(["Motion senate", "Motion nobill", "Final passage"]);
    const senate = r.rows[0]!;
    expect([senate.aye, senate.nay, senate.result, senate.chamberName]).toEqual([1, 2, "fail", "Senate"]);
    expect(senate.billPath).toMatch(/^\/bills\/t[0-9a-f]+\/2027-2028\/hb-2$/);
    expect(r.rows[1]!.billPath).toBeNull();
    const passage = r.rows[2]!;
    expect([passage.aye, passage.nay]).toEqual([3, 2]);
  });

  it("filters by chamber, lower chamber first", async () => {
    const chambers = await floorChambers(web, core.jurisdictionId);
    expect(chambers.map((c) => c.kind)).toEqual(["lower", "upper"]);
    const upper = await floorVotePage(web, core.jurisdictionId, { chamberId: core.upper });
    expect(upper.rows.map((v) => v.motion)).toEqual(["Motion senate"]);
    expect(upper.total).toBe(1);
  });

  it("pages through, and a page past the end shows the last page", async () => {
    const p2 = await floorVotePage(web, core.jurisdictionId, { page: 2, limit: 2 });
    expect([p2.page, p2.rows.length, p2.total]).toEqual([2, 1, 3]);
    expect(p2.rows[0]!.motion).toBe("Final passage");
    const far = await floorVotePage(web, core.jurisdictionId, { page: 99, limit: 2 });
    expect(far.page).toBe(2);
    expect(far.rows.map((v) => v.id)).toEqual(p2.rows.map((v) => v.id));
    expect(FLOOR_VOTES_PAGE).toBe(50);
  });

  it("says so when a legislature has no floor roll calls", async () => {
    const none = await floorVotePage(web, "ocd-jurisdiction/test:none/government");
    expect(none).toEqual({ rows: [], total: 0, page: 1, limit: FLOOR_VOTES_PAGE });
  });

  it("reads the page number from the address, and ignores junk", () => {
    expect(parsePage(undefined)).toBe(1);
    expect(parsePage("3")).toBe(3);
    for (const junk of ["0", "-1", "2.5", "abc", "999999", "1e3"]) expect(parsePage(junk)).toBe(1);
  });

  it("is a public page in the sitemap that links each row to its roll call", () => {
    expect(PUBLIC_ROUTES).toContain("/votes");
    expect(SITEMAP_PATHS).toContain("/votes");
    expect(skeletonFor("/votes")?.shape).toBe("floor-votes");
    const page = readFileSync(join(__dirname, "..", "app/(public)/votes/page.tsx"), "utf8");
    expect(page).toContain("route.public(");
    expect(page).toContain("href={`/votes/${v.id}`}");
    expect(page).toContain("<SourceLine sources={data.rows} fallback={data.read} timeZone={data.state.timezone} />");
    expect(page).toContain('"No floor roll calls are on file for this legislature."');
    expect(page).toContain("Aye and Nay");
    expect(page).not.toMatch(/\b(Yes|No) votes?\b/);
  });
});
