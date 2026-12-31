import { LawSearch } from "@/components/LawSearch";
// A code's root (K-168, K-562): the tops of the tree, in one of four views (treemap, icicle,
// outline, web), with a "My bills" overlay for a signed-in workspace. Outline opens at every width unless a view is requested.
import Link from "next/link";
import { cookies } from "next/headers";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { currentUserId } from "@/lib/workspace-slots/server";
import { PageShell } from "@/components/PageShell";
import { SourceLine } from "@/components/SourceLine";
import { OutLink } from "@/components/OutLink";
import { Pager } from "@/components/Pager";
import { StatuteBillsList, citeNumber } from "@/components/Statutes";
import {
  LawIcicle,
  LawTreemap,
  StatuteBillTotal,
  StatuteMineToggle,
  StatuteOutline,
  StatuteSessionSwitch,
  StatuteViewSwitch,
} from "@/components/LawViews";
import { StatuteWeb } from "@/components/StatuteWeb";
import { CURRENT_WORKSPACE_COOKIE } from "@/lib/data/viewCookie";
import { codeFor, displayHeading, statutePath } from "@/lib/data/statutes";
import { loadLawRoot } from "@/lib/data/lawPages";
import { loadCodes } from "@/lib/data/statuteCodes";
import { lawOverlay, lawWorkspace } from "@/lib/workspace-slots/server";
import { formatCount, formatDateTime, plural } from "@/lib/format";
import { capitalizeFirst } from "@/lib/sources";
import {
  PAGE_SIZE,
  keysetPage,
  rangeSummary,
  rowNumber,
  uuidCursor,
  withQuery,
} from "@/lib/paging";
import {
  STATUTE_VIEWS,
  SHADE_MIN_BILLS,
  LAW_LIST_ROWS,
  lawViewHref,
  listedPage,
  parseStatuteView,
  shadeTotal,
  webTree,
} from "@/lib/statutes/views";

export const dynamic = "force-dynamic";

type Params = { state: string };
type Query = Record<string, string | string[] | undefined>;

/** The cite cursor of the page of listed parts in `?parts=`, or null. A long value is no cite. */
function partCursor(value: string | string[] | undefined): string | null {
  const v = Array.isArray(value) ? value[0] : value;
  return typeof v === "string" && v.length > 0 && v.length <= 200 ? v : null;
}

/** The page of the code's bills, keeping the view, session, and "My bills" choice. */
function billsHref(
  state: string,
  view: string | null,
  mine: boolean,
  session: string | null,
  after: string | null,
  n: number | null,
): string {
  return withQuery(
    `/law/${state}`,
    {
      view: view ?? undefined,
      mine: mine ? "1" : undefined,
      session: session ?? undefined,
    },
    { after, n: n === null ? null : String(n) },
  );
}

export async function generateMetadata({
  params,
}: {
  params: Promise<Params>;
}) {
  await loadCodes();
  const code = codeFor((await params).state);
  if (!code) return { title: "Law not found" };
  return {
    title: code.name,
    description: `The current text of the ${code.name}, with the bills that change each section.`,
  };
}

export default route.public(async function LawPage({
  params,
  searchParams,
}: {
  params: Promise<Params>;
  searchParams: Promise<Query>;
}) {
  const { state } = await params;
  const query = await searchParams;
  const viewValue = Array.isArray(query.view)
    ? (query.view[0] ?? null)
    : (query.view ?? null);
  const chosenView =
    typeof viewValue === "string" &&
    (STATUTE_VIEWS as readonly string[]).includes(viewValue);
  const view = chosenView ? parseStatuteView(viewValue) : "outline";
  const after = uuidCursor(query.after);
  const start = after ? rowNumber(query.n) : 1;
  const requestedSession = Array.isArray(query.session)
    ? (query.session[0] ?? null)
    : (query.session ?? null);
  const data = await loadLawRoot(state, view, requestedSession, after);
  if (!data) notFound();
  const {
    code,
    session,
    sessions,
    sessionId,
    children,
    activityAt,
    subtree,
    edges,
    bills,
    webBills,
    read,
  } = data;
  const page = keysetPage(bills.rows, PAGE_SIZE);
  const sessionIdText = session?.identifier ?? null;
  const partAfter = partCursor(query.parts);
  const parts = listedPage(children, partAfter);

  const userId = await currentUserId();
  const workspace = await lawWorkspace(
    userId,
    (await cookies()).get(CURRENT_WORKSPACE_COOKIE)?.value ?? null,
  );
  const askedMine = Array.isArray(query.mine)
    ? query.mine[0] === "1"
    : query.mine === "1";
  const mine = askedMine && workspace !== null;
  let overlay = null;
  if (mine && userId && workspace) {
    const cites =
      view === "treemap"
        ? children.map((child) => child.cite)
        : [...children, ...subtree.rows].map((node) => node.cite);
    overlay = await lawOverlay(userId, workspace.slug, code, cites, sessionId);
  }
  const mineOn = overlay !== null;
  const shaded = overlay
    ? overlay.totalBills >= SHADE_MIN_BILLS
    : shadeTotal(children) >= SHADE_MIN_BILLS;

  // A page of the listed parts, keyset style, shared by the outline and the "List every" table
  // (K-755). A long level sends one page and a link to the next instead of every row.
  const partsBase = {
    view: chosenView ? view : undefined,
    mine: mineOn ? "1" : undefined,
    session: sessionIdText ?? undefined,
  };
  const partsNext =
    parts.more && parts.last
      ? withQuery(`/law/${state}`, partsBase, { parts: parts.last.cite })
      : null;
  const partsFirst = partAfter
    ? withQuery(`/law/${state}`, partsBase, { parts: null })
    : undefined;
  const level = children[0]?.level ?? "part";

  // Maps also offer a paged table of every part.
  const everyPart =
    children.length > 0 && view !== "outline" && view !== "web" ? (
      <section className="section" id="every-part">
        <details className="more law-every">
          <summary>
            List every {children[0]?.level ?? "part"} (
            {formatCount(children.length)})
          </summary>
          <div className="scroll-x">
            <table className="t law-every-table">
              <thead>
                <tr>
                  <th scope="col">
                    {capitalizeFirst(children[0]?.level ?? "part")}
                  </th>
                  <th scope="col">Name</th>
                  <th scope="col" className="num">
                    Bills
                  </th>
                </tr>
              </thead>
              <tbody>
                {parts.rows.map((child) => (
                  <tr key={child.cite}>
                    <td className="law-every-cite">
                      <Link href={statutePath(state, child.cite)} prefetch={false}>
                        {state === "wa" ? citeNumber(child.cite) : child.cite}
                      </Link>
                    </td>
                    <td>
                      {child.heading
                        ? displayHeading(child.heading)!.replace(/\.$/, "")
                        : null}
                    </td>
                    <td className="num">
                      {child.bills > 0 ? (
                        <Link
                          href={`${statutePath(state, child.cite)}#bills`}
                          prefetch={false}
                          aria-label={plural(child.bills, "bill")}
                        >
                          {formatCount(child.bills)}
                        </Link>
                      ) : (
                        <span className="muted">0</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager
            summary={rangeSummary(
              {
                one: capitalizeFirst(level),
                many: `${capitalizeFirst(level)}s`,
              },
              parts.start,
              parts.rows.length,
              children.length,
            )}
            firstHref={partsFirst}
            nextHref={partsNext ? `${partsNext}#every-part` : null}
            nextLabel={`Next ${formatCount(LAW_LIST_ROWS)} parts`}
          />
        </details>
      </section>
    ) : null;

  const tree =
    view === "web"
      ? webTree(state, children, subtree.rows)
      : { roots: [], children: {}, total: 0 };
  const outline = (
    <StatuteOutline
      abbr={state}
      view={view}
      phone={!chosenView && !requestedSession}
      roots={parts.rows}
      subtree={subtree.rows}
      capped={subtree.capped}
      overlay={overlay}
      session={sessionIdText}
      moreHref={partsNext}
      start={parts.start}
      total={children.length}
    />
  );
  const shownViewBody =
    children.length === 0 ? (
      <p className="empty">
        Kestrel has not loaded the {code.short} yet.{" "}
        <OutLink href={code.homeUrl}>Read it on the official site</OutLink>.
      </p>
    ) : view === "treemap" ? (
      <LawTreemap
        abbr={state}
        view={view}
        nodes={children}
        overlay={overlay}
        session={sessionIdText}
        table={false}
        moreHref="#every-part"
      />
    ) : view === "icicle" ? (
      <LawIcicle
        abbr={state}
        cite={null}
        view={view}
        roots={children}
        subtree={subtree.rows}
        capped={subtree.capped}
        overlay={overlay}
        session={sessionIdText}
        table={false}
      />
    ) : view === "outline" ? (
      outline
    ) : (
      <StatuteWeb
        abbr={state}
        session={sessionIdText}
        roots={tree.roots}
        kids={tree.children}
        edges={edges}
        bills={(webBills ?? bills).rows.map((bill) => ({
          id: bill.billId,
          identifier: bill.identifier,
          title: bill.title,
          path: bill.path,
          cites: bill.cites,
        }))}
        billTotal={bills.total}
        outlineHref={lawViewHref(state, null, "outline", mineOn, sessionIdText)}
        fallback={outline}
      />
    );

  const mapNote =
    view === "outline" ? null : (
      <>
        Area is the sections under a part.{" "}
        {shaded ? (
          overlay ? (
            <>
              Shade is the position your workspace holds on each part, from{" "}
              <Link href="#bills">the bills behind this view</Link>.
            </>
          ) : (
            <>
              Shade is the bills that change it this session, from{" "}
              <Link href="#bills">the bills behind this view</Link>.
            </>
          )
        ) : (
          <>
            Fewer than 20 bills change this part this session, so every block
            shares one color.
          </>
        )}{" "}
      </>
    );

  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/statutes">Statutes</Link> /{" "}
          {code.short}
        </>
      }
      eyebrow={code.short}
      title={code.name}
      meta={
        children.length
          ? `${plural(children.length, "title")} of current law, as the source publishes them. Each section lists the bills that change it.`
          : "Current law, as the source publishes it."
      }
      below={
        <div className="law-toolbar">
          <div className="law-view-switch">
            <StatuteSessionSwitch
              action={`/law/${state}`}
              session={sessionIdText}
              sessions={sessions}
              view={view}
              mine={mineOn}
            />
            <StatuteViewSwitch
              abbr={state}
              cite={null}
              view={view}
              mine={mineOn}
              session={sessionIdText}
            />
          </div>
          <StatuteMineToggle
            abbr={state}
            cite={null}
            view={view}
            mine={mineOn}
            workspace={workspace}
            session={sessionIdText}
          />
        </div>
      }
    >
      <div className="dash bands">
        {await LawSearch({ state, q: query.q })}
        <section className="section" aria-labelledby="law-titles">
          <div className="section-head">
            <h2 id="law-titles">
              {view === "outline" ? "Outline" : "The code"}
            </h2>
            <p className="k-src">
              {activityAt
                ? `Bill counts computed ${formatDateTime(activityAt, code.timeZone)}`
                : "Bill counts have not been computed yet"}
              {session ? ` for ${session.name}.` : "."}
            </p>
          </div>
          {children.length > 0 ? (
            <StatuteBillTotal
              total={bills.total}
              scope={`the ${code.name}`}
              sessionName={session?.name ?? null}
            />
          ) : null}
          {shownViewBody}
          <p className="note">
            {mapNote}
            The official copy governs.
          </p>
          <SourceLine sources={[read]} timeZone={code.timeZone} />
        </section>

        {children.length > 0 ? (
          <section className="section" aria-labelledby="bills">
            <h2 id="bills">Bills that change the law this session</h2>
            <StatuteBillsList
              bills={page.rows}
              abbr={state}
              total={bills.total}
              start={start}
              firstHref={
                after
                  ? billsHref(
                      state,
                      chosenView ? view : null,
                      mineOn,
                      sessionIdText,
                      null,
                      null,
                    )
                  : undefined
              }
              nextHref={
                page.more && page.rows.length > 0
                  ? billsHref(
                      state,
                      chosenView ? view : null,
                      mineOn,
                      sessionIdText,
                      page.rows[page.rows.length - 1]!.billId,
                      start + page.rows.length,
                    )
                  : null
              }
              note={
                <>
                  {plural(bills.total, "bill")} with a section that amends,
                  repeals, recodifies, or adds to the {code.short}, newest
                  action first.
                </>
              }
            />
            <SourceLine sources={[read]} timeZone={code.timeZone} />
          </section>
        ) : null}

        {/* The map views keep this table as its own band (K-609); an outline or web view already
            lists the parts itself, so neither renders it (K-755). */}
        {everyPart}
      </div>
    </PageShell>
  );
});
