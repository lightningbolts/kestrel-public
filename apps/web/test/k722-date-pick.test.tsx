// K-722 (decision 0700): the list filters' date fields open the site's own calendar, in the site's
// colors, instead of the browser's blue one, and a whole date fits in the field. The calendar math
// is tested as functions; the component and styles by render and source, as the test setup has no
// browser.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DatePick } from "@/components/DatePick";
import { addDays, addMonths, dayLabel, isDay, keyMove, monthGrid, monthLabel, today } from "@/lib/calendar";
import { siteCss } from "./k377-css";

const root = join(__dirname, "..");
const source = (rel: string) => readFileSync(join(root, rel), "utf8");
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
const rule = (selector: string) => {
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return [...css.matchAll(new RegExp(`(?:^|\\n)${esc} \\{([^}]*)\\}`, "g"))].map((m) => m[1]!).join(";");
};

describe("the calendar's days", () => {
  it("draws six Sunday-first weeks, the month's days marked", () => {
    const days = monthGrid("2026-12-07");
    expect(days).toHaveLength(42);
    // December 2026 starts on a Tuesday, so the grid opens on Sunday, November 29.
    expect(days[0]).toEqual({ iso: "2026-11-29", day: 29, inMonth: false });
    expect(days[2]).toEqual({ iso: "2026-12-01", day: 1, inMonth: true });
    expect(days.filter((d) => d.inMonth)).toHaveLength(31);
    expect(days.at(-1)!.iso).toBe("2027-01-09");
    // A month that starts on a Sunday opens on its own first day.
    expect(monthGrid("2026-02-14")[0]!.iso).toBe("2026-02-01");
  });

  it("moves by days and months without a time zone or a short month moving the day", () => {
    expect(addDays("2026-03-08", 1)).toBe("2026-03-09"); // the US daylight-saving change
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
    expect(addMonths("2026-01-31", 1)).toBe("2026-02-28");
    expect(addMonths("2028-01-31", 1)).toBe("2028-02-29");
    expect(addMonths("2026-01-15", -1)).toBe("2025-12-15");
  });

  it("moves the active day with the arrow, Home, End, and page keys", () => {
    // 2026-12-09 is a Wednesday.
    expect(keyMove("2026-12-09", "ArrowLeft")).toBe("2026-12-08");
    expect(keyMove("2026-12-09", "ArrowRight")).toBe("2026-12-10");
    expect(keyMove("2026-12-09", "ArrowUp")).toBe("2026-12-02");
    expect(keyMove("2026-12-09", "ArrowDown")).toBe("2026-12-16");
    expect(keyMove("2026-12-09", "Home")).toBe("2026-12-06");
    expect(keyMove("2026-12-09", "End")).toBe("2026-12-12");
    expect(keyMove("2026-12-09", "PageUp")).toBe("2026-11-09");
    expect(keyMove("2026-12-09", "PageDown")).toBe("2027-01-09");
    expect(keyMove("2026-12-09", "a")).toBeNull();
  });

  it("knows a real day, names it, and takes today from the reader's clock", () => {
    expect(isDay("2026-12-07")).toBe(true);
    expect(isDay("2026-02-31")).toBe(false);
    expect(isDay("0002-")).toBe(false);
    expect(monthLabel("2026-12-07")).toBe("December 2026");
    expect(dayLabel("2026-12-07")).toBe("Monday, December 7, 2026");
    expect(today(new Date(2026, 11, 9, 23, 30))).toBe("2026-12-09");
  });
});

describe("the picker", () => {
  it("leaves the native field as it is until the page's scripts run", () => {
    const html = renderToStaticMarkup(
      <DatePick label="Dates from">
        <input id="from" name="from" type="date" className="date-field" defaultValue="2026-12-07" />
      </DatePick>,
    );
    expect(html).toBe(
      '<span class="date-pick"><input id="from" type="date" class="date-field" name="from" value="2026-12-07"/></span>',
    );
  });

  it("wraps every list filter's date fields", () => {
    for (const [file, count] of [
      ["components/BillFilters.tsx", 2],
      ["components/HearingFilters.tsx", 1],
      ["components/OrderFilters.tsx", 1],
    ] as const) {
      expect(source(file).match(/<DatePick label=/g)?.length, file).toBe(count);
    }
  });

  it("fits a whole date beside the calendar button", () => {
    // K-922: 156 px less the rim (2), the left side (10), and the button's room (30) leaves 114 px, well
    // more than the empty "mm/dd/yyyy" takes at the controls' 14 px (84 px) and "12/07/2026" (73 px). At
    // 15 px with 12 and 34 px sides, the placeholder was cut and the year met the button.
    expect(rule(".date-pick")).toMatch(/(?:^|[^-])width:\s*156px/);
    expect(rule(".date-pick")).toMatch(/min-width:\s*156px/);
    expect(rule(".date-pick > .date-field")).toMatch(/font-size:\s*var\(--text-control\)/);
    expect(rule(".date-pick > .date-field")).toMatch(/padding-left:\s*10px/);
    expect(rule(".date-pick.on > .date-field")).toMatch(/padding-right:\s*30px/);
    // The browser's own button goes only where the site's replaces it.
    expect(rule(".date-pick.on > .date-field::-webkit-calendar-picker-indicator")).toMatch(/display:\s*none/);
    expect(css).not.toMatch(/(?:^|\n)\.date-field::-webkit-calendar-picker-indicator/);
  });

  it("draws the calendar in the site's colors, never the browser's blue", () => {
    expect(rule(".date-pop")).toMatch(/background:\s*var\(--raised\)/);
    expect(rule(".date-pop")).toMatch(/box-shadow:\s*var\(--shadow-menu\)/);
    expect(rule('.date-pop td button[aria-pressed="true"]')).toMatch(/background-color:\s*var\(--navy\)/);
    expect(rule('.date-pop td button[aria-current="date"]')).toMatch(/var\(--navy\)/);
    const block = css.slice(css.indexOf(".date-pick {"), css.indexOf(".date-pop-foot"));
    expect(block).not.toMatch(/#[0-9a-f]{3,6}\b|rgb\(/i);
  });
});
