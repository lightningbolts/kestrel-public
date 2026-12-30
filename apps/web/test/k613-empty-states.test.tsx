// K-613 finding F42: the person's voting record and the public and workspace bill pages print an
// empty votes list as plain text under its heading, not inside a bordered "empty box".
import type { ReactElement, ReactNode } from "react";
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
  permanentRedirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {}, prefetch: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
  useSelectedLayoutSegment: () => null,
}));
vi.mock("next/cache", async (orig) => ({
  ...(await orig<object>()),
  revalidatePath: () => {},
  revalidateTag: () => {},
}));
vi.mock("next/headers", () => ({
  headers: async () => new Headers({ "next-router-prefetch": "1" }),
  cookies: async () => ({ get: () => undefined, getAll: () => [], has: () => false, set: () => {}, delete: () => {} }),
}));
const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId ?? "no-user",
  hasSession: async () => session.userId !== null,
  verifiedAccount: async () => null,
}));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

import { VoteRecord } from "@/components/VoteRecord";
import type { VoteRecord as VoteRecordData, VoteRecordQuery } from "@/lib/data/voteRecord";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

const t = tag();
// A two-letter code the legislature routes accept; no real legislature uses it.
const AB = "qm";
const JID = `ocd-jurisdiction/test:k613-${t}/government`;
const SESSION = "2025-2026";
let billId: string;
let owner: { id: string };
const slug = `k613-${t}`;

beforeAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'territory', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
      [JID, `K-613 ${t}`, AB],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
       ($1, $3, 'lower', 'House', 'Representative', 99), ($2, $3, 'upper', 'Senate', 'Senator', 33)`,
      [`k613-${t}-lower`, `k613-${t}-upper`, JID],
    );
    const sessionId = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, $2, $2, 'biennium', true, '2025-01-06') returning id`,
        [JID, SESSION],
      )
    ).rows[0]!.id;
    billId = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                                 title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', 9, 'HB 9', 'Concerning empty votes', 'passed_origin', '2025-02-03', '2025-02-03',
                 '\\x00', now()) returning id`,
        [JID, sessionId, `k613-${t}-lower`],
      )
    ).rows[0]!.id;
  } finally {
    await c.end();
  }
  owner = await makeUser(t, "Olive");
  await makeWorkspace(owner.id, slug, "K-613 firm");
});

afterAll(async () => {
  await cleanup(t);
  const c = await admin();
  try {
    await c.query("delete from ingest.jobs where payload->>'bill_id' = $1", [billId]);
    await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
  } finally {
    await c.end();
  }
});

const html = async (page: Promise<unknown>) => renderToStaticMarkup((await page) as ReactElement);

describe("empty votes states are plain text (F42)", () => {
  it("the person's voting record", () => {
    const data: VoteRecordData = {
      sessions: [],
      session: null,
      stats: { total: 0, voted: 0, aye: 0, nay: 0, missed: 0, broke: 0 },
      counts: { all: 0, voted: 0, aye: 0, nay: 0, nv: 0, broke: 0 },
      rows: [],
      more: false,
      older: null,
      sources: [],
    };
    const query: VoteRecordQuery = { session: null, filter: "all", q: "", before: null, start: 1 };
    const out = renderToStaticMarkup(
      <VoteRecord
        data={data}
        query={query}
        path={`/people/${owner.id}`}
        href={(changes) =>
          `/people/${owner.id}?${new URLSearchParams(Object.entries(changes).filter((e): e is [string, string] => e[1] !== null))}`
        }
      />,
    );
    expect(out).toContain('<p class="empty">No roll calls are recorded for this legislator yet.</p>');
    expect(out).not.toContain('class="empty box"');
  });

  it("the public bill page", async () => {
    session.userId = null;
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = await html(
      BillPage({
        params: Promise.resolve({ state: AB, session: SESSION, id: "hb-9" }),
        searchParams: Promise.resolve({}),
      }),
    );
    expect(page).toContain('<p class="empty">No votes on this bill yet.</p>');
    expect(page).not.toContain('class="empty box">No votes on this bill yet.');
  });

  it("the workspace bill page", async () => {
    session.userId = owner.id;
    const { default: BillPage } = await import("@/app/w/[ws]/bills/[id]/page");
    const page = await html(
      BillPage({
        params: Promise.resolve({ ws: slug, id: billId }),
        searchParams: Promise.resolve({}),
      }),
    );
    expect(page).toContain('<p class="empty">No votes are recorded on this bill yet.</p>');
    expect(page).not.toContain('class="empty box">No votes are recorded on this bill yet.');
  });
});
