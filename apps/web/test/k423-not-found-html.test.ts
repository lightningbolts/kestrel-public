// K-423 (decision 0481): a missing bill, person, roll call or committee answers 404 with the
// not-found page in its HTML, inside the site's header and footer, so a reader without scripts or
// a crawler sees it. Before the fix, Next.js sent an empty <html id="__next_error__"> document and
// drew the page only from the script payload.
//
// The check runs the app's real render path: a production build (`next build` into .next, as
// `npm run build` does) served by `next start`, reading this run's database. The HTML is read as
// sent, with every <script> removed, so nothing it finds depends on a script running.
import { randomUUID } from "node:crypto";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { startNext, type NextServer } from "./k433-next";

let server: NextServer | null = null;
let base = "";

/** The page as a reader without scripts gets it: status, the HTML with scripts removed, title. */
async function load(path: string) {
  const res = await fetch(base + path, { redirect: "manual" });
  const html = await res.text();
  const body = html.replace(/<script\b[\s\S]*?<\/script>/gi, "");
  return { status: res.status, html, body, title: /<title>([^<]*)<\/title>/.exec(html)?.[1] ?? null };
}

/** The site header, the main column, and the footer, in that order, outside any hidden block. */
function expectFrame(body: string) {
  const header = body.indexOf('<header class="pub-nav"');
  const main = body.indexOf('<main id="main"');
  const footer = body.indexOf('<footer class="site-foot"');
  expect(header).toBeGreaterThan(-1);
  expect(main).toBeGreaterThan(header);
  expect(footer).toBeGreaterThan(main);
  expect(body).not.toContain('id="__next_error__"');
  return body.slice(main, footer);
}

beforeAll(async () => {
  // One build per test run, shared with the other files that serve the app (k433-next.ts).
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!);
  base = server.base;
}, 900_000);

afterAll(() => {
  server?.stop();
});

describe("a missing record's page is in the HTML, not only the script payload", () => {
  it.each([
    ["a bill", "/bills/zz/9999/hb-1"],
    ["a person", `/people/${randomUUID()}`],
    ["a roll call", `/votes/${randomUUID()}`],
    ["a committee", "/committees/zz-no-such-committee"],
  ])("%s answers 404 with the header, Page not found, and the footer", async (_name, path) => {
    const page = await load(path);
    expect(page.status).toBe(404);
    const main = expectFrame(page.body);
    expect(main).toContain("<h1>Page not found</h1>");
    expect(main).toContain("There is no page at this address");
    expect(page.title).toBe("Page not found, Kestrel");
    // Not found pages stay out of search results.
    expect(page.html).toMatch(/<meta name="robots" content="noindex"\/>/);
  });

  it.each([
    ["the crawler page", "/bot"],
    ["the bill search", "/bills"],
  ])("%s, which exists, still answers 200 with its own page in the same frame", async (_name, path) => {
    const page = await load(path);
    expect(page.status).toBe(200);
    const main = expectFrame(page.body);
    expect(main).not.toContain("Page not found");
    expect(page.html).not.toMatch(/<meta name="robots" content="noindex"\/>/);
  });
});
