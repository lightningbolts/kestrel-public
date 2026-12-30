// K-471 (decision 0524): "Who signed in" on the bill page (design spec section 11). For each hearing
// that heard the bill, newest first, a table of organizations by position (Support, Oppose, Other)
// and participation, then one line of counts for individuals. Never a person's name (rule 11).
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { WhoSignedIn, hearingLine, individualsLine } from "@/components/WhoSignedIn";
import { BLOCKED_FISCAL, BLOCKED_TESTIMONY } from "@/lib/blockedSites";
import {
  TESTIMONY_READ,
  signInsForBill,
  sortSignIns,
  testimonyEmpty,
  testimonyRead,
  type HearingSignIns,
  type OrgSignIn,
} from "@/lib/data/testimony";
import { sourceName } from "@/lib/sources";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let web: Client;
let committeeId = "";

const ZONE = "America/Chicago";

const sample: HearingSignIns = {
  itemId: "i1",
  committeeName: "Ways & Means",
  chamberName: "House of Representatives",
  day: "2027-03-02",
  orgs: sortSignIns([
    { org: "Texas Other Group", position: "other", mode: "testify", people: 1 },
    { org: "Gamma Union", position: "con", mode: "written", people: 1 },
    { org: "Beta Association", position: "pro", mode: "testify", people: 2 },
    { org: "Alpha League", position: "pro", mode: "position_only", people: 2 },
    { org: "Aardvark Club", position: "pro", mode: "position_only", people: 1 },
  ]),
  individuals: [
    { position: "pro", mode: "testify", count: 40 },
    { position: "pro", mode: "position_only", count: 1 },
    { position: "con", mode: "position_only", count: 12 },
  ],
};

const html = (hearings: HearingSignIns[], empty = "empty", read: { adapter: string; asOf: string } | null = null) =>
  renderToStaticMarkup(<WhoSignedIn hearings={hearings} timeZone={ZONE} empty={empty} read={read} />);

describe("the Who signed in panel", () => {
  it("heads a table of organizations with the spec's labels, Support first, most people first", () => {
    const out = html([sample], "empty", { adapter: "tx-witness", asOf: "2027-03-04T12:00:00Z" });
    expect(out).toContain("Who signed in");
    expect(out).toContain("from the Texas Legislature&#x27;s committee witness lists");
    for (const h of ["Organization", "Position", "Participation", "People"]) expect(out).toContain(`>${h}</th>`);
    expect(out).toContain("Ways &amp; Means — Mar 2, 2027");
    const order = ["Alpha League", "Beta Association", "Aardvark Club", "Gamma Union", "Texas Other Group"].map((n) => out.indexOf(n));
    expect(order).toEqual([...order].sort((a, b) => a - b));
    expect(out).toContain('<span class="pos-support">Support</span>');
    expect(out).toContain('<span class="pos-oppose">Oppose</span>');
    expect(out).toContain("<span>Other</span>");
    expect(out).toContain("Spoke");
    expect(out).toContain("Signed in only");
    expect(out).toContain("Written testimony");
    expect(out).toContain("41 people supported it, 12 people opposed it");
    expect(out).toContain("Kestrel shows organizations by name and counts individuals without naming them.");
  });

  it("sorts ties by name", () => {
    const rows: OrgSignIn[] = [
      { org: "Zeta", position: "pro", mode: "testify", people: 1 },
      { org: "Alpha", position: "pro", mode: "testify", people: 1 },
    ];
    expect(sortSignIns(rows).map((r) => r.org)).toEqual(["Alpha", "Zeta"]);
  });

  it("names a hearing by committee, or by chamber when it has no committee", () => {
    expect(hearingLine({ committeeName: "State Affairs", chamberName: "Senate", day: "2025-03-03" })).toBe("State Affairs — Mar 3, 2025");
    expect(hearingLine({ committeeName: null, chamberName: "Senate", day: "2025-03-03" })).toBe("Senate hearing — Mar 3, 2025");
  });

  it("counts individuals in one line: singular, plural, and only the positions with any", () => {
    expect(individualsLine([])).toBeNull();
    expect(individualsLine([{ position: "pro", mode: "testify", count: 1 }])).toBe("1 person supported it");
    expect(individualsLine([{ position: "con", mode: "testify", count: 1 }, { position: "other", mode: "written", count: 1 }])).toBe(
      "1 person opposed it, 1 person took no position",
    );
    expect(
      individualsLine([
        { position: "other", mode: "testify", count: 3 },
        { position: "pro", mode: "testify", count: 2 },
        { position: "con", mode: "testify", count: 0 },
      ]),
    ).toBe("2 people supported it, 3 people took no position");
  });

  it("says when there are organizations but no individuals, and individuals but no organizations", () => {
    const orgsOnly = html([{ ...sample, individuals: [] }]);
    expect(orgsOnly).toContain("No individuals signed in on their own.");
    const peopleOnly = html([{ ...sample, orgs: [] }]);
    expect(peopleOnly).toContain("No organizations signed in.");
    expect(peopleOnly).not.toContain("<table");
  });

  it("carries no field a person's name could ride in", () => {
    const keys = new Set([...sample.orgs.flatMap((o) => Object.keys(o)), ...sample.individuals.flatMap((i) => Object.keys(i))]);
    expect([...keys].sort()).toEqual(["count", "mode", "org", "people", "position"]);
  });

  it("shows the legislature's empty line and no note when no one signed in", () => {
    const out = html([], "Texas does not publish who testified on bills.");
    expect(out).toContain('<p class="empty box">Texas does not publish who testified on bills.</p>');
    expect(out).not.toContain("counts individuals without naming them");
  });
});

describe("empty lines per legislature (decision 0521)", () => {
  const read = { asOf: "2027-03-04T12:00:00Z" };
  it("Texas: no one signed in once the adapter has run, not loaded before", () => {
    expect(testimonyEmpty("tx", "Texas", read)).toBe("No one has signed in on this bill at any Texas hearing Kestrel has read.");
    expect(testimonyEmpty("tx", "Texas")).toBe("Kestrel has not loaded testimony records from Texas yet.");
  });
  it("a legislature with no public source", () => {
    expect(testimonyEmpty("al", "Alabama")).toBe("Alabama does not publish who testified on bills.");
  });
  it("a legislature whose site restricts automated access", () => {
    expect(testimonyEmpty("tn", "Tennessee")).toBe(
      "Tennessee's legislative website restricts automated access, so Kestrel cannot show its testimony records.",
    );
    for (const a of ["tn", "ok", "dc"]) expect(BLOCKED_TESTIMONY).toContain(a);
    // Arizona's sign-ins come through the Legislature's API now (decision 0548).
    expect(BLOCKED_TESTIMONY).not.toContain("az");
    expect(BLOCKED_TESTIMONY).not.toContain("fl");
    // The new entries leave the fiscal list alone.
    expect(BLOCKED_FISCAL).toEqual(["ok", "tn"]);
  });
  it("Florida: its records are scanned handwritten forms", () => {
    expect(testimonyEmpty("fl", "Florida")).toBe(
      "Florida publishes testimony records only as scanned handwritten forms with home addresses and emails, so Kestrel does not read them.",
    );
  });
  it("Washington waits on the records requests", () => {
    expect(testimonyEmpty("wa", "Washington")).toBe(
      "Kestrel has asked the Washington Legislature for its sign-in records and will show them, without individual names, when they arrive.",
    );
  });
  it("a legislature whose source is queued", () => {
    expect(testimonyEmpty("ks", "Kansas")).toBe("Kestrel has not loaded testimony records from Kansas yet.");
  });
  it("cites the Texas witness list adapter", () => {
    expect(TESTIMONY_READ.tx).toEqual({ adapter: "tx-witness" });
    expect(sourceName("tx-witness")).toBe("the Texas Legislature's committee witness lists");
  });
  it("Arizona: read from the Request to Speak sign-ins (decision 0548)", () => {
    expect(TESTIMONY_READ.az).toEqual({ adapter: "az-rts" });
    expect(sourceName("az-rts")).toBe("the Arizona Legislature's Request to Speak sign-ins");
    expect(testimonyEmpty("az", "Arizona")).toBe("Kestrel has not loaded testimony records from Arizona yet.");
    expect(testimonyEmpty("az", "Arizona", read)).toBe(
      "No one has signed in on this bill at any Arizona hearing Kestrel has read.",
    );
  });
});

describe("sign-ins for a bill from the database", () => {
  let runId = 0;
  beforeAll(async () => {
    core = await makeCore(t);
    web = await webClient();
    const c = await admin();
    try {
      const [b1, b2] = [core.bills[0]!.id, core.bills[1]!.id];
      committeeId = (
        await c.query<{ id: string }>(
          `insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, 'Ways & Means') returning id`,
          [core.jurisdictionId, core.lower],
        )
      ).rows[0]!.id;
      const hearing = async (key: string, at: string, opts: { committee?: boolean; removed?: boolean } = {}) =>
        (
          await c.query<{ id: string }>(
            `insert into core.hearings (jurisdiction_id, chamber_id, committee_id, starts_at, status, source_key, content_hash, removed_at)
             values ($1, $2, $3, $4, 'held', $5, '\\x00', $6) returning id`,
            [core.jurisdictionId, core.lower, opts.committee ? committeeId : null, at, `k471-${t}-${key}`, opts.removed ? new Date() : null],
          )
        ).rows[0]!.id;
      const item = async (hearingId: string, bill: string, ordinal = 1) =>
        (
          await c.query<{ id: string }>(
            `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, $2, $3, 'public_hearing') returning id`,
            [hearingId, ordinal, bill],
          )
        ).rows[0]!.id;
      const org = async (name: string, mergedInto: string | null = null) =>
        (
          await c.query<{ id: string }>(
            `insert into core.orgs (name, normalized_name, merged_into) values ($1, $2, $3) returning id`,
            [name, `k471 ${t} ${name.toLowerCase()}`, mergedInto],
          )
        ).rows[0]!.id;
      let n = 0;
      const sign = (itemId: string, bill: string, orgId: string, position: string, mode: string, people = 1) =>
        c.query(
          `insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, people_count, source_key)
           values ($1, $2, $3, $4, $5, $6, $7)`,
          [itemId, bill, orgId, position, mode, people, `k471-${t}-${n++}`],
        );
      const count = (itemId: string, position: string, mode: string, k: number) =>
        c.query(`insert into core.testimony_counts (hearing_item_id, position, mode, individual_count) values ($1, $2, $3, $4)`, [
          itemId,
          position,
          mode,
          k,
        ]);
      // 03:00 UTC is the evening before in Los Angeles, the test legislature's zone (rule 7).
      const newer = await item(await hearing("newer", "2027-03-03T03:00:00Z", { committee: true }), b1);
      const older = await item(await hearing("older", "2027-02-10T17:00:00Z"), b1);
      const gone = await item(await hearing("removed", "2027-03-10T17:00:00Z", { committee: true, removed: true }), b1);
      await item(await hearing("silent", "2027-03-20T17:00:00Z", { committee: true }), b1);
      const alpha = await org("Alpha League");
      const merged = await org("Alpha League Inc", alpha);
      const beta = await org("Beta Association");
      const gamma = await org("Gamma Union");
      await sign(newer, b1, beta, "pro", "testify", 2);
      await sign(newer, b1, alpha, "pro", "position_only", 1);
      await sign(newer, b1, merged, "pro", "position_only", 1);
      await sign(newer, b1, gamma, "con", "written", 1);
      await count(newer, "pro", "testify", 40);
      await count(newer, "pro", "position_only", 1);
      await count(newer, "con", "testify", 12);
      await count(newer, "other", "testify", 0);
      await count(older, "con", "testify", 1);
      await sign(gone, b1, beta, "con", "testify", 9);
      // Another bill on the same hearing.
      await sign(await item((await c.query<{ hearing_id: string }>("select hearing_id from core.hearing_items where id = $1", [newer])).rows[0]!.hearing_id, b2, 2), b2, gamma, "pro", "testify");
      runId = (
        await c.query<{ id: number }>(
          `insert into ingest.runs (adapter, kind, status, finished_at, code_version)
           values ('tx-witness', 'live', 'succeeded', '2999-01-01 00:00+00', 'test') returning id`,
        )
      ).rows[0]!.id;
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from core.testimony where source_key like $1", [`k471-${t}-%`]);
      await c.query("delete from core.hearings where source_key like $1", [`k471-${t}-%`]);
      await c.query("update core.orgs set merged_into = null where normalized_name like $1", [`k471 ${t} %`]);
      await c.query("delete from core.orgs where normalized_name like $1", [`k471 ${t} %`]);
      await c.query("delete from core.committees where id = $1", [committeeId]);
      if (runId) await c.query("delete from ingest.runs where id = $1", [runId]);
    } finally {
      await c.end();
    }
    await web?.end();
    await cleanup(t);
  });

  it("reads each hearing with a record, newest first, as the web role", async () => {
    const rows = await signInsForBill({ client: web }, core.bills[0]!.id);
    expect(rows.map((r) => r.day)).toEqual(["2027-03-02", "2027-02-10"]);
    const [newer, older] = rows;
    expect(newer!.committeeName).toBe("Ways & Means");
    expect(older!.committeeName).toBeNull();
    expect(older!.chamberName).toBe("House of Representatives");
    // The merged org counts under the one it was merged into; Support first, most people first.
    expect(newer!.orgs).toEqual([
      { org: "Alpha League", position: "pro", mode: "position_only", people: 2 },
      { org: "Beta Association", position: "pro", mode: "testify", people: 2 },
      { org: "Gamma Union", position: "con", mode: "written", people: 1 },
    ]);
    expect(individualsLine(newer!.individuals)).toBe("41 people supported it, 12 people opposed it");
    expect(older!.orgs).toEqual([]);
    expect(individualsLine(older!.individuals)).toBe("1 person opposed it");
  });

  it("finds the witness list adapter's newest read", async () => {
    const read = await testimonyRead({ client: web }, "tx");
    expect(read?.adapter).toBe("tx-witness");
    expect(read?.asOf).not.toBeNull();
    expect(await testimonyRead({ client: web }, "al")).toBeNull();
  });
});
