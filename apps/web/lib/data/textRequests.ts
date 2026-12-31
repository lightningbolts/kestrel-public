// Readers' text requests (decision 0221). When the bill text page shows a version that has no text
// yet, the browser asks POST /api/text-request to fetch it. The web app queues one `text_request`
// job, as it already queues comparison and report jobs (the web role may insert into ingest.jobs
// and nothing else there), and the worker's request runner (kestrel_ingest.text.requests) turns it
// into a priority-1 fetch within a minute. The job is deduplicated while it is open, so one
// version holds at most one request however many readers open it.
import type { ClientBase } from "pg";

import { BLOCKED_TEXT_HOSTS, blockedTextUrl } from "@/lib/workspace-slots/server";

/**
 * Sites whose text Kestrel does not fetch: a bot challenge on every request, or a robots.txt that
 * disallows us (lib/blockedSites.ts, decision 0392). The page links to the official text and
 * queues nothing.
 */
export const TEXT_UNREACHABLE_HOSTS: readonly string[] = BLOCKED_TEXT_HOSTS;

export const unreachableText = blockedTextUrl;

/**
 * The words the worker writes in a fetch job's last error when the site did not answer at all: the
 * connection timed out or was refused (decision 0293). Keep in step with NO_ANSWER in
 * services/ingest/src/kestrel_ingest/text/hosts.py. NO_ANSWER_ERROR also matches the errors the
 * worker wrote for such a fetch before it used these words.
 */
export const NO_ANSWER = "site not answering";
export const NO_ANSWER_ERROR = `(${NO_ANSWER}|^URLError: <urlopen error (timed out|\\[Errno)|^(TimeoutError|ConnectionRefusedError|ConnectionResetError|ConnectionError|RemoteDisconnected)\\M)`;

/**
 * What the page tells the reader about a version's text. "not_answering": the official site did
 * not answer Kestrel's last fetch, so the page stops waiting and links to the official document.
 * "blocked": the site restricts automated access, so Kestrel never fetches it (decision 0392).
 */
export type TextState = "ready" | "waiting" | "unavailable" | "not_answering" | "blocked";

/** A final answer about a version's text: the page says it at once and asks the worker for nothing. */
export type TextFinal = "blocked" | "unavailable" | "not_answering";

export type TextRequest = { state: TextState; billId: string | null };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Ask for one version's text. Returns "ready" when it is stored, "unavailable" for an unknown or
 * removed version or one on a site Kestrel cannot read, "not_answering" when the official site did
 * not answer the version's last fetch (decision 0293), else queues the request (once) and returns
 * "waiting". One primary-key read and at most one insert.
 */
type VersionJobs = {
  billId: string;
  url: string | null;
  hasText: boolean;
  removed: boolean;
  open: boolean;
  openSilent: boolean;
  deadSilent: boolean | null;
};

/** One version's text and its fetch_text jobs: one primary-key read and two index reads. */
async function versionJobs(client: ClientBase, versionId: string): Promise<VersionJobs | null> {
  const { rows } = await client.query<VersionJobs>(
    `select v.bill_id as "billId", v.url, v.text_object_key is not null as "hasText",
            v.removed_at is not null as removed,
            o.id is not null as open, coalesce(o.last_error ~ $2, false) as "openSilent",
            (select coalesce(d.last_error ~ $2, false) from ingest.jobs d
              where d.kind = 'fetch_text' and d.dedupe_key = 'fetch_text:' || v.id
                and d.status = 'dead' order by d.id desc limit 1) as "deadSilent"
       from core.bill_versions v
       left join ingest.jobs o on o.kind = 'fetch_text' and o.dedupe_key = 'fetch_text:' || v.id
                              and o.status in ('pending', 'running')
      where v.id = $1`,
    [versionId, NO_ANSWER_ERROR],
  );
  return rows[0] ?? null;
}

/**
 * The final answer for a version with no text, or null while a fetch may still bring it (decisions
 * 0221, 0293 and 0392): "blocked" on a site Kestrel does not fetch, "not_answering" when the
 * official site did not answer the last fetch, "unavailable" when the fetch failed for good (only
 * the backlog's --retry-dead tries it again) or the version has no address.
 */
function finalOf(v: VersionJobs): TextFinal | null {
  if (v.removed || !v.url) return "unavailable";
  if (blockedTextUrl(v.url)) return "blocked";
  // The site did not answer the last fetch: the worker tries again on its own (decision 0293).
  if (v.openSilent || (!v.open && v.deadSilent)) return "not_answering";
  if (!v.open && v.deadSilent === false) return "unavailable";
  return null;
}

/**
 * What the text page says about a version before it draws the wait (decision 0392): its final
 * answer, or null when the version has text or a fetch may still bring it. Reads only; the browser
 * asks for the fetch (requestText), so a crawler queues nothing.
 */
export async function textFinal(client: ClientBase, id: string): Promise<TextFinal | null> {
  if (!UUID.test(id)) return "unavailable";
  const v = await versionJobs(client, id.toLowerCase());
  if (!v) return "unavailable";
  return v.hasText && !v.removed ? null : finalOf(v);
}

/**
 * Ask for one version's text. Returns "ready" when it is stored, "unavailable" for an unknown or
 * removed version, "blocked" for one on a site Kestrel does not fetch, "not_answering" when the
 * official site did not answer the version's last fetch (decision 0293), else queues the request
 * (once) and returns "waiting". One primary-key read and at most one insert.
 */
export async function requestText(client: ClientBase, id: string): Promise<TextRequest> {
  if (!UUID.test(id)) return { state: "unavailable", billId: null };
  // One spelling per version, so the dedupe key holds one request however the id was written.
  const versionId = id.toLowerCase();
  const v = await versionJobs(client, versionId);
  if (!v || v.removed || !v.url) return { state: "unavailable", billId: v?.billId ?? null };
  if (v.hasText) return { state: "ready", billId: v.billId };
  const final = finalOf(v);
  if (final) return { state: final, billId: v.billId };
  await client.query(
    `insert into ingest.jobs (kind, payload, dedupe_key, priority)
     values ('text_request', $1, $2, 1) on conflict do nothing`,
    [JSON.stringify({ version_id: versionId }), `text_request:${versionId}`],
  );
  return { state: "waiting", billId: v.billId };
}

export type DiffRequest = { state: TextState; billId: string | null };

/**
 * Ask for the comparison of two versions of one bill (decision 0221): "ready" when it is stored,
 * "unavailable" when the two are not versions of one bill with text or either was read by OCR
 * (decision 0103), else queues one `diff_versions` job (once, deduplicated with the workspace's
 * requests) and returns "waiting". The worker computes the diff, never the request (rule 24).
 */
export async function requestDiffPair(client: ClientBase, a: string, b: string): Promise<DiffRequest> {
  if (!UUID.test(a) || !UUID.test(b)) return { state: "unavailable", billId: null };
  const fromId = a.toLowerCase();
  const toId = b.toLowerCase();
  if (fromId === toId) return { state: "unavailable", billId: null };
  const { rows } = await client.query<{ billId: string; usable: boolean; stored: boolean }>(
    `select f.bill_id as "billId",
            f.text_object_key is not null and t.text_object_key is not null
              and not (f.text_from_ocr or t.text_from_ocr) as usable,
            exists (select 1 from core.bill_version_diffs d
                     where d.from_version_id = f.id and d.to_version_id = t.id) as stored
       from core.bill_versions f
       join core.bill_versions t on t.bill_id = f.bill_id and t.id = $2 and t.removed_at is null
      where f.id = $1 and f.removed_at is null`,
    [fromId, toId],
  );
  const r = rows[0];
  if (!r) return { state: "unavailable", billId: null };
  if (r.stored) return { state: "ready", billId: r.billId };
  if (!r.usable) return { state: "unavailable", billId: r.billId };
  const key = `diff_versions:${fromId}:${toId}`;
  const queued = await client.query(
    `insert into ingest.jobs (kind, payload, dedupe_key, priority)
     values ('diff_versions', $1, $2, 1) on conflict do nothing`,
    [JSON.stringify({ from: fromId, to: toId }), key],
  );
  if (queued.rowCount === 0) {
    // A workspace queued this pair first, at a lower priority. The web role cannot change a job, so
    // it asks the request runner to raise it (decision 0221), once while the request is open.
    await client.query(
      `insert into ingest.jobs (kind, payload, dedupe_key, priority)
       select 'text_request', $1, $2, 1
        where exists (select 1 from ingest.jobs where kind = 'diff_versions' and dedupe_key = $3
                       and status = 'pending' and priority > 1)
       on conflict do nothing`,
      [JSON.stringify({ from: fromId, to: toId }), `text_request:diff:${fromId}:${toId}`, key],
    );
  }
  return { state: "waiting", billId: r.billId };
}
