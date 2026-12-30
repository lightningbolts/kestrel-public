// K-796: one chip above the composer names the page the dialog is looking at, with a page icon and
// a remove button. Removing it fades the chip and leaves its row reserved for the dialog's life, so
// the conversation's last line never moves.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DrawerView, type DrawerViewProps } from "@/components/assistant/DrawerView";
import { PAGE_COPY } from "@/lib/assistant/client/page-copy";

const subject = { type: "bill", id: "us/2025-2026/HR1520", title: "H.R. 1520" };

const props: DrawerViewProps = {
  id: "ask",
  state: "ready",
  turns: [],
  question: "",
  suggestion: null,
  busy: false,
  signInHref: "/sign-in",
  origin: "https://kestrel.test",
  subject,
  subjectRemoved: false,
  onRemoveSubject: () => undefined,
  onQuestion: () => undefined,
  onSubmit: () => undefined,
  onStop: () => undefined,
  onClose: () => undefined,
  onRetry: () => undefined,
};

describe("the page context chip", () => {
  it("shows the page's title with a page icon and a remove button", () => {
    const html = renderToStaticMarkup(<DrawerView {...props} />);
    expect(html).toContain("About H.R. 1520");
    expect(html).toContain('class="ask-page-context"');
    expect(html).toContain('class="ask-page-chip"');
    expect(html).toContain('class="ask-page-icon"');
    expect(html).toContain(`aria-label="${PAGE_COPY.remove}"`);
    expect(html).toContain('class="ask-page-remove ask-icon-button"');
  });

  it("sits inside the composer above the textarea", () => {
    const html = renderToStaticMarkup(<DrawerView {...props} />);
    expect(html.indexOf("ask-page-context")).toBeGreaterThan(html.indexOf("ask-composer"));
    const form = html.slice(html.indexOf('class="ask-composer"'));
    expect(form.indexOf("ask-page-chip")).toBeLessThan(form.indexOf("<textarea"));
  });

  it("draws no chip on a page with no subject", () => {
    const html = renderToStaticMarkup(<DrawerView {...props} subject={null} />);
    expect(html).not.toContain("ask-page-context");
    expect(html).not.toContain("About ");
  });

  it("keeps the reserved row and hides the chip once it is removed", () => {
    const html = renderToStaticMarkup(<DrawerView {...props} subjectRemoved />);
    expect(html).toContain('class="ask-page-context"');
    expect(html).toContain("data-removed");
    expect(html).toContain('aria-hidden="true"');
    expect(html).toMatch(/class="ask-page-remove ask-icon-button"[^>]*disabled/);
  });
});
