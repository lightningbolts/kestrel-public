// K-593: every bill page names the stored code sections it changes, grouped by kind, with long
// lists folded, and the RCW names its own code.
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { BillCodeChanges, CODE_CHANGES_SHOWN, groupCodeChanges } from "@/components/BillCodeChanges";
import { statutePath } from "@/lib/data/statutes";

const wa = (cite: string, kind: string) => ({ cite, kind, path: statutePath("wa", cite) });
const src = [{ adapter: "wa-legislature", asOf: new Date("2026-12-06T12:00:00Z") }];

describe("BillCodeChanges", () => {
  it("groups by kind in reading order and keeps unknown kinds last", () => {
    const g = groupCodeChanges([wa("RCW 1.1.1", "repeals"), wa("RCW 1.1.2", "other"), wa("RCW 1.1.3", "amends"), wa("RCW 1.1", "adds")]);
    expect(g.map((x) => x.kind)).toEqual(["amends", "adds", "repeals", "other"]);
  });

  it("names the RCW for a Washington bill and links each section page", () => {
    const html = renderToStaticMarkup(
      <BillCodeChanges abbr="wa" changes={[wa("RCW 49.46.020", "amends")]} sources={src} timeZone="America/Los_Angeles" />,
    );
    expect(html).toContain("RCW sections this bill changes");
    expect(html).toContain('href="/law/wa/RCW-49.46.020"');
    expect(html).toContain("Amends");
  });

  it("folds a long list under Show all", () => {
    const rows = Array.from({ length: CODE_CHANGES_SHOWN + 5 }, (_, i) => wa(`RCW 1.16.${100 + i}`, "amends"));
    const html = renderToStaticMarkup(<BillCodeChanges abbr="wa" changes={rows} sources={src} timeZone="America/Los_Angeles" />);
    expect(html).toContain(`Show all ${CODE_CHANGES_SHOWN + 5}`);
    expect(html).toContain('<details class="more">');
  });

  it("says code sections when a state bill also cites the U.S. Code", () => {
    const html = renderToStaticMarkup(
      <BillCodeChanges
        abbr="wa"
        changes={[wa("RCW 49.46.020", "amends"), { cite: "42 U.S.C. 1983", kind: "amends", path: statutePath("us", "42 U.S.C. 1983") }]}
        sources={src}
        timeZone="America/Los_Angeles"
      />,
    );
    expect(html).toContain("Code sections this bill changes");
  });

  it("renders nothing without changes", () => {
    expect(renderToStaticMarkup(<BillCodeChanges abbr="wa" changes={[]} sources={src} timeZone="UTC" />)).toBe("");
  });
});
