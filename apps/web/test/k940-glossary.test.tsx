// K-940 item 6 (decision 0841): <abbr> definitions for version prefixes and stages. A first-time
// reader can hover or focus "ESSB" or "Passed committee" and read its plain words; the rules live
// in lib/glossary.ts and components/Define.tsx, and the bill pages draw them.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Define, VersionLabel } from "@/components/Define";
import { StageBar, StageTrack } from "@/components/StageBar";
import { describePrefix, splitPrefixed } from "@/lib/glossary";

const src = (...p: string[]) => readFileSync(join(__dirname, "..", ...p), "utf8");

describe("version prefixes in plain words", () => {
  it("names each Washington prefix and leaves a bare bill type alone", () => {
    expect(describePrefix("ESSB")).toEqual({ prefix: "ES", type: "SB", meaning: "Engrossed Substitute Senate Bill" });
    expect(describePrefix("E2SHB")?.meaning).toBe("Engrossed Second substitute House Bill");
    expect(describePrefix("SHB")?.meaning).toBe("Substitute House Bill");
    expect(describePrefix("2SSB")?.meaning).toBe("Second substitute Senate Bill");
    expect(describePrefix("HB")).toBeNull();
    expect(describePrefix("nonsense")).toBeNull();
  });
  it("splits a labelled version into the prefix and the number, and says it is one bill", () => {
    expect(splitPrefixed("ESSB 5001")).toEqual({
      word: "ESSB",
      rest: " 5001",
      meaning: "Engrossed Substitute Senate Bill: a version of the bill, not a different bill.",
    });
    expect(splitPrefixed("HB 1427")).toBeNull();
  });
  it("draws a version label as <abbr> and leaves an unprefixed number as plain text", () => {
    expect(renderToStaticMarkup(<VersionLabel label="ESSB 5001" />)).toBe(
      '<abbr title="Engrossed Substitute Senate Bill: a version of the bill, not a different bill.">ESSB</abbr> 5001',
    );
    expect(renderToStaticMarkup(<VersionLabel label="HB 1427" />)).toBe("HB 1427");
    expect(renderToStaticMarkup(<Define title="A committee is reviewing it.">In committee</Define>)).toBe(
      '<abbr title="A committee is reviewing it.">In committee</abbr>',
    );
  });
  it("is used where version labels are drawn, on both bill pages", () => {
    expect(src("app", "(public)", "bills", "[state]", "[session]", "[id]", "page.tsx")).toContain("<VersionLabel label={v.label} />");
    expect(src("app", "(public)", "bills", "[state]", "[session]", "[id]", "page.tsx")).toContain("<VersionLabel label={bill.identifier} />");
    expect(src("app", "w", "[ws]", "bills", "[id]", "page.tsx")).toContain("<VersionLabel label={bill.identifier} />");
    expect(src("components", "VersionDiff.tsx")).toContain("<VersionLabel label={v.label} />");
  });
});

describe("stages with their meanings", () => {
  it("wraps the stage bar and every step of the track in <abbr title>", () => {
    const bar = renderToStaticMarkup(<StageBar stage="enacted" />);
    expect(bar).toContain('<abbr title="It became law.">Enacted</abbr>');
    const track = renderToStaticMarkup(<StageTrack stage="in_committee" changes={[]} />);
    expect(track).toContain('<abbr title="A committee is reviewing it and may hold a hearing, change it, or leave it there.">In committee</abbr>');
    expect(track).toContain('<abbr title="Filed and given a number. No committee has acted on it yet.">Introduced</abbr>');
  });
  it("styles the dotted underline in the root bill stylesheet", () => {
    expect(src("app", "styles", "bill-page.css")).toContain("abbr[title]");
  });
});
