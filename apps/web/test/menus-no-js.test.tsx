// Decision 0067: every themed select works with JavaScript off. Until it hydrates, MenuSelect
// renders a native <select> with the same name, options, and value over its closed button, and
// exactly one control carries each name, so a plain GET submit gives the same filters back.
// MultiMenuSelect does the same with its first chosen value: without scripts a reader picks one
// value of a filter at a time.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }) }));

import { BillFilterPanel, type BillFilterMenus } from "@/components/BillFilters";
import { CommitteeSelect } from "@/components/CommitteeSelect";
import { MenuSelect } from "@/components/MenuSelect";
import { parseBillFilters } from "@/lib/bill-filters";
import { sizerLabels } from "@/lib/selSizer";

const options = [
  { value: "", label: "All" },
  { value: "ways", label: "Appropriations and Ways and Means", help: "Senate" },
  { value: "h", label: "Housing" },
];

/** What a browser with scripts off sends for the controls in `html`: [name, value] in order. */
function submitted(html: string, formId?: string): [string, string][] {
  const pairs: [string, string][] = [];
  const re = /<input\b([^>]*)>|<select\b([^>]*)>([\s\S]*?)<\/select>/g;
  for (const m of html.matchAll(re)) {
    const attrs = m[1] ?? m[2]!;
    const attr = (a: string) => attrs.match(new RegExp(`\\b${a}="([^"]*)"`))?.[1];
    const name = attr("name");
    if (!name) continue;
    if (formId && attr("form") && attr("form") !== formId) continue;
    if (m[1] !== undefined) {
      pairs.push([name, attr("value") ?? ""]);
      continue;
    }
    const opts = [...m[3]!.matchAll(/<option\b([^>]*)>/g)].map((o) => o[1]!);
    const chosen = opts.find((o) => /\bselected=""/.test(o)) ?? opts[0];
    pairs.push([name, chosen?.match(/\bvalue="([^"]*)"/)?.[1] ?? ""]);
  }
  return pairs;
}

describe("menus without JavaScript", () => {
  it("server-renders a native select with every option and the chosen value", () => {
    const html = renderToStaticMarkup(<MenuSelect name="c" label="Committee" options={options} defaultValue="h" />);
    const select = html.match(/<select[^>]*>[\s\S]*<\/select>/)![0];
    expect(select).toMatch(/^<select name="c" aria-label="Committee" class="sel-native" data-toggle="">/);
    for (const o of options) expect(select).toContain(`<option value="${o.value}"`);
    expect(select).toContain('<option value="h" selected="">Housing</option>');
    expect(select.match(/selected=""/g)).toHaveLength(1);
    // The hidden input and the native select never both carry the name.
    expect(html).not.toContain('type="hidden"');
    expect(submitted(html)).toEqual([["c", "h"]]);
  });

  it("keeps a value that is not among the options, under the placeholder", () => {
    const html = renderToStaticMarkup(
      <MenuSelect name="sponsor" label="Sponsor" options={options} defaultValue="someone" placeholder="Chosen sponsor" />,
    );
    expect(html).toContain('<option value="someone" selected="">Chosen sponsor</option>');
    expect(submitted(html)).toEqual([["sponsor", "someone"]]);
  });

  it("keeps the closed button under the select for width and height, out of the tab order", () => {
    const html = renderToStaticMarkup(<MenuSelect name="c" label="Committee" options={options} defaultValue="" />);
    expect(html).toMatch(/^<div class="sel sel-static"><button type="button" tabindex="-1" aria-hidden="true">/);
    // The closed button holds the longest labels to size itself (K-325, decision 0398).
    for (const l of sizerLabels(["Choose", ...options.map((o) => o.label)])) {
      expect(html).toContain(`<span aria-hidden="true">${l}</span>`);
    }
  });

  it("ties a menu outside its form to the form by id", () => {
    const html = renderToStaticMarkup(<MenuSelect name="sort" label="Sort" options={options} defaultValue="h" form="f" />);
    expect(html).toContain('<select name="sort" form="f"');
  });

  it("gives the committee filter its native select", () => {
    const html = renderToStaticMarkup(
      <CommitteeSelect picked="c2" submitOnChange committees={[{ id: "c1", name: "Rules" }, { id: "c2", name: "Housing" }]} />,
    );
    expect(html).toContain('<option value="c2" selected="">Housing</option>');
    expect(html).not.toContain("<noscript>");
    expect(submitted(html)).toEqual([["committee", "c2"]]);
  });

  describe("the /bills filter form", () => {
    const menus: BillFilterMenus = {
      legislatures: [
        { value: "wa", label: "Washington" },
        { value: "or", label: "Oregon" },
      ],
      chambers: [
        { kind: "lower", name: "House" },
        { kind: "upper", name: "Senate" },
      ],
      sessions: [
        { value: "2025-2026", label: "2025-2026" },
        { value: "2023-2024", label: "2023-2024" },
      ],
      billTypes: [
        { value: "bill", label: "Bills" },
        { value: "resolution", label: "Resolutions" },
      ],
      subjects: [
        { value: "Housing", label: "Housing" },
        { value: "Taxes", label: "Taxes" },
      ],
      sponsors: [],
    };
    const query = {
      q: "rent",
      state: "wa",
      session: "2025-2026",
      chamber: "upper",
      type: "resolution",
      stage: "in_committee",
      topic: "budget",
      subject: "Taxes",
      from: "2025-01-01",
      to: "2025-03-01",
      sort: "title",
    };
    const parsed = parseBillFilters(query);
    const html = renderToStaticMarkup(
      <BillFilterPanel
        filters={parsed.filters}
        typed={parsed.typed}
        errors={[]}
        menus={menus}
        sentence="Bills."
        clearHref="/bills"
      >
        <p>list</p>
      </BillFilterPanel>,
    );

    it("renders each menu as a native select showing the current filter", () => {
      const shown = {
        state: "wa",
        session: "2025-2026",
        type: "resolution",
        stage: "in_committee",
        topic: "budget",
        subject: "Taxes",
        sort: "title",
      };
      for (const [name, value] of Object.entries(shown)) {
        const select = html.match(new RegExp(`<select name="${name}"[^>]*>([\\s\\S]*?)</select>`));
        expect(select, name).not.toBeNull();
        expect(select![1]).toContain(`<option value="${value}" selected="">`);
      }
    });

    it("sends each name once, and a submit gives back the same filters", () => {
      const pairs = submitted(html, "bill-filters");
      const names = pairs.map(([n]) => n);
      expect(names.length).toBe(new Set(names).size);
      expect(parseBillFilters(Object.fromEntries(pairs)).filters).toEqual(parsed.filters);
    });

    it("submits a changed menu through the form", () => {
      const pairs = submitted(html, "bill-filters").map(([n, v]): [string, string] =>
        n === "stage" ? [n, "passed_committee"] : [n, v],
      );
      expect(parseBillFilters(Object.fromEntries(pairs)).filters).toEqual({ ...parsed.filters, stages: ["passed_committee"] });
    });

    it("gives each multi-value menu its any item first", () => {
      for (const [name, any] of [
        ["state", "All legislatures"],
        ["type", "Any type"],
        ["stage", "Any stage"],
        ["topic", "Any topic"],
        ["subject", "Any subject"],
      ]) {
        const select = html.match(new RegExp(`<select name="${name}"[^>]*>([\\s\\S]*?)</select>`))![1]!;
        expect(select, name).toMatch(new RegExp(`^<option value="">${any}</option>`));
      }
    });

    it("shows and submits the first of several values, which still parses", () => {
      const several = parseBillFilters({
        state: "or,wa",
        type: "bill,resolution",
        stage: "in_committee,enacted",
        topic: "budget,taxes",
        subject: "Housing|Taxes",
      });
      const page = renderToStaticMarkup(
        <BillFilterPanel
          filters={several.filters}
          typed={several.typed}
          errors={[]}
          menus={{ ...menus, sessions: [] }}
          sentence="Bills."
          clearHref="/bills"
        >
          <p>list</p>
        </BillFilterPanel>,
      );
      const pairs = submitted(page, "bill-filters");
      const names = pairs.map(([n]) => n);
      expect(names.length).toBe(new Set(names).size);
      expect(Object.fromEntries(pairs)).toMatchObject({
        state: "or",
        type: "bill",
        stage: "in_committee",
        topic: "budget",
        subject: "Housing",
      });
      expect(parseBillFilters(Object.fromEntries(pairs)).filters).toMatchObject({
        abbrs: ["or"],
        billTypes: ["bill"],
        stages: ["in_committee"],
        topics: ["budget"],
        subjects: ["Housing"],
      });
    });

    it("has submit buttons for readers without scripts, the sort one tied to the form", () => {
      expect(html).toMatch(/<form id="bill-filters"[^>]* action="\/bills" method="get">/);
      expect(html).toContain('<noscript><button class="btn" type="submit">Apply filters</button></noscript>');
      expect(html).toContain('<noscript><button class="btn" type="submit" form="bill-filters">Sort</button></noscript>');
      expect(html).toContain('<select name="sort" form="bill-filters"');
    });
  });
});
