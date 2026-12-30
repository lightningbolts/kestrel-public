// K-931: at 320 px the pager's three buttons keep room inside their pills, on one line, with no
// sideways scroll, and in the same places on every page. Headless Chrome with the app's stylesheets.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { Pager } from "@/components/Pager";
import { launch, type Browser } from "./k433-chrome";

vi.mock("@/components/PagerLink", () => ({
  PagerLink: ({ href, children }: { href: string; children: string }) => (
    <a className="btn small" href={href}>
      {children}
    </a>
  ),
}));
vi.mock("@/components/PagerHold", () => ({ PagerHold: () => <span hidden /> }));

const web = join(__dirname, "..");
const read = (path: string) => readFileSync(join(web, path), "utf8");
const css = [...read("app/layout.tsx").matchAll(/^import "\.\/(.+\.css)";$/gm)].map((m) => read(`app/${m[1]}`)).join("\n");

/** Page 1, a middle page and the last page of three, as the people directory draws them. */
const url = (page: number) => {
  const html = renderToStaticMarkup(
    <div style={{ padding: "0 16px" }}>
      <Pager
        summary={`Members ${page}01 to ${page}50 of 7,500.`}
        firstHref={page > 1 ? "#" : null}
        prevHref={page > 1 ? "#" : null}
        nextHref={page < 3 ? "#" : null}
      />
    </div>,
  );
  return `data:text/html,${encodeURIComponent(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style>${html}`)}`;
};

let browser: Browser;

beforeAll(async () => {
  browser = await launch();
}, 30_000);

afterAll(() => browser?.close());

type Button = { text: string; room: number; lines: number; left: number; width: number; top: number; height: number };

describe("the pager at 320 px", () => {
  it("has room inside each pill, on one line, in the same places on every page", async () => {
    const pages: Button[][] = [];
    for (const page of [1, 2, 3]) {
      await browser.open(url(page), { width: 320 });
      expect(await browser.evaluate<number>("document.documentElement.scrollWidth")).toBeLessThanOrEqual(320);
      pages.push(
        await browser.evaluate<Button[]>(`[...document.querySelectorAll('.pager-links .btn')].map((b) => {
          const range = document.createRange();
          range.selectNodeContents(b);
          const rects = [...range.getClientRects()];
          const r = b.getBoundingClientRect();
          const left = Math.min(...rects.map((x) => x.left)), right = Math.max(...rects.map((x) => x.right));
          return { text: b.textContent, room: Math.min(left - r.left, r.right - right), lines: new Set(rects.map((x) => Math.round(x.top))).size, left: r.left, width: r.width, top: r.top, height: r.height };
        })`),
      );
    }
    expect(pages[0]!.map((b) => b.text)).toEqual(["First page", "Previous page", "Next page"]);
    for (const buttons of pages) {
      for (const b of buttons) {
        expect(b.lines, b.text).toBe(1);
        // At least 6 px between the words and the rim.
        expect(b.room, b.text).toBeGreaterThanOrEqual(6);
      }
    }
    const places = (buttons: Button[]) => buttons.map(({ left, width, top, height }) => ({ left, width, top, height }));
    expect(places(pages[1]!)).toEqual(places(pages[0]!));
    expect(places(pages[2]!)).toEqual(places(pages[0]!));
  }, 60_000);
});
