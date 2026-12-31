// One title, chapter, or section of a code (K-168, K-562). A structural node offers the four
// views of its children; a section prints its text, the bills that change it this session, the
// bills in every session on file, and its cross-references. Every level also lists the bills that
// change it, linked to the bill section that does so.
import Link from "next/link";
import { cookies } from "next/headers";
import { notFound, permanentRedirect } from "next/navigation";
import * as route from "@/lib/route";
import { currentUserId } from "@/lib/workspace-slots/server";
import { PageShell } from "@/components/PageShell";
import { SourceLine } from "@/components/SourceLine";
import { OutLink } from "@/components/OutLink";
import { CiteText, StatuteBills, citeNumberFor } from "@/components/Statutes";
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
import { FollowButton } from "@/lib/workspace-slots/client";
import { followProps } from "@/lib/workspace-slots/server";
import { CopyCitationButton } from "@/components/CopyCitationButton";
import { ShareButton } from "@/lib/workspace-slots/client";
import { placeLabel } from "@/lib/congress";
import { siteUrl } from "@/lib/site";
import { CURRENT_WORKSPACE_COOKIE } from "@/lib/data/viewCookie";
import {
  dedupeHistory,
  displayHeading,
  statutePath,
  isNewCiteSegment,
} from "@/lib/data/statutes";
import { loadLawNode, loadLawPart } from "@/lib/data/lawPages";
import { RulesForStatute } from "@/components/rules/RulesForStatute";
import { lawOverlay, lawWorkspace } from "@/lib/workspace-slots/server";
import { formatCount, formatDate, formatDateTime, plural } from "@/lib/format";
import { withQuery } from "@/lib/paging";
import {
  STATUTE_VIEWS,
  SHADE_MIN_BILLS,
  lawViewHref,
  listedPage,
  parseStatuteView,
  shadeTotal,
  webTree,
} from "@/lib/statutes/views";

export const dynamic = "force-dynamic";

type Params = { state: string; cite: string };
type Query = Record<string, string | string[] | undefined>;

const LEVEL = {
  title: "Title",
  subtitle: "Subtitle",
  division: "Division",
  part: "Part",
  subpart: "Subpart",
  chapter: "Chapter",
  subchapter: "Subchapter",
  article: "Article",
  subdivision: "Subdivision",
  section: "Section",
} as const;

/** The cite cursor of the page of listed parts in `?parts=`, or null. A long value is no cite. */
function partCursor(value: string | string[] | undefined): string | null {
  const v = Array.isArray(value) ? value[0] : value;
  return typeof v === "string" && v.length > 0 && v.length <= 200 ? v : null;
}

function nodeName(level: string, cite: string, abbr: string): string {
  if (abbr !== "wa") return cite;
  const n = citeNumberFor("wa", cite);
  return level === "section"
    ? `RCW ${n}`
    : `${LEVEL[level as keyof typeof LEVEL] ?? "Part"} ${n} RCW`;
}

/**
 * The new address of a resolved cite, with the chosen view, session, and "My bills", or null when
 * the address is already the part's own. Washington and the U.S. Code keep their addresses and
 * never move (K-751, decision 0717).
 */
function movedAddress(
  { state, cite: slug }: Params,
  cite: string,
  query: Query,
): string | null {
  // A segment that already carries the whole cite is the part's own address, so it must not
  // redirect even when its slug prefix is written in another case (decision 0717).
  if (isNewCiteSegment(state, slug)) return null;
  const canonical = statutePath(state, cite);
  if (`/law/${state}/${slug}` === canonical) return null;
  const keep = new URLSearchParams();
  for (const key of ["view", "session", "mine"] as const) {
    const value = query[key];
    if (typeof value === "string") keep.set(key, value);
  }
  const search = keep.toString();
  return search ? `${canonical}?${search}` : canonical;
}

/** The session `?session=` asks for, as the title and the page both read it. */
const askedSession = (query: Query): string | null =>
  Array.isArray(query.session) ? (query.session[0] ?? null) : (query.session ?? null);

export async function generateMetadata({
  params,
  searchParams,
}: {
  params: Promise<Params>;
  searchParams?: Promise<Query>;
}) {
  const { state, cite } = await params;
  const node = await loadLawNode(state, cite, askedSession((await searchParams) ?? {}));
  if (!node) return { title: "Law not found" };
  return {
    title: `${nodeName(node.level, node.cite, state)}${node.heading ? `, ${displayHeading(node.heading)!.replace(/\.$/, "")}` : ""}`,
    description: `The current text of ${nodeName(node.level, node.cite, state)} and the bills that change it.`,
  };
}

export default route.public(async function StatutePage({
  params,
  searchParams,
}: {
  params: Promise<Params>;
  searchParams: Promise<Query>;
}) {
  const p = await params;
  const query = await searchParams;
  const viewValue = Array.isArray(query.view)
    ? (query.view[0] ?? null)
    : (query.view ?? null);
  const view = parseStatuteView(viewValue);
  const chosenView =
    typeof viewValue === "string" &&
    (STATUTE_VIEWS as readonly string[]).includes(viewValue);
  const requestedSession = askedSession(query);
  // An address from before K-751 named only the cite's last word, so it can open another part
  // that shares the word. It still resolves in `loadLawPart`; send the reader on before the page reads
  // anything else, keeping the chosen view, session, and "My bills" (decision 0717).
  const data = await loadLawPart(p, view, requestedSession, (cite) => {
    const moved = movedAddress(p, cite, query);
    if (moved) permanentRedirect(moved);
  });
  if (!data) notFound();
  const {
    code,
    path,
    node,
    children,
    text,
    allBills,
    currentBills,
    activityAt,
    subtree,
    edges,
    cites,
    citedBy,
    rules,
    session,
    sessions,
    sessionId,
    read,
  } = data;
  const structural = node.level !== "section";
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
  const mine = askedMine && workspace !== null && structural;
  let overlay = null;
  if (mine && userId && workspace) {
    const shown =
      view === "treemap" ? children : [...children, ...subtree.rows];
    overlay = await lawOverlay(
      userId,
      workspace.slug,
      code,
      shown.map((n) => n.cite),
      sessionId,
    );
  }
  const mineOn = overlay !== null;
  const shaded = overlay
    ? overlay.totalBills >= SHADE_MIN_BILLS
    : shadeTotal(children) >= SHADE_MIN_BILLS;

  // A page of the listed parts, keyset style (K-755), shared by the outline and the web fallback.
  const partsBase = {
    view: chosenView ? view : undefined,
    mine: mineOn ? "1" : undefined,
    session: sessionIdText ?? undefined,
  };
  const partsNext =
    parts.more && parts.last
      ? withQuery(statutePath(p.state, node.cite), partsBase, { parts: parts.last.cite })
      : null;

  // A reader who has not chosen a view gets the treemap on a wide screen and the Outline below
  // 640 px from the same address (audit 2026-12-06, finding 6 correction). An explicit view wins
  // at every width. Both drawings send one page of rows (K-755, decision 0719).
  const responsive =
    structural && children.length > 0 && !chosenView && view !== "outline";

  const current = text?.current ?? null;
  // Copy citation (K-940, decision 0841): the section's number, heading, the date its text was read, the official source, and this page.
  const citation = {
    jurisdiction: placeLabel({ abbr: p.state }),
    label: citeNumberFor(p.state, node.cite),
    title: displayHeading(node.heading),
    status: current ? `Text as of ${formatDate(current.asOf)}` : node.removed ? "No longer listed by the source" : null,
    source: node.officialUrl || null,
    url: `${siteUrl()}${statutePath(p.state, node.cite)}`,
  };
  const versions = current ? current.body.split(/\n{2,}/) : [];
  const childWord = children[0]?.level ?? "part";
  const billWords =
    node.level === "section"
      ? "Bills with a section that amends, repeals, or recodifies this section"
      : `Bills with a section that changes the law in this ${node.level}`;
  const tree =
    view === "web"
      ? webTree(p.state, children, subtree.rows)
      : { roots: [], children: {}, total: 0 };
  const outline = (
    <StatuteOutline
      abbr={p.state}
      view={view}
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
  const viewBody =
    children.length === 0 ? (
      <p className="empty">The source lists no {childWord}s under this part.</p>
    ) : view === "treemap" ? (
      <LawTreemap
        abbr={p.state}
        view={view}
        nodes={children}
        overlay={overlay}
        session={sessionIdText}
        // The under-20 table sits beside the wide drawing, so a desktop keeps the table a chart
        // with fewer than 20 bills needs; a phone gets the paged outline below (K-755).
        moreHref={lawViewHref(
          p.state,
          node.cite,
          "outline",
          mineOn,
          sessionIdText,
        )}
      />
    ) : view === "icicle" ? (
      <LawIcicle
        abbr={p.state}
        cite={node.cite}
        view={view}
        roots={children}
        subtree={subtree.rows}
        capped={subtree.capped}
        overlay={overlay}
        session={sessionIdText}
      />
    ) : view === "outline" ? (
      outline
    ) : (
      <StatuteWeb
        abbr={p.state}
        session={sessionIdText}
        roots={tree.roots}
        kids={tree.children}
        edges={edges}
        bills={currentBills.rows.map((bill) => ({
          id: bill.billId,
          identifier: bill.identifier,
          title: bill.title,
          path: bill.path,
          cites: bill.cites,
        }))}
        billTotal={currentBills.total}
        outlineHref={lawViewHref(
          p.state,
          node.cite,
          "outline",
          mineOn,
          sessionIdText,
        )}
        fallback={outline}
      />
    );

  // The map views are unreadable at 375 px, so a reader who has not chosen a view gets the
  // Outline on a phone and the treemap on a desktop from the same address (audit 2026-12-06,
  // finding 6 correction). The phone's copy is the same paged outline, its rows linking each part
  // at the part's own address, so the same part is not sent a third drawing (K-755, decision 0719).
  const phoneOutline = responsive ? (
    <StatuteOutline
      abbr={p.state}
      view="outline"
      roots={parts.rows}
      subtree={subtree.rows}
      capped={subtree.capped}
      overlay={overlay}
      session={sessionIdText}
      moreHref={partsNext}
      start={parts.start}
      total={children.length}
      phone
    />
  ) : null;
  const shownViewBody = responsive ? (
    <>
      <div className="law-wide-only">{viewBody}</div>
      <div className="law-phone-only">{phoneOutline}</div>
    </>
  ) : (
    viewBody
  );

  const citeList = (
    title: string,
    rows: { cite: string; heading: string | null }[],
    total: number,
    id: string,
  ) => (
    <section className="section" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {rows.length === 0 ? (
        <p className="empty">None on file.</p>
      ) : (
        <ul className="law-cites">
          {rows.map((row) => (
            <li key={row.cite}>
              <Link href={statutePath(p.state, row.cite)} prefetch={false}>
                {citeNumberFor(p.state, row.cite)}
              </Link>
              {row.heading ? (
                <span>, {displayHeading(row.heading)!.replace(/\.$/, "")}</span>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {total > rows.length ? (
        <p className="note">
          Kestrel shows {formatCount(rows.length)} of {formatCount(total)}.
        </p>
      ) : null}
      {current ? (
        <p className="source">
          Cross-references from the text as of {formatDate(current.asOf)}.
        </p>
      ) : null}
      <SourceLine sources={[read]} timeZone={code.timeZone} />
    </section>
  );

  const follow = node.removed ? null : await followProps({ kind: "law", target: `${code.jurisdictionId}|${node.cite}` }, `/law/${p.state}/${p.cite}`);
  return (
    <PageShell
      subjectId={`${p.state}/${node.cite}`}
      actions={
        <>
          {follow ? <FollowButton small {...follow} name={node.cite} /> : null}
          <CopyCitationButton citation={citation} />
          <ShareButton
            target={{
              type: "law",
              id: `${p.state}/${node.cite}`,
              url: `/law/${p.state}/${encodeURIComponent(node.cite)}`,
              title: displayHeading(node.heading) ?? nodeName(node.level, node.cite, p.state),
              identifier: node.cite,
              jurisdiction: code.short,
            }}
          />
        </>
      }
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/statutes">Statutes</Link> /{" "}
          <Link href={`/law/${p.state}`} prefetch={false}>{code.short}</Link>
          {path.slice(0, -1).map((a) => (
            <span key={a.cite}>
              {" "}
              /{" "}
              <Link href={statutePath(p.state, a.cite)} prefetch={false}>
                {citeNumberFor(p.state, a.cite)}
              </Link>
            </span>
          ))}{" "}
          / {citeNumberFor(p.state, node.cite)}
        </>
      }
      eyebrow={nodeName(node.level, node.cite, p.state)}
      title={
        displayHeading(node.heading) ?? nodeName(node.level, node.cite, p.state)
      }
      meta={
        node.removed
          ? "The source no longer lists this section: it was repealed, recodified, or expired. The text below is the last Kestrel read."
          : node.level === "section"
            ? current
              ? `Current text as of ${formatDate(current.asOf)}.`
              : null
            : `${plural(children.length, childWord)}.`
      }
      below={
        <div className="law-toolbar">
          <div className="law-view-switch">
            <Link className="btn small" href={`/connections?kind=statute&id=${encodeURIComponent(`${p.state}:${node.cite}`)}`} prefetch={false}>
              Explore connections
            </Link>
            <StatuteSessionSwitch
              action={statutePath(p.state, node.cite)}
              session={sessionIdText}
              sessions={sessions}
              view={view}
              mine={mineOn}
            />
            {structural ? (
              <div className="law-switch-wide">
                <StatuteViewSwitch
                  abbr={p.state}
                  cite={node.cite}
                  view={view}
                  mine={mineOn}
                  session={sessionIdText}
                />
              </div>
            ) : null}
            {responsive ? (
              <div className="law-switch-phone">
                <StatuteViewSwitch
                  abbr={p.state}
                  cite={node.cite}
                  view="outline"
                  mine={mineOn}
                  session={sessionIdText}
                />
              </div>
            ) : null}
          </div>
          {structural ? (
            <StatuteMineToggle
              abbr={p.state}
              cite={node.cite}
              view={view}
              mine={mineOn}
              workspace={workspace}
              session={sessionIdText}
            />
          ) : null}
        </div>
      }
    >
      <div className="dash bands">
        <section aria-labelledby="law-facts">
          <div className="box pad">
            <h2 id="law-facts" className="sr-only">
              About this {node.level}
            </h2>
            <dl className="facts">
              <dt>Citation</dt>
              <dd>{nodeName(node.level, node.cite, p.state)}</dd>
              {current?.history ? (
                <>
                  <dt>History</dt>
                  <dd>{dedupeHistory(current.history)}</dd>
                </>
              ) : null}
              <dt>
                {node.level === "section"
                  ? "Bills that amend this section"
                  : `Bills that change this ${node.level}`}
              </dt>
              <dd>
                {currentBills.total > 0 ? (
                  <a href="#bills">{plural(currentBills.total, "bill")}</a>
                ) : (
                  "None on file"
                )}
              </dd>
              <dt>Official copy</dt>
              <dd>
                <OutLink href={node.officialUrl}>
                  {p.state === "wa"
                    ? "Washington State Legislature"
                    : code.short}
                </OutLink>
              </dd>
            </dl>
          </div>
        </section>

        {node.level === "section" ? (
          <section className="section" aria-labelledby="law-text">
            <h2 id="law-text">Text</h2>
            {current ? (
              <div className="box pad bill-body statute-body">
                {versions.map((v, i) => (
                  <div key={i}>
                    {v.split("\n").map((para, j) =>
                      para.trim() ? (
                        versions.length > 1 && j === 0 ? (
                          <h3 key={j}>{para}</h3>
                        ) : (
                          <p key={j}>
                            <CiteText
                              text={para}
                              abbr={p.state}
                              cites={cites.map((row) => row.cite)}
                            />
                          </p>
                        )
                      ) : null,
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p className="empty">
                Kestrel has not read this section&rsquo;s text yet.{" "}
                <OutLink href={node.officialUrl}>
                  Read the official copy
                </OutLink>
                .
              </p>
            )}
            {current?.notes ? (
              <details className="box pad mt-3">
                <summary>Notes from the source</summary>
                {current.notes
                  .split("\n")
                  .map((para, i) =>
                    para.trim() ? <p key={i}>{para}</p> : null,
                  )}
              </details>
            ) : null}
            {current ? (
              <p className="source">
                Text as read from the official{" "}
                <OutLink href={current.url} fallback="file">
                  file
                </OutLink>
                , unchanged since {formatDate(current.asOf)}
                {text && text.earlier.length
                  ? `; earlier texts on file from ${text.earlier.map((d) => formatDate(d)).join(", ")}`
                  : ""}
                . The official copy governs.
              </p>
            ) : null}
            <SourceLine sources={[read]} timeZone={code.timeZone} />
          </section>
        ) : (
          <section className="section" aria-labelledby="law-children">
            <div className="section-head">
              <h2 id="law-children">
                {view === "outline" ? (
                  "Outline"
                ) : responsive ? (
                  <>
                    <span className="law-wide-only">The {node.level}</span>
                    <span className="law-phone-only">Outline</span>
                  </>
                ) : (
                  `The ${node.level}`
                )}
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
                total={currentBills.total}
                scope={`this ${node.level}`}
                sessionName={session?.name ?? null}
              />
            ) : null}
            {shownViewBody}
            <p className="note">
              {view === "outline" ? null : (
                <span className={responsive ? "law-wide-only" : undefined}>
                  Area is the sections under a part.{" "}
                  {shaded ? (
                    overlay ? (
                      <>
                        Shade is the position your workspace holds on each part,
                        from{" "}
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
                      Fewer than 20 bills change this part this session, so
                      every block shares one color.
                    </>
                  )}{" "}
                </span>
              )}
              The official copy governs.
            </p>
            <SourceLine sources={[read]} timeZone={code.timeZone} />
          </section>
        )}

        {node.level === "section" ? (
          <section className="section" aria-labelledby="bills">
            <h2 id="bills">Bills amending this section this session</h2>
            <p className="note">{`${billWords} in ${session?.name ?? "the current session"}, newest action first.`}</p>
            {activityAt ? (
              <p className="source">
                Bill counts computed {formatDateTime(activityAt, code.timeZone)}
                .
              </p>
            ) : null}
            {currentBills.rows.length === 0 ? (
              <p className="empty">
                No bill on file amends this section this session.
              </p>
            ) : (
              <StatuteBills bills={currentBills.rows} abbr={p.state} />
            )}
            {currentBills.total > currentBills.rows.length ? (
              <p className="note">
                Kestrel shows the {formatCount(currentBills.rows.length)} with
                the newest action of {formatCount(currentBills.total)} bills.
              </p>
            ) : null}
            <SourceLine sources={[read]} timeZone={code.timeZone} />
          </section>
        ) : (
          <section className="section" aria-labelledby="bills">
            <h2 id="bills">Bills that change it this session</h2>
            <p className="note">
              {billWords} in {session?.name ?? "the current session"}, newest
              action first.
            </p>
            {currentBills.rows.length === 0 ? (
              <p className="empty">
                No bill on file changes this {node.level} this session.
              </p>
            ) : (
              <StatuteBills bills={currentBills.rows} abbr={p.state} />
            )}
            {currentBills.total > currentBills.rows.length ? (
              <p className="note">
                Kestrel shows the {formatCount(currentBills.rows.length)} with
                the newest action of {formatCount(currentBills.total)} bills.
              </p>
            ) : null}
            <SourceLine sources={[read]} timeZone={code.timeZone} />
          </section>
        )}

        {node.level === "section" && allBills.total > 0 ? (
          <section className="section" aria-labelledby="all-bills">
            <h2 id="all-bills">Bills that change it in earlier sessions</h2>
            <StatuteBills bills={allBills.rows} abbr={p.state} />
            {allBills.total > allBills.rows.length ? (
              <p className="note">
                Kestrel shows the {formatCount(allBills.rows.length)} with the
                newest action of {formatCount(allBills.total)} bills.
              </p>
            ) : null}
            <SourceLine sources={[read]} timeZone={code.timeZone} />
          </section>
        ) : null}

        {rules ? <RulesForStatute data={rules} abbr={p.state} cite={node.cite} /> : null}

        {node.level === "section" ? (
          <>
            {citeList("Cites", cites, cites.length, "law-cites")}
            {citeList("Cited by", citedBy.rows, citedBy.total, "law-cited-by")}
          </>
        ) : null}
      </div>
    </PageShell>
  );
});
