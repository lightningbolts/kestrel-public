// K-600 (December 2026 UI/UX audit): the vote feed's line builder, the merge of same-bill items,
// the two-step report Delete, and every file's Download link.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { groupFeed, voteFeedLine, type FeedItem } from "@/lib/data/follows";
import { whoCouldOffer } from "@/lib/data/drafts";
import { inWorkspace } from "@/lib/db";
import { ConfirmButton } from "@/components/ConfirmButton";
import { RunList } from "@/components/RunList";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

function item(over: Partial<FeedItem> = {}): FeedItem {
  return {
    eventId: "1",
    kind: "introduced" as const,
    personId: "00000000-0000-4000-8000-000000000001",
    personName: "Jamie Raskin",
    detectedAt: new Date("2026-12-05T12:00:00Z"),
    occurredOn: "2026-12-04",
    billId: "b1",
    identifier: "H.R. 11224",
    title: "A bill",
    path: "/bills/us/119/hr-11224",
    detail: "cosponsor",
    motion: null,
    result: null,
    voteId: null,
    isNew: false,
    cursor: "1",
    ...over,
  };
}

describe("the followed legislators' vote line", () => {
  it("never says 'on On'", () => {
    expect(voteFeedLine("aye", "On the Cloture Motion S.Res. 979", "S.Res. 979", "pass")).toBe(
      "Voted Aye on the Cloture Motion S.Res. 979, S.Res. 979 (passed)",
    );
  });

  it("does not repeat a motion that only says the result", () => {
    expect(voteFeedLine("aye", "Passed", "HB 1", "pass")).toBe("Voted Aye, HB 1 (passed)");
    expect(voteFeedLine("nay", null, "HB 2", "fail")).toBe("Voted Nay, HB 2 (failed)");
    expect(voteFeedLine("aye", "Passed", "HB 1", "pass")).not.toContain("Passed, passed");
  });

  it("merges the same bill and action kind on one day", () => {
    const groups = groupFeed([
      item({ personName: "Jamie Raskin", personId: "p1" }),
      item({ personName: "James P. McGovern", personId: "p2" }),
    ]);
    expect(groups).toHaveLength(1);
    expect(groups[0]!.names).toBe("Jamie Raskin and James P. McGovern");
  });
});

describe("reports", () => {
  it("asks twice before Delete", () => {
    const first = renderToStaticMarkup(<ConfirmButton action="Delete" thing="Weekly update" className="btn link report-delete" />);
    expect(first).toContain(">Delete</button>");
    expect(first).not.toContain("Delete Weekly update?");
  });

  it("gives a Word file a label and a Download link", () => {
    const run = {
      id: "1",
      reportId: "r",
      status: "done" as const,
      createdAt: new Date("2026-12-06T12:00:00Z"),
      finishedAt: new Date("2026-12-06T12:01:00Z"),
      scheduledFor: null,
      renderMs: 1000,
      lastError: null,
      format: "docx" as const,
      ready: true,
    };
    const html = renderToStaticMarkup(<RunList slug="acme" runs={[run]} />);
    expect(html).toContain("Word file");
    expect(html).toContain(">Download</a>");
  });
});

describe("who could offer an amendment", () => {
  const t = tag();
  let core: Core;
  let owner: { id: string };
  let house = "";
  let senate = "";
  let committeeSenator = "";

  beforeAll(async () => {
    core = await makeCore(t);
    owner = await makeUser(t, "Avery Offer");
    await makeWorkspace(owner.id, `k600o-${t}`, "Offer firm");
    const c = await admin();
    try {
      const people = await c.query<{ id: string }>(
        `insert into core.people (full_name, sort_name)
         values ($1, 'A'), ($2, 'B'), ($3, 'C') returning id`,
        [`House sponsor ${t}`, `Senate sponsor ${t}`, `Senate committee ${t}`],
      );
      house = people.rows[0]!.id;
      senate = people.rows[1]!.id;
      committeeSenator = people.rows[2]!.id;
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values
         ($1, $4, 'Democratic', '2025-01-01'), ($2, $5, 'Democratic', '2025-01-01'),
         ($3, $5, 'Democratic', '2025-01-01')`,
        [house, senate, committeeSenator, core.lower, core.upper],
      );
      const bill = core.bills[1]!.id;
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values
         ($1, $2, 'House sponsor', 'primary', 1), ($1, $3, 'Senate sponsor', 'cosponsor', 2)`,
        [bill, house, senate],
      );
      const committee = await c.query<{ id: string }>(
        `insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, 'Judiciary') returning id`,
        [core.jurisdictionId, core.upper],
      );
      const session = await c.query<{ id: string }>(`select session_id as id from core.bills where id = $1`, [bill]);
      await c.query(
        `insert into core.committee_members (committee_id, person_id, session_id) values ($1, $2, $3)`,
        [committee.rows[0]!.id, committeeSenator, session.rows[0]!.id],
      );
      // The bill is now in the Senate, referred to the Senate committee: that is its latest action.
      await c.query(
        `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, committee_id, description, action_hash)
         values ($1, 90, '2027-03-01', $2, 'chamber', $3, 'Referred in Senate', '\\x99')`,
        [bill, core.upper, committee.rows[0]!.id],
      );
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `delete from core.bill_actions where bill_id in
           (select id from core.bills where jurisdiction_id = $1)`,
        [core.jurisdictionId],
      );
      await c.query(
        `delete from core.committee_members where committee_id in
           (select id from core.committees where jurisdiction_id = $1)`,
        [core.jurisdictionId],
      );
      await c.query(`delete from core.committees where jurisdiction_id = $1`, [core.jurisdictionId]);
      await c.query(
        `delete from core.person_roles where person_id in (select id from core.people where full_name like $1)`,
        [`%${t}`],
      );
    } finally {
      await c.end();
    }
    await cleanup(t);
    const after = await admin();
    try {
      await after.query(`delete from core.people where full_name like $1`, [`%${t}`]);
    } finally {
      await after.end();
    }
  });

  it("lists the chamber the bill now sits in, not the House sponsors", async () => {
    const offerers = await inWorkspace(owner.id, `k600o-${t}`, (tx) => whoCouldOffer(tx, core.bills[1]!.id));
    const ids = offerers.map((o) => o.id);
    expect(ids).not.toContain(house);
    expect(ids).toContain(senate);
    expect(ids).toContain(committeeSenator);
  });

  it("keeps the old wording out of the amendment header", () => {
    const source = readFileSync(join(__dirname, "..", "app", "w", "[ws]", "drafts", "[id]", "page.tsx"), "utf8");
    expect(source).toContain('" version"');
  });
});
