// K-916 (plan T3 and T11, decision 0817): a client's page takes the same SQL filters and paged
// table as the other folders, and always stays that one client's.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode; prefetch?: unknown; scroll?: unknown }) => (
    <a href={href} {...{ ...rest, prefetch: undefined, scroll: undefined }}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {}, prefetch: () => {} }),
  usePathname: () => "/w",
  useSearchParams: () => new URLSearchParams(),
  useSelectedLayoutSegment: () => null,
}));
const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
}));

import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { readFields, setPosition } from "@/lib/data/positions";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k916p-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let acme: string;
let beta: string;

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owen");
  guest = await makeUser(t, "Gail");
  const wsId = await makeWorkspace(owner.id, slug, "K-916 client page");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
    // 120 more bills, so Acme's table has two pages.
    await c.query(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                               identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       select $1, (select id from core.sessions where jurisdiction_id = $1), $2, 'HB', n, 'HB ' || n,
              'Concerning item ' || n, 'introduced', '2027-01-12', '2027-01-12', '\\x00', now()
         from generate_series(101, 220) n`,
      [core.jurisdictionId, core.lower],
    );
  } finally {
    await c.end();
  }
  await inWorkspace(owner.id, slug, async (tx) => {
    acme = await addClient(tx, "Acme Health");
    beta = await addClient(tx, "Beta Water");
    const forAcme = await createList(tx, "Acme", acme);
    const numbers = Array.from({ length: 120 }, (_, i) => `HB ${i + 101}`);
    await addBills(tx, forAcme, core.jurisdictionId, ["HB 1", "HB 2", ...numbers].join(", "));
    await addBills(tx, await createList(tx, "Beta", beta), core.jurisdictionId, "HB 3");
    await setPosition(tx, core.bills[1]!.id, acme, readFields({ grade: "oppose" })!);
  });
  await addMember(guest.id, wsId, "guest", acme);
}, 60_000);

afterAll(async () => {
  await cleanup(t);
});

async function page(query: Record<string, string>, as = owner.id): Promise<string> {
  session.userId = as;
  const { default: Client } = await import("@/app/w/[ws]/clients/[id]/page");
  return renderToStaticMarkup(
    await Client({ params: Promise.resolve({ ws: slug, id: acme }), searchParams: Promise.resolve(query) }),
  );
}
/** The bill rows of the folder's table, by the bill each one opens. */
const rows = (html: string) => [...html.matchAll(/data-row-href="[^"]*\/bills\/([^"]+)"/g)].map((m) => m[1]);

describe("a client's page", () => {
  it("pages the table in SQL", async () => {
    const first = await page({ sort: "number" });
    expect(rows(first)).toHaveLength(100);
    expect(first).toContain("Bills 1 to 100 of 122.");
    const second = await page({ sort: "number", page: "2" });
    expect(rows(second)).toHaveLength(22);
    expect(second).toContain("Bills 101 to 122 of 122.");
  });

  it("applies the filters before paging and keeps them in the pager", async () => {
    expect(rows(await page({ pos: "oppose" }))).toEqual([core.bills[1]!.id]);
    expect(rows(await page({ q: "hb2", view: "table", pos: "oppose" }))).toEqual([core.bills[1]!.id]);
    const items = await page({ q: "concerning item" });
    expect(items).toContain("Bills 1 to 100 of 120.");
    expect(items).toMatch(/href="[^"]*q=concerning\+item[^"]*page=2/);
    expect(await page({ q: "no such bill" })).toContain("No bills match these filters.");
    // The board reads the same filters.
    const board = await page({ view: "board", pos: "oppose" });
    expect(board).toContain(core.bills[1]!.id);
    expect(board).not.toContain("Concerning item 101");
  });

  it("stays this client's whatever the address says, and offers no Client menu", async () => {
    const html = await page({ client: beta, sort: "number" });
    expect(html).toContain("Bills 1 to 100 of 122.");
    expect(html).not.toContain(core.bills[2]!.id);
    expect(html).not.toContain('name="client"');
    expect(html).not.toContain(`client=${beta}`);
    expect(html).toContain('name="assignee"');
  });

  it("gives the client's guest the filters without the Owner menu", async () => {
    const html = await page({ pos: "oppose" }, guest.id);
    expect(rows(html)).toEqual([core.bills[1]!.id]);
    expect(html).toContain('name="q"');
    expect(html).not.toContain('name="assignee"');
  });
});
