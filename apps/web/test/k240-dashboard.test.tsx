// The K-240 dashboard panels (decision 0316): recorded votes and sponsor strength. Rows are written
// here as the superuser, standing in for the insights job. Checks: two clients' rows merge by vote
// (or bill) and position, every count links to its bills, a client guest sees only their client's
// bills, and whether a vote went your way is said in words, not party colors.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { billsBehind, figureHref, insights, type SponsorRow, type VoteRow } from "@/lib/data/insights";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import { SponsorsPanel, VotesPanel } from "@/components/InsightVotes";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k240-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let c1: string;
let c2: string;
const V1 = "00000000-0000-4000-8000-000000002401";
const V2 = "00000000-0000-4000-8000-000000002402";
const P1 = "00000000-0000-4000-8000-000000002411";
const P2 = "00000000-0000-4000-8000-000000002412";
const COUNTED = "2027-02-20T18:40:00+00:00";

function vote(id: string, bill: string, position: string, over: Partial<VoteRow> = {}): VoteRow {
  return {
    vote_id: id, bill_id: bill, identifier: "HB 1", title: "A bill", position, abbr: "wa",
    chamber: "House", committee: null, voted_on: "2027-02-19", motion: "Final passage",
    motion_kind: "passage", direction: null, result: "pass", ayes: 50, nays: 47, margin: 3,
    close: true, our_way: position === "support", split_count: 0, splits: [], ...over,
  }; // prettier-ignore
}

function sponsor(bill: string, over: Partial<SponsorRow> = {}): SponsorRow {
  return {
    bill_id: bill, identifier: "HB 2", title: "Another bill", position: "support",
    stage: "in_committee", abbr: "wa", chamber: "House", majority_party: "Democratic",
    prime: { person_id: P1, name: "Rep. Alvarez", party: "Democratic", majority: true, sponsored: 6, passed: 2 },
    cosponsors: 3, majority_cosponsors: 2, minority_only: false, ...over,
  }; // prettier-ignore
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Odile");
  guest = await makeUser(t, "Gale");
  const wsId = await makeWorkspace(owner.id, slug, "Votes firm");
  const [b1, b2, b3] = core.bills.map((b) => b.id) as [string, string, string];
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Water District");
    await addBills(tx, await createList(tx, "Tenants bills", c1), core.jurisdictionId, "HB 1, HB 2");
    await addBills(tx, await createList(tx, "Water bills", c2), core.jurisdictionId, "HB 2, HB 3");
  });
  await addMember(guest.id, wsId, "guest", c1);
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    const rows: [string, string, unknown[]][] = [
      // c1 supports b1, which passed; c2 opposes b3 and the same roll call (V2) counts for both.
      [c1, "votes", [vote(V1, b1, "support"), vote(V2, b2, "support")]],
      [
        c2,
        "votes",
        [
          vote(V2, b2, "support"),
          vote(V1, b3, "oppose", {
            close: false,
            margin: 20,
            split_count: 1,
            splits: [{ person_id: P2, name: "Rep. Brooks", party: "Republican", position: "aye" }],
          }),
        ],
      ],
      [c1, "sponsors", [sponsor(b2)]],
      [
        c2,
        "sponsors",
        [
          sponsor(b2),
          sponsor(b3, {
            minority_only: true,
            majority_cosponsors: 0,
            prime: { person_id: P2, name: "Rep. Brooks", party: "Republican", majority: false, sponsored: 4, passed: 2 },
          }),
        ],
      ],
    ];
    const src = JSON.stringify([{ adapter: "wa-wslws", as_of: COUNTED }]);
    for (const [client, panel, r] of rows) {
      await c.query(
        `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
         values ($1, $2, $3, $4::jsonb, $5::jsonb, $6)`,
        [wsId, client, panel, JSON.stringify(r), src, COUNTED],
      );
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("recorded votes", () => {
  it("merges clients by vote and position, and links every count to its bills", async () => {
    const [b1, b2, b3] = core.bills.map((b) => b.id);
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    // V2 on b2 for support twice is one row; V1 is two rows (b1 support, b3 oppose).
    expect(view.votes).toHaveLength(3);
    expect(billsBehind(view, { panel: "votes", group: "our_way" }).sort()).toEqual([b1, b2].sort());
    expect(billsBehind(view, { panel: "votes", group: "against" })).toEqual([b3]);
    expect(billsBehind(view, { panel: "votes", group: "close" }).sort()).toEqual([b1, b2].sort());
    expect(billsBehind(view, { panel: "votes", group: "splits" })).toEqual([b3]);
    expect(billsBehind(view, { panel: "votes" })).toHaveLength(3);
    expect(view.meta.votes.computedAt).not.toBeNull();

    const html = renderToStaticMarkup(<VotesPanel view={view} ctx={{ slug, client: null, j: null }} />);
    expect(html).toContain(figureHref(slug, { panel: "votes", group: "against", client: null, j: null }).replace(/&/g, "&amp;"));
    expect(html).toContain(`/w/${slug}/votes/${V1}`);
    expect(html).toContain(`/people/${P2}`);
    expect(html).toContain("Against you");
    expect(html).toContain("Aye");
    // Party colors mark party only: the way a vote went carries no party class.
    expect(html).not.toMatch(/data-way="[a-z]+" class="(dem|rep)"/);
    expect(html).not.toMatch(/class="(dem|rep)"[^>]*data-way/);
  });

  it("cuts a client guest to their client's bills", async () => {
    const [b1, b2] = core.bills.map((b) => b.id);
    const view = await inWorkspace(guest.id, slug, (tx) => insights(tx));
    expect(new Set(view.votes.map((v) => v.bill_id))).toEqual(new Set([b1, b2]));
    expect(view.sponsors.map((r) => r.bill_id)).toEqual([b2]);
  });
});

describe("sponsor strength", () => {
  it("lists minority-only bills first and links the counts", async () => {
    const [, b2, b3] = core.bills.map((b) => b.id);
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    expect(view.sponsors.map((r) => r.bill_id)).toEqual([b3, b2]);
    expect(billsBehind(view, { panel: "sponsors", group: "minority_only" })).toEqual([b3]);
    expect(billsBehind(view, { panel: "sponsors", group: "majority_prime" })).toEqual([b2]);

    const html = renderToStaticMarkup(<SponsorsPanel view={view} ctx={{ slug, client: null, j: null }} />);
    expect(html).toContain("Only minority-party sponsors");
    expect(html).toContain(`/people/${P1}`);
    expect(html).toContain("2 of 4");
    expect(html).toContain('class="rep"');
  });
});
