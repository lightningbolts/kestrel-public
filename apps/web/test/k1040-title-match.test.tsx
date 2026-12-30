// K-1040 (decision 0910): a match cut off by the two-line title clamp also shows the Full title
// excerpt, cut from the marked text already read; a visible match (early or in a short title) adds
// no line, and HTML in the title or excerpt stays escaped.
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { hiddenTitleSnippet, MarkedText, MatchLine, markedRuns, TITLE_VISIBLE_CHARS } from "@/components/SearchMatch";
import { MARK_END, MARK_START } from "@/lib/data/public";
import { admin, tag } from "./fixtures";

vi.mock("next/cache", async (orig) => ({ ...(await orig<object>()), revalidatePath: () => {} }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));

const t = tag();
const AB = "kx";
const JID = `ocd-jurisdiction/test:k1040-title-${t}/government`;
const W = `qz${t.replace(/[0-9]/g, (d) => "abcdefghij"[Number(d)]!)}`;
let c: Client;

const html = async (sp: Record<string, string>) => {
  const { default: Page } = await import("@/app/(public)/bills/(index)/page");
  return renderToStaticMarkup((await Page({ searchParams: Promise.resolve(sp) })) as ReactNode);
};

beforeAll(async () => {
  c = await admin();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'territory', $2, $3, 'America/Chicago', 'Test Legislature')`,
    [JID, `K-1040 title ${t}`, AB],
  );
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
     values ($1, $2, 'lower', 'House', 'Representative', 99)`,
    [`k1040-title-${t}-lower`, JID],
  );
  const session = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
      [JID],
    )
  ).rows[0]!.id;
  const long = "Concerning residential tenancy regulation, rent increases, eviction notices and tenant protections across the state ";
  const add = async (n: number, title: string) => {
    await c.query(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                               title, stage, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, $3, 'HB', $4::int, 'HB ' || $4::int, $5, 'in_committee', '2025-03-25', '2025-04-09', '\\x00', now())`,
      [JID, session, `k1040-title-${t}-lower`, n, title],
    );
  };
  await add(11, `${W} stabilization of residential rents`);
  await add(12, `${long}${W} tenant protections`);
  await add(13, `Concerning ${W}`);
  await add(14, `${long}<b>${W}</b> & <script>alert(1)</script>`);
}, 60_000);

afterAll(async () => {
  await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.jurisdictions where id = $1", [JID]);
  await c.end();
});

describe("a match hidden by the two-line title clamp", () => {
  it("says nothing for an early match or a short title", () => {
    expect(hiddenTitleSnippet(`Concerning ${MARK_START}housing${MARK_END} assistance`)).toBeNull();
    expect(hiddenTitleSnippet(`Rent ${MARK_START}stabilization${MARK_END} act`)).toBeNull();
    expect(hiddenTitleSnippet(`A ${MARK_START}short${MARK_END} title`)).toBeNull();
  });

  it("cuts a short excerpt around a late match from the marked text already read", () => {
    const before = "Concerning residential tenancy regulation and tenant protections across the state and local rules and notices and hearings and appeals and reviews and reports and records";
    expect(before.length).toBeGreaterThan(TITLE_VISIBLE_CHARS);
    const marked = `${before} ${MARK_START}stabilization${MARK_END} of rents and costs and fees and more words`;
    const snippet = hiddenTitleSnippet(marked)!;
    expect(snippet.field).toBe("title");
    expect(markedRuns(snippet.text).filter((r) => r.hit).map((r) => r.text)).toEqual(["stabilization"]);
    expect(snippet.text.split(/\s+/).length).toBeLessThanOrEqual(8);
    const html = renderToStaticMarkup(<MatchLine snippet={snippet} />);
    expect(html).toContain("Full title:");
    expect(html).toContain('<b class="match">stabilization</b>');
  });

  it("keeps HTML in a title and its excerpt escaped", () => {
    const marked = `${"word ".repeat(30)}&lt;${MARK_START}housing${MARK_END}&gt; & <script>alert(1)</script>`;
    const snippet = hiddenTitleSnippet(marked)!;
    const line = renderToStaticMarkup(<MatchLine snippet={snippet} />);
    expect(line).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
    expect(line).not.toContain("<script>");
    const title = renderToStaticMarkup(<MarkedText text={marked} />);
    expect(title).not.toContain("<script>");
    expect(title).toContain("&lt;");
  });

  it("shows the extra line on the bills page only for the late matches", async () => {
    const page = await html({ state: AB, q: W });
    // Two late matches (plain and HTML) show the Full title line; the early and short matches do not.
    expect(page.match(/Full title:/g)).toHaveLength(2);
    expect(page).toContain(`<b class="match">${W}</b>`);
    expect(page).not.toContain("<script>alert(1)</script>");
    expect(page).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
    expect(page).toContain("&lt;b&gt;");
  });
});
