// What anyone can do without an account.
import { expect, test } from "../test";

test("find a bill by number and meet its sponsor", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^Search/ }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("combobox").fill("HB 1003");
  await dialog.getByRole("option", { name: /HB 1003/ }).first().click();

  await expect(page).toHaveURL(/\/bills\/wa\/2025-2026\/hb-1003$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Concerning test subject 3");
  await expect(page.getByRole("list", { name: "Stage: Passed both chambers, 6 of 8 steps" })).toBeVisible();

  const sponsor = page.getByRole("complementary", { name: "Sponsors and related bills" }).getByRole("link").first();
  const name = (await sponsor.textContent())!;
  await sponsor.click();
  // On a desktop a person opens beside the bill first, with the way to the full page on the panel.
  const panel = page.getByRole("dialog", { name });
  await panel.getByRole("link", { name: "Open full page" }).click();
  await expect(page).toHaveURL(/\/people\/[0-9a-f-]+$/);
  await expect(page.getByRole("heading", { level: 1 })).toContainText(name);
});

test("narrow the bill list and open a result", async ({ page }) => {
  await page.goto("/bills?state=wa");
  await expect(page.getByRole("region", { name: /35 bills/ })).toBeVisible();
  await page.getByRole("navigation", { name: "Chamber" }).getByRole("link", { name: "Senate" }).click();
  await expect(page.getByRole("region", { name: /\b6 / })).toBeVisible();
  await page.getByRole("textbox", { name: "Search bills" }).fill("senate subject 4");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByRole("link", { name: "SB 5001" })).toHaveCount(0);
  await page.getByRole("link", { name: "SB 5004" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Concerning senate subject 4");
});

test("read a roll call from the list of floor votes", async ({ page }) => {
  await page.goto("/votes");
  await page.getByRole("row", { name: /H\.R\. 2/ }).getByRole("link", { name: "On passage" }).click();
  await expect(page).toHaveURL(/\/votes\/[0-9a-f-]+$/);
  const main = page.getByRole("main");
  await expect(main.getByRole("img", { name: "4 aye, 1 nay, 0 not voting" }).first()).toBeVisible();
  await expect(main.getByRole("link", { name: "H.R. 2" }).first()).toBeVisible();
});

test("follow a dashboard number to the bills behind it", async ({ page }) => {
  await page.goto("/dashboards/wa");
  await page.getByRole("region", { name: "This session" }).getByRole("link", { name: "30", exact: true }).first().click();
  await expect(page).toHaveURL(/\/dashboards\/figures\//);
  await page.getByRole("link", { name: "HB 1024" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Concerning test subject 24");
});

test("tracking and workspaces ask for sign-in and keep the way back", async ({ page, request }) => {
  await page.goto("/bills/wa/2025-2026/hb-1001");
  await page.getByRole("main").getByRole("link", { name: "Track this bill" }).first().click();
  await expect(page).toHaveURL(/\/sign-in\?/);
  expect(new URL(page.url()).searchParams.get("redirect_url")).toContain("/bills/wa/2025-2026/hb-1001");

  await page.goto("/w");
  await expect(page).toHaveURL(/\/sign-in\?/);
  expect((await request.get("/api/inbox")).status()).toBe(401);
});
