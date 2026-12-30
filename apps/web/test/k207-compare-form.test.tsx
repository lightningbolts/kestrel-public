// K-207: the From and To menus compare in place. The address a choice opens keeps the page's other
// choices, drops empty ones, and has no #diff, so the panel does not jump; the router replaces the
// history entry instead of adding one. Without scripts the form is a GET to #diff with a button.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: () => {}, push: () => {} }) }));

import { CompareForm, compareUrl } from "@/components/CompareForm";

describe("CompareForm", () => {
  it("opens the pair at the page's path with no #diff", () => {
    const url = compareUrl("/bills/us/119/hr-4464/text", [
      ["version", "v1"],
      ["from", "a"],
      ["to", "b"],
      ["empty", ""],
    ]);
    expect(url).toBe("/bills/us/119/hr-4464/text?version=v1&from=a&to=b");
    expect(url).not.toContain("#");
  });

  it("is a plain GET form to #diff without scripts", () => {
    const html = renderToStaticMarkup(
      <CompareForm action="/bills/x/text">
        <noscript>
          <button type="submit">Compare</button>
        </noscript>
      </CompareForm>,
    );
    expect(html).toContain('action="/bills/x/text#diff"');
    expect(html).toContain('method="get"');
    expect(html).toContain('class="row mt-3"');
  });
});
