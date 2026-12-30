// K-956, decision 0858: the Law page describes Rules and Lobbying, with figures only when loaded.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import { PUBLIC_NAV } from "@/components/PublicNav";
import { FOOTER_COLUMNS } from "@/components/SiteFooter";

const none = { rules: { codes: 0, sections: 0 }, lobbying: { jurisdictions: 0 } };
let extra = none;
vi.mock("next/navigation", () => ({
  useRouter: () => ({}), usePathname: () => "/law", useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/cache", async (original) => ({
  ...(await original<typeof import("@/lib/cache")>()),
  sharedRead: async () => ({
    codes: [], bills: { total: 0, enacted: 0, jurisdictions: 0 }, votes: { legislatures: 0, latestVotedOn: null },
    orders: { total: 0, jurisdictions: 0, latestSignedOn: null }, hearings: { upcoming: 0, past: 0, jurisdictions: 0 },
    ...extra,
  }),
}));

import Law from "@/app/(public)/law/page";

const card = async (href: string) => {
  const html = renderToStaticMarkup(await Law({ searchParams: Promise.resolve({}) }));
  return html.split("<article").find((part) => part.includes(`<h3><a href="${href}"`))!.split("</article>")[0];
};

beforeEach(() => {
  extra = none;
});

it("shows the stored figures on the Rules and Lobbying cards", async () => {
  extra = { rules: { codes: 2, sections: 61234 }, lobbying: { jurisdictions: 2 } };
  expect(await card("/rules")).toMatch(/2<\/b><span>Codes.*61,234<\/b><span>Sections/);
  expect(await card("/lobbying")).toMatch(/2<\/b><span>Jurisdictions/);
  // Federal and state reports are never added together (decision 0840).
  expect(await card("/lobbying")).not.toContain("Reports</span>");
});

it("shows no zeros before anything is loaded", async () => {
  expect(await card("/rules")).not.toContain("law-figures");
  expect(await card("/lobbying")).not.toContain("law-figures");
});

it("lists Lobbying under Law after Rules, and nowhere else in the header", () => {
  const holding = PUBLIC_NAV.filter((e) => e.kind === "group" && e.items.some((i) => i.href === "/lobbying"));
  expect(holding.map((e) => e.label)).toEqual(["Law"]);
  const law = PUBLIC_NAV.find((e) => e.label === "Law");
  expect(law?.kind === "group" && law.items.map((i) => i.href).slice(-2)).toEqual(["/rules", "/lobbying"]);
  const footer = FOOTER_COLUMNS.flatMap((c) => c.links.map(([href]) => href));
  expect(footer.indexOf("/lobbying")).toBe(footer.indexOf("/rules") + 1);
});
