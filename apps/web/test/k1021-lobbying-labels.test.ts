// Nebraska, South Dakota and Tennessee lobbying in the pages' words (K-1021, decision 0889).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  SOURCE_NAMES_BILLS,
  bareWords,
  filerNouns,
  filingCalendar,
  filingDueOn,
  filingKind,
  filingLabel,
  hasYearBefore,
  noBillsNote,
  partYearNote,
  showsFilerId,
} from "../lib/data/lobbyingLabels";
import { sourceName } from "../lib/sources";

describe("Nebraska's quarters", () => {
  it("names a filing by its quarter and takes 30 days", () => {
    expect(filingLabel("ne", "2026-07-01")).toBe("Q3 2026");
    expect(filingCalendar("ne").unit).toBe("quarter");
    expect(filingDueOn("ne", "2026-09-30")).toBe("2026-10-30");
    expect(filingKind("ne", 100)).toBe("Report");
  });
  it("sets no year against a year that was never published", () => {
    const starts = ["2026-01-01", "2024-01-01", "2022-01-01"];
    for (const start of starts) expect(hasYearBefore(starts, start)).toBe(false);
    expect(hasYearBefore(["2026-01-01", "2025-01-01"], "2026-01-01")).toBe(true);
    expect(hasYearBefore(["2026-01-01", "2025-01-01", "2023-01-01"], "2026-01-01")).toBe(true);
  });
  it("sets the only year, or the first, against nothing", () => {
    expect(hasYearBefore(["2026-01-01"], "2026-01-01")).toBe(false);
    expect(hasYearBefore(["2026-01-01", "2025-01-01"], "2025-01-01")).toBe(false);
  });
  it("says where a finished year's reports stop", () => {
    expect(partYearNote("ne", true, "2024-07-31")).toBe("The published reports for 2024 end in September. No later quarter is in these totals.");
    expect(partYearNote("ne", false, "2026-07-31")).toBeNull();
    expect(partYearNote("ne", true, "2024-10-31")).toBeNull();
    expect(partYearNote("nv", true, "2024-07-31")).toBeNull();
  });
});

describe("South Dakota and Tennessee registrations", () => {
  it("are registrations of lobbyists, by the year", () => {
    for (const place of ["sd", "tn"]) {
      expect(filingKind(place, null)).toBe("Registration");
      expect(filingLabel(place, "2026-01-01")).toBe("2026");
      expect(filerNouns(place).one).toBe("lobbyist");
    }
  });
  it("say what is reported and not loaded", () => {
    expect(bareWords("sd", "South Dakota").note).toBe("South Dakota's lobbying source lists who is registered to lobby for whom. Kestrel loads no amounts from the state's separate expense reports.");
    expect(bareWords("tn", "Tennessee").note).toContain("in ranges, which Kestrel does not load");
    expect(bareWords("il", "Illinois").note).toContain("It gives no amounts paid.");
  });
});

describe("a state with no bill to count", () => {
  const ne = { abbr: "ne", name: "Nebraska" };
  const sd = { abbr: "sd", name: "South Dakota" };
  const tn = { abbr: "tn", name: "Tennessee" };
  it("is said to name none only where its source does", () => {
    expect(noBillsNote([ne])).toBe("Lobbying reports in Nebraska name bills, but none has been matched to a bill Kestrel holds yet");
    expect(noBillsNote([sd])).toBe("Lobbying reports in South Dakota do not name bills");
    expect(noBillsNote([tn, ne, sd])).toBe(
      "Lobbying reports in South Dakota and Tennessee do not name bills. Lobbying reports in Nebraska name bills, but none has been matched to a bill Kestrel holds yet",
    );
  });
  it("has its source's answer written down for every state the loaders read", () => {
    const live = readFileSync(new URL("../../../services/ingest/src/kestrel_ingest/lobbying/states/live.py", import.meta.url), "utf8");
    const registry = live.slice(live.indexOf("STATES: dict"), live.indexOf("LOCK ="));
    const states = [...registry.matchAll(/"([a-z]{2})":/g)].map((m) => m[1]!);
    expect(states).toContain("ne");
    expect(states.sort()).toEqual(Object.keys(SOURCE_NAMES_BILLS).sort());
  });
});

describe("the three sources", () => {
  it("shows a filer id only where the source gives one", () => {
    expect([showsFilerId("ne"), showsFilerId("sd"), showsFilerId("tn")]).toEqual([false, false, true]);
  });
  it("are named", () => {
    for (const adapter of ["ne-clerk-lobby", "sd-sos-lobby", "tn-bec-lobby"]) expect(sourceName(adapter)).toMatch(/^the /);
  });
});
