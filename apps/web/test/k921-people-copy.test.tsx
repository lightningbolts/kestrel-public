// K-921: legislator profiles offer a quiet one-click copy button beside the existing email and
// phone links, without adding any extra page exports.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const page = readFileSync(join(__dirname, "..", "app", "(public)", "people", "[id]", "page.tsx"), "utf8");

describe("legislator contact copy buttons", () => {
  it("imports the quiet CopyButton and places copy controls beside the email and phone links", () => {
    expect(page).toContain('import { CopyButton } from "@/components/Toast";');
    const mail = page.indexOf("href={`mailto:${m.contact.email}`}");
    const copyEmail = page.indexOf('<CopyButton text={m.contact.email} label="Copy email" done="Email address copied" />');
    const tel = page.indexOf("href={`tel:${phone.replace(/[^\\d+]/g, \"\")}`}");
    const copyPhone = page.indexOf('<CopyButton text={phone} label="Copy phone" done="Phone number copied" />');
    expect(mail).toBeGreaterThan(-1);
    expect(copyEmail).toBeGreaterThan(mail);
    expect(tel).toBeGreaterThan(copyEmail);
    expect(copyPhone).toBeGreaterThan(tel);
    expect(copyEmail - mail).toBeLessThan(250);
    expect(copyPhone - tel).toBeLessThan(250);
  });

  it("keeps the profile page's Next.js-only exports unchanged", () => {
    expect(page.match(/^export /gm)?.length).toBe(3);
    expect(page).toContain('export const dynamic = "force-dynamic";');
    expect(page).toContain("export async function generateMetadata(");
    expect(page).toContain("export default route.public(async function PersonPage(");
  });
});
