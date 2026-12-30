// K-940 item 7 (decision 0841): the hands-on demo on /for-organizations. A real public bill read from
// core (no mock data, rule 10), labelled as an example; the visitor sets a position and sees the alert
// and the client line it would produce; nothing is saved.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { GRADES, GRADE_LABELS } from "@kestrel/schema/positions";
import { Demo, PositionDemo } from "@/components/PositionDemo";
import { demoLines, type DemoBill } from "@/lib/forOrgDemo";
import { demoBillAction } from "@/lib/actions/demo";
import { formatDate } from "@/lib/format";
import { admin, cleanup, makeCore, tag } from "./fixtures";

const src = (...p: string[]) => readFileSync(join(__dirname, "..", ...p), "utf8");
const BILL: DemoBill = {
  identifier: "HB 1234",
  title: "Concerning tenant protections",
  place: "Washington",
  status: "Passed the House",
  lastAction: "Passed to Rules Committee",
  lastActionOn: "Dec 20, 2026",
  asOf: "Dec 21, 2026",
  href: "/bills/wa/2027-2028/hb-1234",
};

describe("the lines a position produces", () => {
  it("writes an alert and a client line for every position, each naming the bill and the position", () => {
    for (const g of GRADES) {
      const { alert, client } = demoLines(BILL, g);
      expect(alert).toBe(`HB 1234 moved: Passed to Rules Committee. Status is now passed the House. Your position: ${GRADE_LABELS[g]}.`);
      expect(client.startsWith("HB 1234, Concerning tenant protections. Our client ")).toBe(true);
      expect(client).toContain("Currently passed the House; Passed to Rules Committee (Dec 20, 2026).");
    }
    expect(demoLines(BILL, "support").client).toContain("Our client supports this bill.");
    expect(demoLines(BILL, "oppose_unless_amended").client).toContain("opposes this bill unless it is amended");
    expect(demoLines(BILL, "monitor").client).toContain("no position yet");
  });
  it("changes with the position and with nothing else", () => {
    const a = demoLines(BILL, "support");
    const b = demoLines(BILL, "oppose");
    expect(a.alert).not.toBe(b.alert);
    expect(a.client).not.toBe(b.client);
    expect(demoLines(BILL, "support")).toEqual(a);
  });
});

describe("the demo as the visitor sees it", () => {
  it("is labelled as an example, names its source and time, and offers every position", () => {
    const html = renderToStaticMarkup(<Demo bill={BILL} />);
    expect(html).toContain("This is a real public bill from Washington");
    expect(html).toContain("Nothing you pick here is saved.");
    expect(html).toContain("From the Washington legislature via Kestrel, as of Dec 21, 2026.");
    for (const g of GRADES) expect(html).toContain(`>${GRADE_LABELS[g]}</option>`);
    // The first view is Support.
    expect(html).toContain("Your position: Support.");
  });
  it("says it needs scripts while it reads the bill, and draws no form that could post", () => {
    const html = renderToStaticMarkup(<PositionDemo />);
    expect(html).toContain("requires scripts to run");
    const source = src("components", "PositionDemo.tsx");
    expect(source).not.toMatch(/<form|fetch\(|method=/);
    // The only server call is the read of the bill.
    expect([...source.matchAll(/@\/lib\/actions\/(\w+)/g)].map((m) => m[1])).toEqual(["demo"]);
    expect(src("lib", "actions", "demo.ts")).not.toMatch(/\b(insert|update|delete)\b\s+(into|from)?\s*app\./i);
  });
  it("is on the page, and says so plainly when no bill is loaded", () => {
    expect(src("app", "(public)", "for-organizations", "page.tsx")).toContain("<PositionDemo />");
    expect(src("components", "PositionDemo.tsx")).toContain("No bill loaded yet, so there&apos;s nothing to try here.");
    const code = src("lib", "actions", "demo.ts").replace(/\/\/.*$/gm, "");
    expect(code).not.toMatch(/mock|sample|fake|lorem|source: ["']mock/i);
  });
});

describe("the bill it reads", () => {
  const t = tag();
  let today = "";
  beforeAll(async () => {
    const core = await makeCore(t);
    const c = await admin();
    try {
      await c.query("update core.jurisdictions set kind = 'state' where id = $1", [core.jurisdictionId]);
      const d = await c.query<{ d: string }>(
        "select (now() at time zone j.timezone)::date::text as d from core.jurisdictions j where j.id = $1",
        [core.jurisdictionId],
      );
      today = d.rows[0]!.d;
      // The eligible bill's action is today on the legislature's own calendar, with the highest
      // ordinal on that day so another test's action cannot win the tie.
      await c.query(
        `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
         values ($1, 2000000, $2::date, $3, 'chamber', 'House passed the substitute.', '\\x99')`,
        [core.bills[0]!.id, today, core.lower],
      );
      // A future-dated action (an effective date) and a removed action are newer but must not be chosen.
      await c.query(
        `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
         values ($1, 3000000, $2::date + 60, $3, 'other', 'Effective date.', '\\x98')`,
        [core.bills[1]!.id, today, core.lower],
      );
      await c.query(
        `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash, removed_at)
         values ($1, 3000000, $2::date, $3, 'chamber', 'Withdrawn action.', '\\x97', now())`,
        [core.bills[2]!.id, today, core.lower],
      );
    } finally {
      await c.end();
    }
  });
  afterAll(() => cleanup(t));

  it("is read from core: the bill with the newest live action no later than today, never a future or removed one", async () => {
    const bill = await demoBillAction();
    expect(bill).not.toBeNull();
    expect(bill).toMatchObject({
      identifier: "HB 1",
      title: "Concerning tenant protections",
      place: `Test ${t}`,
      status: "Passed origin chamber",
      lastAction: "House passed the substitute.",
      lastActionOn: formatDate(today),
    });
    expect(bill!.href).toBe(`/bills/t${t}/2027-2028/hb-1`);
  });
});
