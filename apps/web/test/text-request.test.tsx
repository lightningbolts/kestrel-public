// K-165 (decision 0221): a reader's request for a version's text or a comparison. The web role queues
// one deduplicated job in ingest.jobs and writes nothing in core (rule 2); the worker does the rest.
// The text page names the version to wait for and offers "Compare with" the other versions.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => {} }) }));

import { BillText, compareChoices } from "@/components/BillText";
import { VersionDiff } from "@/components/VersionDiff";
import { requestDiffPair, requestText, unreachableText } from "@/lib/data/textRequests";
import { waitingVersion, type Version } from "@/lib/data/versions";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
let web: Client;
const ids: Record<string, string> = {};

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  web = await webClient();
  const bill = core.bills[0]!.id;
  const rows: [string, string, boolean, boolean][] = [
    ["Original", "https://example.test/o.pdf", true, false],
    ["Substitute", "https://example.test/s.pdf", true, false],
    ["Scan", "https://example.test/scan.pdf", true, true],
    ["Engrossed", "https://example.test/e.pdf", false, false],
    ["California", "https://leginfo.legislature.ca.gov/x.pdf", false, false],
    ["Silent", "https://silent.example.test/s.pdf", false, false],
    ["Legacy", "https://silent.example.test/l.pdf", false, false],
  ];
  for (const [i, [label, url, text, ocr]] of rows.entries()) {
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url,
                                       text_sha256, text_object_key, text_from_ocr)
       values ($1, $2, $3, $4, $5, $6, $7, $8) returning id`,
      [bill, `tr-${t}-${i}`, label, 20 + i, url, text ? "\\x00" : null, text ? `text/${t}-${i}.txt` : null, ocr],
    );
    ids[label] = r.rows[0]!.id;
  }
});

afterAll(async () => {
  await c.query("delete from ingest.jobs where payload ->> 'version_id' = any($1) or payload ->> 'to' = any($1)", [
    Object.values(ids),
  ]);
  await web.end();
  await c.end();
  await cleanup(t);
});

async function asWeb<T>(fn: (client: Client) => Promise<T>): Promise<T> {
  await web.query("begin");
  try {
    const out = await fn(web);
    await web.query("commit");
    return out;
  } catch (e) {
    await web.query("rollback");
    throw e;
  }
}

const jobs = async (key: string) =>
  (await c.query<{ kind: string; priority: number }>("select kind, priority from ingest.jobs where dedupe_key = $1", [key]))
    .rows;

describe("text requests", () => {
  it("queues one text_request for a version with no text, however often it is asked", async () => {
    const id = ids["Engrossed"]!;
    expect((await asWeb((w) => requestText(w, id))).state).toBe("waiting");
    expect((await asWeb((w) => requestText(w, id))).state).toBe("waiting");
    expect(await jobs(`text_request:${id}`)).toEqual([{ kind: "text_request", priority: 1 }]);
  });

  it("keys a request by the id in lower case, and gives up on a version whose fetch died", async () => {
    const id = ids["Engrossed"]!;
    expect((await asWeb((w) => requestText(w, id.toUpperCase()))).state).toBe("waiting");
    expect(await jobs(`text_request:${id}`)).toEqual([{ kind: "text_request", priority: 1 }]);
    await c.query(
      `insert into ingest.jobs (kind, payload, dedupe_key, status) values ('fetch_text', $1, $2, 'dead')`,
      [JSON.stringify({ version_id: id }), `fetch_text:${id}`],
    );
    expect((await asWeb((w) => requestText(w, id))).state).toBe("unavailable");
  });

  it("says the official site is not answering when the last fetch got no answer (decision 0293)", async () => {
    const id = ids["Silent"]!;
    const key = `fetch_text:${id}`;
    const payload = JSON.stringify({ version_id: id });
    // A retry is pending after a fetch that timed out: the page stops waiting and queues nothing.
    await c.query(
      `insert into ingest.jobs (kind, payload, dedupe_key, attempts, last_error)
       values ('fetch_text', $1, $2, 1, 'SiteNotAnswering: https://silent.example.test/s.pdf: site not answering (URLError: <urlopen error timed out>)')`,
      [payload, key],
    );
    expect((await asWeb((w) => requestText(w, id))).state).toBe("not_answering");
    expect(await jobs(`text_request:${id}`)).toEqual([]);
    // The job died on its second try: still not answering, not "unavailable".
    await c.query("update ingest.jobs set status = 'dead', last_error = 'PermanentJobError: ' || last_error where dedupe_key = $1", [key]);
    expect((await asWeb((w) => requestText(w, id))).state).toBe("not_answering");
    // A job held because another fetch from the site got no answer.
    await c.query("delete from ingest.jobs where dedupe_key = $1", [key]);
    await c.query(
      `insert into ingest.jobs (kind, payload, dedupe_key, last_error)
       values ('fetch_text', $1, $2, 'site not answering: held for 60 minutes after a fetch from silent.example.test got no answer')`,
      [payload, key],
    );
    expect((await asWeb((w) => requestText(w, id))).state).toBe("not_answering");
    // A fetch that died before the worker used these words.
    const legacy = ids["Legacy"]!;
    await c.query(
      `insert into ingest.jobs (kind, payload, dedupe_key, status, last_error)
       values ('fetch_text', $1, $2, 'dead', 'URLError: <urlopen error timed out>')`,
      [JSON.stringify({ version_id: legacy }), `fetch_text:${legacy}`],
    );
    expect((await asWeb((w) => requestText(w, legacy))).state).toBe("not_answering");
    await c.query("update ingest.jobs set last_error = 'RuntimeError: HTTP 404' where dedupe_key = $1", [`fetch_text:${legacy}`]);
    expect((await asWeb((w) => requestText(w, legacy))).state).toBe("unavailable");
  });

  it("answers ready for stored text and unavailable for a blocked site or a bad id", async () => {
    expect((await asWeb((w) => requestText(w, ids["Original"]!))).state).toBe("ready");
    // K-319: a site Kestrel does not fetch answers "blocked", so the page can say why (decision 0392).
    expect((await asWeb((w) => requestText(w, ids["California"]!))).state).toBe("blocked");
    expect(await jobs(`text_request:${ids["California"]}`)).toEqual([]);
    expect((await asWeb((w) => requestText(w, "not-a-uuid"))).state).toBe("unavailable");
    expect(unreachableText("https://LEGINFO.legislature.ca.gov/a")).toBe(true);
    expect(unreachableText("https://example.test/a")).toBe(false);
  });

  it("queues a comparison at priority 1 and reads it once stored", async () => {
    const [from, to] = [ids["Original"]!, ids["Substitute"]!];
    expect((await asWeb((w) => requestDiffPair(w, from, to))).state).toBe("waiting");
    expect(await jobs(`diff_versions:${from}:${to}`)).toEqual([{ kind: "diff_versions", priority: 1 }]);
    await c.query(
      `insert into core.bill_version_diffs (from_version_id, to_version_id, diff_version, words_added, words_removed, hunks)
       values ($1, $2, 't', 1, 0, '[]')`,
      [from, to],
    );
    expect((await asWeb((w) => requestDiffPair(w, from, to))).state).toBe("ready");
  });

  it("asks the runner to raise a comparison a workspace queued first", async () => {
    const [from, to] = [ids["Substitute"]!, ids["Original"]!];
    await c.query(
      `insert into ingest.jobs (kind, payload, dedupe_key, priority) values ('diff_versions', $1, $2, 3)`,
      [JSON.stringify({ from, to }), `diff_versions:${from}:${to}`],
    );
    expect((await asWeb((w) => requestDiffPair(w, from.toUpperCase(), to))).state).toBe("waiting");
    expect(await jobs(`diff_versions:${from}:${to}`)).toEqual([{ kind: "diff_versions", priority: 3 }]);
    expect(await jobs(`text_request:diff:${from}:${to}`)).toEqual([{ kind: "text_request", priority: 1 }]);
  });

  it("never compares a scan or a version without text", async () => {
    const o = ids["Original"]!;
    expect((await asWeb((w) => requestDiffPair(w, o, ids["Scan"]!))).state).toBe("unavailable");
    expect((await asWeb((w) => requestDiffPair(w, o, ids["Engrossed"]!))).state).toBe("unavailable");
    expect((await asWeb((w) => requestDiffPair(w, o, o))).state).toBe("unavailable");
  });

  it("writes nothing in core as the web role", async () => {
    await expect(
      asWeb((w) => w.query("update core.bill_versions set url = url where id = $1", [ids["Original"]])),
    ).rejects.toThrow();
  });
});

const v = (id: string, label: string, hasText: boolean, fromScan = false): Version => ({
  id,
  label,
  note: null,
  versionDate: null,
  url: `https://example.test/${id}.pdf`,
  pageCount: null,
  hasText,
  fromScan,
});

describe("the text page", () => {
  const versions = [v("a", "Original", true), v("b", "Substitute", true), v("s", "Scan", true, true), v("c", "Engrossed", false)];

  it("waits for the named version, or the newest when it has no text", () => {
    expect(waitingVersion(versions, "c")?.id).toBe("c");
    expect(waitingVersion(versions, "a")).toBeNull();
    expect(waitingVersion(versions, null)?.id).toBe("c");
    expect(waitingVersion(versions.slice(0, 2), null)).toBeNull();
  });

  // K-319: the first render says Kestrel is checking; "fetching" waits for the route (decision 0392).
  it("says it is checking for the text and links to the official text", () => {
    const html = renderToStaticMarkup(
      <BillText versions={versions} version={versions[1]!} text={null} fetching={versions[3]!} compareHref="/t" />,
    );
    expect(html).toContain("Checking for the text of Engrossed.");
    expect(html).not.toContain("Kestrel is fetching");
    expect(html).toContain('href="https://example.test/c.pdf"');
  });

  it("offers Compare with the other versions with text, never a scan", () => {
    expect(compareChoices(versions, versions[1]!).map((x) => x.id)).toEqual(["a"]);
    expect(compareChoices(versions, versions[2]!)).toEqual([]);
    const html = renderToStaticMarkup(
      <BillText versions={versions} version={versions[1]!} text={null} compareHref="/bills/x/text" />,
    );
    expect(html).toContain("Compare with");
    expect(html).toContain('action="/bills/x/text#diff"');
    expect(html).toContain('name="to" value="b"');
  });

  it("asks the worker for a picked pair with no stored diff", () => {
    const three = [v("a", "Original", true), v("b", "Substitute", true), v("d", "Second", true)];
    const html = renderToStaticMarkup(
      <VersionDiff href="/t" versions={three} pair={[three[0]!, three[2]!]} diff={null} summaries={[]} queued={false} ask stored={[]} />,
    );
    // The first render is the asking line (K-344, P1); the waiting line follows the server's answer.
    expect(html).toContain("Checking for a comparison of Original to Second.");
    expect(html).toContain("Compare from");
    const kept = renderToStaticMarkup(
      <VersionDiff href="/t" versions={three} pair={[three[0]!, three[2]!]} diff={null} summaries={[]} queued={false} ask stored={[]} keep={{ version: "Second" }} />,
    );
    expect(kept).toContain('<input type="hidden" name="version" value="Second"/>');
    const plain = renderToStaticMarkup(
      <VersionDiff href="/t" versions={three} pair={[three[0]!, three[2]!]} diff={null} summaries={[]} queued={false} stored={[]} />,
    );
    expect(plain).toContain("No comparison of Original to Second is available yet");
  });
});
