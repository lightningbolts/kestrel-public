// K-822: bill and vote results start with a plain summary worked out from the record, using
// records as Kestrel returned them on 2026-12-12 (trimmed).
import { describe, expect, it } from "vitest";
import { summarize } from "@/lib/assistant/onDevice/digest";

const HRES_1690 = {
  bill_id: "01a266e0-d62c-7f33-bfee-c9ec69026031", identifier: "H.Res. 1690",
  title: "Impeaching Donald John Trump for high crimes and misdemeanors in the House of Representatives.", short_title: null,
  state: "us", jurisdiction: "United States", session: "119th Congress", stage: "introduced",
  sponsors: [{ name: "Al Green", party: "Democratic", district: "TX-9", kind: "primary" }],
  actions: [
    { acted_on: "2026-12-09", chamber: "House of Representatives", description: "On motion to table Agreed to by the Yeas and Nays: 232 - 149, 44 Present (Roll no. 344)." },
    { acted_on: "2026-12-09", chamber: "House of Representatives", description: "Mr. Schmidt moved to table the measure." },
  ],
  roll_calls: [{ vote_id: "01a266e5-2b8e-7ba9-aaae-69d8ec34edaf", voted_on: "2026-12-09", chamber: "House of Representatives", committee: null, motion: "On Motion to Table", result: "pass", counts: { Nay: 149, Aye: 232, Present: 44, "Not voting": 7 } }],
};

const HB_1960 = {
  bill_id: "01a2008d-b4f2-7431-aba9-97324594eec6", identifier: "HB 1960",
  title: "Encouraging renewable energy in Washington through tax policy and investment in local communities.", short_title: "Renewable energy",
  state: "wa", jurisdiction: "Washington", session: "2025-2026 Regular Session", stage: "enacted",
  sponsors: [
    { name: "Alex Ramel", party: "Democratic", district: "40", kind: "primary" },
    { name: "April Berg", party: "Democratic", district: "44", kind: "cosponsor" },
    { name: "Beth Doglio", party: "Democratic", district: "22", kind: "cosponsor" },
  ],
  actions: [
    { acted_on: "2026-04-01", chamber: null, description: "Effective date 1/1/2028." },
    { acted_on: "2026-04-01", chamber: null, description: "Governor signed." },
  ],
  roll_calls: [
    { vote_id: "01a2008d-ccd9-7361-97b0-c771b0692aca", voted_on: "2026-03-11", chamber: "House of Representatives", committee: null, motion: "Final Passage as Amended by the Senate", result: "pass", counts: { Aye: 86, Nay: 9, Absent: 0, Excused: 3 } },
    { vote_id: "01a2008d-c55d-72b9-8cc4-ed7662235235", voted_on: "2026-02-23", chamber: "House of Representatives", committee: null, motion: "3rd Reading & Final Passage", result: "pass", counts: { Aye: 74, Nay: 15, Absent: 0, Excused: 9 } },
  ],
};

const VOTE = {
  vote_id: "01a2008d-ccd9-7361-97b0-c771b0692aca", identifier: "HB 1960", voted_on: "2026-03-11",
  chamber: "House of Representatives", committee: null, motion: "Final Passage as Amended by the Senate", result: "pass",
  counts: { Aye: 4, Nay: 2, Absent: 0, Excused: 1 },
  members: [
    { name: "Peter Abbarno", party: "Republican", position: "Aye" },
    { name: "Chris Corry", party: "Republican", position: "Nay" },
    { name: "April Berg", party: "Democratic", position: "Aye" },
    { name: "Alex Ramel", party: "Democratic", position: "Aye" },
    { name: "Mari Leavitt", party: "Democratic", position: "Nay" },
    { name: "Mary Fosse", party: "Democratic", position: "Excused" },
    { name: "Hunter Abell", party: "Republican", position: "Aye" },
  ],
};

describe("a bill result starts with a plain summary (K-822)", () => {
  it("says a tabled measure was set aside, not adopted", () => {
    const text = summarize("get_bill", HRES_1690)!;
    expect(text).toContain("H.Res. 1690 (United States, 119th Congress): Impeaching");
    expect(text).toContain("Stage: Introduced.");
    expect(text).toContain("Tabled Dec 9, 2026: On motion to table Agreed to");
    expect(text).toContain("The measure was set aside, not adopted.");
    expect(text).toContain('Dec 9, 2026, House of Representatives, on "On Motion to Table": passed. Aye 232, Nay 149, Present 44, Not voting 7. This was a vote to table the measure');
  });

  it("states sponsors, the effective date, and each vote with its counts in order", () => {
    const text = summarize("get_bill", HB_1960)!;
    expect(text).toContain("HB 1960 (Washington, 2025-2026 Regular Session): Renewable energy.");
    expect(text).toContain("Stage: Enacted.");
    expect(text).toContain("Sponsors (3): primary sponsor Alex Ramel (Democratic); cosponsors April Berg (Democratic), Beth Doglio (Democratic).");
    expect(text).toContain("Effective date, from the action of Apr 1, 2026: Effective date 1/1/2028.");
    expect(text).toContain('- Mar 11, 2026, House of Representatives, on "Final Passage as Amended by the Senate": passed. Aye 86, Nay 9, Excused 3. vote_id 01a2008d-ccd9-7361-97b0-c771b0692aca');
    expect(text).toContain("Feb 23, 2026, House of Representatives, on \"3rd Reading & Final Passage\": passed. Aye 74, Nay 15, Excused 9.");
    expect(text).not.toMatch(/tabl/i);
  });
});

describe("a vote result starts with the tally by party and the names (K-822)", () => {
  it("counts each party's positions from the members", () => {
    const text = summarize("get_vote", VOTE)!;
    expect(text).toContain('HB 1960, Mar 11, 2026, House of Representatives, on "Final Passage as Amended by the Senate": passed. Aye 4, Nay 2, Excused 1.');
    expect(text).toContain("By party: Democratic Aye 2, Nay 1, Excused 1; Republican Aye 2, Nay 1.");
    expect(text).toContain("Nay (2): Chris Corry, Mari Leavitt.");
  });

  it("leaves other tools and odd values alone", () => {
    expect(summarize("search_bills", HB_1960)).toBeNull();
    expect(summarize("get_bill", "text")).toBeNull();
    expect(summarize("get_bill", { bill_id: "x" })).toBeNull();
  });
});
