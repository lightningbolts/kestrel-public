// The executive order list's filters apply on their own (K-60): no visible Show or Sort button (the
// search box has its Search button, as on the bill list, decision 0598), and
// with scripts off each form still carries every other setting (decision 0067). "Issued by" and
// "Status" take several values, comma-separated in the address.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }) }));

import { OrderFilterPanel } from "@/components/OrderFilters";

function render(current: Record<string, string> = { j: "wa", status: "in_effect", from: "2025-01-15", sort: "title", page: "2" }) {
  return renderToStaticMarkup(
    <OrderFilterPanel
      current={current}
      typed={{ from: "2025-01-15", to: "" }}
      places={[
        { value: "us", label: "The President" },
        { value: "wa", label: "Washington" },
      ]}
      statuses={[
        { value: "in_effect", label: "In effect" },
        { value: "expired", label: "Expired" },
      ]}
      sorts={[
        { value: "newest", label: "Newest first" },
        { value: "title", label: "Title A to Z" },
      ]}
      sentence="3 orders match these filters."
      clearHref="/executive-orders?sort=title"
      errors={[]}
    >
      <p>rows</p>
    </OrderFilterPanel>,
  );
}

describe("executive order filters", () => {
  it("shows no button to apply a filter; the only one is the search box's, as on the bill list", () => {
    const forms = [...render().replace(/<noscript>[\s\S]*?<\/noscript>/g, "").matchAll(/<form\b[\s\S]*?<\/form>/g)].map((m) => m[0]);
    const [search, ...filters] = forms;
    expect(search).toMatch(/aria-label="Search executive orders"/);
    expect([...search!.matchAll(/<button[^>]*type="submit"[^>]*>([^<]*)</g)].map((m) => m[1])).toEqual(["Search"]);
    for (const f of filters) expect(f).not.toMatch(/<button[^>]*type="submit"/);
  });

  it("keeps every other setting in each form, and drops the page", () => {
    const forms = [...render().matchAll(/<form\b[\s\S]*?<\/form>/g)].map((m) => m[0]);
    expect(forms).toHaveLength(3);
    const hidden = (form: string) =>
      [...form.matchAll(/<input type="hidden" name="([^"]+)"/g)].map((m) => m[1]).sort();
    expect(hidden(forms[0]!)).toEqual(["from", "j", "sort", "status"]);
    expect(hidden(forms[1]!)).toEqual(["sort"]);
    expect(hidden(forms[2]!)).toEqual(["from", "j", "status"]);
  });

  it("carries several values of a filter to the sort form, and counts them on the closed menu", () => {
    const html = render({ j: "us,wa", status: "in_effect,expired", sort: "title" });
    const forms = [...html.matchAll(/<form\b[\s\S]*?<\/form>/g)].map((m) => m[0]);
    expect(forms[2]).toContain('<input type="hidden" name="j" value="us,wa"/>');
    expect(forms[2]).toContain('<input type="hidden" name="status" value="in_effect,expired"/>');
    expect(forms[1]).toContain('<span class="sel-current">2 jurisdictions</span>');
    expect(forms[1]).toContain('<span class="sel-current">2 statuses</span>');
  });

  it("puts the search in the address and keeps it in the other forms (decision 0598)", () => {
    const html = render({ q: "wildfire", sort: "title" });
    const forms = [...html.matchAll(/<form\b[\s\S]*?<\/form>/g)].map((m) => m[0]);
    expect(forms[0]).toMatch(/<input id="eo-q"[^>]*name="q"[^>]*value="wildfire"/);
    expect(forms[1]).toContain('<input type="hidden" name="q" value="wildfire"/>');
    expect(forms[2]).toContain('<input type="hidden" name="q" value="wildfire"/>');
  });

  it("offers an any item first, and with scripts off submits the first chosen value", () => {
    const html = render({ j: "us,wa" });
    const select = html.match(/<select name="j"[\s\S]*?<\/select>/)?.[0] ?? "";
    expect([...select.matchAll(/<option value="([^"]*)"/g)].map((m) => m[1])).toEqual(["", "us", "wa"]);
    expect(select).toMatch(/<option value="us" selected="">/);
  });

  it("fills the date fields from the address", () => {
    expect(render()).toMatch(/id="eo-from"[^>]*value="2025-01-15"/);
  });
});
