// K-964 (decision 0863): every control, menu, tooltip and picker is Kestrel's own component. This
// guard fails when app code ships a stock browser control: a <select> outside the two no-script
// stand-ins inside MenuSelect and MultiMenuSelect, a <datalist>, a date field outside DatePick (whose
// calendar replaces the browser's), or the browser's own alert, confirm and prompt dialogs.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { WEB, appSources, stockControls } from "./app-sources";

describe("K-964: no stock browser control in the app", () => {
  it("finds the app's sources", () => {
    const files = appSources();
    expect(files.length).toBeGreaterThan(200);
    expect(files).toContain("components/MenuSelect.tsx");
    expect(files.some((f) => f.startsWith("test/"))).toBe(false);
  });

  it("ships no native select, datalist, bare date field, or alert, confirm or prompt", () => {
    const found = appSources().flatMap((f) => stockControls(f, readFileSync(join(WEB, f), "utf8")));
    expect(found).toEqual([]);
  });

  it("allows the no-script stand-ins and dates inside DatePick", () => {
    expect(stockControls("components/MenuSelect.tsx", "<select name='x'><option /></select>")).toEqual([]);
    expect(stockControls("components/MultiMenuSelect.tsx", "<select name='x' />")).toEqual([]);
    expect(stockControls("components/F.tsx", '<DatePick label="From">\n<input type="date" name="from" />\n</DatePick>')).toEqual([]);
    // A comment that names a control is not one.
    expect(stockControls("components/F.tsx", "// a native <select> stands in\n/* <datalist> */")).toEqual([]);
  });

  it("catches each kind it guards against", () => {
    expect(stockControls("components/F.tsx", '<select name="period">')).toEqual(["components/F.tsx: <select>"]);
    expect(stockControls("components/F.tsx", '<datalist id="m" />')).toEqual(["components/F.tsx: <datalist>"]);
    expect(stockControls("components/F.tsx", '<input type="date" name="from" />')).toEqual(["components/F.tsx: a date field outside DatePick"]);
    expect(stockControls("components/F.tsx", '<DatePick label="A"><input type="date" /></DatePick>\n<input type="date" />')).toEqual([
      "components/F.tsx: a date field outside DatePick",
    ]);
    expect(stockControls("lib/f.ts", 'document.createElement("select")')).toEqual(["lib/f.ts: createElement of a select or datalist"]);
    for (const call of ["window.alert('x')", "window.confirm('Sure?')", "window.prompt('Name')"]) {
      expect(stockControls("lib/f.ts", call)).toEqual(["lib/f.ts: the browser's alert, confirm or prompt"]);
    }
  });
});
