// K-931: a member's name keeps a visible gap before the party suffix, in the directory's rows (the
// wide table and the phone's stacked rows) and in the list of delegates, read from headless Chrome
// with the app's own stylesheets.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { PersonName } from "@/components/PersonName";
import { launch, type Browser } from "./k433-chrome";

vi.mock("next/link", () => ({ default: (p: { href: string; className: string; children: string }) => <a href={p.href} className={p.className}>{p.children}</a> }));

const web = join(__dirname, "..");
const read = (path: string) => readFileSync(join(web, path), "utf8");
const css = [...read("app/layout.tsx").matchAll(/^import "\.\/(.+\.css)";$/gm)].map((m) => read(`app/${m[1]}`)).join("\n");

const name = <PersonName id="1" name="Ann Li" party="Democratic" district="10" />;
const page = renderToStaticMarkup(
  <main className="people-page">
    <div className="scroll-x pp-flat">
      <table className="t stack people-list">
        <tbody>
          <tr>
            <td className="col-name">{name}</td>
            <td data-label="District">10</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div className="seat-delegates">
      <ul>
        <li>{name}</li>
      </ul>
    </div>
  </main>,
);

const url = `data:text/html,${encodeURIComponent(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style>${page}`)}`;
let browser: Browser;

beforeAll(async () => {
  browser = await launch();
}, 30_000);

afterAll(() => browser?.close());

/** The space between the name's last letter and the suffix's first, in px, on one line. */
const gap = (row: string) =>
  browser.evaluate<{ px: number; sameLine: boolean }>(`(() => {
    const link = document.querySelector('${row} .person-link');
    const text = [...link.nextElementSibling.childNodes].find((n) => n.textContent.includes('D-10'));
    const range = document.createRange();
    range.setStart(text, text.textContent.indexOf('D'));
    range.setEnd(text, text.textContent.indexOf('D') + 1);
    const a = link.getBoundingClientRect(), d = range.getBoundingClientRect();
    return { px: d.left - a.right, sameLine: Math.abs(d.top - a.top) < 4 };
  })()`);

describe.each([375, 1280])("a member's name and party at %i px", (width) => {
  it.each([".col-name", ".seat-delegates"])("in %s has a space between them", async (row) => {
    await browser.open(url, { width });
    const measured = await gap(row);
    expect(measured.sameLine).toBe(true);
    expect(measured.px).toBeGreaterThanOrEqual(3);
  }, 60_000);

  it.each([".col-name", ".seat-delegates li"])("in %s wraps the suffix whole, flush under the name", async (row) => {
    await browser.open(url, { width });
    // Room for the name but not the suffix too.
    const wrapped = await browser.evaluate<{ below: boolean; indent: number; lines: number }>(`(() => {
      const box = document.querySelector('${row}');
      const link = box.querySelector('.person-link');
      const suffix = link.nextElementSibling;
      const holder = link.parentElement;
      holder.style.cssText = 'display:block;width:' + (link.getBoundingClientRect().width + 12) + 'px';
      const a = link.getBoundingClientRect();
      const text = [...suffix.childNodes].find((n) => n.textContent.includes('D-10'));
      const range = document.createRange();
      range.setStart(text, text.textContent.indexOf('D'));
      range.setEnd(text, text.textContent.length);
      const rects = [...range.getClientRects()].filter((r) => r.width > 0);
      return { below: rects[0].top >= a.bottom - 4, indent: rects[0].left - a.left, lines: new Set(rects.map((r) => Math.round(r.top))).size };
    })()`);
    expect(wrapped.below).toBe(true);
    expect(wrapped.lines).toBe(1);
    expect(Math.abs(wrapped.indent)).toBeLessThan(1);
  }, 60_000);
});
