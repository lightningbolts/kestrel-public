// K-324 (decision 0397): the lobbying log's report is Washington's L-2. Every workspace sees the
// C-13 qualifier; one that tracks only other states' bills gets no L-2 (no Export CSV, no print,
// no filing line), and its CSV export is a 404. A workspace tracking no bill yet counts as
// Washington's, the home state.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { L2_QUALIFIER, offersL2 } from "@/lib/lobbying/l2";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
}));

const t = tag();
const other = `lobother-${t}`;
const home = `lobhome-${t}`;
let core: Core;
let owner: { id: string };

async function sql(text: string, values: unknown[] = []): Promise<void> {
  const c = await admin();
  try {
    await c.query(text, values);
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  // makeCore's legislature is a test one, never Washington.
  core = await makeCore(t);
  owner = await makeUser(t, "Dana");
  const otherId = await makeWorkspace(owner.id, other, "Other state firm");
  await makeWorkspace(owner.id, home, "New firm");
  await sql("update app.workspaces set plan = 'firm' where slug in ($1, $2)", [other, home]);
  await sql("insert into app.watchlists (workspace_id, name, created_by) values ($1, 'Housing', $2)", [otherId, owner.id]);
  await sql(
    `insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by)
     select $1, w.id, $2, $3 from app.watchlists w where w.workspace_id = $1`,
    [otherId, core.bills[0]!.id, owner.id],
  );
  session.userId = owner.id;
});

afterAll(async () => {
  await cleanup(t);
});

async function page(slug: string): Promise<string> {
  const { default: LobbyingPage } = await import("@/app/w/[ws]/lobbying/page");
  return renderToStaticMarkup(
    await LobbyingPage({ params: Promise.resolve({ ws: slug }), searchParams: Promise.resolve({ period: "2027-02" }) }),
  );
}

const escaped = L2_QUALIFIER.replace(/'/g, "&#x27;");

describe("the L-2 is offered only for Washington", () => {
  it("decides from the bills a workspace tracks", () => {
    expect(offersL2({ any: false, washington: false })).toBe(true);
    expect(offersL2({ any: true, washington: true })).toBe(true);
    expect(offersL2({ any: true, washington: false })).toBe(false);
  });

  it("shows a non-Washington workspace C-13 and no L-2", async () => {
    const html = await page(other);
    expect(html).toContain("Report for February 2027");
    expect(html).toContain(escaped);
    expect(html).not.toContain("Export CSV");
    expect(html).not.toContain("/lobbying/export");
    expect(html).not.toContain("data-l2-actions");
    expect(html).not.toContain("L-2, Lobbyist Monthly Expense Report");
  });

  it("offers a Washington workspace the L-2 under C-13", async () => {
    const html = await page(home);
    expect(html).toContain(escaped);
    expect(html).toContain("Export CSV");
    expect(html).toContain("L-2, Lobbyist Monthly Expense Report");
  });

  it("refuses the CSV export to a non-Washington workspace", async () => {
    const { GET } = await import("@/app/w/[ws]/lobbying/export/route");
    const ask = (ws: string) =>
      GET(new Request(`https://kestrel.test/w/${ws}/lobbying/export?period=2027-02`), {
        params: Promise.resolve({ ws }),
      });
    expect((await ask(other)).status).toBe(404);
    expect((await ask(home)).status).toBe(200);
  });
});
