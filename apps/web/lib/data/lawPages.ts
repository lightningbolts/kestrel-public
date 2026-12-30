// What the public law pages read (K-1052, decision 0920). Crawlers open about 270,000 law pages a
// day, and the code behind them changes a few times a year, so each page's reads are kept
// (lib/kept.ts) under the version of the data they came from, and a repeat view reads no page data
// from the database.
//
// The versions come from one small shared read per code (`lawHead`), at most ten minutes old:
// - `text`: the newest finished run of the code's loader that changed anything. Washington's and the
//   United States' codes are read each Sunday, and most weeks change little or nothing. The daily
//   links step rewrites core.statute_codes.loaded_at every time, so that time is no version.
// - `activity`: when each session's bill counts were computed and how many there are, so a count
//   that was removed is seen too.
// - `bills`: which of the legislature's bills are removed, and when the daily restage last moved one.
// - `rules`: when the rules and filings that name a statute were last read.
// Everything here is the same for every reader; the page adds a signed-in reader's own overlay.
import type { ClientBase } from "pg";
import { publicConnection, sharedRead, type PublicConnection } from "@/lib/cache";
import { canKeep, kept, lookUp, type Found, type KeptOptions, type KeptValues, type Key, type Kind } from "@/lib/kept";
import { perRequest } from "@/lib/requestCache";
import { loadStatuteRules, readTimes, type RuleReads } from "@/lib/data/rules";
import {
  citeInAddress,
  citeParamFor,
  codeBillsStamp,
  codeFor,
  codeRead,
  listedBillsStamp,
  ownLinksStamp,
  resolveCite,
  statuteBills,
  statuteChildren,
  statuteCitedBy,
  statuteCites,
  statuteNode,
  statuteReferenceEdges,
  statuteSessions,
  statuteSubtree,
  statuteText,
  type Code,
  type Read,
  type ReferenceEdge,
  type StatuteBillsQuery,
  type StatuteNode,
  type StatuteSessionRow,
} from "@/lib/data/statutes";
import { loadCodes } from "@/lib/data/statuteCodes";
import { PAGE_SIZE } from "@/lib/paging";
import { pickStatuteSession, WEB_BILL_CAP, type StatuteView } from "@/lib/statutes/views";

const BILL_LIMIT = 200;
const SUBTREE_LIMIT = 700;
const EDGE_LIMIT = 500;
/** How long a page's bills are served before a one-row check that none has changed. */
const BILLS_CHECK = 300;
/**
 * The oldest bill list served for a part with others under it, and for the code's page. Their check
 * reads the listed bills, not every link under the part. A link that changed while no count did
 * (another kind, or a bill's text replaced) shows within a day.
 */
const LISTED_MAX_AGE = 24 * 60 * 60;

type LawHead = {
  sessions: StatuteSessionRow[];
  /** By session id: when its bill counts were computed, and how many there are. */
  activity: Record<string, { at: Date | null; rows: number }>;
  read: Read;
  /** The newest finished run that changed the code, or failed: it may have written before it stopped. */
  loadedAt: Date | null;
  rules: RuleReads;
  bills: string;
};

/**
 * What a loader's run counts besides its writes (kestrel_ingest.statutes). A run with only these
 * changed nothing. Any other counter, a new one included, counts as a change: the worst a name
 * missing here can do is one more read of each page.
 */
const NOT_WRITES = [
  "fetched", "fetched_bytes", "reused", "listed", "heading_files", "files_deferred", "files_unchanged",
  "nodes_unchanged", "statutes_unchanged", "rcw_published", "release_point", "titles_deferred", "titles_read",
  "titles_skipped", "titles_unchanged", "units_fallback", "units_planned", "units_unchanged", "walk_complete",
  "walk_skipped",
];

async function readHead(client: ClientBase, code: Code): Promise<LawHead> {
  const [sessions, activity, read, loaded, rules, bills] = await Promise.all([
    statuteSessions(client, code),
    client.query<{ id: string; at: Date | null; rows: number }>(
      `select session_id as id, max(computed_at) as at, count(*)::int as rows
         from core.statute_activity where jurisdiction_id = $1 group by session_id order by session_id`,
      [code.jurisdictionId],
    ),
    codeRead(client, code),
    client.query<{ at: Date | null }>(
      `select max(finished_at) as at from ingest.runs
        where adapter = $1 and jurisdiction_id = $2
          and (status <> 'succeeded'
               or exists (select from jsonb_each_text(counts) c(name, n) where c.name <> all($3::text[]) and c.n <> '0'))`,
      [code.source, code.jurisdictionId, NOT_WRITES],
    ),
    readTimes(client, code.jurisdictionId, code.abbr, null),
    // Stamps are for the store: with none, nothing asks for them.
    canKeep() ? codeBillsStamp(client, code) : "",
  ]);
  return {
    sessions,
    activity: Object.fromEntries(activity.rows.map(({ id, at, rows }) => [id, { at, rows }])),
    read,
    loadedAt: loaded.rows[0]?.at ?? null,
    rules,
    bills,
  };
}

const headOf = (code: Code, on: PublicConnection) =>
  sharedRead(["law-head-1", code.abbr], (client) => readHead(client, code), { on, ttl: 300, stale: 600 });

/** The versions a code's entries are kept under. */
function versions(head: LawHead, sessionId: string | null) {
  const text = head.loadedAt?.toISOString() ?? "";
  const session = sessionId ? head.activity[sessionId] : undefined;
  return {
    text,
    tree: JSON.stringify([text, sessionId, session ?? null]),
    links: JSON.stringify([text, sessionId, head.activity, head.rules]),
    lists: JSON.stringify([text, sessionId, head.activity, head.rules, head.bills]),
  };
}

/**
 * The session in a key. A page opened with none named is kept under "", so its entries can be looked
 * up before the code's newest session is known; which session that was is in the version.
 */
const sessionKey = (requested: string | null, session: StatuteSessionRow | null | undefined) =>
  requested === null ? "" : (session?.identifier ?? "");
type LawOptions<T> = Pick<KeptOptions<T>, "keep" | "maxAge"> & { recheck?: { was: (value: T) => string; is: (client: ClientBase, value: T) => Promise<string> } };

/** Kept on a Worker; elsewhere the shared cache, as every page did before. */
function keep<K extends Kind>(
  where: Key<K> | Found<K>,
  version: string,
  on: PublicConnection,
  read: (client: ClientBase) => Promise<KeptValues[K]>,
  options: LawOptions<KeptValues[K]> = {},
): Promise<KeptValues[K]> {
  const key = "entry" in where ? where.key : where;
  if (!canKeep()) return sharedRead([...key, version], read, { on, keep: options.keep });
  const { recheck } = options;
  return kept(where, {
    version,
    read: () => on.use(read),
    keep: options.keep,
    maxAge: options.maxAge,
    recheck: recheck && { after: BILLS_CHECK, was: recheck.was, is: (value) => on.use((client) => recheck.is(client, value)) },
    staleOnError: true,
  });
}

/**
 * Reads asked for while the connection is busy or opening go out together, in one transaction. A
 * failed statement ends its transaction, so if one of them fails, each unanswered read is asked
 * alone and only the one at fault fails.
 */
export function together(on: PublicConnection): PublicConnection {
  type Ask = { read: (client: ClientBase) => Promise<unknown>; done: (value: unknown) => void; fail: (error: unknown) => void };
  let waiting: Ask[] = [];
  const send = async () => {
    let asks: Ask[] = [];
    let answers: PromiseSettledResult<unknown>[] = [];
    try {
      await on.use(async (client) => {
        asks = waiting;
        waiting = [];
        answers = await Promise.allSettled(asks.map((ask) => ask.read(client)));
        const failed = answers.find((answer) => answer.status === "rejected");
        if (failed) throw failed.reason;
      });
    } catch (error) {
      if (asks.length === 0) [asks, waiting] = [waiting, []]; // the connection did not open
      if (asks.length <= 1 || answers.length === 0) return asks.forEach((ask) => ask.fail(error));
    }
    for (const [i, ask] of asks.entries()) {
      const answer = answers[i]!;
      if (answer.status === "fulfilled") ask.done(answer.value);
      else on.use(ask.read).then(ask.done, ask.fail);
    }
  };
  return {
    use: <T>(read: (client: ClientBase) => Promise<T>) =>
      new Promise<T>((done, fail) => {
        waiting.push({ read, done: done as (value: unknown) => void, fail });
        if (waiting.length === 1) void send();
      }),
    close: () => on.close(),
  };
}

/** One page's connection: opened by its first miss, and each read sees one moment of the database. */
async function onePage<T>(work: (on: PublicConnection) => Promise<T>): Promise<T> {
  const on = together(publicConnection({ pipeline: true, snapshot: true }));
  try {
    return await work(on);
  } finally {
    await on.close();
  }
}

/** The stamp of a page's lists of bills, for a part with others under it and for the code's page. */
const listsStamp = (client: ClientBase, code: Code, lists: readonly StatuteBillsQuery[]): Promise<string> =>
  listedBillsStamp(
    client,
    code,
    [...new Set(lists.flatMap((list) => list.rows.map((bill) => bill.billId)))].sort(),
    lists.some((list) => list.total > list.rows.length),
  );

export type LawTree = {
  children: Awaited<ReturnType<typeof statuteChildren>>;
  subtree: Awaited<ReturnType<typeof statuteSubtree>>;
};
export type Edges = { edges: ReferenceEdge[]; failed: boolean };

const readTree = (code: Code, node: StatuteNode | null, view: StatuteView, sessionId: string | null) => async (client: ClientBase): Promise<LawTree> => {
  const [children, subtree] = await Promise.all([
    statuteChildren(client, code, node, sessionId),
    view === "treemap" ? { rows: [], capped: false } : statuteSubtree(client, code, node, 2, sessionId, SUBTREE_LIMIT),
  ]);
  return { children, subtree };
};

/** The web view's cross-references. A read that fails is shown as none, as before, and not kept. */
const readEdges = (key: Key<"law-edges">, version: string, on: PublicConnection, code: Code, node: StatuteNode | null): Promise<Edges> =>
  keep(key, version, on, async (client) => ({ edges: await statuteReferenceEdges(client, code, node, EDGE_LIMIT, { strict: true }), failed: false })).catch(
    (error: unknown) => {
      console.warn("law page: cross-references skipped", error);
      return { edges: [], failed: true };
    },
  );

export type RootBills = { bills: StatuteBillsQuery; webBills: StatuteBillsQuery | null; stamp: string };
const listsOf = ({ bills, webBills }: Omit<RootBills, "stamp">) => (webBills ? [bills, webBills] : [bills]);

/** A code's own page: its top level, and one page of the bills that change it. */
export async function loadLawRoot(state: string, view: StatuteView, requestedSession: string | null, after: string | null) {
  await loadCodes();
  const code = codeFor(state);
  if (!code) return null;
  return onePage(async (on) => {
    const keys = (name: string): { tree: Key<"law-tree">; bills: Key<"law-root-bills"> } => ({
      tree: ["law-tree", state, null, view, name],
      bills: ["law-root-bills", state, view === "web" ? "web" : null, name],
    });
    const early = requestedSession === null ? keys("") : null;
    const found = early && { tree: lookUp(early.tree), bills: after === null ? lookUp(early.bills) : null };
    const head = await headOf(code, on);
    const session = pickStatuteSession(head.sessions, requestedSession);
    const sessionId = session?.id ?? null;
    const v = versions(head, sessionId);
    const name = session?.identifier ?? "";
    const named = keys(sessionKey(requestedSession, session));
    const readBills = async (client: ClientBase): Promise<RootBills> => {
      const [bills, webBills] = await Promise.all([
        statuteBills(client, code, null, PAGE_SIZE + 1, sessionId, after),
        // The web and tree draw the newest bills whatever page of the list is open. They were sent
        // the list's page plus its look-ahead row, so the toggle read "Bills (51)" (K-642).
        view === "web" ? statuteBills(client, code, null, WEB_BILL_CAP, sessionId) : null,
      ]);
      return { bills, webBills, stamp: canKeep() ? await listsStamp(client, code, listsOf({ bills, webBills })) : "" };
    };
    const [tree, web, listed] = await Promise.all([
      keep(found?.tree ?? named.tree, v.tree, on, readTree(code, null, view, sessionId)),
      view === "web" ? readEdges(["law-edges", state, null], v.text, on, code, null) : null,
      // Only the first page is kept: a cursor can name any bill, and each would be an entry.
      after === null
        ? keep(found?.bills ?? named.bills, v.lists, on, readBills, {
            maxAge: LISTED_MAX_AGE,
            recheck: { was: (value) => value.stamp, is: (client, value) => listsStamp(client, code, listsOf(value)) },
          })
        : sharedRead(["law-root-bills", state, view, name, after], readBills, { on }),
    ]);
    return {
      code,
      session,
      sessions: head.sessions,
      sessionId,
      children: tree.children,
      activityAt: (sessionId && head.activity[sessionId]?.at) || null,
      subtree: tree.subtree,
      edges: web?.edges ?? [],
      bills: listed.bills,
      webBills: listed.webBills,
      read: head.read,
    };
  });
}

/** What changes with the bills and rules that name a part, not with its text. */
export type Linked = {
  allBills: StatuteBillsQuery;
  currentBills: StatuteBillsQuery;
  rules: Awaited<ReturnType<typeof loadStatuteRules>>;
  stamp: string;
};

export type LawBase = {
  path: StatuteNode[];
  text: Awaited<ReturnType<typeof statuteText>> | null;
  cites: Awaited<ReturnType<typeof statuteCites>>;
  citedBy: Awaited<ReturnType<typeof statuteCitedBy>>;
};

const readBase = (code: Code, cite: string) => async (client: ClientBase): Promise<LawBase | null> => {
  const path = await statuteNode(client, code, cite);
  if (!path) return null;
  if (path[path.length - 1]!.level !== "section") return { path, text: null, cites: [], citedBy: { rows: [], total: 0 } };
  const [text, citedBy] = await Promise.all([statuteText(client, code, cite), statuteCitedBy(client, code, cite)]);
  return { path, text, citedBy, cites: await statuteCites(client, code, cite, text.current?.body ?? null) };
};

/**
 * One part's node, parents, and text, or null for a 404. The code and the cite are checked before
 * they reach SQL or a cache key (K-413): an unknown legislature or a malformed cite reads nothing.
 */
const loadBase = perRequest(async (state: string, slug: string, requestedSession: string | null) => {
  await loadCodes();
  const code = codeFor(state);
  if (!code || slug.length > 200) return null;
  return onePage(async (on) => {
    const at = async (cite: string) => {
      // Asked for beside the part itself, so a page whose entries stand waits on one trip to the store.
      const entry = lookUp(["law-base", state, cite]);
      const links = requestedSession === null ? lookUp(["law-linked", state, cite, ""]) : null;
      const head = await headOf(code, on);
      const session = pickStatuteSession(head.sessions, requestedSession);
      const linked = links ?? lookUp(["law-linked", state, cite, sessionKey(requestedSession, session)]);
      const base = await keep(entry, versions(head, null).text, on, readBase(code, cite));
      return base && { code, cite, head, session, base, linked };
    };
    // Washington and the U.S. Code keep their validators, and a state's address carries its whole
    // cite. Only an old state address names a cite's last word, which is looked up (K-652, K-751).
    if (code.abbr === "wa" || code.abbr === "us") {
      const cite = citeParamFor(code.abbr, slug);
      return cite ? at(cite) : null;
    }
    const named = citeInAddress(code, slug);
    const found = named ? await at(named) : null;
    if (found) return found;
    const cite = await sharedRead(["law-cite", state, slug], (client) => resolveCite(client, code, slug), { on });
    return cite && cite !== named ? at(cite) : null;
  });
});

/** The part's node, for the page's title. */
export async function loadLawNode(state: string, slug: string, requestedSession: string | null): Promise<StatuteNode | null> {
  const found = await loadBase(state, slug, requestedSession);
  return found ? found.base.path[found.base.path.length - 1]! : null;
}

/** One title, chapter, or section, or null for a 404. */
export async function loadLawPart(
  { state, cite: slug }: { state: string; cite: string },
  view: StatuteView,
  requestedSession: string | null,
  // Called as soon as the address names a stored cite. The page uses it to send an old address on
  // to the part's new one (K-751, decision 0717).
  onCite?: (cite: string) => void,
) {
  const found = await loadBase(state, slug, requestedSession);
  if (!found) return null;
  const { code, cite, head, session, base } = found;
  onCite?.(cite);
  const node = base.path[base.path.length - 1]!;
  const structural = node.level !== "section";
  const sessionId = session?.id ?? null;
  const v = versions(head, sessionId);
  const name = sessionKey(requestedSession, session);
  // A part with nothing under it is stamped by its own links; a larger one by the bills it lists.
  const own = node.removed || node.leaf === true;
  const stampOf = (client: ClientBase, lists: readonly StatuteBillsQuery[]) =>
    own ? ownLinksStamp(client, code, cite) : listsStamp(client, code, lists);
  return onePage(async (on) => {
    const [tree, web, linked] = await Promise.all([
      structural ? keep(["law-tree", state, cite, view, name], v.tree, on, readTree(code, node, view, sessionId)) : null,
      structural && view === "web" ? readEdges(["law-edges", state, cite], v.text, on, code, node) : null,
      keep(
        found.linked,
        own ? v.links : v.lists,
        on,
        async (client) => {
          const [allBills, currentBills, rules, links] = await Promise.all([
            structural ? { rows: [], total: 0 } : statuteBills(client, code, node, BILL_LIMIT, null, null, sessionId),
            statuteBills(client, code, node, BILL_LIMIT, sessionId),
            loadStatuteRules(client, code.jurisdictionId, code.abbr, cite, structural, head.rules),
            // Its own links are known now, so their stamp shares the reads' round trip.
            own && canKeep() ? ownLinksStamp(client, code, cite) : "",
          ]);
          const stamp = own || !canKeep() ? links : await listsStamp(client, code, [allBills, currentBills]);
          return { allBills, currentBills, rules, stamp };
        },
        {
          maxAge: own ? undefined : LISTED_MAX_AGE,
          recheck: { was: (value) => value.stamp, is: (client, value) => stampOf(client, [value.allBills, value.currentBills]) },
        },
      ),
    ]);
    return {
      code,
      path: base.path,
      node,
      children: tree?.children ?? [],
      text: base.text,
      allBills: linked.allBills,
      currentBills: linked.currentBills,
      activityAt: (sessionId && head.activity[sessionId]?.at) || null,
      subtree: tree?.subtree ?? { rows: [], capped: false },
      edges: web?.edges ?? [],
      cites: base.cites,
      citedBy: base.citedBy,
      rules: linked.rules,
      session,
      sessions: head.sessions,
      sessionId,
      read: head.read,
    };
  });
}
