// What a new customer does, from the first workspace to a colleague at work in it.
import { createWorkspace, expect, pasteBills, setPlan, test } from "../test";

test("start a workspace, track bills and take a position", async ({ person, tag }) => {
  const { page } = await person("ada");
  await createWorkspace(page, `Cascade ${tag}`);
  await pasteBills(page, "HB 1001, SB 5002");

  const row = page.getByRole("row", { name: /HB 1001/ });
  await expect(row).toBeVisible();
  await expect(page.getByRole("row", { name: /SB 5002/ })).toBeVisible();
  await row.getByRole("button", { name: /position/i }).click();
  await page.getByRole("option", { name: /^Support/ }).first().click();
  await expect(page.getByRole("status").filter({ hasText: "Position set to support" })).toBeVisible();

  await page.reload();
  await expect(row.getByRole("button", { name: /position/i })).toContainText("Support");
});

test("track a public bill, then stop", async ({ person, tag }) => {
  const { page } = await person("ada");
  const home = await createWorkspace(page, `Cascade ${tag}`);
  await page.goto("/bills/wa/2025-2026/hb-1005");
  await page.getByRole("button", { name: "Track this bill: HB 1005" }).click();
  const tracking = page.getByRole("button", { name: /^Tracking: HB 1005/ });
  // The button changes its word at once and never waits for the server (decision 0996), so the message
  // is what says that the bill is saved. Leaving sooner reads the workspace before it is.
  await expect(tracking).toBeEnabled();
  await expect(page.getByRole("status").getByText("Tracking HB 1005")).toBeVisible();
  await page.goto(`${home}?view=table`);
  await expect(page.getByRole("row", { name: /HB 1005/ })).toBeVisible();

  await page.goBack();
  // On, the button opens its menu: the bill's page in the workspace, and the way out (K-1225).
  await tracking.click();
  await expect(page.getByRole("menuitem", { name: "Open in workspace" })).toBeVisible();
  await page.getByRole("menuitem", { name: "Stop tracking" }).click();
  await expect(page.getByRole("button", { name: "Track this bill: HB 1005" })).toBeEnabled();
  await expect(page.getByRole("status").getByText("Stopped tracking HB 1005")).toBeVisible();
  await page.goto(home);
  await expect(page.getByText("No tracked bills yet.")).toBeVisible();
});

test("the folder tree counts a bill as soon as it is added", async ({ person, tag }) => {
  const { page } = await person("ada");
  const home = await createWorkspace(page, `Cascade ${tag}`);
  const all = page.getByRole("link", { name: /^All tracked bills/ });
  await expect(all).toContainText("0");
  await pasteBills(page, "HB 1006");
  // A new request reads for itself, whatever the server answered before (K-1218).
  await page.goto(`${home}/settings`);
  await expect(all).toContainText("1");
  await expect(page.getByText("No lists yet")).toHaveCount(0);
});

test("invite a colleague, who joins and sees the bills; nobody else does", async ({ person, tag }) => {
  const owner = await person("ada");
  const colleague = await person("ben");
  const outsider = await person("eve");
  const home = await createWorkspace(owner.page, `Cascade ${tag}`);
  await pasteBills(owner.page, "HB 1006");
  await setPlan(home, "team");

  await owner.page.goto(`${home}/settings`);
  const invite = owner.page.getByRole("region", { name: "Invite by email" });
  await invite.getByRole("textbox").first().fill(colleague.email);
  await invite.getByRole("button", { name: /invit/i }).click();
  await expect(owner.page.getByRole("region", { name: /Waiting for a reply/ })).toContainText(colleague.email);

  await colleague.page.goto("/w");
  await colleague.page.getByRole("button", { name: "Accept and join" }).click();
  await expect(colleague.page).toHaveURL(new RegExp(home));
  await colleague.page.goto(`${home}?view=table`);
  await expect(colleague.page.getByRole("row", { name: /HB 1006/ })).toBeVisible();

  const refused = await outsider.page.goto(home);
  expect(refused!.status()).toBe(404);
  await expect(outsider.page.getByText("HB 1006")).toHaveCount(0);
});

test("turn on an alert for a list", async ({ person, tag }) => {
  const { page } = await person("ada");
  const home = await createWorkspace(page, `Cascade ${tag}`);
  await pasteBills(page, "HB 1007");
  await page.goto(`${home}/settings/alerts`);
  const box = page.getByRole("checkbox", { name: "Alert me about Watchlist" });
  await box.check();
  const form = page.locator("form").filter({ has: box });
  await form.getByRole("button", { name: /save/i }).click();
  await expect(page.getByRole("status").filter({ hasText: "1 alert saved" })).toBeVisible();
  await page.reload();
  await expect(box).toBeChecked();
});
