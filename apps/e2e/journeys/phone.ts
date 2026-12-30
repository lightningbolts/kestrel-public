// The way through the site at phone width, where the header's links sit behind Menu.
import { expect, test } from "../test";

test("reach a bill through the menu on a phone", async ({ page }) => {
  await page.goto("/");
  const menu = page.locator(".pub-menu > summary");
  await menu.tap();
  await page.locator("#pub-menu-panel").getByRole("link", { name: "Bills", exact: true }).tap();
  await expect(page).toHaveURL(/\/bills$/);
  await expect(page.locator("#pub-menu-panel")).toBeHidden();

  await page.getByRole("textbox", { name: "Search bills" }).fill("HB 1002");
  await page.getByRole("button", { name: "Search", exact: true }).tap();
  await page.getByRole("link", { name: "HB 1002" }).first().tap();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/Concerning (test|earlier) subject 2/);
});
