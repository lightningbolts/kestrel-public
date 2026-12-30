// K-946: a bill's code-section heading names its code from the first render, before any law page
// has merged core.statute_codes into the process-wide code list.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { BillCodeChanges } from "@/components/BillCodeChanges";
import { CODES, statutePaths } from "@/lib/data/statutes";

const src = [{ adapter: "nj-statutes", asOf: new Date("2026-12-22T12:00:00Z") }];

describe("the code sections heading", () => {
  it("uses the code's own short name from the read rows, even when CODES has not loaded it", () => {
    delete CODES.nj;
    const changes = statutePaths([{ cite: "N.J. Stat. Ann. 18A:36-1", kind: "amends", abbr: "nj", short: "N.J. Stat. Ann." }]);
    expect(changes[0]!.short).toBe("N.J. Stat. Ann.");
    const html = renderToStaticMarkup(<BillCodeChanges abbr="nj" changes={changes} sources={src} timeZone="America/New_York" />);
    expect(html).toContain("<h2>N.J. Stat. Ann. sections this bill changes</h2>");
  });

  it("still says Code sections when more than one code is cited", () => {
    const html = renderToStaticMarkup(
      <BillCodeChanges
        abbr="wa"
        changes={[
          { cite: "RCW 49.46.020", kind: "amends", path: "/law/wa/RCW-49.46.020", short: "RCW" },
          { cite: "42 U.S.C. 1983", kind: "amends", path: "/law/us/42%20U.S.C.%201983", short: "U.S. Code" },
        ]}
        sources={src}
        timeZone="America/Los_Angeles"
      />,
    );
    expect(html).toContain("<h2>Code sections this bill changes</h2>");
  });
});
