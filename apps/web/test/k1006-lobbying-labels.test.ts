// Iowa and North Carolina lobbying in the pages' words (K-1006, decision 0903).
import { describe, expect, it } from "vitest";
import {
  amountNote,
  bareWords,
  basisWords,
  countNouns,
  filerNouns,
  filingCalendar,
  filingKind,
  filingLabel,
  noAmountCell,
  openYearNote,
  positionWord,
  reportNouns,
  showsFilerId,
  spendingNotes,
  totalLabel,
} from "../lib/data/lobbyingLabels";
import { connectionEdgeLabelText } from "../lib/connections/graphView";
import { sourceName } from "../lib/sources";

describe("Iowa's declarations", () => {
  it("are monthly declarations with no amounts, not registrations or reports", () => {
    const words = bareWords("ia", "Iowa");
    expect(words.label).toBe("No amounts");
    expect(`${words.label} ${words.listHead}`).not.toContain("egist");
    expect(filingKind("ia", null)).toBe("Declarations");
    expect(filingLabel("ia", "2025-02-01")).toBe("February 2025");
    expect(filerNouns("ia").many).toBe("lobbyists");
    expect(filingCalendar("ia").zone).toBe("America/Chicago");
  });
  it("says Undecided and Withdrawn as declared", () => {
    expect([positionWord("undecided"), positionWord("withdrawn")]).toEqual(["Undecided", "Withdrawn"]);
  });
  it("are called declarations wherever they are counted", () => {
    expect(reportNouns("ia")).toEqual({ one: "declaration", many: "declarations" });
    expect([bareWords("ia", "Iowa").meta, bareWords("ia", "Iowa").report]).toEqual(["declarations", "declaration"]);
    const id = "ocd-jurisdiction/country:us/state:ia/government";
    expect([countNouns("ia", "filing").many, countNouns(id, "report").one]).toEqual(["declarations", "declaration"]);
    // An organization with another place's reports too keeps the word that is true of both.
    expect(countNouns(["ia"], "lobbying report").one).toBe("declaration");
    expect(countNouns(["ia", "nc"], "report")).toEqual({ one: "report", many: "reports" });
    expect(countNouns([], "filing").many).toBe("filings");
    const line = { from: "a", to: "b", kind: "lobbied" as const, label: "", filingCount: 2 };
    expect(connectionEdgeLabelText({ ...line, filingNoun: "declaration" })).toBe("2 declarations");
    expect(connectionEdgeLabelText(line)).toBe("2 filings");
  });
  it("can still grow until the year ends", () => {
    expect(openYearNote("ia", "2026", "December 31, 2026")).toBe("Lobbyists can declare on bills until December 31, 2026, so the figures for 2026 can still grow.");
  });
  it("names its source", () => {
    expect(sourceName("ia-legis-lobby")).toBe("the Iowa Legislature's lobbyist declarations");
  });
});

describe("North Carolina's yearly compilation", () => {
  it("is called compensation and expenditures, never only spending on lobbying", () => {
    expect(totalLabel("nc")).toBe("Compensation and expenditures reported");
    expect(spendingNotes("nc").total).toContain("without the contracts");
    expect(spendingNotes("nc").list).toContain("lobbying and other work");
    expect(basisWords("state-reports", "nc")).toBe("Its own reports");
  });
  it("calls a row with no amount a registration and counts no amount as missing from it", () => {
    expect(filingKind("nc", null)).toBe("Registration");
    expect(filingKind("nc", 100)).toBe("Yearly report");
    expect(noAmountCell("nc")).toBe("None: a registration");
    expect(reportNouns("nc").many).toBe("filings");
    expect(filerNouns("nc").many).toBe("lobbyists and employers");
    expect(showsFilerId("nc")).toBe(false);
    expect(amountNote({ exact: 1 }, 6, "nc")).toBeNull();
  });
  it("names its source", () => {
    expect(sourceName("nc-sos-lobby")).toBe("the North Carolina Secretary of State's lobbying compilation reports");
  });
});
