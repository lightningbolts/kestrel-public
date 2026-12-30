// K-917 (decision 0818), the pages themselves against the database: the workspace home shows the
// caught-up line once nothing is new; a review link opens the bill page with the banner for the
// holder it names, as far as the reader may see and act; and every list past 50 rows pages to its end.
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
vi.mock("next/cache", async (orig) => ({ ...(await orig<object>()), revalidatePath: () => {}, revalidateTag: () => {} }));
// A prefetch: the bill page records no view, marks nothing seen, and queues no comparison.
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

import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { markReviewedAction } from "@/lib/actions/workspace";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { readFields, setPosition } from "@/lib/data/positions";
import { reviewHref, staleReviews } from "@/lib/data/triage";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k917p-${t}`;
const EXTRA = 52;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let viewer: { id: string };
let wsId: string;
let acme: string;
let beta: string;
let hb1: string;
let v2: string;
let v3: string;
let sessionId: string;
let runId: string | null = null;

const asOwner = <T,>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);

async function su(text: string, params: unknown[] = []) {
  const c = await admin();
  try {
    return (await c.query(text, params)).rows;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  hb1 = core.bills[0]!.id;
  owner = await makeUser(t, "Olga");
  guest = await makeUser(t, "Gus");
  viewer = await makeUser(t, "Vera");
  wsId = await makeWorkspace(owner.id, slug, "K-917 pages");
  await su("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
  acme = await asOwner((tx) => addClient(tx, "Acme Health"));
  beta = await asOwner((tx) => addClient(tx, "Beta Water"));
  await addMember(guest.id, wsId, "guest", acme);
  await addMember(viewer.id, wsId, "viewer");
  const acmeList = await asOwner((tx) => createList(tx, "Acme bills", acme));
  const betaList = await asOwner((tx) => createList(tx, "Beta bills", beta));
  await asOwner((tx) => addBills(tx, acmeList, core.jurisdictionId, "HB 1"));
  await asOwner((tx) => addBills(tx, betaList, core.jurisdictionId, "HB 1"));
  const f = readFields({ grade: "support" })!;
  for (const client of [null, acme, beta]) await asOwner((tx) => setPosition(tx, hb1, client, f));
  // Three versions, each with text; the positions were set on the first.
  await su("update core.bill_versions set text_object_key = 'text/k917.txt' where id = $1", [core.versionId]);
  const version = async (n: number, label: string) =>
    (
      await su(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, text_object_key)
         values ($1, $2, $3, $4, 'https://example.test/hb1.pdf', 'text/k917.txt') returning id`,
        [hb1, `v${n}`, label, n],
      )
    )[0].id as string;
  v2 = await version(2, "SHB");
  v3 = await version(3, "2SHB");
  // The comparison a review opens, already stored by the worker.
  await su(
    `insert into core.bill_version_diffs (from_version_id, to_version_id, words_added, words_removed, hunks, diff_version)
     values ($1, $2, 1, 0, '[]', '1')`,
    [core.versionId, v3],
  );
  sessionId = (await su("select session_id from core.bills where id = $1", [hb1]))[0].session_id;
  // The session covers today, whatever day the test runs.
  await su("update core.sessions set start_date = current_date - 30 where id = $1", [sessionId]);
});

afterAll(async () => {
  await su("delete from core.session_cutoffs where session_id = $1", [sessionId]);
  await su("delete from core.bill_events where run_id = $1", [runId]);
  await su("delete from ingest.runs where id = $1", [runId]);
  await cleanup(t);
});

type Page = (props: { params: Promise<Record<string, string>>; searchParams: Promise<Record<string, string>> }) => Promise<ReactElement>;

async function render(who: { id: string }, path: string, query: Record<string, string> = {}, params: Record<string, string> = {}) {
  session.userId = who.id;
  const { default: P } = (await import(path)) as { default: Page };
  return renderToStaticMarkup(await P({ params: Promise.resolve({ ws: slug, ...params }), searchParams: Promise.resolve(query) }));
}
const HOME = "@/app/w/[ws]/(home)/page";
const ATTENTION = "@/app/w/[ws]/attention/page";
const ALERTS = "@/app/w/[ws]/settings/alerts/page";
const COVERAGE = "@/app/w/[ws]/alerts/coverage/page";
const bill = (who: { id: string }, query: Record<string, string>) => render(who, "@/app/w/[ws]/bills/[id]/page", query, { id: hb1 });
const BANNER = 'data-review-position=""';
const cutoff = (kind: string, days: number, label: string) =>
  su(
    `insert into core.session_cutoffs (session_id, kind, cutoff_on, label, exempt_note, source_url)
     values ($1, $2, (now() at time zone 'America/Los_Angeles')::date + $3::int, $4, 'Budget bills are exempt.', 'https://example.test/c')`,
    [sessionId, kind, days, label],
  );

describe("the workspace home", () => {
  it("names the positions to review and the one cutoff once nothing is new", async () => {
    await cutoff("floor_opposite", 2, "Senate floor cutoff");
    const html = await render(owner, HOME);
    expect(html).toContain("No new activity.");
    expect(html).toContain('href="#attention-review">3 positions need review</a>');
    expect(html).toContain(`href="/w/${slug}/bills/${hb1}">1 bill near a cutoff</a>`);
    expect(html).toContain("Senate floor cutoff, by ");
    expect(html).toContain('<span class="warn-text">2 days</span>');
    expect(html).toContain("Budget bills are exempt.");
    expect(html).not.toContain("since you last looked</span>");
  });

  it("shows a client guest only their own client's position", async () => {
    const html = await render(guest, HOME);
    expect(html).toContain(`review=${acme}#diff">1 position needs review</a>`);
    expect(html).not.toContain(beta);
  });

  it("keeps the plain yellow line while something is new", async () => {
    const [run] = await su(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
       values ('k917-pages-test', $1, 'live', 'succeeded', 'test') returning id`,
      [core.jurisdictionId],
    );
    runId = run.id;
    await su(
      `select core.record_event($1, 'stage.changed', $2, current_date, '{"from":"introduced","to":"in_committee"}'::jsonb, $3)`,
      [hb1, "introduced>in_committee", runId],
    );
    const html = await render(owner, HOME);
    expect(html).toContain('<span class="hl">1 new action since you last looked</span>');
    expect(html).not.toContain('id="needs-attention"');
  });
});

describe("a review link on the bill page", () => {
  it("opens the workspace's own position against the newest version", async () => {
    const html = await bill(owner, { tab: "text", from: core.versionId, to: v3, review: "workspace" });
    expect(html).toContain(BANNER);
    expect(html).toContain("Reviewing position set on Original.");
    expect(html).toContain("Original to 2SHB.");
    expect(html).toContain("Mark position reviewed");
  });

  it("opens a client's, and compares with the newest version even from an older link", async () => {
    const html = await bill(owner, { tab: "text", from: core.versionId, to: v2, review: beta });
    expect(html).toContain("Reviewing position set on Original for Beta Water.");
    expect(html).toContain("Original to 2SHB.");
    const [r] = (await asOwner((tx) => staleReviews(tx, { billId: hb1 }))).filter((x) => x.clientId === beta);
    expect(html).toContain(`name="expectedUpdatedAt" value="${r!.setAt}"`);
    expect(reviewHref(slug, r!)).toBe(`/w/${slug}/bills/${hb1}?tab=text&from=${core.versionId}&to=${v3}&review=${beta}#diff`);
  });

  it("shows a guest their own client's banner without the button, and no other holder's", async () => {
    const own = await bill(guest, { tab: "text", review: acme });
    expect(own).toContain("Reviewing position set on Original for Acme Health.");
    expect(own).toContain("A workspace editor can mark it reviewed.");
    expect(own).not.toContain("Mark position reviewed");
    for (const other of [beta, "workspace"]) {
      const html = await bill(guest, { tab: "text", review: other });
      expect(html).not.toContain(BANNER);
      expect(html).not.toContain("Beta Water");
    }
  });

  it("shows a viewer the banner without the button", async () => {
    const html = await bill(viewer, { tab: "text", review: "workspace" });
    expect(html).toContain(BANNER);
    expect(html).not.toContain("Mark position reviewed");
  });

  it("shows no banner without a review, or for an unknown holder", async () => {
    for (const review of [null, "nobody", wsId]) {
      expect(await bill(owner, { tab: "text", ...(review ? { review } : {}) })).not.toContain(BANNER);
    }
  });

  it("marks only that holder reviewed, refuses a changed stamp, and then drops the banner", async () => {
    session.userId = owner.id;
    const setAt = (await asOwner((tx) => staleReviews(tx, { billId: hb1 }))).find((r) => r.clientId === acme)!.setAt;
    const form = (stamp: string) => {
      const f = new FormData();
      f.set("expectedUpdatedAt", stamp);
      f.set("seenVersionId", v3);
      return f;
    };
    // Without scripts each answer is a redirect back to the bill, with ?error= or ?done=.
    await expect(markReviewedAction(slug, hb1, acme, form("2020-01-01 00:00:00+00"))).rejects.toThrow(/error=/);
    expect(await bill(owner, { tab: "text", review: acme })).toContain(BANNER);
    await expect(markReviewedAction(slug, hb1, acme, form(setAt))).rejects.toThrow(/done=/);
    expect(await bill(owner, { tab: "text", review: acme })).not.toContain(BANNER);
    expect(await bill(owner, { tab: "text", review: beta })).toContain(BANNER);
  });

  // K-932: the newest version has no text yet, so the page compares an older pair.
  it("offers no sign-off while the newest version cannot be compared, and refuses a form naming none", async () => {
    const [v4] = await su(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v4', '3SHB', 4, 'https://example.test/hb1.pdf') returning id`,
      [hb1],
    );
    try {
      const html = await bill(owner, { tab: "text", review: beta });
      expect(html).toContain(BANNER);
      expect(html).toContain("The comparison is not available, so it cannot be marked reviewed here.");
      expect(html).not.toContain("Mark position reviewed");
      // The workspace's and Acme's cards keep their button; Beta's, under review here, has none.
      expect(html.split(">Mark reviewed<")).toHaveLength(3);

      session.userId = owner.id;
      const setAt = (await asOwner((tx) => staleReviews(tx, { billId: hb1 }))).find((r) => r.clientId === beta)!.setAt;
      const form = new FormData();
      form.set("expectedUpdatedAt", setAt);
      await expect(markReviewedAction(slug, hb1, beta, form)).rejects.toThrow(/error=A(\+|%20)newer/);
      expect((await asOwner((tx) => staleReviews(tx, { billId: hb1 }))).map((r) => r.clientId)).toContain(beta);
    } finally {
      await su("delete from core.bill_versions where id = $1", [v4.id]);
    }
  });
});

describe("lists past 50 rows", () => {
  // K-927: the attention list's rows put the bill link inside the row's text block.
  const items = (html: string) =>
    [...html.matchAll(/<li[^>]*><div class="row-list-main"><a [^>]*href="[^"]*\/bills\/[^"]*"[^>]*>(HB \d+)<\/a>/g)].map((m) => m[1]!);
  const numbers = Array.from({ length: EXTRA }, (_, i) => 101 + i);

  beforeAll(async () => {
    await su(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                               stage, introduced_on, content_hash, changed_at)
       select $1, $2, $3, 'HB', n, 'HB ' || n, 'Concerning bill ' || n, 'passed_origin', '2027-01-12', '\\x00', now()
         from unnest($4::int[]) n`,
      [core.jurisdictionId, sessionId, core.lower, numbers],
    );
    const list = await asOwner((tx) => createList(tx, "Many bills", null));
    await asOwner((tx) => addBills(tx, list, core.jurisdictionId, numbers.map((n) => `HB ${n}`).join(", ")));
  });

  it("pages every bill near a cutoff, and every one past it", async () => {
    for (const show of ["near", "missed"]) {
      if (show === "missed") await su("update core.session_cutoffs set cutoff_on = cutoff_on - 5 where session_id = $1", [sessionId]);
      const first = await render(owner, ATTENTION, { show });
      expect(first).toContain(`Bills 1 to 50 of ${EXTRA + 1}.`);
      expect(first).toContain(`href="/w/${slug}/attention?show=${show}&amp;page=2"`);
      const second = await render(owner, ATTENTION, { show, page: "2" });
      expect(second).toContain(`Bills 51 to 53 of ${EXTRA + 1}.`);
      const all = [...items(first), ...items(second)];
      expect(new Set(all).size).toBe(EXTRA + 1);
      expect(all).toHaveLength(EXTRA + 1);
      expect(first).toContain("Budget bills are exempt.");
      expect(first).toContain('<p class="source">As of ');
    }
  });

  it("lays each row out with its title and gives an editor, not a viewer or guest, Review position (K-927, K-946)", async () => {
    const reviews = await render(owner, ATTENTION, { show: "reviews" });
    expect(reviews).toContain('<ul class="row-list">');
    // K-946: the button opens the same comparison as the bill number beside it.
    const link = `<a href="/w/${slug}/bills/${hb1}?tab=text&amp;from=${core.versionId}&amp;to=${v3}&amp;review=`;
    expect(reviews).toContain(`${link}workspace#diff" class="btn small">Review position</a>`);
    expect(reviews).toContain(`${link}${beta}#diff" class="btn small">Review position</a>`);
    expect(reviews).not.toContain("#positions");
    const missed = await render(owner, ATTENTION, { show: "missed" });
    expect(missed).toContain('<ul class="row-list">');
    expect(missed).toContain(`<a href="/w/${slug}/bills/${hb1}#positions" class="btn small">Review position</a>`);
    expect(missed).toContain('<span class="row-list-title">Concerning bill 101</span>');
    for (const who of [viewer, guest]) {
      const html = await render(who, ATTENTION, { show: "missed" });
      expect(html).toContain('<ul class="row-list">');
      expect(html).not.toContain("Review position");
    }
    expect(await bill(owner, {})).toContain('<div class="ws-bill-card" id="positions">');
  });

  it("holds the reviews list to what a guest may see", async () => {
    const html = await render(guest, ATTENTION, { show: "reviews" });
    expect(html).toContain("No positions to review.");
    expect(html).not.toContain("Beta Water");
    expect(await render(owner, ATTENTION, { show: "reviews" })).toContain("Beta Water");
  });

  it("pages the uncovered bills behind the figure on Your alerts", async () => {
    const total = EXTRA + 1;
    const first = await render(owner, COVERAGE, { show: "uncovered" });
    expect(await render(owner, ALERTS)).toContain(
      `href="/w/${slug}/alerts/coverage?show=uncovered">${total} uncovered tracked bills</a>`,
    );
    expect(first).toContain(`Bills 1 to 50 of ${total}.`);
    expect(first).toContain(`href="/w/${slug}/alerts/coverage?show=uncovered&amp;page=2"`);
    const second = await render(owner, COVERAGE, { show: "uncovered", page: "2" });
    expect(second).toContain(`Bills 51 to 53 of ${total}.`);
    const seen = (html: string) => numbers.filter((n) => html.includes(`Concerning bill ${n}<`));
    expect(new Set([...seen(first), ...seen(second)]).size).toBe(EXTRA);
  });

  it("pages the failed deliveries, and a page past the end shows the last", async () => {
    const rule = await su(
      `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
       values ($1, $2, '{"bills":[]}', '{stage.changed}', 'email', 'instant') returning id`,
      [wsId, owner.id],
    );
    await su(
      `with k as (insert into core.event_keys (bill_id, type, dedupe_key)
                  select id, 'stage.changed', 'k917-pages' from core.bills where jurisdiction_id = $4 and base_number > 100 returning id)
       insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status, created_at)
       select $1, $2, $3, k.id, 'email', 'failed', now() from k`,
      [wsId, rule[0].id, owner.id, core.jurisdictionId],
    );
    const first = await render(owner, COVERAGE, { show: "issues" });
    expect(first).toContain(`Delivery issues 1 to 50 of ${EXTRA}.`);
    const last = await render(owner, COVERAGE, { show: "issues", page: "9" });
    expect(last).toContain(`Delivery issues 51 to 52 of ${EXTRA}.`);
    const seen = (html: string) => numbers.filter((n) => html.includes(`Alert history for HB ${n}<`));
    expect(new Set([...seen(first), ...seen(last)]).size).toBe(EXTRA);
  });
});
