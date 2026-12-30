// What a page shows while it loads (design spec section 4, "Loading"; decisions 0068, 0201, and
// 0464): blocks in the sunk color with a slow, faint shimmer, so nothing moves when the page arrives.
//
// The skeleton is built from the page's own layout classes (K-406): the same page head (.crumbs-row,
// .head, an h1, .meta), the same area wrappers (.bill-browse, .home-pad, .pp-cols, .ws-area and
// the like), the same section heads, and real tables with the page's table classes. Only the words
// are swapped for shimmer bars (.sk-text), each inside the element that would hold the words, so the
// line heights, gaps, columns, and padding are the page's own and cannot drift from it.
// lib/page-loading.ts names each shape's layout classes, and test/k406-skeletons checks that each
// page still carries them.
import { Fragment, type CSSProperties, type ReactNode } from "react";
import { routeSkeleton, type SkeletonRoute, type SkeletonShape } from "@/lib/page-loading";
import type { PageWidth } from "@/lib/page-widths";
import { SkeletonBody, SkeletonRoot } from "@/components/Reveal";

const hide = { "aria-hidden": true } as const;

/** One bar of shimmer standing in for a run of words, `w` wide (any CSS length). */
function Bar({ w, className }: { w: string; className?: string }) {
  return <span className={className ? `sk sk-text ${className}` : "sk sk-text"} style={{ "--w": w } as CSSProperties} />;
}

/** A shimmer block the size of a control: a pill button, a field, or a segmented switch. */
function Pill({ w, kind = "button" }: { w?: string; kind?: "button" | "field" | "small" }) {
  return <span className={`sk sk-${kind}`} style={w ? ({ "--w": w } as CSSProperties) : undefined} />;
}

/** Several lines of text in one element: full lines, then a shorter last one. */
function Lines({ n, last = "62%" }: { n: number; last?: string }) {
  return (
    <>
      {Array.from({ length: n }, (_, i) => (
        <Bar key={i} w={i === n - 1 ? last : "100%"} className="sk-line" />
      ))}
    </>
  );
}

function Frame({ main, page, children }: { main?: string; page: string; children: ReactNode }) {
  return (
    // SkeletonRoot is the <main>, armed so the page cross-fades in when it replaces this (K-476).
    <SkeletonRoot className={main}>
      {/* While a page loads, <main> keeps the old page's height and this block, which carries the
          page's own frame classes, sticks under the header inside it (PageLoading, K-179). */}
      <div className={`sk-pin ${page}`}>
        <p className="sr-only" role="status">
          Loading
        </p>
        {children}
      </div>
    </SkeletonRoot>
  );
}

function pageClass(width: PageWidth) {
  return width === "wide" ? "page" : `page page-${width}`;
}

type HeadProps = {
  /** The line above the title (a bill number, a legislature). */
  eyebrow?: boolean;
  /** The title's lines: a bill's or a vote's title often takes two. */
  title?: number;
  meta?: boolean;
  /** A lede under the head's text, in this class. */
  lede?: string;
  /** Buttons on the right, by width. */
  actions?: string[];
  /** A row of filters between the title and the line under it, by width (the workspace Dashboard). */
  filters?: string[];
  /** A photo before the text, and a row of pill buttons under it (a legislator). */
  photo?: boolean;
};

/** The page head as PageShell draws it: Back and the crumbs, then the head with its title. */
function Head({ eyebrow, title = 1, meta = true, lede, actions, filters, photo }: HeadProps) {
  return (
    <>
      <div className="crumbs-row" {...hide}>
        <span className="sk sk-back" />
        <p className="crumbs">
          <Bar w="11em" />
        </p>
      </div>
      <div className={photo ? "head top" : "head"} {...hide}>
        {photo ? <span className="sk photo" /> : null}
        <div className="sk-head-text">
          {eyebrow ? (
            <p className="meta eyebrow">
              <Bar w="14em" />
            </p>
          ) : null}
          <h1>
            {title > 1 ? (
              <>
                <Bar w="88%" /> <Bar w="46%" />
              </>
            ) : (
              <Bar w="9em" />
            )}
          </h1>
          {filters ? (
            <div className="actions dash-filters">
              {filters.map((w, i) => (
                <Pill key={i} w={w} />
              ))}
            </div>
          ) : null}
          {meta ? (
            <div className="meta">
              <Bar w="30em" />
            </div>
          ) : null}
          {lede ? (
            <p className={lede}>
              <Lines n={2} />
            </p>
          ) : null}
          {photo ? (
            <div className="row pp-contact">
              <Pill w="96px" />
              <Pill w="88px" />
              <Pill w="104px" />
            </div>
          ) : null}
        </div>
        {actions ? (
          <div className="actions">
            {actions.map((w, i) => (
              <Pill key={i} w={w} />
            ))}
          </div>
        ) : null}
      </div>
    </>
  );
}

/** A section's head: the heading, and its note or source line on the right. */
function SectionHead({ className = "section-head", h = "9em", note = true }: { className?: string; h?: string; note?: boolean }) {
  return (
    <div className={className} {...hide}>
      <h2>
        <Bar w={h} />
      </h2>
      {note ? (
        <p className="note">
          <Bar w="14em" />
        </p>
      ) : null}
    </div>
  );
}

/** A heading on its own, as a <section> or .panel's first child draws it. */
function H2({ w = "9em" }: { w?: string }) {
  return (
    <h2 {...hide}>
      <Bar w={w} />
    </h2>
  );
}

/** The row lengths a table cycles through, so it never reads as stripes. */
const ROW = [1, 0.7, 0.86, 0.6, 0.94];

/**
 * A table in the page's own classes: `cols` are each column's bar width at its longest, and an
 * optional cell class per column (the page's col-* classes, which set the column widths).
 */
function Table({
  wrap = "scroll-x",
  className = "t",
  cols,
  rows = 8,
  head = true,
}: {
  wrap?: string;
  className?: string;
  cols: [string, string?][];
  rows?: number;
  head?: boolean;
}) {
  return (
    <div className={wrap} {...hide}>
      <table className={className}>
        {head ? (
          <thead>
            <tr>
              {cols.map(([, cls], i) => (
                <th key={i} className={cls}>
                  <Bar w="4.5em" />
                </th>
              ))}
            </tr>
          </thead>
        ) : null}
        <tbody>
          {Array.from({ length: rows }, (_, r) => (
            <tr key={r}>
              {cols.map(([w, cls], i) => (
                <td key={i} className={cls}>
                  <Bar w={i === 0 ? w : `calc(${w} * ${ROW[(r + i) % ROW.length]})`} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A paragraph of `n` lines in `className`. */
function P({ className, n = 3 }: { className?: string; n?: number }) {
  return (
    <p className={className} {...hide}>
      <Lines n={n} />
    </p>
  );
}

/** A chart or map's frame: a sunk block `h` tall. */
function Chart({ h, className }: { h: string; className?: string }) {
  return <div className={className ? `sk sk-chart ${className}` : "sk sk-chart"} style={{ "--h": h } as CSSProperties} {...hide} />;
}

/** A labelled control, as the toolbars draw one: the small label over its pill. */
function Tool({ w, className = "tool" }: { w: string; className?: string }) {
  return (
    <div className={className}>
      <span className="label-inline">
        <Bar w="4em" />
      </span>
      <Pill w={w} />
    </div>
  );
}

/** The side column's titled lists, as an .aside draws them. */
function AsideLists({ className = "aside", groups = [3, 4, 2] }: { className?: string; groups?: number[] }) {
  return (
    <aside className={className} {...hide}>
      {groups.map((n, g) => (
        <div key={g} className="sk-aside-group">
          <h3>
            <Bar w="8em" />
          </h3>
          {Array.from({ length: n }, (_, i) => (
            <p key={i} className="sk-aside-line">
              <Bar w={`${[84, 62, 74, 56][i % 4]}%`} />
            </p>
          ))}
        </div>
      ))}
    </aside>
  );
}

// ---------------------------------------------------------------------------------------------
// The shapes, one per kind of page (lib/page-loading.ts names which page takes which).

/** The home page and For organizations (decision 0857): the dark opening, a window tall, then a
 * section. The data-head attribute gives the header the opening's colors before the page arrives. */
function Landing() {
  return (
    <>
      <section className="dark-band sk-opening" data-head="dark" {...hide}>
        <div className="k-wrap">
          <div className="k-h1">
            <Bar w="72%" /> <Bar w="48%" />
          </div>
          <p className="k-lede">
            <Lines n={2} last="60%" />
          </p>
          <Pill w="12em" />
        </div>
      </section>
      <section className="home-pad">
        <div className="k-wrap">
          <SectionHead className="section-head k-head" />
          <Table className="t log" head={false} rows={6} cols={[["5em", "nowrap"], ["6em", "nowrap"], ["5em", "nowrap"], ["30em", "log-main"]]} />
        </div>
      </section>
    </>
  );
}

/** The bill list (K-379): the search across the top, the filters folded in a left column, the list. */
function Bills() {
  return (
    <>
      <Head meta={false} />
      <div className="bill-area bill-browse" {...hide}>
        <div className="bill-filter-form">
          <div className="row bill-search">
            <span className="sk sk-search grow" />
            <span className="sk sk-search" style={{ "--w": "96px" } as CSSProperties} />
          </div>
          <div className="bill-fold" data-fold-on-phone="">
            <p className="sk-fold-summary">
              <Bar w="4em" />
            </p>
            <div className="filter-fields">
              {[0, 1, 2, 3, 4, 5].map((i) => (
                <div key={i} className="field">
                  <span className="label">
                    <Bar w="5em" />
                  </span>
                  <Pill kind="field" w="100%" />
                </div>
              ))}
            </div>
          </div>
        </div>
        <section className="list-panel">
          <div className="list-head">
            <p className="list-summary">
              <Bar w="18em" />
            </p>
            <div className="menu-form">
              <Pill w="160px" kind="field" />
            </div>
          </div>
          <Table
            wrap="box"
            className="t bill-list"
            rows={10}
            cols={[
              ["4.5em", "col-bill"],
              ["22em", "col-title"],
              ["7em", "col-stage"],
              ["16em", "col-action"],
              ["5em", "col-track"],
            ]}
          />
        </section>
      </div>
    </>
  );
}

/** A bill's page (K-379, K-609): the head, the stage track, then the body's section bands. */
function Bill() {
  const section = (key: number, main = false) => (
    <section key={key} className={main ? "section band-main" : "section"}>
      <SectionHead />
      <P className="lede m-0" n={key === 1 ? 3 : 2} />
    </section>
  );
  return (
    <>
      <Head eyebrow title={2} lede="lede bill-lede" actions={["112px"]} />
      <div className="bill-area bill-page" {...hide}>
        <ol className="stage-track">
          {Array.from({ length: 6 }, (_, i) => (
            <li key={i}>
              <span className="sk st-bar" />
              <span className="st-name">
                <Bar w="5em" />
              </span>
              <span className="st-when">
                <Bar w="4em" />
              </span>
            </li>
          ))}
        </ol>
        <div className="bands">
          <div className="aside-layout bill-cols">
            <div>
              <section className="section">
                <SectionHead />
                <P className="lede m-0" n={3} />
              </section>
            </div>
            <AsideLists className="aside cards" groups={[3, 2]} />
          </div>
          {section(1)}
          <div className="aside-layout bill-cols">
            <div>
              <section className="section">
                <SectionHead />
                <P className="lede m-0" n={2} />
              </section>
            </div>
            <AsideLists className="aside cards" groups={[2]} />
          </div>
          {section(2, true)}
          {section(3, true)}
          {section(4, true)}
        </div>
      </div>
    </>
  );
}

/** A bill's text (K-379): the head, then the text in the reading face. */
function Text() {
  return (
    <>
      <Head eyebrow title={2} actions={["112px"]} />
      <div className="bill-area text-page" {...hide}>
        <div className="bill-body">
          {[6, 5, 6, 4].map((n, i) => (
            <p key={i}>
              <Lines n={n} />
            </p>
          ))}
        </div>
      </div>
    </>
  );
}

/** Bills side by side (K-379): the comparison table in the bill area, then its sections. */
function Compare() {
  return (
    <>
      <Head eyebrow />
      <div className="bill-area compare-page" {...hide}>
        <Table wrap="box scroll-x" cols={[["8em"], ["16em"], ["16em"], ["16em"]]} rows={6} />
        <section className="section">
          <SectionHead />
          <P className="m-0" n={3} />
        </section>
      </div>
    </>
  );
}

/** The bot and For organizations pages: a lede, then titled sections. */
/** The Privacy policy and Terms of service (K-733): the date line, the contents list, then sections. */
function Legal() {
  return (
    <>
      <Head />
      <div className="ac-page legal" {...hide}>
        <nav className="legal-toc">
          <Bar w="5em" />
          <Lines n={6} />
        </nav>
        {[0, 1].map((i) => (
          <section key={i} className="section">
            <SectionHead note={false} />
            <Lines n={4} />
          </section>
        ))}
      </div>
    </>
  );
}

function Prose() {
  return (
    <>
      <Head meta={false} />
      <div className="ac-page" {...hide}>
        <P className="lede measure m-0" n={2} />
        <section className="section">
          <SectionHead note={false} />
          <dl className="ac-dl">
            {[0, 1, 2, 3, 4].map((i) => (
              <div key={i}>
                <dt>
                  <Bar w="7em" />
                </dt>
                <dd>
                  <Bar w={`${[90, 70, 80, 60, 75][i]}%`} />
                </dd>
              </div>
            ))}
          </dl>
        </section>
      </div>
    </>
  );
}

/** Civic tools (K-380): sections on alternating white bands, each a head and a paragraph. */
function Civic() {
  return (
    <>
      <Head eyebrow meta={false} actions={["200px"]} />
      {[false, true, false].map((band, i) => (
        <section key={i} className={band ? "pp-sec pp-band" : "pp-sec"} {...hide}>
          <SectionHead />
          <P className="pp-p" n={2} />
        </section>
      ))}
    </>
  );
}

/** The people list (K-380): the makeup chart on a white band, then the filters and the list. */
function People() {
  return (
    <>
      <Head />
      <section className="pp-sec pp-band" {...hide}>
        <SectionHead className="section-head makeup-head" h="12em" />
        <div className="view-switch makeup-pick">
          <Pill w="220px" kind="field" />
          <Pill w="200px" kind="field" />
        </div>
        <Chart h="320px" />
      </section>
      <div className="pp-sec" {...hide}>
        <div className="box filters people-filters">
          <div className="filter-row">
            <Pill w="20rem" kind="field" />
            <Pill w="14rem" kind="field" />
          </div>
        </div>
        <Table
          wrap="scroll-x pp-flat"
          className="t stack people-list"
          rows={10}
          cols={[
            ["11em", "col-member"],
            ["4em", "col-district"],
            ["8em", "col-where"],
            ["6em", "col-tenure"],
            ["6em", "col-bills"],
          ]}
        />
      </div>
    </>
  );
}

/** A legislator (K-380, K-609): the head, the bills beside the aside, the voting record on a band. */
function Person() {
  return (
    <>
      <Head eyebrow photo />
      <div className="bands" {...hide}>
        <div className="aside-layout pp-cols">
          <div>
            <section className="pp-sub">
              <SectionHead />
              <div className="pp-stats">
                {[0, 1, 2, 3].map((i) => (
                  <div key={i}>
                    <b>
                      <Bar w="2.2em" />
                    </b>
                    <span>
                      <Bar w="8em" />
                    </span>
                  </div>
                ))}
              </div>
            </section>
            <section className="pp-sub">
              <SectionHead />
              <Table wrap="scroll-x pp-flat" cols={[["5em"], ["24em"], ["6em"]]} rows={8} />
            </section>
          </div>
          <AsideLists />
        </div>
        <section className="section pp-sub band-main">
          <SectionHead />
          <Table wrap="scroll-x pp-flat" cols={[["6em"], ["8em"], ["24em"], ["6em"]]} rows={8} />
        </section>
      </div>
    </>
  );
}

/** A committee (K-380, K-609): the members beside an aside, then the chamber on a band. */
function Committee() {
  return (
    <>
      <Head eyebrow />
      <div className="bands" {...hide}>
        <div className="aside-layout pp-cols">
          <div>
            <div className="pp-sub">
              <SectionHead />
              <Table wrap="scroll-x pp-flat" cols={[["12em"], ["6em"], ["6em"]]} rows={10} />
            </div>
          </div>
          <AsideLists groups={[4, 3]} />
        </div>
        <section className="section pp-sub band-main">
          <SectionHead />
          <Chart h="360px" />
        </section>
      </div>
    </>
  );
}

/** The address form (the finder, and Your legislators before the reader picks districts). */
function Form({ section }: { section: boolean }) {
  return (
    <>
      <Head />
      <div className="finder" {...hide}>
        <div className="row">
          <span className="sk sk-field grow" />
          <Pill w="104px" />
        </div>
      </div>
      {section ? (
        <section className="pp-sec" {...hide}>
          <H2 />
          <P n={3} />
        </section>
      ) : null}
    </>
  );
}

/** Your legislators (K-380): the head with buttons, three member cards, then a vote table on a band. */
function Reps() {
  return (
    <>
      <Head lede="source" actions={["128px", "128px"]} />
      <div className="pp-sec" {...hide}>
        <SectionHead />
        <div className="reps3">
          {[0, 1, 2].map((i) => (
            <div key={i} className="rep-card">
              <div className="role">
                <Bar w="7em" />
              </div>
              <div className="name">
                <Bar w="9em" />
              </div>
              <ul>
                {[0, 1, 2].map((r) => (
                  <li key={r}>
                    <Bar w={`${[80, 60, 70][r]}%`} />
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </div>
      <section className="pp-sec pp-band" {...hide}>
        <SectionHead />
        <Table wrap="scroll-x pp-flat" cols={[["6em"], ["24em"], ["6em"], ["6em"]]} rows={6} />
      </section>
    </>
  );
}

/** The dashboards index (K-378): the map panel, then the legislatures table. */
function DashIndex() {
  return (
    <>
      <Head />
      <div className="dash" {...hide}>
        <section className="section panel">
          <SectionHead className="section-head k-head" />
          <Chart h="420px" />
        </section>
        <section className="section">
          <SectionHead className="section-head k-head" />
          <Table wrap="box scroll-x" cols={[["10em"], ["6em"], ["6em"], ["6em"]]} rows={8} />
        </section>
      </div>
    </>
  );
}

/** A legislature's dashboard (K-378): the head with its lede, then panels on alternating bands. */
function DashBands() {
  return (
    <>
      <Head meta lede="k-lede" actions={["200px"]} />
      <div className="dash dash-bands" {...hide}>
        <section className="section panel">
          <SectionHead className="section-head k-head" />
          <div className="k-three">
            {[0, 1, 2].map((i) => (
              <div key={i} className="k-stat">
                <b>
                  <Bar w="2.6em" />
                </b>
                <span>
                  <Bar w="9em" />
                </span>
              </div>
            ))}
          </div>
        </section>
        <section className="section panel">
          <SectionHead className="section-head k-head" />
          <Chart h="280px" />
        </section>
        <section className="section panel">
          <SectionHead className="section-head k-head" />
          <Table wrap="box scroll-x" cols={[["14em"], ["6em"], ["6em"]]} rows={6} />
        </section>
      </div>
    </>
  );
}

/** A district map (K-378): the panel's head and switch, the map, then the seats table. */
function DashMap() {
  return (
    <>
      <Head />
      <div className="dash" {...hide}>
        <div className="panel">
          <SectionHead className="section-head k-head" />
          <div className="view-switch">
            <Pill w="240px" kind="field" />
          </div>
          <Chart h="480px" />
          <Table wrap="box scroll-x" cols={[["8em"], ["14em"], ["6em"], ["6em"]]} rows={8} />
        </div>
      </div>
    </>
  );
}

/** A dashboard figure's bills, and the executive orders list: a table in the dashboard's look. */
function DashTable({ filters = false }: { filters?: boolean }) {
  if (filters) {
    return (
      <>
        <Head eyebrow={false} />
        <div className="dash" {...hide}>
          <div className="bill-browse">
            <div className="row bill-search order-search">
              <span className="sk sk-search grow" />
              <span className="sk sk-search" style={{ "--w": "96px" } as CSSProperties} />
            </div>
            <div className="bill-fold">
              <p className="sk-fold-summary">
                <Bar w="4em" />
              </p>
              <div className="filter-fields">
                {[0, 1, 2, 3].map((i) => (
                  <div key={i} className="field">
                    <span className="label">
                      <Bar w="5em" />
                    </span>
                    <Pill kind="field" w="100%" />
                  </div>
                ))}
              </div>
            </div>
            <section className="list-panel">
              <div className="list-head">
                <p className="list-summary">
                  <Bar w="14em" />
                </p>
                <div className="menu-form">
                  <Pill w="160px" kind="field" />
                </div>
              </div>
              <Table
                wrap="box scroll-x"
                className="t stack order-list"
                cols={[["5em"], ["24em"], ["8em"], ["6em"], ["6em"]]}
                rows={10}
              />
            </section>
          </div>
        </div>
      </>
    );
  }
  return (
    <>
      <Head eyebrow />
      <div className="dash" {...hide}>
        <Table wrap="box scroll-x" className="t" cols={[["5em"], ["24em"], ["8em"], ["6em"], ["6em"]]} rows={10} />
      </div>
    </>
  );
}

/** One executive order (K-609): its facts and source on paper, then its text on a band. */
function Order() {
  return (
    <>
      <Head eyebrow title={2} />
      <div className="dash bands" {...hide}>
        <section>
          <div className="box pad">
            <dl className="facts">
              {[70, 50, 90, 60].map((w, i) => (
                <Fragment key={i}>
                  <dt>
                    <Bar w="5em" />
                  </dt>
                  <dd>
                    <Bar w={`${w}%`} />
                  </dd>
                </Fragment>
              ))}
            </dl>
          </div>
        </section>
        <section className="section">
          <SectionHead />
          <div className="box pad bill-body">
            <P n={6} />
          </div>
        </section>
      </div>
    </>
  );
}

/** A law state or title page (K-609): the summary, the code or text, and the bills, on bands. */
function Law() {
  return (
    <>
      <Head eyebrow />
      <div className="dash bands" {...hide}>
        <section className="section">
          <SectionHead />
          <Chart h="320px" />
        </section>
        <section className="section">
          <SectionHead />
          <Table cols={[["8em"], ["24em"], ["6em"]]} rows={8} />
        </section>
        <section className="section">
          <SectionHead />
          <P n={3} />
        </section>
      </div>
    </>
  );
}

/** The public lobbying page (K-939) as it opens, with every legislature: one filter and its table (K-1049). */
/** A search row, the filters folded in a left column, and a table: Lobbying, and Statutes (K-1232). */
function Browse({ area, table }: { area: string; table: ReactNode }) {
  return (
    <>
      <Head />
      <div className={`bill-browse ${area}`} {...hide}>
        <div className="bill-filter-form">
          <div className="row bill-search">
            <span className="sk sk-search grow" />
            <span className="sk sk-search" style={{ "--w": "96px" } as CSSProperties} />
          </div>
          <div className="bill-fold" data-fold-on-phone="">
            <p className="sk-fold-summary">
              <Bar w="4em" />
            </p>
            <div className="filter-fields">
              <div className="field">
                <span className="label">
                  <Bar w="5em" />
                </span>
                <Pill kind="field" w="100%" />
              </div>
            </div>
          </div>
        </div>
        <section className="list-panel">
          <div className="list-head">
            <p className="list-summary">
              <Bar w="14em" />
            </p>
          </div>
          <SectionHead />
          {table}
        </section>
      </div>
    </>
  );
}

function Lobbying() {
  return <Browse area="lobby-browse" table={<Table className="t lobby-table stack" cols={[["8em"], ["4em"], ["4em"], ["5em"], ["9em"], ["9em"]]} rows={12} />} />;
}

function Statutes() {
  return <Browse area="rules-browse" table={<Table className="t stack rules-table" cols={[["8em"], ["14em"], ["4em"], ["7em"]]} rows={12} />} />;
}

function Lobby() {
  return (
    <>
      <Head eyebrow />
      <div className="dash bands" {...hide}>
        <section className="section">
          <SectionHead />
          <dl className="facts">
            {[70, 50, 90, 60].map((w, i) => (
              <Fragment key={i}>
                <dt>
                  <Bar w="5em" />
                </dt>
                <dd>
                  <Bar w={`${w}%`} />
                </dd>
              </Fragment>
            ))}
          </dl>
        </section>
        <section className="section">
          <SectionHead />
          <Table className="t lobby-table stack" cols={[["14em"], ["8em"], ["6em"], ["6em"]]} rows={8} />
        </section>
        <section className="section">
          <SectionHead />
          <Table className="t lobby-table stack" cols={[["14em"], ["8em"], ["6em"]]} rows={6} />
        </section>
      </div>
    </>
  );
}

/**
 * Hearings (K-381): the head with its lede and switch, then the bill list's search row and filter
 * column (K-450), and each day's ruled list beside them.
 */
function Hearings() {
  return (
    <>
      <Head lede="k-lede" actions={["200px"]} />
      <div className="bill-browse hearing-browse" {...hide}>
        <div className="bill-filter-form">
          <div className="row bill-search">
            <span className="sk sk-search grow" />
            <span className="sk sk-search" style={{ "--w": "96px" } as CSSProperties} />
          </div>
          <div className="bill-fold" data-fold-on-phone="">
            <p className="sk-fold-summary">
              <Bar w="4em" />
            </p>
            <div className="filter-fields">
              {[0, 1, 2, 3, 4, 5].map((i) => (
                <div key={i} className="field">
                  <span className="label">
                    <Bar w="5em" />
                  </span>
                  <Pill kind="field" w="100%" />
                </div>
              ))}
            </div>
          </div>
        </div>
        <section className="list-panel">
          <div className="list-head">
            <p className="list-summary">
              <Bar w="14em" />
            </p>
          </div>
          <div className="hearings-page">
            {/* K-619: one table, one header row, a divider row per day. */}
            <div className="scroll-x" {...hide}>
              <table className="t log hearings">
                <thead>
                  <tr>
                    {["3em", "6em", "4em", ""].map((w, i) => (
                      <th key={i}>{w ? <Bar w={w} /> : null}</th>
                    ))}
                  </tr>
                </thead>
                {[3, 4].map((n, d) => (
                  <tbody key={d}>
                    <tr className="hearing-day-row">
                      <th colSpan={4}>
                        <h2 className="day">
                          <Bar w="9em" />
                        </h2>
                      </th>
                    </tr>
                    {Array.from({ length: n }, (_, r) => (
                      <tr key={r}>
                        {["4em", "12em", "20em", "6em"].map((w, i) => (
                          <td key={i}>
                            <Bar w={i === 0 ? w : `calc(${w} * ${ROW[(r + i) % ROW.length]})`} />
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                ))}
              </table>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}

/**
 * Floor votes (K-858): the head, then the bill list's search row and filter column, and the ruled
 * list beside them, as the page lays them out.
 */
function FloorVotes() {
  return (
    <>
      <Head />
      <div className="bill-browse vote-browse" {...hide}>
        <div className="bill-filter-form">
          <div className="row bill-search">
            <span className="sk sk-search grow" />
            <span className="sk sk-search" style={{ "--w": "96px" } as CSSProperties} />
          </div>
          <div className="bill-fold" data-fold-on-phone="">
            <p className="sk-fold-summary">
              <Bar w="4em" />
            </p>
            <div className="filter-fields">
              {[0, 1, 2, 3, 4].map((i) => (
                <div key={i} className="field">
                  <span className="label">
                    <Bar w="5em" />
                  </span>
                  <Pill kind="field" w="100%" />
                </div>
              ))}
            </div>
          </div>
        </div>
        <section className="list-panel">
          <div className="list-head">
            <p className="list-summary">
              <Bar w="14em" />
            </p>
          </div>
          <div className="floor-votes-page">
            <Table
              className="t log floor-votes"
              rows={10}
              cols={[
                ["5em", "col-date"],
                ["4em", "col-chamber"],
                ["5em", "col-bill"],
                ["16em", "col-motion"],
                ["4em", "col-result"],
                ["7em", "col-bar"],
              ]}
            />
          </div>
        </section>
      </div>
    </>
  );
}

/** A roll call's result: the tally, its line, and the bar beside the party table. */
function VoteResult() {
  return (
    <article className="mb-4">
      <div className="box pad">
        <div className="aside-layout tight">
          <div>
            <div className="tally">
              <Bar w="3.4em" />
            </div>
            <p>
              <Lines n={2} />
            </p>
            <span className="sk sk-vbar" />
          </div>
          <div className="party-votes">
            <h3 className="party-votes-h">
              <Bar w="7em" />
            </h3>
            <Table cols={[["8em"], ["3em"], ["3em"], ["3em"]]} rows={3} />
          </div>
        </div>
      </div>
    </article>
  );
}

/** A roll call (K-381, K-609): the result, the seats, the breaks, the roll call, other votes. */
function Vote() {
  return (
    <>
      <Head eyebrow title={2} />
      <div className="vote-page bands" {...hide}>
        <section className="vote-result">
          <VoteResult />
        </section>
        <section className="section">
          <div className="seat-bar">
            <Tool className="seat-control" w="240px" />
            <Tool className="seat-control" w="200px" />
          </div>
          <Chart h="360px" />
        </section>
        <section className="section">
          <SectionHead />
          <Table cols={[["10em"], ["4em"], ["8em"]]} rows={3} />
        </section>
        <section className="section">
          <SectionHead />
          <Table cols={[["14em"], ["5em"], ["5em"]]} rows={8} />
        </section>
        <section className="section">
          <SectionHead />
          <Table cols={[["6em"], ["12em"], ["18em"], ["4em"], ["4em"]]} rows={3} />
        </section>
      </div>
    </>
  );
}

// The workspace pages (K-382, K-383): every page's content sits in .ws-area and its own class.

/** The workspace home, a list, and a client: the head with Share and Export, the toolbar, the table. */
function WsFolder({ area }: { area: string }) {
  return (
    <>
      <Head actions={["88px", "96px"]} />
      <div className={area} {...hide}>
        <div className="folder-tools">
          <Tool w="200px" />
          <Tool w="180px" />
          <Tool w="180px" />
        </div>
        <Table cols={[["5em"], ["20em"], ["14em"], ["7em"]]} rows={10} />
      </div>
    </>
  );
}

/** The workspace dashboard (K-383): the view switch and client menu, then its panels. */
function WsInsights({ area }: { area: string }) {
  return (
    <>
      <Head filters={["240px", "260px"]} />
      <div className={area} {...hide}>
        {[5, 4].map((n, i) => (
          <section key={i} className="section panel">
            <SectionHead className="section-head k-head" />
            <Table wrap="box scroll-x" cols={[["16em"], ["5em"], ["5em"], ["5em"]]} rows={n} />
          </section>
        ))}
      </div>
    </>
  );
}

/** A workspace list page (drafts, history, conflicts, people, a panel's bills, the firm roll-up). */
function WsList({ area }: { area: string }) {
  return (
    <>
      <Head />
      <div className={area} {...hide}>
        <Table wrap="box scroll-x" cols={[["6em"], ["22em"], ["10em"], ["7em"]]} rows={10} />
      </div>
    </>
  );
}

/** Settings, alerts, Slack, reports, and the lobbying log: tabs or a note, then titled sections. */
/** Titled sections of tables, as a settings tab or a sections page draws its body. */
function SectionsBody() {
  return (
    <>
      {[4, 3].map((n, i) => (
        <section key={i} className="section">
          <SectionHead />
          <Table wrap="scroll-x" cols={[["12em"], ["8em"], ["6em"]]} rows={n} />
        </section>
      ))}
    </>
  );
}

/**
 * The body of a page whose head and tab row stay on screen in a layout (K-627, decision 0651), such
 * as a settings tab: only the sections load, never the frame around them.
 */
export function TabBodySkeleton() {
  return (
    <SkeletonBody className="sk-body">
      <div {...hide}>
        <SectionsBody />
      </div>
    </SkeletonBody>
  );
}

function WsSections({ area, tabs }: { area: string; tabs: boolean }) {
  return (
    <>
      <Head />
      <div className={area} {...hide}>
        {tabs ? (
          <nav className="settings-tabs">
            {["6em", "5em", "4em"].map((w, i) => (
              <span key={i} className="sk-tab">
                <Bar w={w} />
              </span>
            ))}
          </nav>
        ) : null}
        {[4, 3].map((n, i) => (
          <section key={i} className="section">
            <SectionHead />
            <Table wrap="box scroll-x" cols={[["12em"], ["8em"], ["6em"]]} rows={n} />
          </section>
        ))}
      </div>
    </>
  );
}

/** A workspace bill or draft: the head, then a main column beside the aside. */
function WsDetail({ area }: { area: string }) {
  return (
    <>
      <Head eyebrow title={2} actions={["112px"]} />
      <div className={area} {...hide}>
        <div className="aside-layout">
          <div>
            <section className="section">
              <SectionHead />
              <Table cols={[["5em"], ["22em"], ["6em"]]} rows={6} />
            </section>
          </div>
          <AsideLists groups={[2, 3, 2]} />
        </div>
      </div>
    </>
  );
}

/** A roll call inside a workspace. */
function WsVote({ area }: { area: string }) {
  return (
    <>
      <Head eyebrow title={2} />
      <div className={area} {...hide}>
        <section>
          <VoteResult />
        </section>
        <div className="seat-bar">
          <Tool className="seat-control" w="240px" />
          <Tool className="seat-control" w="200px" />
        </div>
        <Chart h="360px" />
      </div>
    </>
  );
}

/** A chamber inside a workspace: the view switch, the seat controls, the chart. */
function WsChamber({ area }: { area: string }) {
  return (
    <>
      <Head eyebrow meta={false} />
      <div className={area} {...hide}>
        <div className="view-switch">
          <Pill w="240px" kind="field" />
        </div>
        <div className="box pad">
          <div className="seat-controls">
            <Pill w="200px" kind="field" />
          </div>
          <Chart h="360px" />
        </div>
      </div>
    </>
  );
}

function body(shape: SkeletonShape, area: string): ReactNode {
  switch (shape) {
    case "home":
      return <Landing />;
    case "bills":
      return <Bills />;
    case "bill":
      return <Bill />;
    case "text":
      return <Text />;
    case "compare":
      return <Compare />;
    case "prose":
      return <Prose />;
    case "legal":
      return <Legal />;
    case "civic":
      return <Civic />;
    case "people":
      return <People />;
    case "person":
      return <Person />;
    case "committee":
      return <Committee />;
    case "form":
      return <Form section={false} />;
    case "reps":
      return <Reps />;
    case "dash":
      return <DashIndex />;
    case "dash-bands":
      return <DashBands />;
    case "dash-map":
      return <DashMap />;
    case "dash-table":
      return <DashTable />;
    case "orders":
      return <DashTable filters />;
    case "order":
      return <Order />;
    case "law":
      return <Law />;
    case "statutes":
      return <Statutes />;
    case "lobbying":
      return <Lobbying />;
    case "lobby":
      return <Lobby />;
    case "hearings":
      return <Hearings />;
    case "floor-votes":
      return <FloorVotes />;
    case "vote":
      return <Vote />;
    case "ws-folder":
      return <WsFolder area={area} />;
    case "ws-insights":
      return <WsInsights area={area} />;
    case "ws-list":
      return <WsList area={area} />;
    case "ws-tabs":
      return <WsSections area={area} tabs />;
    case "ws-sections":
      return <WsSections area={area} tabs={false} />;
    case "ws-detail":
      return <WsDetail area={area} />;
    case "ws-vote":
      return <WsVote area={area} />;
    case "ws-chamber":
      return <WsChamber area={area} />;
  }
}

/**
 * The skeleton for one page: `shape` from lib/page-loading.ts, at that page's `width`. `area` is a
 * workspace page's area classes (".ws-area ws-settings"), so its own rules apply to the skeleton.
 */
export function PageSkeleton({
  shape = "bills",
  width = "wide",
  area = "ws-area",
}: {
  shape?: SkeletonShape;
  width?: PageWidth;
  area?: string;
}) {
  // The home page and For organizations draw their own frame, with no page column (decision 0857).
  if (shape === "home") return <Frame page="home">{body(shape, area)}</Frame>;
  return <Frame page={pageClass(width)}>{body(shape, area)}</Frame>;
}

/** A loading.tsx's skeleton: the shape, width, and area lib/page-loading.ts gives `route`. */
export function RouteSkeleton({ route }: { route: SkeletonRoute }) {
  const { shape, width, area } = routeSkeleton(route);
  return <PageSkeleton shape={shape} width={width} area={area} />;
}
