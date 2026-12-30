// K-645: a toggle never reloads the page. Every shared toggle carries data-toggle, so the <head>
// guard (lib/toggleGuard.ts) holds a toggle used before the page hydrates and replays it after, so
// the router handles it. The guard script's own tests are in k673-toggle-guard.test.tsx: K-673
// changed when it lets go (when the link itself has hydrated, not the root).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Segmented } from "@/components/Segmented";
import { LiveSegmented } from "@/components/QueryLink";
import { MenuSelect } from "@/components/MenuSelect";
import { BillTypeMenu } from "@/components/map/BillTypeMenu";
import { PagerLink } from "@/components/PagerLink";

describe("every shared toggle carries data-toggle", () => {
  const marked = (html: string) => (html.match(/data-toggle=""/g) ?? []).length;
  const options = [
    { value: "lower", label: "House", href: "/dashboards/districts/wa-lower" },
    { value: "upper", label: "Senate", href: "/dashboards/districts/wa-upper" },
  ];

  it("Segmented and LiveSegmented mark every option", () => {
    expect(marked(renderToStaticMarkup(<Segmented options={options} current="lower" label="Chamber" />))).toBe(2);
    expect(marked(renderToStaticMarkup(<Segmented options={options} current="lower" label="Chamber" scroll />))).toBe(2);
    expect(marked(renderToStaticMarkup(<LiveSegmented options={options} current="lower" label="Chamber" keep={["type"]} />))).toBe(2);
  });

  it("MenuSelect, as a view switch, marks its native select", () => {
    const html = renderToStaticMarkup(
      <MenuSelect name="sort" label="Sort" submitOnChange options={[{ value: "new", label: "Newest" }]} defaultValue="new" />,
    );
    expect(html).toMatch(/<select[^>]*data-toggle=""/);
  });

  it("BillTypeMenu marks its menu", () => {
    const html = renderToStaticMarkup(
      <BillTypeMenu current="all" options={[{ value: "all", label: "All bills" }]} onPick={() => {}} />,
    );
    expect(html).toMatch(/<select[^>]*data-toggle=""/);
  });

  it("PagerLink marks its link", () => {
    expect(renderToStaticMarkup(<PagerLink href="/bills?page=2">2</PagerLink>)).toMatch(/<a [^>]*data-toggle=""/);
  });
});
