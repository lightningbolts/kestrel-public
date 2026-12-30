// K-319 (decision 0392): the bill text and fiscal panels tell the truth, and every stored outside
// address is checked before it goes into a link or an image. A site Kestrel may not fetch, or a
// fetch that died, gets its final line from the server with the official link and asks for
// nothing; the first render of a wait only says Kestrel is checking; the text's source line gives
// its real read time; a fiscal office Kestrel never read is not said to have published nothing;
// the enrolled or enacted text sorts newest.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => {} }) }));

import { BillText } from "@/components/BillText";
import { FiscalNotes } from "@/components/FiscalNotes";
import { MemberCard, websiteOf } from "@/components/MemberCard";
import { OutLink } from "@/components/OutLink";
import { TextFetch } from "@/components/TextFetch";
import { BLOCKED_FISCAL, BLOCKED_TEXT_HOSTS, blockedTextUrl } from "@/lib/blockedSites";
import { fiscalEmpty, type FiscalPackage } from "@/lib/data/fiscalNotes";
import { requestText, textFinal } from "@/lib/data/textRequests";
import { billVersions, labelStage, orderVersions, pickVersion, waitingVersion, type Version } from "@/lib/data/versions";
import { safeExternalUrl } from "@/lib/url";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const OK_URL = "https://www.oklegislature.gov/cf_pdf/2025-26 INT/hB/HB1772 INT.PDF";
const OK_HREF = "https://www.oklegislature.gov/cf_pdf/2025-26%20INT/hB/HB1772%20INT.PDF";
const C1 = "Oklahoma&#x27;s legislative website restricts automated access, so Kestrel cannot load the text of HB 1772.";
const C2 = "Kestrel could not load the text of HB 1772 from the official site.";
const C3 = "Checking for the text of HB 1772.";
const FETCHING = "Kestrel is fetching the text";

const version = (over: Partial<Version>): Version => ({
  id: "00000000-0000-4000-8000-000000000001",
  label: "Introduced",
  note: null,
  versionDate: null,
  url: "https://example.test/a.pdf",
  pageCount: null,
  hasText: false,
  fromScan: false,
  ...over,
});

const source = (path: string) => readFileSync(join(__dirname, "..", path), "utf8");

describe("safeExternalUrl", () => {
  it("encodes spaces and keeps only http and https", () => {
    expect(safeExternalUrl(OK_URL)).toBe(OK_HREF);
    expect(safeExternalUrl("http://example.test/a b")).toBe("http://example.test/a%20b");
    expect(safeExternalUrl("  https://example.test/x  ")).toBe("https://example.test/x");
    expect(safeExternalUrl("javascript:alert(1)")).toBeNull();
    expect(safeExternalUrl("JavaScript:alert(1)")).toBeNull();
    expect(safeExternalUrl("data:text/html,<b>x</b>")).toBeNull();
    expect(safeExternalUrl("mailto:a@example.test")).toBeNull();
    expect(safeExternalUrl("/bills/wa")).toBeNull();
    expect(safeExternalUrl("example.test/a.pdf")).toBeNull();
    expect(safeExternalUrl("")).toBeNull();
    expect(safeExternalUrl(null)).toBeNull();
  });

  it("leaves out a link or image whose address is unsafe", () => {
    expect(renderToStaticMarkup(<OutLink href="javascript:alert(1)">x</OutLink>)).toBe("");
    expect(renderToStaticMarkup(<OutLink href={OK_URL}>x</OutLink>)).toContain(`href="${OK_HREF}"`);
    const bad = version({ url: "javascript:alert(1)", hasText: true, label: "Enrolled" });
    const html = renderToStaticMarkup(<BillText versions={[bad]} version={bad} text={null} />);
    expect(html).not.toContain("javascript:");
    expect(html).not.toContain("Official text</a>");
    const fiscal: FiscalPackage = {
      packageId: 1,
      status: "published",
      versionId: null,
      versionLabel: "Introduced",
      proposed: false,
      amendment: null,
      publishedOn: "2026-01-01",
      firstSeen: "2026-01-01",
      source: "tx-lbb",
      sourceUrl: "javascript:alert(1)",
      parseStatus: "link_only",
      adapter: null,
      asOf: null,
      notes: [],
    };
    const panel = renderToStaticMarkup(<FiscalNotes packages={[fiscal]} timeZone="America/Chicago" empty="none" fallback={null} />);
    expect(panel).not.toContain("javascript:");
  });

  it("is used for every stored outside address on the listed pages", () => {
    const pages = [
      "app/(public)/bills/[state]/[session]/[id]/page.tsx",
      "components/BillText.tsx",
      "components/TextFetch.tsx",
      "components/VersionDiff.tsx",
      "components/MemberCard.tsx",
      "app/(public)/people/[id]/page.tsx",
      "app/(public)/hearings/page.tsx",
      "app/(public)/civic/page.tsx",
      "app/(public)/executive-orders/[state]/[number]/page.tsx",
    ];
    for (const p of [...pages, "components/FiscalNotes.tsx"]) expect(source(p), p).toMatch(/safeExternalUrl\(|<OutLink /);
    // No stored address goes into an href or src unchecked.
    const raw =
      /<a[^>]*\shref=\{(v\.url|version\.url|first\.url|note\.sourceUrl|p\.sourceUrl|c\.sourceUrl|o\.sourceUrl|h\.agendaUrl|m\.contact\.contact_form)\}|src=\{m\.imageUrl\}/;
    for (const p of [...pages, "components/FiscalNotes.tsx"]) expect(source(p), p).not.toMatch(raw);
  });

  it("takes a member's website and contact form only when they are http or https", () => {
    const member = {
      links: [
        { url: "javascript:alert(1)", note: null },
        { url: "https://example.test/my site", note: null },
      ],
    } as unknown as Parameters<typeof websiteOf>[0];
    expect(websiteOf(member)).toBe("https://example.test/my%20site");
    expect(typeof MemberCard).toBe("function");
  });
});

describe("blocked sites", () => {
  it("lists Oklahoma for text and fiscal notes, California for text, in one place", () => {
    expect(BLOCKED_TEXT_HOSTS).toEqual(expect.arrayContaining(["leginfo.legislature.ca.gov", "www.oklegislature.gov", "oklegislature.gov"]));
    expect(BLOCKED_FISCAL).toEqual(["ok", "tn"]);
    expect(blockedTextUrl(OK_URL)).toBe(true);
    expect(blockedTextUrl("https://OKLEGISLATURE.gov/x.pdf")).toBe(true);
    expect(blockedTextUrl("https://www.okhouse.gov/x.pdf")).toBe(false);
  });

  it("stays in step with the worker's list", () => {
    const py = readFileSync(
      join(__dirname, "..", "..", "..", "services/ingest/src/kestrel_ingest/text/hosts.py"),
      "utf8",
    );
    for (const host of BLOCKED_TEXT_HOSTS) expect(py).toContain(`"${host}"`);
  });
});

describe("TextFetch", () => {
  it("first says it is checking, never that it is fetching", () => {
    const html = renderToStaticMarkup(
      <TextFetch versionId="00000000-0000-4000-8000-000000000001" label="Introduced" url={OK_URL} bill="HB 1772" state="Oklahoma" />,
    );
    expect(html).toContain(C3);
    expect(html).not.toContain(FETCHING);
    // Without JavaScript the box still links to the official text.
    expect(html).toContain(`href="${OK_HREF}"`);
  });

  it("gives a blocked site's final line at once, with the encoded link and no wait", () => {
    const html = renderToStaticMarkup(
      <TextFetch versionId="00000000-0000-4000-8000-000000000001" label="Introduced" url={OK_URL} bill="HB 1772" state="Oklahoma" final="blocked" />,
    );
    expect(html).toContain(C1);
    expect(html).toContain(`href="${OK_HREF}"`);
    expect(html).not.toContain(FETCHING);
    expect(html).not.toContain(C3);
    // The final line is not the wait, which is the only part that asks /api/text-request.
    expect(html).not.toContain("aria-live");
  });

  it("gives a dead fetch's final line", () => {
    const html = renderToStaticMarkup(
      <TextFetch versionId="00000000-0000-4000-8000-000000000001" label="Introduced" url="javascript:x" bill="HB 1772" state="Oklahoma" final="unavailable" />,
    );
    expect(html).toContain(C2);
    expect(html).not.toContain("javascript:");
    expect(html).not.toContain("aria-live");
  });
});

describe("fiscalEmpty", () => {
  const read = { asOf: "2026-11-30T12:00:00Z" };
  it("says an office published nothing only once Kestrel has read it", () => {
    expect(fiscalEmpty("us", "United States")).toBe("Kestrel has not loaded cost estimates from the Congressional Budget Office yet.");
    expect(fiscalEmpty("us", "United States", read)).toBe(
      "The Congressional Budget Office has not published a cost estimate for this bill.",
    );
    expect(fiscalEmpty("wa", "Washington")).toBe(
      "Kestrel has not loaded fiscal notes from Washington's Office of Financial Management (OFM) yet.",
    );
    expect(fiscalEmpty("tx", "Texas", read)).toBe("Texas's Legislative Budget Board (LBB) has not published a fiscal note for this bill.");
  });

  it("is the text page's line too, not Washington's for every state", () => {
    const page = source("app/(public)/bills/[state]/[session]/[id]/text/page.tsx");
    expect(page).toContain("fiscalEmpty(bill.abbr, bill.jurisdictionName, fiscal.read)");
    expect(page).not.toContain("Office of Financial Management");
  });
});

describe("version order", () => {
  it("names stages from labels", () => {
    expect(labelStage("Introduced in House")).toBe(0);
    expect(labelStage("Reported in Senate")).toBe(1);
    expect(labelStage("2SHB")).toBe(1);
    expect(labelStage("E2SSB")).toBe(2);
    expect(labelStage("Engrossed in House")).toBe(2);
    expect(labelStage("Enrolled Bill")).toBe(3);
    expect(labelStage("Public Law")).toBe(4);
    expect(labelStage("Chaptered")).toBe(4);
    expect(labelStage("House floor amendment 1")).toBeNull();
  });

  it("sorts an Enrolled version with no date newest, and the law after it", () => {
    // BILLSTATUS order after the U.S. adapter (congress/billstatus.py): dated versions by date,
    // the undated Enrolled Bill last, after Public Law.
    const listed = [
      { label: "Introduced in House", versionDate: "2025-07-14", ordinal: 1 },
      { label: "Engrossed in House", versionDate: "2025-09-03", ordinal: 2 },
      { label: "Received in Senate", versionDate: "2025-09-04", ordinal: 3 },
      { label: "Reported in Senate", versionDate: "2025-10-01", ordinal: 4 },
      { label: "Enrolled Bill", versionDate: null, ordinal: 5 },
    ];
    expect(orderVersions(listed).map((v) => v.label)).toEqual([
      "Introduced in House",
      "Engrossed in House",
      "Received in Senate",
      "Reported in Senate",
      "Enrolled Bill",
    ]);
    const withLaw = [
      ...listed.slice(0, 4),
      { label: "Public Law", versionDate: "2025-12-12", ordinal: 5 },
      { label: "Enrolled Bill", versionDate: null, ordinal: 6 },
    ];
    expect(orderVersions(withLaw).map((v) => v.label).slice(-2)).toEqual(["Enrolled Bill", "Public Law"]);
    const versions = orderVersions(
      listed.map((v, i) => ({ ...version({ id: `v${i}`, label: v.label, versionDate: v.versionDate, hasText: i === 4 }), ordinal: v.ordinal })),
    );
    expect(pickVersion(versions)?.label).toBe("Enrolled Bill");
    expect(waitingVersion(versions)).toBeNull();
  });

  it("keeps a source's order when the labels name no stage", () => {
    const listed = [
      { label: "HB 5348", versionDate: "2026-01-10", ordinal: 1 },
      { label: "House floor amendment 1", versionDate: null, ordinal: 2 },
      { label: "Committee Substitute", versionDate: "2026-02-01", ordinal: 3 },
    ];
    expect(orderVersions(listed).map((v) => v.ordinal)).toEqual([1, 2, 3]);
  });
});

describe("on the database", () => {
  const t = tag();
  let core: Core;
  let c: Client;
  let web: Client;
  let runId: string;
  const ids: Record<string, string> = {};

  beforeAll(async () => {
    core = await makeCore(t);
    c = await admin();
    web = await webClient();
    const bill = core.bills[0]!.id;
    const rows: [string, string, boolean, string | null][] = [
      ["Oklahoma", OK_URL, false, null],
      ["Dead", `https://k319-${t}.example.test/dead.pdf`, false, null],
      ["Read", `https://k319-${t}.example.test/read.pdf`, true, "2026-01-05"],
      ["Enrolled", `https://k319-${t}.example.test/enr.pdf`, false, null],
    ];
    for (const [i, [label, url, text, date]] of rows.entries()) {
      const r = await c.query<{ id: string }>(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url,
                                         text_sha256, text_object_key, version_date)
         values ($1, $2, $3, $4, $5, $6, $7, $8) returning id`,
        [bill, `k319-${t}-${i}`, label, 40 + i, url, text ? "\\x00" : null, text ? `text/${t}-${i}.txt` : null, date],
      );
      ids[label] = r.rows[0]!.id;
    }
    runId = (
      await c.query<{ id: string }>(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
         values ('bill-text', null, 'live', 'succeeded', 'k319-test') returning id`,
      )
    ).rows[0]!.id;
    await c.query(
      `insert into ingest.raw_objects (run_id, source, url, fetched_at, http_status, media_type, bytes, sha256, object_key)
       values ($1, 'bill-text', $2, '2026-11-29T18:00:00Z', 200, 'application/pdf', 1, '\\x00', 'raw/k319')`,
      [runId, rows[2]![1]],
    );
    await c.query(
      `insert into ingest.jobs (kind, payload, dedupe_key, status, last_error) values ('fetch_text', $1, $2, 'dead', 'RuntimeError: HTTP 404')`,
      [JSON.stringify({ version_id: ids["Dead"] }), `fetch_text:${ids["Dead"]}`],
    );
  });

  afterAll(async () => {
    await c.query("delete from ingest.jobs where dedupe_key like any($1)", [Object.values(ids).map((id) => `%${id}`)]);
    await c.query("delete from ingest.raw_objects where run_id = $1", [runId]);
    await c.query("delete from ingest.runs where id = $1", [runId]);
    await web.end();
    await c.end();
    await cleanup(t);
  });

  async function asWeb<T>(fn: (client: Client) => Promise<T>): Promise<T> {
    await web.query("begin");
    try {
      return await fn(web);
    } finally {
      await web.query("commit");
    }
  }

  const jobCount = async (id: string) =>
    Number((await c.query("select count(*) from ingest.jobs where dedupe_key like $1", [`%${id}`])).rows[0].count);

  it("decides a blocked site on the server and queues nothing", async () => {
    const id = ids["Oklahoma"]!;
    expect(await asWeb((w) => textFinal(w, id))).toBe("blocked");
    expect((await asWeb((w) => requestText(w, id))).state).toBe("blocked");
    expect(await jobCount(id)).toBe(0);
    const versions = await asWeb((w) => billVersions({ client: w }, core.bills[0]!.id));
    const ok = versions.find((v) => v.id === id)!;
    const html = renderToStaticMarkup(
      <BillText versions={[ok]} version={null} text={null} fetching={ok} final="blocked" bill="HB 1772" state="Oklahoma" />,
    );
    expect(html).toContain(C1);
    expect(html).toContain(`href="${OK_HREF}"`);
    expect(html).not.toContain(FETCHING);
  });

  it("gives a version whose newest fetch died its final line", async () => {
    expect(await asWeb((w) => textFinal(w, ids["Dead"]!))).toBe("unavailable");
    expect(await asWeb((w) => textFinal(w, ids["Enrolled"]!))).toBeNull();
    expect(await asWeb((w) => textFinal(w, ids["Read"]!))).toBeNull();
  });

  it("gives the text's real read time to the source line", async () => {
    const versions = await asWeb((w) => billVersions({ client: w }, core.bills[0]!.id));
    const read = versions.find((v) => v.id === ids["Read"])!;
    expect(read.readAt).not.toBeNull();
    expect(new Date(read.readAt!).toISOString()).toBe("2026-11-29T18:00:00.000Z");
    const html = renderToStaticMarkup(
      <BillText versions={versions} version={read} text={null} timeZone="America/Chicago" />,
    );
    expect(html).not.toContain("not recorded");
    // The undated Enrolled version sorts after the dated ones.
    expect(versions[versions.length - 1]!.id).toBe(ids["Enrolled"]);
  });

  it("is wired into the text page before the wait is drawn", () => {
    const page = source("app/(public)/bills/[state]/[session]/[id]/text/page.tsx");
    expect(page).toContain("loadTextFinal(bill.id, fetching.id)");
    expect(page).toContain("final={final}");
  });
});
