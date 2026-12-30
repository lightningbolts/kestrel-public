// Follow's page had no top bar, and Follow stood taller than the button beside it (K-979).
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { FollowButton } from "@/components/FollowButton";

const ACCOUNT = join(__dirname, "../app/account");

it("puts the account bar on every account page, since the layout has none", () => {
  const pages = readdirSync(ACCOUNT, { recursive: true, encoding: "utf8" }).filter((f) => /(^|\/)page\.tsx$/.test(f));
  expect(pages).toContain("follow/page.tsx");
  expect(pages.filter((f) => !readFileSync(join(ACCOUNT, f), "utf8").includes("<AccountBar "))).toEqual([]);
});

it("draws Follow at the height of the page head's other buttons", () => {
  expect(renderToStaticMarkup(<FollowButton small kind="org" target="x" name="Acme" back="/lobbying/orgs/x" places={null} />)).toContain('class="btn small"');
});
