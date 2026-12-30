// The people directory's filters apply on their own (K-50): no visible Show or Search button, and
// with scripts off each form still carries every other setting (decision 0067). Legislature and
// Committee take several values.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

// No live address, as when the page renders outside the router: the panel uses the server's query.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }), useSearchParams: () => null }));

import { PeopleFilterPanel } from "@/components/PeopleFilters";
import { siteCss } from "./k377-css";

function render(current: Record<string, string> = { leg: "wa", party: "rep", q: "smith", sort: "district", committee: "c1", page: "2" }) {
  return renderToStaticMarkup(
    <PeopleFilterPanel
      className="box filters"
      current={current}
      legislatures={[
        { value: "wa", label: "Washington" },
        { value: "or", label: "Oregon" },
      ]}
      showChamber
      committees={[
        { value: "c1", label: "Housing", help: "Washington, House" },
        { value: "c2", label: "Revenue", help: "Oregon, Senate" },
      ]}
      sorts={[
        { value: "name", label: "Name" },
        { value: "district", label: "District" },
      ]}
      sentence="3 sitting Republicans"
      clearHref="/people?leg=wa"
    >
      <p>rows</p>
    </PeopleFilterPanel>,
  );
}

describe("people filters", () => {
  it("shows no button to apply a filter; the buttons are for readers without scripts", () => {
    const html = render().replace(/<noscript>[\s\S]*?<\/noscript>/g, "");
    expect(html).not.toMatch(/<button[^>]*type="submit"/);
  });

  it("keeps every other setting in each form, and drops the page", () => {
    const html = render();
    const forms = [...html.matchAll(/<form\b[\s\S]*?<\/form>/g)].map((m) => m[0]);
    expect(forms).toHaveLength(3);
    const hidden = (form: string) =>
      [...form.matchAll(/<input type="hidden" name="([^"]+)"/g)].map((m) => m[1]).sort();
    expect(hidden(forms[0]!)).toEqual(["committee", "party", "sort"]);
    expect(hidden(forms[1]!)).toEqual(["leg", "party", "q", "sort"]);
    expect(hidden(forms[2]!)).toEqual(["committee", "leg", "party", "q"]);
  });

  it("links each segment to the address with that choice and no page", () => {
    const html = render();
    expect(html).toContain('href="/people?leg=wa&amp;party=dem&amp;q=smith&amp;sort=district&amp;committee=c1"');
    expect(html).toMatch(/<a aria-current="page" data-keep-scroll="" data-toggle="" href="[^"]*">Republicans</);
  });

  it("adds the any item to each multi-select menu, and shows the first chosen value without scripts", () => {
    const html = render({ leg: "or,wa", committee: "c2,c1" });
    const selects = [...html.matchAll(/<select name="([^"]+)"[\s\S]*?<\/select>/g)].map((m) => m[0]);
    const leg = selects.find((x) => x.includes('name="leg"'))!;
    const committee = selects.find((x) => x.includes('name="committee"'))!;
    expect([...leg.matchAll(/<option value="([^"]*)"/g)].map((m) => m[1])).toEqual(["", "wa", "or"]);
    expect(leg).toMatch(/<option value="or" selected="">/);
    expect([...committee.matchAll(/<option value="([^"]*)"/g)].map((m) => m[1])).toEqual(["", "c1", "c2"]);
    expect(committee).toMatch(/<option value="c2" selected="">/);
    expect(html).toContain("All legislatures");
    expect(html).toContain("Any committee");
  });

  it("keeps several values, comma-separated, in the other forms and the segment links", () => {
    const html = render({ leg: "wa,or", committee: "c1,c2", party: "rep" });
    const forms = [...html.matchAll(/<form\b[\s\S]*?<\/form>/g)].map((m) => m[0]);
    expect(forms[0]).toContain('<input type="hidden" name="committee" value="c1,c2"/>');
    expect(forms[1]).toContain('<input type="hidden" name="leg" value="wa,or"/>');
    expect(html).toContain('href="/people?leg=wa%2Cor&amp;committee=c1%2Cc2"');
  });

  // K-183: one filter to a line, each starting with a label in the same fixed-width column, so every
  // control starts at the same place whatever the legislature.
  it("puts each filter on its own line, after a label in the label column", () => {
    const html = render().split('id="directory"')[0]!;
    const rows = [...html.matchAll(/<(form|span)[^>]*class="filter-row"[^>]*>([\s\S]*?)<span class="label-inline( lead)?">([^<]+)</g)];
    expect(rows.map((r) => r[4])).toEqual(["Legislature", "Chamber", "Party", "Status", "Committee"]);
    for (const r of rows) expect(r[3], r[4]).toBe(" lead");
    for (const r of rows) expect(r[2]!.replace(/<input type="hidden"[^>]*\/>/g, ""), r[4]).toBe("");
    const css = siteCss();
    expect(css).toMatch(/\.people-filters \.label-inline\.lead \{ flex: 0 0 6rem; \}/);
    expect(css).toMatch(/\.people-filters \.sel > button[^{]*\{ width: 20rem;/);
  });
});
