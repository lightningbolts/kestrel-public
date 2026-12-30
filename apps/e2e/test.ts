// The `test` every journey uses. Each test gets its own reader address, so the public rate limit
// (120 requests a minute an address) counts it alone, can reach nothing but the local server, and
// fails when the page throws an error nobody caught.
import { randomBytes } from "node:crypto";
import { Client } from "pg";
import { expect, test as base, type BrowserContext, type Page } from "playwright/test";
import { COOKIE, sessionCookie } from "./account";

export { expect };

type Fixtures = {
  /** Unique to this test, for names and addresses that must not meet another test's. */
  tag: string;
  /** A new account in a browser of its own, signed in with nothing made for it yet. */
  person: (name: string) => Promise<{ page: Page; email: string }>;
};

async function guard(context: BrowserContext, origin: string, tag: string, errors: string[]): Promise<void> {
  await context.setExtraHTTPHeaders({ "x-forwarded-for": `e2e-${tag}` });
  // Map tiles and the like: a test never calls a live service.
  await context.route(
    (url) => url.protocol.startsWith("http") && url.origin !== origin,
    (route) => route.abort(),
  );
  context.on("weberror", (e) => errors.push(`${e.page()?.url()}: ${e.error().stack ?? e.error().message}`));
}

export const test = base.extend<Fixtures & { errors: string[] }>({
  baseURL: async ({}, use) => use(process.env.E2E_BASE_URL),
  tag: async ({}, use) => use(randomBytes(4).toString("hex")),
  errors: [
    async ({}, use) => {
      const errors: string[] = [];
      await use(errors);
      expect(errors, "uncaught errors in the page").toEqual([]);
    },
    { auto: true },
  ],
  context: async ({ context, baseURL, tag, errors }, use) => {
    await guard(context, baseURL!, tag, errors);
    await use(context);
  },
  person: async ({ browser, baseURL, contextOptions, tag, errors }, use) => {
    const opened: BrowserContext[] = [];
    await use(async (name) => {
      const context = await browser.newContext({ ...contextOptions, baseURL });
      opened.push(context);
      await guard(context, baseURL!, tag, errors);
      const email = `${name}-${tag}@journeys.test`;
      await context.addCookies([{ name: COOKIE, value: sessionCookie({ sub: `${name}-${tag}`, email }), url: baseURL! }]);
      return { page: await context.newPage(), email };
    });
    for (const context of opened) await context.close();
  },
});

/** Makes a workspace on the picker, as a new reader does, and returns its address. */
export async function createWorkspace(page: Page, name: string): Promise<string> {
  await page.goto("/w");
  await page.getByRole("textbox", { name: "Name" }).fill(name);
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "All tracked bills" })).toBeVisible();
  return new URL(page.url()).pathname;
}

/** Tracks Washington bills by number on a workspace that has none yet. */
export async function pasteBills(page: Page, numbers: string): Promise<void> {
  await page.getByRole("textbox", { name: "Bill numbers" }).fill(numbers);
  await page.getByRole("button", { name: "Add bills" }).click();
  await page.waitForURL(/view=table/);
}

/** Puts a workspace on a paid plan. In real use only Stripe's webhook does (AGENTS.md rule 20). */
export async function setPlan(path: string, plan: "team" | "firm"): Promise<void> {
  const c = new Client({ connectionString: process.env.E2E_ADMIN_URL });
  await c.connect();
  try {
    const done = await c.query("update app.workspaces set plan = $2 where slug = $1", [path.replace("/w/", ""), plan]);
    expect(done.rowCount).toBe(1);
  } finally {
    await c.end();
  }
}
