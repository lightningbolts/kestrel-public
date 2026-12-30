// K-765: a question-shaped q on /bills offers the same "Ask Kestrel about this" button above the
// results and in the empty state. A bill number or an ordinary word search never does.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const openAsk = vi.fn();
vi.mock("@/lib/assistant/open", () => ({ openAsk: (question?: string) => openAsk(question) }));

const { AskAboutButton } = await import("@/components/assistant/AskAboutButton");
const { ASK_HEADER_COPY } = await import("@/lib/assistant/client/copy");

const WEB = join(__dirname, "..");
const page = readFileSync(join(WEB, "app/(public)/bills/(index)/page.tsx"), "utf8");

beforeEach(() => openAsk.mockReset());

describe("the bills page's Ask button", () => {
  it("says the exact label and opens Ask with the question", () => {
    const html = renderToStaticMarkup(<AskAboutButton question="who voted on HB 1000" />);
    expect(html).toContain('class="btn ask-about"');
    expect(html).toContain(ASK_HEADER_COPY.ask_about);
    const element = AskAboutButton({ question: "who voted on HB 1000" });
    (element.props.onClick as () => void)();
    expect(openAsk).toHaveBeenCalledWith("who voted on HB 1000");
  });

  it("is drawn only for an askable q, above both the results and the empty state", () => {
    expect(page).toContain("isAskable");
    expect(page).toMatch(/\{filters\.q && isAskable\(filters\.q\) \? <AskAboutButton question=\{filters\.q\} \/> : null\}/);
    const button = page.indexOf("<AskAboutButton");
    expect(button).toBeGreaterThan(0);
    expect(button).toBeLessThan(page.indexOf("data.bills.length === 0"));
    expect(button).toBeLessThan(page.indexOf('<table className="t bill-list">'));
  });
});
