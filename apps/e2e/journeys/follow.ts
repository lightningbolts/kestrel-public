// Track and Follow are one control (K-1225, decision 0993): a press moves nothing on the page, the
// alert is in the menu, and search results show the same button with the same state.
import { Client } from "pg";
import type { Page } from "playwright/test";
import { createWorkspace, expect, test } from "../test";

/** An organization that files for itself in Washington and Congress. */
async function makeOrg(tag: string): Promise<{ id: string; name: string }> {
  const c = new Client({ connectionString: process.env.E2E_ADMIN_URL });
  await c.connect();
  try {
    const name = `Quillmark ${tag} Corporation`;
    const { rows } = await c.query<{ id: string }>("insert into core.orgs (name, normalized_name) values ($1, lower($1)) returning id", [name]);
    const id = rows[0]!.id;
    await c.query(
      `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count)
       select $1, $2, array_agg(id), '2026-01-01', '2026-06-30', 2, 0 from core.jurisdictions where abbr in ('wa', 'us') and kind <> 'city'`,
      [id, name],
    );
    await c.query(
      `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, basis, reports, filers, bills)
       select $1, id, '2026-01-01', '2026-03-31', $2, 'lda-expenses', 1, 1, 0 from core.jurisdictions
        where abbr in ('wa', 'us') and kind <> 'city'`,
      [id, name],
    );
    return { id, name };
  } finally {
    await c.end();
  }
}

/** Where every button and link of the page's head is. */
const places = (page: Page) =>
  page.evaluate(() =>
    Array.from(document.querySelectorAll("main h1, main .btn")).slice(0, 12).map((e) => {
      const r = e.getBoundingClientRect();
      return [r.left, r.top + scrollY, r.width, r.height].map(Math.round).join();
    }),
  );

test("follow an organization, change its alert, and find it followed in search", async ({ person, tag }) => {
  const { page } = await person("ada");
  await createWorkspace(page, `Cascade ${tag}`);
  const org = await makeOrg(tag);
  await page.goto(`/lobbying/orgs/${org.id}`);
  const before = await places(page);
  await page.getByRole("button", { name: /^Follow: / }).click();
  const following = page.getByRole("button", { name: /^Following: / });
  await expect(following).toBeEnabled();
  expect(await places(page)).toEqual(before);

  await following.click();
  const filing = page.getByRole("menuitemcheckbox", { name: "New lobbying filing" });
  await expect(filing).toHaveAttribute("aria-checked", "true");
  await filing.click();
  await expect(page.getByRole("status").getByText("Alert saved")).toBeVisible();
  await page.keyboard.press("Escape");
  expect(await places(page)).toEqual(before);

  // The choice was kept, and a search shows the organization once, already followed.
  await page.reload();
  await following.click();
  await expect(filing).toHaveAttribute("aria-checked", "false");
  await page.keyboard.press("Escape");
  await page.keyboard.press("ControlOrMeta+k");
  await page.getByRole("combobox").last().fill(`Quillmark ${tag}`);
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: /^Following: / })).toHaveCount(1);
  await dialog.getByRole("button", { name: /^Following: / }).click();
  await dialog.getByRole("menuitem", { name: "Unfollow" }).click();
  await expect(dialog.getByRole("button", { name: /^Follow: / })).toBeVisible();
});

test("a Track menu in a list stays on a narrow screen, with a long workspace name", async ({ person, tag }) => {
  const { page } = await person("cy");
  await createWorkspace(page, `Harbor Health Alliance of Eastern Washington ${tag}`);
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto("/bills?q=bill");
  // One list to put it in: the first press tracks at once, and the next opens the menu.
  await page.getByRole("button", { name: /^Track this bill: / }).last().click();
  const tracked = page.getByRole("button", { name: /^Tracking: / }).last();
  await expect(tracked).not.toHaveAttribute("aria-disabled", "true");
  await tracked.click();
  const menu = page.locator(".pick-menu");
  await menu.locator("button, a").first().waitFor();
  // Let the opening motion end, then compare the menu with the window and its words with the menu.
  await menu.evaluate((m) => Promise.all(m.getAnimations().map((a) => a.finished)));
  const box = await menu.evaluate((m) => ({ left: m.getBoundingClientRect().left, right: m.getBoundingClientRect().right, window: document.documentElement.clientWidth, spill: m.scrollWidth - m.clientWidth }));
  expect(box.left).toBeGreaterThanOrEqual(0);
  expect(box.right).toBeLessThanOrEqual(box.window);
  expect(box.spill).toBe(0);
});

test("tracking a bill moves nothing on its page", async ({ person, tag }) => {
  const { page } = await person("ben");
  await createWorkspace(page, `Harbor ${tag}`);
  await page.goto("/bills/wa/2025-2026/hb-1005");
  const before = await places(page);
  await page.getByRole("button", { name: "Track this bill: HB 1005" }).click();
  await expect(page.getByRole("button", { name: /^Tracking: HB 1005/ })).toBeEnabled();
  expect(await places(page)).toEqual(before);
});

// K-1228 (decision 0996): a press shows in the next frames, eases, and never waits for the server.
// The large button drains from navy to an outline; the small one, with no fill, fades its words.
for (const kind of ["large", "small"] as const) {
  test(`a press changes the ${kind} button at once and smoothly, while the server is slow`, async ({ person, tag }) => {
    const { page } = await person("ada");
    await createWorkspace(page, `Orchard ${tag}`);
    await page.goto(kind === "large" ? "/bills/wa/2025-2026/hb-1005" : `/lobbying/orgs/${(await makeOrg(tag)).id}`);
    await page.route("**/*", async (route) => {
      if (route.request().method() === "POST") await new Promise((r) => setTimeout(r, 1500));
      await route.continue();
    });
    const button = page.locator("main .pick > .btn").first();
    await expect(button).toHaveAccessibleName(/^(Follow|Track this bill): /);
    await button.hover();
    // Let the change the pointer itself makes finish.
    await button.evaluate((b) => Promise.all(b.getAnimations().map((a) => a.finished)));
    const frames = await button.evaluate(async (b: HTMLElement) => {
      const look = (t: number) => {
        const s = getComputedStyle(b);
        const words = Array.from(b.querySelectorAll<HTMLElement>(".swap > span")).map((w) => Number(getComputedStyle(w).opacity));
        return { t, label: b.getAttribute("aria-label")!, fill: s.backgroundColor, words, dim: s.opacity, size: `${b.offsetWidth}x${b.offsetHeight}` };
      };
      const out = [look(-1)];
      const start = performance.now();
      b.click();
      for (let t = 0; t < 600; t = performance.now() - start) {
        await new Promise(requestAnimationFrame);
        out.push(look(performance.now() - start));
      }
      return out;
    });
    const last = frames.at(-1)!;
    const between = (of: (f: (typeof frames)[number]) => string) => frames.filter((f) => of(f) !== of(frames[0]!) && of(f) !== of(last)).length;
    // The words change within a tenth of a second, though the answer takes 1.5 seconds.
    expect(frames.find((f) => /^(Following|Tracking): /.test(f.label))!.t).toBeLessThan(100);
    // Colors and words pass through what lies between, and the button never dims or resizes.
    expect(between((f) => f.words.join())).toBeGreaterThan(2);
    if (kind === "large") expect(between((f) => f.fill)).toBeGreaterThan(2);
    expect(last.words).toEqual([0, 1]);
    expect([...new Set(frames.map((f) => f.dim))]).toEqual(["1"]);
    expect(new Set(frames.map((f) => f.size)).size).toBe(1);
    // It is saved, and stays so.
    await expect(page.getByRole("status").getByText(/^(Following|Tracking) /)).toBeVisible();
    await page.reload();
    await expect(page.locator("main .pick > .btn").first()).toHaveAccessibleName(/^(Following|Tracking): /);
  });
}
