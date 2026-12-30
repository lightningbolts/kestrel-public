// Connecticut lobbying in the pages' words (K-1060, decision 0925).
import { describe, expect, it } from "vitest";
import {
  SOURCE_NAMES_BILLS,
  bareWords,
  filerNouns,
  filingCalendar,
  filingKind,
  filingLabel,
  noBillsNote,
  showsFilerId,
} from "../lib/data/lobbyingLabels";
import { sourceName } from "../lib/sources";

describe("Connecticut registrations", () => {
  it("are registrations of lobbyists, by the year", () => {
    expect(filingKind("ct", null)).toBe("Registration");
    expect(filingLabel("ct", "2025-01-01")).toBe("2025");
    expect(filingCalendar("ct")).toEqual({ days: 0, zone: "America/New_York", unit: "year" });
    expect(filerNouns("ct").one).toBe("lobbyist");
    expect(showsFilerId("ct")).toBe(false);
  });
  it("say that hired firms' clients are missing", () => {
    expect(bareWords("ct", "Connecticut").note).toBe(
      "Connecticut's lobbying source lists who is registered to lobby for whom. Kestrel loads only an organization's own employees. The source does not name the clients of hired lobbying firms, so they are missing, and it gives no amounts paid.",
    );
  });
  it("name no bills, and their source", () => {
    expect(SOURCE_NAMES_BILLS.ct).toBe(false);
    expect(noBillsNote([{ abbr: "ct", name: "Connecticut" }])).toBe("Lobbying reports in Connecticut do not name bills");
    expect(sourceName("ct-ose-lobby")).toBe("the Connecticut Office of State Ethics' list of lobbyists on data.ct.gov");
  });
});
