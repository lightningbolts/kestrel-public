// K-1049 (decision 0918): a name its source prints all in capitals is shown in normal case only where
// that is safe. A wrong "Seiu" is worse than capitals, so a name with one word in doubt is left as printed.
import { describe, expect, it } from "vitest";
import { nameCase } from "@/lib/nameCase";

describe("names all in capitals", () => {
  it.each([
    ["SUMMIT HEALTH NETWORK, INC.", "Summit Health Network, Inc."],
    ["GENERAL MOTORS COMPANY", "General Motors Company"],
    ["GENERAL MOTORS LLC", "General Motors LLC"],
    ["HOUSE OF REPRESENTATIVES", "House of Representatives"],
    ["THE NATURE CONSERVANCY", "The Nature Conservancy"],
    ["AT&T SERVICES, INC.", "AT&T Services, Inc."],
    ["AMERICAN HOSPITAL ASSOCIATION (AHA)", "American Hospital Association (AHA)"],
    ["JOHNSON & JOHNSON", "Johnson & Johnson"],
    ["TOYOTA MOTOR NORTH AMERICA, INC", null],
    ["PLANNED PARENTHOOD ACTION PAC", "Planned Parenthood Action PAC"],
    ["VOLUNTEERS OF AMERICA", "Volunteers of America"],
    ["CHILDREN'S HOSPITAL", "Children's Hospital"],
    ["U.S. CHAMBER OF COMMERCE", "U.S. Chamber of Commerce"],
    ["MCDONALD'S CORPORATION", "McDonald's Corporation"],
    ["CVS HEALTH", "CVS Health"],
    ["21ST CENTURY MORTGAGE", "21st Century Mortgage"],
    ["SEIU HEALTHCARE", "SEIU Healthcare"],
    ["SMITH, JOHN Q", "Smith, John Q"],
    ["BUILDING INDUSTRY ASSOCIATION OF WASHINGTON", "Building Industry Association of Washington"],
    ["WOMEN IN TRUCKING", "Women in Trucking"],
    ["HEALTH CARE FOR LA", "Health Care for LA"],
    ["T-MOBILE USA, INC.", "T-Mobile USA, Inc."],
    // A middle initial, and the word "a".
    ["JOHN A SMITH", "John A Smith"],
    ["SMITH, JOHN A", "Smith, John A"],
    ["THE JOHN A HARTFORD FOUNDATION", "The John A Hartford Foundation"],
    ["CITIZENS FOR A BETTER STATE", "Citizens for a Better State"],
    // Names with a capital inside.
    ["FEDEX CORPORATION", "FedEx Corporation"],
    ["UNITEDHEALTH GROUP, INC.", "UnitedHealth Group, Inc."],
    // Two words written as one: whether the second has a capital is not known.
    ["LIFECENTER NORTHWEST", null],
    ["FIBERNET MERCURYDELTA", null],
    ["PATRIOT CLAIMS LLC, DBA VETCLAIMS.AI", null],
    ["MOBILOANS, LLC", "MobiLoans, LLC"],
    ["MACDONALD FOUNDATION", null],
    ["HEALTHCARE SERVICES", "Healthcare Services"],
    ["COURTHOUSE NETWORK", "Courthouse Network"],
  ])("%s", (printed, shown) => {
    expect(nameCase(printed)).toBe(shown ?? printed);
  });

  it.each([
    // One word alone may be an abbreviation, however it sounds.
    "AFSCME", "NYSERDA", "BOEINGCO", "AARP", "3M", "USA", "AT&T", "PAC",
    // A word in doubt keeps the whole name as printed.
    "NALEO EDUCATIONAL FUND", "WASBO TRAINING", "ALTRIA CLIENT SERVICES LLC", "FRIENDS OF WSECU ALUMNI ZEBI", "PORTLAND, OR",
    // The source's own spelling.
    "PhRMA", "eBay Inc.", "McKESSON", "Boeing Company", "iHEARTMEDIA", "Kaiser", "",
    // Letters this does not know.
    "ÉNERGIE RÉSEAU",
  ])("leaves %s as printed", (name) => {
    expect(nameCase(name)).toBe(name);
  });

  it("changes capitals only: the letters, digits and marks stay", () => {
    for (const n of ["SUMMIT HEALTH NETWORK, INC.", "AT&T SERVICES, INC.", "MCDONALD'S CORPORATION", "CITY OF SEATTLE - PUBLIC UTILITIES"]) expect(nameCase(n).toUpperCase()).toBe(n);
  });
});
