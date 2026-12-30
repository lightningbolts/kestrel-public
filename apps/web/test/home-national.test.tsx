// The national home (decision 0153): its week of actions, floor votes, and tile map span every
// loaded legislature, a few actions from each so one busy chamber does not fill the list, and the
// floor votes note gives a count with no link, since no page lists every legislature's votes.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { VotesMore } from "@/components/HomeMore";
import { OtherLegislatures } from "@/components/OtherLegislatures";
import type { Legislature } from "@/lib/data/dashboards";
import { floorVoteCountNational, homeNational, recentActionsNational, recentFloorVotesNational } from "@/lib/data/public";
import { reportedTally } from "@/lib/votes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let web: Client;
let totalsOnly: string;

beforeAll(async () => {
  core = await makeCore(t);
  const c = await admin();
  try {
    // The national lists read legislatures only; the fixture's jurisdiction is a city.
    await c.query("update core.jurisdictions set kind = 'district' where id = $1", [core.jurisdictionId]);
    // A second bill that moved the same week, to check the per-legislature cap.
    await c.query("update core.bills set last_action_on = '2027-02-19' where id = $1", [core.bills[1]!.id]);
    await c.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
       values ($1, 1, '2027-02-19', $2, 'committee', 'Public hearing held.', '\\x05')`,
      [core.bills[1]!.id, core.lower],
    );
    // A scheduled action that has come due before the daily restage moved last_action_on (PR 204 review).
    await c.query("update core.bills set last_action_on = '2027-01-12' where id = $1", [core.bills[2]!.id]);
    await c.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
       values ($1, 1, '2027-02-21', $2, 'committee', 'Scheduled for public hearing.', '\\x06')`,
      [core.bills[2]!.id, core.lower],
    );
    // A roll call stored with official totals and no named casts.
    const v = await c.query<{ id: string }>(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                               record_kind, result, reported_counts, counts_match, source_key)
       select session_id, $1, id, '2027-02-21', 'Final passage', 'passage', 'majority_elected', 'roll_call',
              'pass', '{"aye": 79, "nay": 62}', null, $2
         from core.bills where id = $3 returning id`,
      [core.lower, `k09-${t}-totals`, core.bills[1]!.id],
    );
    totalsOnly = v.rows[0]!.id;
  } finally {
    await c.end();
  }
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
  await cleanup(t);
});

describe("national home data", () => {
  it("lists each legislature's newest actions, at most a few per legislature, newest first", async () => {
    const three = (await recentActionsNational(web, { today: "2027-02-21", days: 7, perLegislature: 3, limit: 500 })).filter(
      (r) => r.abbr === core.abbr,
    );
    // Each bill once, with its newest action on or before the day (not HB 1's Feb 22 action). HB 3's
    // action counts on its day though its bill's last_action_on has not moved yet.
    expect(three.map((r) => [r.identifier, r.actedOn, r.description])).toEqual([
      ["HB 3", "2027-02-21", "Scheduled for public hearing."],
      ["HB 1", "2027-02-20", "Third reading, passed; yeas, 57; nays, 40."],
      ["HB 2", "2027-02-19", "Public hearing held."],
    ]);
    const one = (await recentActionsNational(web, { today: "2027-02-21", days: 7, perLegislature: 1, limit: 500 })).filter(
      (r) => r.abbr === core.abbr,
    );
    expect(one.map((r) => r.identifier)).toEqual(["HB 3"]);
    // The day before, HB 3's action is still ahead and stays out.
    const before = (await recentActionsNational(web, { today: "2027-02-20", days: 7, perLegislature: 3, limit: 500 })).filter(
      (r) => r.abbr === core.abbr,
    );
    expect(before.map((r) => r.identifier)).toEqual(["HB 1", "HB 2"]);
  });

  it("lists floor roll calls from every legislature with their counts", async () => {
    const votes = await recentFloorVotesNational(web, 500);
    const mine = votes.find((v) => v.id === core.voteId);
    expect(mine).toMatchObject({ abbr: core.abbr, aye: 3, nay: 2, billIdentifier: "HB 1" });
    const days = votes.map((v) => String(v.votedOn));
    expect([...days].sort().reverse()).toEqual(days);
    expect(await floorVoteCountNational(web)).toBeGreaterThanOrEqual(1);
  });

  it("stores the lists the page would read live, and reads live once the row is 6 hours old (decision 0289)", async () => {
    const c = await admin();
    try {
      // An action on the legislature's own today, so the stored week of actions is not empty.
      await c.query(
        `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
         select b.id, 9, (now() at time zone j.timezone)::date, $2, 'chamber', 'First reading.', '\\x09'
           from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id where b.id = $1`,
        [core.bills[0]!.id, core.lower],
      );
      // Every test file shares this database, and one can add or remove its own votes between the
      // stored copy and the live read. Store and compare again until both saw the same rows; lists
      // that truly differ never match, and fail with their difference.
      await vi.waitFor(
        async () => {
          await c.query(
            `insert into ml.dashboard_home (id, payload, computed_at) values (true, ml.home_national(), now())
             on conflict (id) do update set payload = excluded.payload, computed_at = excluded.computed_at`,
          );
          const stored = await homeNational(web);
          expect(stored).not.toBeNull();
          expect(stored!.actions.some((a) => a.abbr === core.abbr && a.description === "First reading.")).toBe(true);
          expect(stored!.actions).toEqual(await recentActionsNational(web, { days: 7, perLegislature: 2, limit: 12 }));
          const live = await recentFloorVotesNational(web, 6);
          expect(stored!.votes).toEqual(live);
          expect(stored!.voteTotal).toBe(live.length < 6 ? live.length : await floorVoteCountNational(web));
        },
        { timeout: 10_000, interval: 100 },
      );
    } finally {
      await c.end();
    }
    expect(await homeNational(web, new Date(Date.now() + 7 * 60 * 60 * 1000))).toBeNull();
  }, 20_000);

  it("marks a totals-only roll call, so the home shows its official totals and not 0 to 0", async () => {
    const v = (await recentFloorVotesNational(web, 500)).find((x) => x.id === totalsOnly);
    expect(v).toMatchObject({ casts: 0, aye: 0, nay: 0 });
    expect(reportedTally(v!.reportedCounts)).toMatchObject({ aye: 79, nay: 62 });
  });
});

function leg(abbr: string, name: string, kind = "state"): Legislature {
  return {
    abbr,
    name,
    title: `${name} Legislature`,
    kind,
    sessionName: null,
    computedAt: null,
    sources: [],
    notCurrent: [],
    figures: { introduced: { value: 10, bills: 10 } },
    chambers: [],
    makeup: null,
    representation: {},
    senators: [],
  } as unknown as Legislature;
}

describe("national home panels", () => {
  it("puts every loaded state on the map, Washington included", () => {
    const html = renderToStaticMarkup(
      <OtherLegislatures
        states={[leg("ga", "Georgia"), leg("wa", "Washington")]}
        congress={leg("us", "United States", "federal")}
        label="Legislatures with bills loaded"
        empty="No legislatures have bills loaded yet."
      />,
    );
    expect(html).toContain('href="/bills?state=wa"');
    expect(html).toContain('href="/bills?state=ga"');
    expect(html).toContain('aria-label="Legislatures with bills loaded"');
  });

  it("gives the floor votes count with no link when the list spans legislatures", () => {
    const html = renderToStaticMarkup(<VotesMore shown={6} total={1234} />);
    expect(html).toBe("");
  });
});
