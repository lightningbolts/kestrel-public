// Public bill list and search (spec section 17, `/bills`), with filters and seven orders (K-31,
// docs/decisions/0044-bill-filters.md; K-49, docs/decisions/0059-more-bill-filters.md). The search words are a bill number or title words, not
// personal data, so they may sit in the URL. The list pages by keyset (design spec section 4):
// `after` is the id of the last bill on the previous page, in the chosen order. Most filters take
// several values (lib/bill-filters.ts); a list of several legislatures lives only at this address
// (`/bills?state=wa,or`), and the session menu shows only with exactly one.
import type { Metadata } from "next";
import Link from "next/link";
import { perRequest } from "@/lib/requestCache";
import type { ClientBase } from "pg";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { BillFilterPanel, type BillFilterMenus } from "@/components/BillFilters";
import { AskAboutButton } from "@/lib/workspace-slots/client";
import { PageShell } from "@/components/PageShell";
import { Pager } from "@/components/Pager";
import { SourceLine } from "@/components/SourceLine";
import { StageBar } from "@/components/StageBar";
import {
  billsHref,
  billTypeOptions,
  checkFilters,
  droppedMessages,
  filterHref,
  filterSentence,
  hasFilters,
  listCacheKey,
  parseBillFilters,
  totalCacheKey,
} from "@/lib/bill-filters";
import { keysetPage, PAGE_SIZE, rangeSummary, rowNumber, uuidCursor, withQuery } from "@/lib/paging";
import { countUnlessTooLarge, optionalTotal, rowsWithTotal } from "@/lib/optionalTotal";
import {
  countBills,
  jurisdictionsWithBills,
  latestRead,
  latestReadNational,
  listBillsInOrder,
  searchMarks,
  withPublic,
  type ListedOrder,
  type SearchMarks,
} from "@/lib/data/public";
import { hiddenTitleSnippet, MarkedText, MatchLine } from "@/components/SearchMatch";
import {
  billTypesWithBills,
  filterMenus,
  legislatureLabel,
  mergeSubjects,
  sponsorNames,
  type FilterMenus,
} from "@/lib/data/bill-filters";
import { sideLabel } from "@/lib/chambers";
import { formatCount, formatDate, sharedZone } from "@/lib/format";
import { cookies } from "next/headers";
import { revalidatePath } from "next/cache";
import { currentUserId, requireUserId } from "@/lib/workspace-slots/server";
import { inWorkspace, NotFound, type WorkspaceTx } from "@/lib/db";
import { live } from "@/lib/live/notify";
import { checkBillLimit, LimitReached, PUBLIC_BILL_LIMIT } from "@/lib/data/limits";
import { ChooseFirst, ensureWorkspaceWatchlist, inPersonalWorkspace } from "@/lib/data/personal";
import { CURRENT_WORKSPACE_COOKIE } from "@/lib/data/viewCookie";
import { shortlistIds } from "@/lib/localShortlist";
import { isAskable } from "@/lib/workspace-slots/server";
import { hearingsHref, NO_HEARING_FILTERS } from "@/lib/hearing-filters";
import { targetsForBill, trackBill, trackTargets, withoutNames } from "@/lib/data/track";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import { TrackButton } from "@/components/TrackButton";
import { LocalShortlist, type ShortlistMove } from "@/components/LocalShortlist";
import type { Stage } from "@/lib/stages";

export const dynamic = "force-dynamic";

/** One read of the legislature list per request, for the tab title and the page (decision 0414). */
const readLegislatures = perRequest(() => sharedRead(["bill-legislatures"], (client) => jurisdictionsWithBills(client)));

/** The page's own heading as the tab title: "Washington bills" for one legislature, else "Bills" (decision 0396). */
export async function generateMetadata({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}): Promise<Metadata> {
  const { abbrs } = parseBillFilters(await searchParams).filters;
  if (abbrs.length !== 1) return { title: "Bills" };
  const states = await readLegislatures();
  const jur = states.find((s) => s.abbr === abbrs[0]);
  return { title: jur ? `${legislatureLabel(jur)} bills` : "Bills" };
}

/** "Prime sponsor of 12 bills, cosponsor of 40": the help line of a sponsor in the menu. */
function sponsorHelp(prime: number, cosponsored: number): string {
  const n = (k: number) => `${formatCount(k)} ${k === 1 ? "bill" : "bills"}`;
  const parts = [
    prime > 0 ? `Prime sponsor of ${n(prime)}` : null,
    cosponsored > 0 ? `cosponsor of ${n(cosponsored)}` : null,
  ];
  const text = parts.filter(Boolean).join(", ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * Put the bills on a workspace-wide list, never a client's, in the caller's one transaction
 * (ensureWorkspaceWatchlist says which, and makes it when there is none). On the Free plan it takes
 * what fits under 25 bills, in the order given. `done` are the bills now tracked, and those no
 * longer in Kestrel, so the browser can let both go; the rest stay saved there.
 */
async function moveInto(tx: WorkspaceTx, ids: string[]) {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow adding bills.");
  const listId = await ensureWorkspaceWatchlist(tx);
  const room = await checkBillLimit(tx, []);
  const { rows } = await tx.client.query<{ id: string; tracked: boolean }>(
    `select b.id, exists (select 1 from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.bill_id = b.id) as tracked
       from core.bills b where b.id = any($2::uuid[]) and b.removed_at is null`,
    [tx.ws.id, ids],
  );
  const known = new Map(rows.map((r) => [r.id, r.tracked]));
  const moved: string[] = [];
  let used = 0;
  for (const id of ids) {
    const tracked = known.get(id);
    if (tracked === undefined || (!tracked && used >= room)) continue;
    await trackBill(tx, listId, id);
    if (!tracked) used += 1;
    moved.push(id);
  }
  const gone = ids.filter((id) => !known.has(id));
  return { slug: tx.ws.slug, listId, moved, gone, left: ids.length - moved.length - gone.length };
}

/**
 * Move browser-saved bills into the Watchlist (K-919, decision 0820). Only a click posts it. The
 * ids come from the browser, so they are checked again here, and row-level security and the Free
 * plan's limit apply as they do to Track. The workspace is the one the reader was last in, else
 * their only one, else a new personal one.
 */
async function moveShortlist(posted: string[]): Promise<ShortlistMove> {
  "use server";
  const userId = await requireUserId("/bills");
  const ids = shortlistIds(posted);
  if (ids.length === 0) return { ok: false, message: "No saved bills to move.", done: [] };
  try {
    const changes = live();
    const work = changes.bind((tx: WorkspaceTx) => moveInto(tx, ids));
    const slug = (await cookies()).get(CURRENT_WORKSPACE_COOKIE)?.value;
    const result = await (slug
      ? inWorkspace(userId, slug, work).catch((error: unknown) => {
          // A cookie left by a workspace the reader has since left.
          if (error instanceof NotFound) return inPersonalWorkspace(userId, work);
          throw error;
        })
      : inPersonalWorkspace(userId, work));
    if (result.moved.length > 0) {
      await changes.send("track", [result.listId, ...result.moved]);
      revalidatePath(`/w/${result.slug}`, "layout");
    }
    const n = (k: number) => `${k} ${k === 1 ? "bill" : "bills"}`;
    const parts = [result.moved.length > 0 ? `Moved ${n(result.moved.length)} into your Watchlist.` : "No bills were moved."];
    if (result.gone.length > 0) parts.push(`${n(result.gone.length)} no longer in Kestrel.`);
    if (result.left > 0) {
      parts.push(`The Free plan tracks up to ${PUBLIC_BILL_LIMIT} bills, so ${n(result.left)} stayed in this browser.`);
    }
    return { ok: result.moved.length > 0, message: parts.join(" "), done: [...result.moved, ...result.gone] };
  } catch (error) {
    if (error instanceof ChooseFirst) {
      return { ok: false, message: "You have several lists. Open a saved bill and use Track to choose one.", done: [] };
    }
    // The bills are counted to fit, so only the list limit refuses: a client's list takes the plan's
    // room. The limit's own words name the workspace and the list, so they are not repeated here.
    if (error instanceof LimitReached) {
      return {
        ok: false,
        message: "Your plan has no room for a Watchlist beside your client's list, so nothing was moved. Open a saved bill and use Track to choose a list, or upgrade the workspace.",
        done: [],
      };
    }
    if (error instanceof Error && /does not allow|row-level security|permission denied/i.test(error.message)) {
      return { ok: false, message: "Your role does not allow adding bills.", done: [] };
    }
    console.error("move shortlist", error);
    return { ok: false, message: "Something went wrong. Your saved bills are still here.", done: [] };
  }
}

/** The first day of the last 7, today included, in the list's own zone (AGENTS.md rule 7). */
function weekStart(timeZone: string): string {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const d = new Date(`${today}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 6);
  return d.toISOString().slice(0, 10);
}

export default route.public(async function BillsPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const parsed = parseBillFilters(sp);
  const after = uuidCursor(sp.after);
  // The row number of the first bill here; it only labels the pager.
  const start = after ? rowNumber(sp.n) : 1;

  // Check every value against what the database offers before it can name a cache entry: the
  // legislatures against those with bills; the session against the one chosen legislature's
  // menus; the chamber, bill types, and subjects against the chosen legislatures' menus together;
  // and the bill types against every legislature's types when none is chosen.
  // The reads that need nothing from each other start together (decision 0390): the reader's
  // session, the legislatures, and with no legislature named, every legislature's bill types.
  const userIdRead = currentUserId();
  // Awaited below; this only keeps an early failure elsewhere from leaving it unhandled.
  userIdRead.catch(() => {});
  const readTypes = () => sharedRead(["bill-types"], (client) => billTypesWithBills(client));
  const [states, allTypes] = await Promise.all([
    readLegislatures(),
    parsed.filters.abbrs.length ? Promise.resolve(null) : readTypes(),
  ]);
  const jurs = states.filter((s) => parsed.filters.abbrs.includes(s.abbr));
  // Each legislature's menus are one shared entry, all read at once: the same entries a list of that
  // legislature alone uses.
  const menuList: FilterMenus[] = await Promise.all(
    jurs.map((j) => sharedRead(["bill-filter-menus", j.abbr], (client) => filterMenus(client, j))),
  );
  const jur = jurs.length === 1 ? jurs[0]! : null;
  const menus = jur ? menuList[0]! : null;
  const billTypes = jurs.length
    ? [...new Set(menuList.flatMap((m) => m.billTypes))]
    : (allTypes ?? (await readTypes()));
  const subjects = mergeSubjects(menuList);
  // Several legislatures share one chamber filter when any of them has both chambers, labeled by
  // the names they share ("House / Assembly" for mixed names, decision 0124).
  const chambers = menus
    ? menus.chambers
    : jurs.length === 0 || menuList.some((m) => m.chambers.length === 2)
      ? (["lower", "upper"] as const).map((kind) => ({
          kind,
          name: sideLabel(menuList.map((m) => m.chambers.find((c) => c.kind === kind)?.name), kind),
        }))
      : [];
  const filters = checkFilters(parsed.filters, {
    abbrs: states.map((s) => s.abbr),
    billTypes,
    chambers: chambers.map((c) => c.kind),
    subjects: subjects.map((s) => s.name),
    // A year whose bills moved to its term is still a session to filter by (decision 0401).
    sessions: menus ? [...menus.sessions.map((s) => s.identifier), ...Object.keys(menus.sessionFamilies ?? {})] : undefined,
  });
  // The term and its years listed with the chosen session (decision 0401); empty for most.
  const sessionFamily = (filters.session && menus?.sessionFamilies?.[filters.session]) || [];
  // The chosen legislatures' names, in the order of `filters.abbrs`.
  const names = filters.abbrs.map((a) => legislatureLabel(states.find((s) => s.abbr === a)!));

  const read = async (client: ClientBase) => {
    const listed = await listBillsInOrder(client, { ...filters, sessionFamily, after, limit: PAGE_SIZE + 1 });
    const page = keysetPage(listed.rows, PAGE_SIZE);
    // Why each bill matched the search words (K-967): only this page's bills, by id.
    const marks = filters.q
      ? Object.fromEntries(await searchMarks(client, page.rows.map((b) => b.id), filters.q))
      : {};
    const sources = (
      await client.query<{ adapter: string | null; asOf: Date | null }>(
        // Each adapter behind the listed bills, with its newest succeeded read in those bills' own
        // legislatures or with no legislature (decision 0393): one probe of runs_succeeded_finished
        // per adapter and legislature, not a scan of every run (decision 0390).
        `select a.adapter, max(l.max) as "asOf"
           from (select distinct x.adapter, b.jurisdiction_id from core.bills b join ingest.runs x on x.id = b.last_run_id
                  where b.id = any($1::uuid[])) a
           cross join lateral (
             select max(r.finished_at) from ingest.runs r
              where r.adapter = a.adapter and r.status = 'succeeded'
                and (r.jurisdiction_id = a.jurisdiction_id or r.jurisdiction_id is null)) l
          group by a.adapter
         having max(l.max) is not null
          order by a.adapter`,
        [page.rows.map((b) => b.id)],
      )
    ).rows;
    // No bills: the line names the newest read of the chosen legislature's bill feeds, or of any
    // legislature's when none or several are chosen, so it still says when Kestrel last looked.
    const one = jurs.length === 1 ? jurs[0]! : null;
    const fallback =
      page.rows.length > 0 ? null : one ? await latestRead(client, one.id) : await latestReadNational(client);
    const sponsors = await sponsorNames(client, filters.sponsors);
    return { bills: page.rows, more: page.more, sources, fallback, sponsors, marks, order: listed.order };
  };
  // Lists without search words come from the shared cache, keyed only by checked values (decision
  // 0035). Searches go straight to the database: their words rarely repeat. Counting a search
  // costs as much as the search, so only an unsearched list carries a total. The total is its own
  // entry, read on its own connection at the same time as the page (decision 0275), and shared by
  // every page and order of the same filters. The total is optional (K-647): when its read fails,
  // even at the statement ceiling, the page shows its rows without "of N" and stores no total. Rows
  // that are ready do not wait long for it (K-1011, decision 0888).
  const key = listCacheKey(filters, after);
  const totalKey = totalCacheKey(filters);
  const rowsRead = key ? sharedRead(key, read) : withPublic(read);
  const readTotal = async () =>
    totalKey
      ? optionalTotal("/bills", () =>
          countUnlessTooLarge(totalKey, () =>
            sharedRead(totalKey, (client) => countBills(client, { ...filters, sessionFamily })),
          ),
        )
      : null;
  // A topic's count and its rows read the same bills from disk, so together each slows the other:
  // the count waits until the rows are read (K-1033, decision 0904).
  const [rows, total] = await rowsWithTotal(
    rowsRead,
    filters.topics.length ? rowsRead.then(readTotal, () => null) : readTotal(),
  );
  // A pre-deploy cache entry has no marks or order; read both safely until it expires.
  const data = {
    ...rows,
    marks: (rows as { marks?: Record<string, SearchMarks> }).marks ?? {},
    order:
      (rows as { order?: ListedOrder }).order ??
      ((filters.sort === "best" ? "latest" : filters.sort) as ListedOrder),
    total,
  };

  // Prime sponsors only, with "Any role" every member who sponsors or cosponsors a bill here, or
  // with "Cosponsor" every member who cosponsors one.
  // With several legislatures, each sponsor's help line names the legislature.
  const sponsorMenu = jurs.flatMap((j, i) =>
    menuList[i]!.sponsors
      .filter((s) => (filters.sponsorRole !== "cosponsor" && s.bills > 0) || (filters.sponsorRole !== "primary" && s.cosponsored > 0))
      .map((s) => ({ ...s, legislature: jurs.length > 1 ? legislatureLabel(j) : null })),
  );
  const filterMenusForPanel: BillFilterMenus = {
    legislatures: states.map((s) => ({ value: s.abbr, label: legislatureLabel(s) })),
    chambers,
    sessions: (menus?.sessions ?? []).map((s) => ({
      value: s.identifier,
      label: s.name,
      help: `${formatCount(s.bills)} ${s.bills === 1 ? "bill" : "bills"}`,
    })),
    billTypes: billTypeOptions(billTypes),
    subjects: subjects.map((s) => ({
      value: s.name,
      label: s.name,
      help: `${formatCount(s.bills)} ${s.bills === 1 ? "bill" : "bills"} in ${
        menus ? `the ${menus.sessionName ?? "current"} session` : "the current sessions"
      }`,
    })),
    sponsors: [
      ...sponsorMenu.map((s) => {
        const help = sponsorHelp(
          filters.sponsorRole === "cosponsor" ? 0 : s.bills,
          filters.sponsorRole === "primary" ? 0 : s.cosponsored,
        );
        return {
          value: s.id,
          label: s.suffix ? `${s.name}, ${s.suffix}` : s.name,
          help: s.legislature ? `${s.legislature}. ${help}` : help,
        };
      }),
      // Sponsors from a link who are not in the menu (former members, or no legislature chosen).
      ...filters.sponsors.flatMap((id, i) =>
        sponsorMenu.some((s) => s.id === id) ? [] : [{ value: id, label: data.sponsors[i] ?? "Unknown legislator" }],
      ),
    ],
  };
  // Best match ranks a search of at most SORT_LIMIT bills; a broader one reads latest action first.
  const unranked = filters.sort === "best" && data.order !== "best";
  const sentence = filterSentence(
    unranked ? { ...filters, sort: "latest" } : filters,
    {
      legislatures: names,
      session: menus?.sessions.find((s) => s.identifier === filters.session)?.name ?? null,
      chamber: chambers.find((c) => c.kind === filters.chamber)?.name ?? null,
      sponsors: data.sponsors,
      sole: menus?.sole ?? null,
    },
    data.total,
  );
  // Clearing the filters clears the search words, and Best match goes with them.
  const clearHref = hasFilters(filters)
    ? withQuery("/bills", {}, { sort: filters.sort === "latest" || filters.sort === "best" ? null : filters.sort })
    : null;
  const last = data.bills[data.bills.length - 1];
  // Tracking is per reader: read through asUser after the shared read, never cached with it.
  const here = after ? billsHref(filters, { after, n: String(start) }) : billsHref(filters);
  const userId = await userIdRead;
  const targets = userId && data.bills.length > 0 ? await trackTargets(userId, data.bills.map((b) => b.id)) : null;
  return (
    <PageShell
      crumbs="Kestrel / Bills"
      title={jur ? `${legislatureLabel(jur)} bills` : "Bills"}
      actions={<LocalShortlist signedIn={userId !== null} move={userId ? moveShortlist : undefined} />}
    >
      <BillFilterPanel
        filters={unranked ? { ...filters, sort: "latest" } : filters}
        typed={parsed.typed}
        errors={[...parsed.errors, ...droppedMessages(parsed.filters, filters, names)]}
        menus={filterMenusForPanel}
        sentence={sentence}
        clearHref={clearHref}
      >
        <p className="note">
          Quick links:{" "}
          <Link href={filterHref(filters, { from: weekStart(jur?.timezone ?? "America/New_York"), to: null })} data-hold-nav="">
            Acted on this week
          </Link>
          ,{" "}
          <Link href={hearingsHref(jur?.abbr, { ...NO_HEARING_FILTERS, testimony: true })} prefetch={false}>
            Open for testimony
          </Link>
        </p>
        {/* A search that reads like a question offers the same Ask row as the dialog (K-765). It
            sits above both the results and the empty state, so it is there either way. */}
        {filters.q && isAskable(filters.q) ? <AskAboutButton question={filters.q} /> : null}
        {unranked && data.bills.length > 0 ? (
          <p className="note">Too many bills match to rank by best match, so they are shown with latest action first. Add a word or filter to rank them.</p>
        ) : null}
        {data.bills.length === 0 ? (
          <p className="empty box">
            {after ? (
              <>
                No more bills.{" "}
                <Link href={filterHref(filters, {})} data-hold-nav="">
                  Back to the first page
                </Link>
              </>
            ) : filters.q ? (
              `No bills match "${filters.q}". Check the bill number, or try fewer words.`
            ) : hasFilters(filters) ? (
              "No bills match these filters. Clear a filter or widen the dates to see more."
            ) : (
              "No bills are loaded yet."
            )}
          </p>
        ) : (
          <div className="box">
            <table className="t bill-list">
              <thead>
                <tr>
                  <th className="col-bill">Bill</th>
                  <th className="col-title">Title</th>
                  <th className="col-stage">Stage</th>
                  <th className="col-action">Last action</th>
                  <th className="col-track">
                    <span className="sr-only">Track</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.bills.map((b) => {
                  const mark = data.marks[b.id];
                  const matchNote = mark?.snippet ?? (mark?.title ? hiddenTitleSnippet(mark.title) : null);
                  return (
                  <tr key={b.id}>
                    <td className="col-bill">
                      <Link className="bill-no" href={b.path} prefetch={false}>
                        {mark?.number ? (
                          <b className="match">{jur ? b.identifier : `${b.abbr.toUpperCase()} ${b.identifier}`}</b>
                        ) : jur ? (
                          b.identifier
                        ) : (
                          `${b.abbr.toUpperCase()} ${b.identifier}`
                        )}
                      </Link>
                      {(filters.sort === "introduced" || filters.sort === "oldest") && b.introducedOn ? (
                        <span className="when">Introduced {formatDate(b.introducedOn)}</span>
                      ) : null}
                    </td>
                    <td className="col-title">
                      <span className="clamp-2" title={b.title}>
                        {mark?.title ? <MarkedText text={mark.title} /> : b.title}
                      </span>
                      {matchNote ? <MatchLine snippet={matchNote} /> : null}
                    </td>
                    <td className="col-stage">
                      <StageBar stage={b.stage as Stage} abbr={b.abbr} />
                    </td>
                    <td className="col-action">
                      {b.lastAction ? (
                        <span className="clamp-3" title={b.lastAction}>
                          {b.lastAction}
                        </span>
                      ) : (
                        <span className="note">No action yet</span>
                      )}
                      {b.lastActionOn ? <span className="when">{formatDate(b.lastActionOn)}</span> : null}
                    </td>
                    <td className="col-track">
                      <TrackButton
                        small
                        billId={b.id}
                        identifier={b.identifier}
                        back={here}
                        workspaces={targets ? withoutNames(targetsForBill(targets, b.id)) : null}
                      />
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <Pager
          summary={rangeSummary({ one: "Bill", many: "Bills" }, start, data.bills.length, data.total)}
          firstHref={after ? filterHref(filters, {}) : null}
          nextHref={
            data.more && last
              ? billsHref(filters, {
                  after: last.id,
                  n: String(start + data.bills.length),
                })
              : null
          }
          nextLabel={`Next ${PAGE_SIZE} bills`}
        />
        <SourceLine
          sources={data.sources}
          fallback={data.fallback}
          timeZone={
            data.bills.length === 0 && jurs.length === 1
              ? jurs[0]!.timezone
              : sharedZone(data.bills.map((b) => ({ legislature: b.abbr, timeZone: states.find((s) => s.abbr === b.abbr)?.timezone })))
          }
        />
      </BillFilterPanel>
    </PageShell>
  );
});
