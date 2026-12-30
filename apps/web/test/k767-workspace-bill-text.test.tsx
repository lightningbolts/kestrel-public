// K-767: the workspace bill page's Text tab embeds the same text reader as the public text page.
// The stored sections render in the bill body, and a version with no stored text still shows the
// reader's fetch state (decision 0221), never mock text (AGENTS.md rule 10).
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
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {}, prefetch: () => {} }),
  usePathname: () => "/w",
  useSearchParams: () => new URLSearchParams(),
  useSelectedLayoutSegment: () => null,
}));
vi.mock("next/cache", async (orig) => ({
  ...(await orig<object>()),
  revalidatePath: () => {},
  revalidateTag: () => {},
}));
// A prefetch: the bill page records no view and marks nothing seen, so the test only reads.
vi.mock("next/headers", () => ({
  headers: async () => new Headers({ "next-router-prefetch": "1" }),
  cookies: async () => ({ get: () => undefined, getAll: () => [], has: () => false }),
}));
const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
  verifiedAccount: async () => null,
}));
// Counts the bill-text reads, so a tab that is not Text can be proven to skip the read, and with
// it the fetch its TextFetch would queue (decision 0221).
const textReads = vi.hoisted(() => ({ count: 0 }));
vi.mock("@/lib/data/pageLoads", async (orig) => {
  const actual = await orig<typeof import("@/lib/data/pageLoads")>();
  return {
    ...actual,
    loadBillText: (...args: Parameters<typeof actual.loadBillText>) => {
      textReads.count++;
      return actual.loadBillText(...args);
    },
  };
});

import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k767-${t}`;
let core: Core;
let owner: { id: string };
let waitingVersionId: string;

const SECTION = "Sec. 1. This act takes effect July 1.";

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  await makeWorkspace(owner.id, slug, "K-767 firm");
  const c = await admin();
  try {
    // The first bill's only version has stored text, with one section (the fixture wrote the row).
    await c.query("update core.bill_versions set text_object_key = $2 where id = $1", [
      core.versionId,
      `text/k767-${t}.txt`,
    ]);
    await c.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
       values ($1, 0, 'Sec. 1.', $2, 0, $3)`,
      [core.versionId, SECTION, SECTION.length],
    );
    // The second bill has one version and no text yet.
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v1', 'Original', 1, 'https://example.test/hb2.pdf') returning id`,
      [core.bills[1]!.id],
    );
    waitingVersionId = r.rows[0]!.id;
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

async function render(billId: string, query: Record<string, string>): Promise<string> {
  session.userId = owner.id;
  const { default: BillPage } = await import("@/app/w/[ws]/bills/[id]/page");
  return renderToStaticMarkup(
    (await BillPage({
      params: Promise.resolve({ ws: slug, id: billId }),
      searchParams: Promise.resolve(query),
    })) as ReactElement,
  );
}

describe("the workspace bill page's Text tab", () => {
  it("renders the stored sections in the bill body", async () => {
    const html = await render(core.bills[0]!.id, { tab: "text" });
    expect(html).toContain('class="box pad bill-body"');
    expect(html).toContain(SECTION);
    expect(html).toContain(`id="sec-0"`);
  });

  it("shows the fetch state for a version with no stored text", async () => {
    const html = await render(core.bills[1]!.id, { tab: "text", version: waitingVersionId });
    expect(html).toContain("Checking for the text of HB 2.");
    expect(html).not.toContain('class="box pad bill-body"');
  });

  it("reads nothing and asks for nothing unless the reader opens the Text tab", async () => {
    textReads.count = 0;
    const html = await render(core.bills[1]!.id, { tab: "history" });
    // No text read, and no BillText, so its TextFetch never mounts and queues a fetch (decision 0221).
    expect(textReads.count).toBe(0);
    expect(html).not.toContain("Checking for the text of");
    expect(html).not.toContain('class="box pad bill-body"');
    // The Text panel holds a plain link instead, because a client tab switch asks the server nothing.
    expect(html).toContain(`href="/w/${slug}/bills/${core.bills[1]!.id}?tab=text"`);
  });
});
