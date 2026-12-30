// K-88 graded positions (decisions 0141 and 0143): the shared scale and its rules, the editor
// and viewer, one position per bill and client across lists, a position for any client, the
// text limits, the audit trail, the version-review flag, removal, and workspace isolation.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { inWorkspace } from "@/lib/db";
import { billItems, billRows } from "@/lib/data/bills";
import { billPage } from "@/lib/data/billPage";
import { addBills, createList, removeItem } from "@/lib/data/lists";
import { untrackBill } from "@/lib/data/track";
import { addClient } from "@/lib/data/members";
import {
  billPositions,
  markReviewed,
  parseFields,
  parseTags,
  readFields,
  setGrade,
  setPosition,
  type BillPosition,
} from "@/lib/data/positions";
import {
  commandText,
  commentStance,
  fromLegacy,
  GRADES,
  gradeFromWords,
  gradePhrase,
  isConflict,
  parsePositionCommand,
  shadeOf,
  sideOf,
} from "@kestrel/schema/positions";
import { NewPositionEditor, PositionEditor, PositionView } from "@/components/PositionEditor";
import { PositionText } from "@/components/PositionSelect";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

describe("the shared scale", () => {
  it("keeps nine fixed steps, amend read as support if amended", () => {
    expect(GRADES).toHaveLength(9);
    expect(fromLegacy("amend")).toBe("support_if_amended");
    expect(fromLegacy("renamed")).toBeNull();
    expect(gradePhrase("support_if_amended")).toBe("support if amended");
  });

  it("flags a conflict for any support grade against any oppose grade (K-62)", () => {
    const support = GRADES.filter((g) => sideOf(g) === "support");
    const oppose = GRADES.filter((g) => sideOf(g) === "oppose");
    expect(support).toEqual(["strong_support", "support", "support_if_amended"]);
    expect(oppose).toEqual(["oppose_unless_amended", "oppose", "strong_oppose"]);
    for (const a of support) for (const b of oppose) expect([isConflict(a, b), isConflict(b, a)]).toEqual([true, true]);
    for (const a of GRADES) {
      for (const b of GRADES) if (sideOf(a) === sideOf(b)) expect(isConflict(a, b)).toBe(false);
      for (const n of ["neutral", "concerns", "monitor"] as const) expect(isConflict(a, n)).toBe(false);
    }
  });

  it("shades strong darkest, conditional lightest, and the rest none", () => {
    expect(GRADES.map(shadeOf)).toEqual([3, 2, 1, 0, 0, 1, 2, 3, 0]);
  });

  it("reads the bot command grammar (K-79, K-80)", () => {
    expect(parsePositionCommand("Position: support if amended")).toEqual({
      grade: "support_if_amended",
      client: null,
      reason: null,
    });
    expect(parsePositionCommand("pos oppose unless amended for Washington Nurses because of the ratio")).toEqual({
      grade: "oppose_unless_amended",
      client: "Washington Nurses",
      reason: "of the ratio",
    });
    expect(parsePositionCommand("Stance: strongly support - top priority")).toEqual({
      grade: "strong_support",
      client: null,
      reason: "top priority",
    });
    expect(parsePositionCommand("Position: amend; needs a sunset")?.grade).toBe("support_if_amended");
    expect(parsePositionCommand("Position: lukewarm")).toBeNull();
    expect(parsePositionCommand("support")).toBeNull();
    expect(gradeFromWords("oppose-unless-amended")).toBe("oppose_unless_amended");
    expect(commandText({ grade: "support_if_amended", client: null })).toBe("Position: support if amended");
  });

  it("preselects the comment stance from the position", () => {
    expect(commentStance("strong_support")).toBe("support");
    expect(commentStance("support_if_amended")).toBe("support");
    expect(commentStance("oppose_unless_amended")).toBe("oppose");
    expect(commentStance("neutral")).toBe("other");
    expect(commentStance("concerns")).toBe("other");
    expect(commentStance("monitor")).toBeNull();
    expect(commentStance(null)).toBeNull();
  });

  it("drops a condition and a draft from a grade that is not conditional", () => {
    const f = readFields({ grade: "oppose", reason: "  Too costly  ", condition: "x", draftId: "d", tags: "Labor, labor , Budget" });
    expect(f).toEqual({ grade: "oppose", reason: "Too costly", condition: null, draftId: null, tags: ["Labor", "Budget"], notes: null });
    expect(readFields({ grade: "amend" })).toBeNull();
    expect(parseTags(" , ")).toEqual([]);
  });

  it("refuses text over a limit with a message for its field, and never cuts it short", () => {
    const long = "x".repeat(2001);
    expect(parseFields({ grade: "oppose_unless_amended", condition: long })).toEqual({
      error: { field: "condition", message: "Condition can be up to 2,000 characters. Shorten it and save again." },
    });
    expect(parseFields({ grade: "oppose", notes: long })).toMatchObject({ error: { field: "notes" } });
    expect(parseFields({ grade: "oppose", reason: "y".repeat(281) })).toMatchObject({ error: { field: "reason" } });
    expect(parseFields({ grade: "oppose", tags: "a".repeat(41) })).toMatchObject({ error: { field: "tags" } });
    expect(readFields({ grade: "oppose", notes: long })).toBeNull();
    const full = "z".repeat(2000);
    expect(readFields({ grade: "oppose_unless_amended", condition: full, notes: full })).toMatchObject({
      condition: full,
      notes: full,
    });
  });
});

const sample = (over: Partial<BillPosition> = {}): BillPosition => ({
  clientId: "c1",
  clientName: "Washington Nurses",
  lists: ["Health"],
  grade: "oppose_unless_amended",
  reason: "Staffing ratio is unworkable",
  condition: "Phase in the ratio over two years",
  draftId: "d1",
  tags: ["labor"],
  notes: null,
  setAt: "2027-02-01 10:00:00+00",
  setByName: "Pat",
  reviewDue: false,
  ...over,
});

describe("editor and viewer", () => {
  it("shows a viewer the word and the reason as plain text, never a form", () => {
    const html = renderToStaticMarkup(<PositionView p={sample({ reviewDue: true })} drafts={[{ id: "d1", title: "Ratio phase-in" }]} />);
    expect(html).toContain('<span class="pos-mark pos-oppose_unless_amended">Oppose unless amended</span>');
    expect(html).toContain("Staffing ratio is unworkable");
    // The condition is drawn from its Markdown under its own label (K-213).
    expect(html).toContain('<p class="note">Condition</p><div class="md"><p>Phase in the ratio over two years</p></div>');
    expect(html).toContain("Draft: Ratio phase-in");
    expect(html).toContain("Review position");
    expect(html).not.toContain("<form");
    expect(html).not.toContain("<select");
  });

  it("gives an editor the grade menu, reason, condition, draft, tags, and notes, with their limits", () => {
    const html = renderToStaticMarkup(
      <PositionEditor
        p={sample({ reviewDue: true })}
        label="Position on HB 1"
        drafts={[{ id: "d1", title: "Ratio phase-in" }]}
        save={async () => null}
        markReviewed={async () => {}}
      />,
    );
    for (const name of ["clientId", "grade", "reason", "condition", "draftId", "tags", "notes"]) expect(html).toContain(`name="${name}"`);
    expect(html).toContain("Mark reviewed");
    expect(html).toContain("Save position");
    expect(html).toContain("Condition <span class=\"note\">(Up to 2,000 characters)</span>");
    expect(html).toContain("Notes <span class=\"note\">(Up to 2,000 characters)</span>");
  });

  it("leaves out the condition for a grade that is not conditional", () => {
    const html = renderToStaticMarkup(
      <PositionEditor p={sample({ grade: "support", condition: null, draftId: null })} label="Position" drafts={[]} save={async () => null} markReviewed={async () => {}} />,
    );
    expect(html).not.toContain('name="condition"');
    expect(html).not.toContain("Mark reviewed");
  });

  it("lets an editor add a position for the workspace or any client", () => {
    const html = renderToStaticMarkup(
      <NewPositionEditor
        holders={[
          { id: "", name: "Firm (the workspace)" },
          { id: "c9", name: "Hospitals" },
        ]}
        label="Position on HB 1"
        drafts={[]}
        save={async () => null}
      />,
    );
    expect(html).toContain("Add a position");
    expect(html).toContain("Position for");
    expect(html).toContain('name="clientId"');
    expect(html).toContain("Hospitals");
    expect(renderToStaticMarkup(<NewPositionEditor holders={[]} label="x" drafts={[]} save={async () => null} />)).toBe("");
  });

  it("reads a value from before K-88 as its new grade", () => {
    expect(renderToStaticMarkup(<PositionText value="amend" />)).toBe(
      '<span class="pos-mark pos-support_if_amended">Support if amended</span>',
    );
  });
});

const t = tag();
const slug = `firm-${t}`;
const other = `other-${t}`;
let core: Core;
let owner: { id: string };
let viewer: { id: string };
let outsider: { id: string };
let nurses: string;
let bill: string;
let firmList: string;
let budgetList: string;

beforeAll(async () => {
  core = await makeCore(t);
  bill = core.bills[0]!.id;
  owner = await makeUser(t, "Owen");
  viewer = await makeUser(t, "Vera");
  outsider = await makeUser(t, "Otto");
  const ws = await makeWorkspace(owner.id, slug, "Position test firm");
  await addMember(viewer.id, ws, "viewer");
  await makeWorkspace(outsider.id, other, "Other firm");
  await inWorkspace(owner.id, slug, async (tx) => {
    nurses = await addClient(tx, "Washington Nurses");
    const l1 = await createList(tx, "Nurses bills", nurses);
    firmList = await createList(tx, "Firm bills", null);
    budgetList = await createList(tx, "Budget bills", null);
    await addBills(tx, l1, core.jurisdictionId, "HB 1");
    await addBills(tx, firmList, core.jurisdictionId, "HB 1");
  });
  await inWorkspace(outsider.id, other, async (tx) => {
    const l = await createList(tx, "Their bills", null);
    await addBills(tx, l, core.jurisdictionId, "HB 1");
    await setPosition(tx, bill, null, readFields({ grade: "strong_support", reason: "Their reason" })!);
  });
});

afterAll(async () => {
  await cleanup(t);
});

async function positionAudit(): Promise<[string, string | undefined, string | undefined][]> {
  const c = await admin();
  try {
    const audit = await c.query<{ action: string; before: { grade?: string }; after: { grade?: string } | null }>(
      `select action, before, after from app.audit_log
        where workspace_id = (select id from app.workspaces where slug = $1) and action like 'position.%'
        order by id`,
      [slug],
    );
    return audit.rows.map((r) => [r.action, r.before?.grade, r.after?.grade]);
  } finally {
    await c.end();
  }
}

describe("positions in the database", () => {
  it("reads monitor for a bill with no position", async () => {
    const rows = await inWorkspace(owner.id, slug, (tx) => billRows(tx));
    expect(rows.map((r) => [r.position, r.reviewDue])).toEqual([["monitor", false]]);
    const positions = await inWorkspace(owner.id, slug, (tx) => billPositions(tx, bill));
    expect(positions.map((p) => [p.clientName, p.grade, p.setAt, p.lists])).toEqual([
      [null, "monitor", null, ["Firm bills"]],
      ["Washington Nurses", "monitor", null, ["Nurses bills"]],
    ]);
  });

  it("holds one position per client, and writes every change to the audit log", async () => {
    await inWorkspace(owner.id, slug, async (tx) => {
      const f = readFields({ grade: "oppose_unless_amended", reason: "Ratio", condition: "Phase it in" })!;
      expect(await setPosition(tx, bill, nurses, f)).toBe("saved");
      expect(await setPosition(tx, bill, nurses, f)).toBe("unchanged");
      expect(await setPosition(tx, bill, null, readFields({ grade: "neutral" })!)).toBe("saved");
      // The inline menu changes the grade of the row's position and keeps the reason.
      const item = (await billItems(tx, bill)).find((i) => i.clientName === "Washington Nurses")!.itemId;
      expect(await setGrade(tx, item, "support_if_amended")).toBe("saved");
    });
    const positions = await inWorkspace(owner.id, slug, (tx) => billPositions(tx, bill));
    expect(positions.map((p) => [p.clientName, p.grade, p.reason, p.condition, p.reviewDue])).toEqual([
      [null, "neutral", null, null, false],
      ["Washington Nurses", "support_if_amended", "Ratio", "Phase it in", false],
    ]);
    expect(await positionAudit()).toEqual([
      ["position.changed", "monitor", "oppose_unless_amended"],
      ["position.changed", "monitor", "neutral"],
      ["position.changed", "oppose_unless_amended", "support_if_amended"],
    ]);
  });

  it("keeps one position per bill and client however many lists track the bill", async () => {
    await inWorkspace(owner.id, slug, async (tx) => {
      await addBills(tx, budgetList, core.jurisdictionId, "HB 1");
      // A grade set from the Budget list's row changes the workspace's one position.
      const budget = (await billItems(tx, bill)).find((i) => i.listName === "Budget bills")!.itemId;
      expect(await setGrade(tx, budget, "concerns")).toBe("saved");
    });
    const positions = await inWorkspace(owner.id, slug, (tx) => billPositions(tx, bill));
    expect(positions.map((p) => [p.clientName, p.grade, [...p.lists].sort()])).toEqual([
      [null, "concerns", ["Budget bills", "Firm bills"]],
      ["Washington Nurses", "support_if_amended", ["Nurses bills"]],
    ]);
    const rows = await inWorkspace(owner.id, slug, (tx) => billItems(tx, bill));
    expect(Object.fromEntries(rows.map((r) => [r.listName, r.position]))).toEqual({
      "Budget bills": "concerns",
      "Firm bills": "concerns",
      "Nurses bills": "support_if_amended",
    });
    await expect(
      inWorkspace(owner.id, slug, (tx) =>
        tx.client.query(
          `insert into app.positions (workspace_id, bill_id, client_id, grade, tags, set_by)
           values ($1, $2, null, 'oppose', '{}', $3)`,
          [tx.ws.id, bill, owner.id],
        ),
      ),
    ).rejects.toThrow(/positions_workspace_id_bill_id_client_id_key/);
  });

  it("sets a position for a client added in Settings, with no list of its own", async () => {
    // The whole flow through the app's own functions: add the client, then pick it as the
    // holder on the bill page. No list is assigned to the client.
    const hospitals = await inWorkspace(owner.id, slug, (tx) => addClient(tx, "State Hospitals"));
    const before = await inWorkspace(owner.id, slug, (tx) => billPage(tx, bill));
    expect(before!.newHolders.map((h) => h.name)).toEqual(["State Hospitals"]);
    expect(
      await inWorkspace(owner.id, slug, (tx) =>
        setPosition(tx, bill, hospitals, readFields({ grade: "strong_oppose", reason: "Cost shift" })!),
      ),
    ).toBe("saved");
    const after = await inWorkspace(owner.id, slug, (tx) => billPage(tx, bill));
    expect(after!.positions.find((p) => p.clientId === hospitals)).toMatchObject({
      clientName: "State Hospitals",
      grade: "strong_oppose",
      reason: "Cost shift",
      lists: [],
    });
    expect(after!.newHolders).toEqual([]);
    // Only a current client of this workspace can hold a position.
    expect(
      await inWorkspace(owner.id, slug, (tx) =>
        setPosition(tx, bill, "00000000-0000-7000-8000-000000000000", readFields({ grade: "support" })!),
      ),
    ).toBe("bad_client");
  });

  it("refuses a draft from another bill", async () => {
    const res = await inWorkspace(owner.id, slug, (tx) =>
      setPosition(tx, bill, nurses, readFields({ grade: "support_if_amended", draftId: "00000000-0000-0000-0000-000000000000" })!),
    );
    expect(res).toBe("bad_draft");
  });

  it("does not let a viewer change a position", async () => {
    // The item lock (select for update) finds no row a viewer may update, so nothing is written;
    // the server action also refuses a viewer before it gets here.
    expect(await inWorkspace(viewer.id, slug, (tx) => setPosition(tx, bill, nurses, readFields({ grade: "oppose" })!))).toBe(
      "missing",
    );
    await expect(
      inWorkspace(viewer.id, slug, (tx) =>
        tx.client.query(
          `insert into app.positions (workspace_id, bill_id, client_id, grade, tags, set_by)
           values ($1, $2, $3, 'oppose', '{}', $4)`,
          [tx.ws.id, core.bills[1]!.id, nurses, viewer.id],
        ),
      ),
    ).rejects.toThrow(/row-level security|permission denied/);
    const updated = await inWorkspace(viewer.id, slug, (tx) => tx.client.query("update app.positions set grade = 'oppose'"));
    expect(updated.rowCount).toBe(0);
    const seen = await inWorkspace(viewer.id, slug, (tx) => billPositions(tx, bill));
    expect(seen.map((p) => p.grade).sort()).toEqual(["concerns", "strong_oppose", "support_if_amended"]);
  });

  it("never shows another workspace's position", async () => {
    const mine = await inWorkspace(owner.id, slug, (tx) =>
      tx.client.query<{ grade: string }>("select grade from app.positions"),
    );
    expect(mine.rows.map((r) => r.grade).sort()).toEqual(["concerns", "strong_oppose", "support_if_amended"]);
    const theirs = await inWorkspace(outsider.id, other, (tx) => billPositions(tx, bill));
    expect(theirs.map((p) => [p.grade, p.reason])).toEqual([["strong_support", "Their reason"]]);
  });

  it("flags a position for review when a new version is adopted, and never changes it", async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
         values ($1, 'v2', 'Substitute', 2, 'https://example.test/hb1-s.pdf')`,
        [bill],
      );
    } finally {
      await c.end();
    }
    const flagged = await inWorkspace(owner.id, slug, (tx) => billPositions(tx, bill));
    expect(flagged.map((p) => [p.grade, p.reviewDue])).toEqual([
      ["concerns", true],
      ["strong_oppose", true],
      ["support_if_amended", true],
    ]);
    const rows = await inWorkspace(owner.id, slug, (tx) => billRows(tx, { watchlistId: undefined }));
    expect(rows.every((r) => r.reviewDue)).toBe(true);
    expect(await inWorkspace(owner.id, slug, (tx) => markReviewed(tx, bill, nurses))).toBe(true);
    const after = await inWorkspace(owner.id, slug, (tx) => billPositions(tx, bill));
    expect(after.map((p) => [p.clientName, p.grade, p.reviewDue])).toEqual([
      [null, "concerns", true],
      ["State Hospitals", "strong_oppose", true],
      ["Washington Nurses", "support_if_amended", false],
    ]);
  });

  it("keeps a bill's positions until the last list lets the bill go", async () => {
    const count = () =>
      inWorkspace(owner.id, slug, async (tx) =>
        (await tx.client.query("select 1 from app.positions where workspace_id = $1 and bill_id = $2", [tx.ws.id, bill]))
          .rowCount,
      );
    await inWorkspace(owner.id, slug, (tx) => untrackBill(tx, budgetList, bill));
    const firmItem = (await inWorkspace(owner.id, slug, (tx) => billItems(tx, bill))).find(
      (i) => i.listName === "Firm bills",
    )!.itemId;
    expect(await inWorkspace(owner.id, slug, (tx) => removeItem(tx, firmItem))).toBe(true);
    // The Nurses list still tracks the bill, so every position stays, the workspace's own too.
    expect(await count()).toBe(3);
    const nursesItem = (await inWorkspace(owner.id, slug, (tx) => billItems(tx, bill)))[0]!.itemId;
    expect(await inWorkspace(owner.id, slug, (tx) => removeItem(tx, nursesItem))).toBe(true);
    expect(await count()).toBe(0);
    expect((await positionAudit()).filter(([a]) => a === "position.removed").map(([, g]) => g).sort()).toEqual([
      "concerns",
      "strong_oppose",
      "support_if_amended",
    ]);
    // The other workspace still tracks the bill and keeps its position.
    expect((await inWorkspace(outsider.id, other, (tx) => billPositions(tx, bill))).map((p) => p.grade)).toEqual([
      "strong_support",
    ]);
  });
});
