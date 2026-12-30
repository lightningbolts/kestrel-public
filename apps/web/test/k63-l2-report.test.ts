// K-63 (spec section 18 B2): a month of fixture log entries fills the Washington PDC L-2 rows.
// Pure: the builder takes rows as the data layer reads them, so no database is needed here.
import { describe, expect, it } from "vitest";
import { buildL2, l2Csv, periodOf, type L2Entry } from "@/lib/lobbying/l2";

let n = 0;
function entry(e: Partial<L2Entry> & { activityOn: string }): L2Entry {
  n += 1;
  return {
    id: `e${n}`,
    clientName: "Tenant Union",
    contact: null,
    billIdentifier: null,
    billTitle: null,
    subject: null,
    expenseKind: null,
    amountCents: null,
    description: null,
    place: null,
    attendees: null,
    ...e,
  };
}

const FEBRUARY: L2Entry[] = [
  // Lobbying contacts: two on one bill (two offices, one subject), one on an issue with no bill.
  entry({ activityOn: "2027-02-02", contact: "Rep. Alvarez", billIdentifier: "HB 1110", billTitle: "Rent increase notice" }),
  entry({ activityOn: "2027-02-09", contact: "House Housing Committee", billIdentifier: "HB 1110", billTitle: "Rent increase notice", subject: "Notice period" }),
  entry({ activityOn: "2027-02-10", contact: "Department of Commerce", subject: "Draft rule on rental registries" }),
  entry({ activityOn: "2027-02-11", clientName: "Ports Alliance", contact: "Sen. Okafor", billIdentifier: "SB 5001", billTitle: "Port district bonds" }),
  // Expenses.
  entry({ activityOn: "2027-02-01", expenseKind: "compensation", amountCents: 400000 }),
  entry({ activityOn: "2027-02-15", expenseKind: "compensation", amountCents: 100000 }),
  entry({ activityOn: "2027-02-03", expenseKind: "personal", amountCents: 4520, description: "Mileage to Olympia" }),
  entry({ activityOn: "2027-02-04", clientName: null, expenseKind: "personal", amountCents: 1200, description: "Parking" }),
  entry({ activityOn: "2027-02-05", expenseKind: "entertainment", amountCents: 6000, description: "Coffee" }),
  entry({ activityOn: "2027-02-06", expenseKind: "entertainment", amountCents: 3500, description: "Lunch" }),
  entry({
    activityOn: "2027-02-12",
    expenseKind: "entertainment",
    amountCents: 18450,
    description: "Dinner",
    place: "Ramblin' Jack's, Olympia",
    attendees: "Rep. Alvarez ($61.50), Rep. Chen ($61.50)",
    billIdentifier: "HB 1110",
    billTitle: "Rent increase notice",
  }),
  entry({ activityOn: "2027-02-14", expenseKind: "election", amountCents: 50000, description: "Friends of Okafor" }),
  entry({ activityOn: "2027-02-20", clientName: "Ports Alliance", expenseKind: "direct", amountCents: 120000, description: "Printing, Capitol Print Co." }),
  // Outside the month: never on the February report.
  entry({ activityOn: "2027-01-31", expenseKind: "compensation", amountCents: 999900 }),
  entry({ activityOn: "2027-03-01", contact: "Rep. Alvarez", billIdentifier: "HB 1999", billTitle: "Later bill" }),
];

describe("the L-2 report for a month", () => {
  const period = periodOf("2027-02")!;
  const report = buildL2(FEBRUARY, period);

  it("names the period and the filing date", () => {
    expect(period.label).toBe("February 2027");
    expect(period.start).toBe("2027-02-01");
    expect(period.end).toBe("2027-03-01");
    expect(period.due).toBe("2027-03-15");
  });

  it("fills the expected rows, section by section", () => {
    const rows = report.rows.map((r) => [
      r.section,
      r.employer,
      r.date,
      r.billNumber,
      r.subject,
      r.lobbied,
      r.description,
      r.amountCents,
      r.itemized,
    ]);
    expect(rows).toEqual([
      ["Compensation", "Tenant Union", "", "", "", "", "Compensation earned this month", 500000, false],
      ["Personal expenses", "Tenant Union", "", "", "", "", "Personal expenses for travel, food and refreshments", 4520, false],
      ["Personal expenses", "Own funds", "", "", "", "", "Personal expenses for travel, food and refreshments", 1200, false],
      ["Entertainment Expenses", "Tenant Union", "2027-02-12", "", "", "", "Dinner", 18450, true],
      ["Entertainment Expenses", "Tenant Union", "", "", "", "", "Non-itemized entertainment ($100 or less per occasion)", 9500, false],
      ["Election expenses", "Tenant Union", "2027-02-14", "", "", "", "Friends of Okafor", 50000, true],
      ["Direct lobbying", "Ports Alliance", "2027-02-20", "", "", "", "Printing, Capitol Print Co.", 120000, true],
      ["Lobbying activity", "Ports Alliance", "", "SB 5001", "Port district bonds", "Sen. Okafor", "", null, null],
      ["Lobbying activity", "Tenant Union", "", "HB 1110", "Rent increase notice; Notice period", "Rep. Alvarez; House Housing Committee", "", null, null],
      ["Lobbying activity", "Tenant Union", "", "", "Draft rule on rental registries", "Department of Commerce", "", null, null],
    ]);
  });

  it("keeps the itemized entertainment details", () => {
    const dinner = report.rows.find((r) => r.description === "Dinner")!;
    expect(dinner.place).toBe("Ramblin' Jack's, Olympia");
    expect(dinner.attendees).toBe("Rep. Alvarez ($61.50), Rep. Chen ($61.50)");
  });

  it("totals each section", () => {
    expect(report.totals).toEqual([
      { section: "Compensation", amountCents: 500000 },
      { section: "Personal expenses", amountCents: 5720 },
      { section: "Entertainment Expenses", amountCents: 27950 },
      { section: "Election expenses", amountCents: 50000 },
      { section: "Direct lobbying", amountCents: 120000 },
    ]);
    expect(report.entryCount).toBe(13);
  });

  it("itemizes entertainment over $100, and not at exactly $100", () => {
    const at = buildL2(
      [
        entry({ activityOn: "2027-02-01", expenseKind: "entertainment", amountCents: 10000, description: "Lunch at $100" }),
        entry({ activityOn: "2027-02-02", expenseKind: "entertainment", amountCents: 10001, description: "Lunch at $100.01" }),
      ],
      period,
    );
    expect(at.rows.map((r) => [r.description, r.itemized])).toEqual([
      ["Lunch at $100.01", true],
      ["Non-itemized entertainment ($100 or less per occasion)", false],
    ]);
  });

  it("is empty for a month with no entries", () => {
    const none = buildL2(FEBRUARY, periodOf("2026-07")!);
    expect(none.rows).toEqual([]);
    expect(none.entryCount).toBe(0);
  });
});

describe("the CSV export", () => {
  const period = periodOf("2027-02")!;

  it("writes a header and one line per row, with the state's field names", () => {
    const csv = l2Csv(buildL2(FEBRUARY, period), { period, lobbyist: "Dana Reyes" });
    const lines = csv.trimEnd().split("\r\n");
    expect(lines[0]).toBe(
      "Period,Lobbyist,Section,Employer,Date,Bill number,Subject,\"Lawmaker, committee, or agency\",Description,Place,Attendees,Amount,Itemized",
    );
    expect(lines).toHaveLength(11);
    expect(lines[1]).toBe("2027-02,Dana Reyes,Compensation,Tenant Union,,,,,Compensation earned this month,,,5000.00,No");
    expect(lines[4]).toBe(
      "2027-02,Dana Reyes,Entertainment Expenses,Tenant Union,2027-02-12,,,,Dinner,\"Ramblin' Jack's, Olympia\",\"Rep. Alvarez ($61.50), Rep. Chen ($61.50)\",184.50,Yes",
    );
    expect(lines[9]).toBe(
      "2027-02,Dana Reyes,Lobbying activity,Tenant Union,,HB 1110,Rent increase notice; Notice period,Rep. Alvarez; House Housing Committee,,,,,",
    );
  });

  it("quotes quotes and keeps a spreadsheet from reading a cell as a formula", () => {
    const csv = l2Csv(
      buildL2(
        [entry({ activityOn: "2027-02-01", expenseKind: "direct", amountCents: 100, description: '=HYPERLINK("x") "ad"' })],
        period,
      ),
      { period, lobbyist: "Dana" },
    );
    expect(csv).toContain(`"'=HYPERLINK(""x"") ""ad"""`);
  });
});

describe("periods", () => {
  it("reads only a real month", () => {
    expect(periodOf("2027-13")).toBeNull();
    expect(periodOf("2027-1")).toBeNull();
    expect(periodOf("junk")).toBeNull();
    expect(periodOf("2027-12")!.due).toBe("2028-01-15");
  });
});
