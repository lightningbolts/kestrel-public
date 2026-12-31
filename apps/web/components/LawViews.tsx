// The four server-drawn views of a code's hierarchy (K-562): the squarified tree map, the icicle,
// the collapsible outline, and the view switch. The web view is the one client component
// (StatuteWeb.tsx); every other view is plain HTML and SVG, so it reads with scripts off.
import Link from "next/link";
import Form from "next/form";
import { formatCount, plural } from "@/lib/format";
import { displayHeading, type ChildNode, type SubTreeNode } from "@/lib/data/statutes";
import type { LawOverlay, OverlayNode } from "@/lib/workspace-slots/server";
import {
  LAW_LIST_ROWS,
  LAW_TREEMAP_BLOCKS,
  SHADE_MIN_BILLS,
  WEB_NODE_CAP,
  VIEW_LABELS,
  STATUTE_VIEWS,
  blockValue,
  icicleBands,
  icicleRuns,
  partChangesPath,
  partCount,
  partPath,
  partViewHref,
  shadeBins,
  largestBySize,
  lawMineHref,
  overlaySide,
  shadeBin,
  shadeTotal,
  squarify,
  statuteBillTotalText,
  type BandItem,
  type PartNote,
  type LawSubject,
  type StatuteSessionChoice,
  type StatuteView,
} from "@/lib/statutes/views";
import { rangeSummary } from "@/lib/paging";
import { MenuSelect } from "./MenuSelect";
import { Pager } from "./Pager";
import { PhoneRows } from "./PhoneRows";
import { later } from "@/lib/phoneRows";
import { Segmented } from "./Segmented";
import { StatuteChildren, citeNumberFor } from "./Statutes";

/**
 * How many bills change this part of the code this session, above every view (tree map, icicle,
 * outline, web, and tree), with the count linked to the full list below (K-642).
 */
export function StatuteBillTotal({
  total,
  scope,
  sessionName,
}: {
  total: number;
  scope: string;
  sessionName: string | null;
}) {
  const text = statuteBillTotalText(total, scope, sessionName);
  if (total <= 0) return <p className="note law-bill-total">{text}</p>;
  const count = plural(total, "bill");
  return (
    <p className="note law-bill-total">
      <Link href="#bills">{count}</Link>
      {text.slice(count.length)}
    </p>
  );
}

const MAP_WIDTH = 1000;
const MAP_HEIGHT = 520;
/** "Treemap" is one word, so the view segment fits one line at 375 px (audit 2026-12-06, finding 40). */
const VIEWS: Record<StatuteView, string> = { ...VIEW_LABELS, treemap: "Treemap" };
/** The four views, as the site's one-row segmented control. The choice stays in `?view=`. */
export function StatuteViewSwitch({
  abbr,
  cite,
  view,
  mine = false,
  session = null,
  subject = "statutes",
}: {
  abbr: string;
  cite: string | null;
  view: StatuteView;
  mine?: boolean;
  session?: string | null;
  subject?: LawSubject;
}) {
  return (
    <div className="law-view-switch">
      <Segmented
        label="View of the code"
        current={view}
        options={STATUTE_VIEWS.map((value) => ({
          value,
          label: VIEWS[value],
          href: partViewHref(subject, abbr, cite, value, mine, session),
        }))}
      />
    </div>
  );
}

/**
 * The session whose bill counts the page shows, as the site's themed select in a GET form that
 * submits on a choice. The view and "My bills" stay in the address with the session. With scripts
 * off, MenuSelect's native select picks a session and the form's button submits it.
 */
export function StatuteSessionSwitch({
  action,
  session,
  sessions,
  view,
  mine = false,
}: {
  /** The page the form reloads, such as "/law/wa" or "/law/wa/RCW-49". */
  action: string;
  session: string | null;
  sessions: StatuteSessionChoice[];
  view: StatuteView;
  mine?: boolean;
}) {
  if (sessions.length < 2) return null;
  return (
    <Form action={action} scroll={false} data-keep-scroll="" className="menu-form" data-law-session-switch="">
      <span className="label-inline">Session</span>
      <input type="hidden" name="view" value={view} />
      {mine ? <input type="hidden" name="mine" value="1" /> : null}
      <MenuSelect
        name="session"
        label="Session"
        defaultValue={session ?? sessions[0]?.identifier}
        submitOnChange
        options={sessions.map((row) => ({ value: row.identifier, label: row.name }))}
      />
      <noscript>
        <button className="btn" type="submit">
          Show
        </button>
      </noscript>
    </Form>
  );
}

/** "My bills": a signed-in workspace reader shades the maps by their tracked bills instead. */
export function StatuteMineToggle({
  abbr,
  cite,
  view,
  mine,
  workspace,
  session = null,
}: {
  abbr: string;
  cite: string | null;
  view: StatuteView;
  mine: boolean;
  workspace: { slug: string; name: string } | null;
  session?: string | null;
}) {
  if (!workspace) return null;
  return (
    <Link
      href={lawMineHref(abbr, cite, view, mine, session)}
      prefetch={false}
      className={mine ? "law-mine on" : "law-mine"}
      role="button"
      aria-pressed={mine}
      data-hold-nav=""
    >
      <span className="law-mine-label">{mine ? "Showing my bills" : "My bills"}</span>
      <span className="law-mine-ws">{workspace.name}</span>
    </Link>
  );
}

function shadeClass(bills: number, subject: LawSubject): string {
  return `law-shade-${shadeBin(bills, subject)}`;
}

/** One neutral fill while fewer than 20 bills or filings are behind the shading; the steps only after that. */
function blockFill(bills: number, node: OverlayNode | undefined, shaded: boolean, subject: LawSubject): string {
  if (!shaded) return "law-shade-0";
  if (node) return `law-pos-${overlaySide(node.support, node.oppose)}`;
  return shadeClass(bills, subject);
}

/** True when every structural block has no section count yet, so blocks size by children. */
function sizesByChildren(nodes: { level: string; sectionCount: number }[]): boolean {
  const structural = nodes.filter((node) => node.level !== "section");
  return structural.length > 0 && structural.every((node) => node.sectionCount === 0);
}

function blockLabel(cite: string, heading: string | null): string {
  return displayHeading(heading)?.replace(/\.$/, "") || cite;
}

/** The stepped legend of the current-session bill shading, and its under-20 alternative. */
export function ShadeLegend({ nodes: list, href = "#bills", subject = "statutes" }: { nodes: ChildNode[]; href?: string; subject?: LawSubject }) {
  const counts = shadeBins(subject).map((bin) => ({
    bin,
    nodes: list.filter((child) => shadeBin(child.bills, subject) === bin.shade).length,
  }));
  return (
    <div className="law-legend" data-law-legend>
      <ul className="law-legend-scale">
        {counts.map(({ bin, nodes }) => (
          <li key={bin.shade}>
            <span className={`law-swatch law-shade-${bin.shade}`} aria-hidden="true" />
            <span>{bin.label}</span>
            {nodes > 0 ? (
              <a href={href}>
                {formatCount(nodes)} {nodes === 1 ? "block" : "blocks"}
              </a>
            ) : null}
          </li>
        ))}
      </ul>
      <p className="law-legend-note">
        {subject === "rules" ? (
          <>
            Shade is the register filings on file that add, amend, or repeal each part.{" "}
            <a href={href}>{plural(shadeTotal(list), "filing")}</a> touch the parts above, counting a filing once
            for each part it changes.
          </>
        ) : (
          <>
            Shade is the bills that change each part this session.{" "}
            <a href={href}>{plural(shadeTotal(list), "bill")}</a> touch the parts below, counting a bill once for
            each part it changes; the list below counts each bill once.
          </>
        )}
      </p>
    </div>
  );
}

/** The position legend of "My bills": navy support, amber oppose, pale blue no position. */
export function OverlayLegend({ overlay }: { overlay: LawOverlay }) {
  const nodes = Object.values(overlay.nodes);
  const rows = [
    { side: "support" as const, label: "Support" },
    { side: "oppose" as const, label: "Oppose" },
    { side: "none" as const, label: "No position" },
  ];
  return (
    <div className="law-legend law-legend-pos" data-law-legend>
      <ul className="law-legend-scale">
        {rows.map((row) => (
          <li key={row.side}>
            <span className={`law-swatch law-pos-${row.side}`} aria-hidden="true" />
            <span>{row.label}</span>
            <a href="#bills">
              {formatCount(nodes.filter((node) => node.side === row.side).length)} blocks
            </a>
          </li>
        ))}
      </ul>
      <p className="law-legend-note">
        Shades are the bills your workspace tracks in this session and their position.{" "}
        <a href="#bills">{plural(overlay.totalBills, "tracked bill")}</a> behind this view.
      </p>
    </div>
  );
}

/** The bills table under the map, in place of the stepped legend, while fewer than 20 bills shade it. */
function UnderTwenty({
  abbr,
  nodes,
  overlay,
  table = true,
  subject = "statutes",
}: {
  abbr: string;
  nodes: ChildNode[];
  overlay: boolean;
  subject?: LawSubject;
  /** False when the page already lists the same parts below the map (K-755). */
  table?: boolean;
}) {
  return (
    <div className="law-under-twenty" data-law-table={table ? "" : undefined}>
      <p className="note">
        {subject === "rules" ? (
          <>Fewer than {SHADE_MIN_BILLS} filings on file change this part, so every block shares one color.</>
        ) : (
          <>
            Fewer than {SHADE_MIN_BILLS} bills {overlay ? "your workspace tracks " : ""}change this part this session,
            so every block shares one color.
          </>
        )}
      </p>
      {table ? (
        <StatuteChildren
          abbr={abbr}
          nodes={nodes}
          label="Parts of the code and the bills that change them"
        />
      ) : null}
    </div>
  );
}

function SizeNote({ byChildren }: { byChildren: boolean }) {
  return byChildren ? (
    <p className="note">Sizes count chapters until section counts are computed.</p>
  ) : null;
}

const TREEMAP_MORE = "\u0000more";

/**
 * The tree map: blocks for the direct children, area by sections, shade by this session's bills.
 * A level with more than `LAW_TREEMAP_BLOCKS` parts draws the largest by section count and one
 * "N more parts" block that links to the outline (K-755), so a code with thousands of parts does
 * not draw (or serialize) thousands of blocks.
 */
export function LawTreemap({
  abbr,
  view,
  nodes,
  overlay = null,
  session = null,
  table = true,
  moreHref,
  subject = "statutes",
  changesHref = "#bills",
}: {
  abbr: string;
  view: StatuteView;
  nodes: ChildNode[];
  overlay?: LawOverlay | null;
  session?: string | null;
  /** False when the page already lists the same parts below the map (K-755). */
  table?: boolean;
  /** Where the "N more parts" block goes; the outline of this level by default. */
  moreHref?: string;
  subject?: LawSubject;
  /** Where the bills or filings behind the shading are listed. */
  changesHref?: string;
}) {
  const byChildren = sizesByChildren(nodes);
  const capped = nodes.length > LAW_TREEMAP_BLOCKS;
  const shown = capped ? largestBySize(nodes, LAW_TREEMAP_BLOCKS, byChildren) : nodes;
  const drawn = overlay
    ? shown.map((child) => ({ ...child, bills: overlay.nodes[child.cite]?.bills ?? 0 }))
    : shown;
  if (drawn.length === 0) return <p className="empty box">The source lists nothing under this part.</p>;
  const shaded = overlay ? overlay.totalBills >= SHADE_MIN_BILLS : shadeTotal(drawn) >= SHADE_MIN_BILLS;
  const hidden = nodes.length - shown.length;
  const hiddenValue = hidden > 0
    ? nodes.reduce((sum, child) => sum + blockValue(child, byChildren), 0) -
      shown.reduce((sum, child) => sum + blockValue(child, byChildren), 0)
    : 0;
  const items = shown.map((child) => ({ key: child.cite, value: blockValue(child, byChildren) }));
  if (hidden > 0) items.push({ key: TREEMAP_MORE, value: Math.max(1, hiddenValue) });
  const rects = squarify(items, MAP_WIDTH, MAP_HEIGHT);
  const byCite = new Map(shown.map((child) => [child.cite, child]));
  const moreLink =
    moreHref ?? partViewHref(subject, abbr, shown[0]?.parentCite ?? null, "outline", overlay !== null, session);
  return (
    <div className="law-treemap" data-law-chart>
      <svg
        viewBox={`0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`}
        className="law-treemap-svg"
        role="group"
        aria-label={`Treemap of the code, sized by ${byChildren ? "its parts" : "sections"}${shaded ? `, shaded by ${subject === "rules" ? "filings" : "bills"}` : ""}`}
      >
        <defs>
          {rects.map((rect, i) => (
            <clipPath id={`tm-clip-${i}`} key={`c-${rect.key}`}>
              <rect
                x={rect.x + 5}
                y={rect.y + 4}
                width={Math.max(0, rect.width - 12)}
                height={Math.max(0, rect.height - 10)}
              />
            </clipPath>
          ))}
        </defs>
        {rects.map((rect, i) => {
          if (rect.key === TREEMAP_MORE) {
            const label = `${formatCount(hidden)} more ${hidden === 1 ? "part" : "parts"}`;
            const chars = Math.floor((rect.width - 16) / 8.6);
            const text = label.length <= chars ? label : "More";
            const showLabel = rect.width >= 76 && rect.height >= 26 && text.length > 0;
            return (
              <a key={rect.key} href={moreLink} className="law-block" aria-label={label}>
                <title>{label}</title>
                <rect
                  x={rect.x}
                  y={rect.y}
                  rx={3}
                  width={Math.max(0, rect.width - 2)}
                  height={Math.max(0, rect.height - 2)}
                  className="law-shade-0"
                />
                {showLabel ? (
                  <g clipPath={`url(#tm-clip-${i})`}>
                    <text x={rect.x + 8} y={rect.y + 20} className="law-block-label">
                      {text}
                    </text>
                  </g>
                ) : null}
              </a>
            );
          }
          const child = byCite.get(rect.key);
          if (!child) return null;
          const node = overlay?.nodes[child.cite];
          const label = blockLabel(child.cite, child.heading);
          const chars = Math.floor((rect.width - 16) / 8.6);
          const shortCite = child.cite.split(/\s+/).at(-1) ?? child.cite;
          // Show a complete heading, then citation, then section/chapter number when narrower.
          const text = label.length <= chars ? label : child.cite.length <= chars ? child.cite : shortCite;
          const labelMin = text.length * 8.6 + 16;
          const showLabel = rect.width >= labelMin && rect.height >= 26 && text.length > 0;
          const dark = shaded && (node ? node.side !== "none" : shadeBin(child.bills, subject) >= 3);
          const sizeText =
            byChildren && child.level !== "section"
              ? plural(child.children, "part")
              : child.level === "section"
                ? "Section"
                : plural(child.sectionCount, "section");
          const rawCount = `${sizeText}${node ? `, ${formatCount(node.bills)} tracked` : `, ${partCount(subject, child.bills)}`}`;
          const countChars = Math.floor((rect.width - 16) / 7.2);
          const countText =
            countChars >= 6
              ? rawCount.length > countChars
                ? (sizeText.length <= countChars ? sizeText : "")
                : rawCount
              : "";
          const showCount = rect.width >= 76 && rect.height >= 48 && countText.length > 0;
          return (
            <a
              key={rect.key}
              href={partViewHref(subject, abbr, child.cite, view, overlay !== null, session)}
              className={dark ? "law-block law-on-dark" : "law-block"}
              aria-label={`${label}, ${sizeText}, ${partCount(
                subject,
                node ? node.bills : child.bills,
              )}${subject === "rules" ? "" : " this session"}`}
            >
              <title>{`${label} — ${rawCount}`}</title>
              <rect
                x={rect.x}
                y={rect.y}
                rx={3}
                width={Math.max(0, rect.width - 2)}
                height={Math.max(0, rect.height - 2)}
                className={blockFill(child.bills, node, shaded, subject)}
              />
              {showLabel || showCount ? (
                <g clipPath={`url(#tm-clip-${i})`}>
                  {showLabel ? (
                    <text x={rect.x + 8} y={rect.y + 20} className="law-block-label">
                      {text}
                    </text>
                  ) : null}
                  {showCount ? (
                    <text x={rect.x + 8} y={rect.y + 38} className="law-block-count">
                      {countText}
                    </text>
                  ) : null}
                </g>
              ) : null}
            </a>
          );
        })}
      </svg>
      {capped ? (
        <p className="note">
          The map draws the largest {formatCount(shown.length)} parts.{" "}
          <Link href={moreLink} prefetch={false}>{formatCount(hidden)} more parts</Link>.
        </p>
      ) : null}
      <SizeNote byChildren={byChildren} />
      {shaded ? (
        overlay ? (
          <OverlayLegend overlay={overlay} />
        ) : (
          <ShadeLegend nodes={drawn} subject={subject} href={changesHref} />
        )
      ) : (
        <UnderTwenty abbr={abbr} nodes={drawn} overlay={overlay !== null} table={table} subject={subject} />
      )}
    </div>
  );
}

/** The icicle: the same hierarchy two levels deep as horizontal bands. */
export function LawIcicle({
  abbr,
  cite,
  view,
  roots,
  subtree,
  capped,
  overlay = null,
  session = null,
  table = true,
  subject = "statutes",
  changesHref = "#bills",
}: {
  abbr: string;
  subject?: LawSubject;
  changesHref?: string;
  cite: string | null;
  view: StatuteView;
  roots: ChildNode[];
  subtree: SubTreeNode[];
  capped: boolean;
  overlay?: LawOverlay | null;
  session?: string | null;
  /** False when the page already lists the same parts below the map (K-755). */
  table?: boolean;
}) {
  const byChildren = sizesByChildren(roots);
  const clipped = roots.length > LAW_TREEMAP_BLOCKS;
  const shown = clipped ? largestBySize(roots, LAW_TREEMAP_BLOCKS, byChildren) : roots;
  const drawn = overlay
    ? shown.map((child) => ({ ...child, bills: overlay.nodes[child.cite]?.bills ?? 0 }))
    : shown;
  if (drawn.length === 0) return <p className="empty box">The source lists nothing under this part.</p>;
  const shaded = overlay ? overlay.totalBills >= SHADE_MIN_BILLS : shadeTotal(drawn) >= SHADE_MIN_BILLS;
  const all = new Map<string, ChildNode | SubTreeNode>();
  for (const node of shown) all.set(node.cite, node);
  // Keep only the subtree under a part still drawn: a clipped root's children have no band to sit in.
  let grew = true;
  while (grew) {
    grew = false;
    for (const node of subtree) {
      if (all.has(node.cite) || !node.parentCite || !all.has(node.parentCite)) continue;
      all.set(node.cite, node);
      grew = true;
    }
  }
  const childCounts = new Map<string, number>();
  for (const node of all.values()) {
    if (!node.parentCite) continue;
    childCounts.set(node.parentCite, (childCounts.get(node.parentCite) ?? 0) + 1);
  }
  const items: BandItem[] = [...all.values()].map((node) => ({
    key: node.cite,
    parent: node.parentCite,
    value: blockValue(
      {
        level: node.level,
        sectionCount: node.sectionCount,
        children: "children" in node ? node.children : (childCounts.get(node.cite) ?? 1),
      },
      byChildren,
    ),
  }));
  const bands = icicleBands(items, MAP_WIDTH, 2, cite);
  // A part whose own parts were not read, or not all of them, is one block in the second row.
  const lastRead = capped ? subtree.findLast((node) => node.parentCite !== null && node.parentCite !== cite)?.parentCite : null;
  const whole = new Set(
    shown.filter((n) => n.level !== "section" && (n.sectionCount > 0 || (n.children ?? 0) > 0) && (!childCounts.has(n.cite) || n.cite === lastRead)).map((n) => n.cite),
  );
  const runs = icicleRuns(bands, (key) => all.get(key)?.parentCite ?? null, whole);
  const joined = runs.some((run) => run.keys.length > 1);
  const joinedNote = joined
    ? ` Neighbors too thin to draw share a block${shaded && !overlay ? ", shaded by the one that changes most" : ""}.`
    : "";
  const billsOf = (key: string) => overlay?.nodes[key]?.bills ?? all.get(key)?.bills ?? 0;
  type Drawn = { key: string; depth: number; x0: number; x1: number; open?: string; title?: string; label?: string };
  const drawnBands: Drawn[] = [
    ...bands.filter((band) => band.depth === 0),
    ...runs.map((run): Drawn => {
      const at = { depth: 1, x0: run.x0, x1: run.x1 };
      if (run.keys.length === 0) {
        const top = shown.find((node) => node.cite === run.parent);
        const count = top?.sectionCount ? plural(top.sectionCount, "section") : plural(top?.children ?? 0, "part");
        return { ...at, key: run.parent, title: `${run.parent}: ${count}`, label: count };
      }
      if (run.keys.length === 1) return { ...at, key: run.keys[0]! };
      const sections = run.keys.every((key) => all.get(key)?.level === "section");
      const count = plural(run.keys.length, sections ? "section" : "part");
      return {
        ...at,
        // The one that changes most stands for the block, so a change never hides among its neighbors.
        key: run.keys.reduce((most, key) => (billsOf(key) > billsOf(most) ? key : most)),
        open: run.parent,
        title: `${run.keys[0]} to ${run.keys.at(-1)}: ${count}`,
        label: count,
      };
    }),
  ];
  const rowH = 54;
  const rowGap = 4;
  const height = 2 * (rowH + rowGap) + 4;
  return (
    <div className="law-icicle" data-law-chart>
      <svg
        viewBox={`0 0 ${MAP_WIDTH} ${height}`}
        className="law-icicle-svg"
        role="group"
        aria-label={`Icicle of the code, two levels deep${shaded ? `, shaded by ${subject === "rules" ? "filings" : "bills"}` : ""}`}
      >
        <defs>
          {drawnBands.map((band, i) => (
            <clipPath id={`ic-clip-${i}`} key={`ic-c-${band.depth}-${band.key}`}>
              <rect
                x={band.x0 + 4}
                y={band.depth * (rowH + rowGap) + 2}
                width={Math.max(0, band.x1 - band.x0 - 8)}
                height={rowH - 4}
              />
            </clipPath>
          ))}
        </defs>
        {drawnBands.map((band, i) => {
          const node = all.get(band.key);
          if (!node) return null;
          const label = band.label ?? blockLabel(node.cite, node.heading);
          const width = Math.max(0.75, band.x1 - band.x0 - 1);
          const y = band.depth * (rowH + rowGap);
          const chart = overlay?.nodes[node.cite];
          const dark = shaded && (chart ? chart.side !== "none" : shadeBin(node.bills, subject) >= 3);
          const chars = Math.floor((width - 10) / 7.8);
          const shown =
            chars >= 4
              ? label.length <= chars
                ? label
                : band.label
                  ? "" // Half a count would read as another number.
                  : `${label.slice(0, chars - 1)}…`
              : "";
          return (
            <a
              key={`${band.depth}-${band.key}`}
              href={partViewHref(subject, abbr, band.open ?? node.cite, view, overlay !== null, session)}
              className={`law-band${dark ? " law-on-dark" : ""}${width < 4 ? " law-band-thin" : ""}`}
            >
              <title>{band.title ?? `${node.cite}${node.heading ? ` — ${node.heading}` : ""}`}</title>
              <rect
                x={band.x0}
                y={y}
                rx={2}
                width={width}
                height={rowH}
                className={blockFill(node.bills, chart, shaded, subject)}
              />
              {width >= 38 && shown ? (
                <g clipPath={`url(#ic-clip-${i})`}>
                  <text x={band.x0 + 6} y={y + 22} className="law-block-label">
                    {shown}
                  </text>
                  {width >= 76 && !band.label ? (
                    <text x={band.x0 + 6} y={y + 40} className="law-block-count">
                      {node.cite}
                    </text>
                  ) : null}
                </g>
              ) : null}
            </a>
          );
        })}
      </svg>
      <SizeNote byChildren={byChildren} />
      {clipped ? (
        <p className="note">
          The icicle draws the largest {formatCount(shown.length)} parts; open a part to go deeper.
        </p>
      ) : capped ? (
        <p className="note">The second row draws some parts as one block; open a part to see inside it.{joinedNote}</p>
      ) : null}
      {joined && (clipped || !capped) ? <p className="note">{joinedNote.trim()}</p> : null}
      {shaded ? (
        overlay ? (
          <OverlayLegend overlay={overlay} />
        ) : (
          <ShadeLegend nodes={drawn} subject={subject} href={changesHref} />
        )
      ) : (
        <UnderTwenty abbr={abbr} nodes={drawn} overlay={overlay !== null} table={table} subject={subject} />
      )}
    </div>
  );
}

function OutlineRow({
  abbr,
  node,
  kidsByParent,
  view,
  session,
  phone = false,
  row,
  subject,
}: {
  subject: LawSubject;
  /** The place among the outline's own rows, which fold on a phone; nested rows have none. */
  row?: number;
  abbr: string;
  node: (ChildNode | SubTreeNode) & PartNote;
  kidsByParent: Record<string, (ChildNode | SubTreeNode)[]>;
  view: StatuteView;
  session: string | null;
  /** The phone's copy of the responsive default: rows link each part at its own address. */
  phone?: boolean;
}) {
  // The responsive phone copy links each part at its own address, so the part page opens in the
  // same responsive default; the outline view keeps the reader in `?view=outline` (K-755).
  const href = phone
    ? partPath(subject, abbr, node.cite)
    : partViewHref(subject, abbr, node.cite, view, false, session);
  const label = displayHeading(node.heading)?.replace(/\.$/, "") || (subject === "rules" ? node.cite : citeNumberFor(abbr, node.cite));
  // A rule is known by its citation, so its row leads with it.
  const name = subject === "rules" && label !== node.cite ? <><span className="bill-no">{node.cite}</span> {label}</> : label;
  const allKids = kidsByParent[node.cite] ?? [];
  // One outline level never draws more than a page of rows; the rest sit on the part's own page,
  // where its outline starts again (K-755). Every part stays reachable by a link, scripts off.
  const kids = allKids.length > LAW_LIST_ROWS ? allKids.slice(0, LAW_LIST_ROWS) : allKids;
  const moreKids = allKids.length - kids.length;
  const counts = (
    <>
      {node.level !== "section" ? <span className="law-outline-count">{plural(node.sectionCount, "section")}</span> : null}
      {node.note ? <span className="law-outline-count">{node.note}</span> : null}
      <Link href={partChangesPath(subject, abbr, node.cite)} className="law-outline-count" prefetch={false}>
        {partCount(subject, node.bills)}
      </Link>
    </>
  );
  const fold = row === undefined ? {} : later(row);
  if (kids.length === 0) {
    return (
      <li {...fold}>
        <div className="law-outline-row">
          <Link href={href} prefetch={false}>{name}</Link>
          {counts}
        </div>
      </li>
    );
  }
  return (
    <li {...fold}>
      <details>
        <summary className="law-outline-row">
          <Link href={href} prefetch={false}>{name}</Link>
          {counts}
        </summary>
        <ul>
          {kids.map((kid) => (
            <OutlineRow key={kid.cite} abbr={abbr} node={kid} kidsByParent={kidsByParent} view={view} session={session} phone={phone} subject={subject} />
          ))}
          {moreKids > 0 ? (
            <li>
              <Link
                href={
                  phone
                    ? partPath(subject, abbr, node.cite)
                    : partViewHref(subject, abbr, node.cite, "outline", false, session)
                }
                prefetch={false}
              >
                {`More parts of ${label} (${formatCount(moreKids)})`}
              </Link>
            </li>
          ) : null}
        </ul>
      </details>
    </li>
  );
}

/** The accessible path: the hierarchy as nested lists under `<details>`, scripts off. */
export function StatuteOutline({
  abbr,
  view,
  roots,
  subtree,
  capped,
  overlay = null,
  session = null,
  moreHref = null,
  start = 1,
  total,
  phone = false,
  subject = "statutes",
}: {
  subject?: LawSubject;
  abbr: string;
  view: StatuteView;
  roots: ChildNode[];
  subtree: SubTreeNode[];
  capped: boolean;
  overlay?: LawOverlay | null;
  session?: string | null;
  /** Where the next page of this level's rows goes; null on a level that fits one page. */
  moreHref?: string | null;
  /** The row number of the first row here, for the pager's summary. */
  start?: number;
  /** Every row at this level, so the pager can say how many there are. */
  total?: number;
  /**
   * The phone's copy of the outline in the responsive default. The rows are the same paged
   * outline, but each links its part at the part's own address rather than `?view=outline`, so a
   * phone that opens part after part keeps the responsive default (K-755, decision 0719).
   */
  phone?: boolean;
}) {
  const kidsByParent: Record<string, (ChildNode | SubTreeNode)[]> = {};
  for (const node of subtree) {
    if (!node.parentCite) continue;
    const shownNode = overlay ? { ...node, bills: overlay.nodes[node.cite]?.bills ?? 0 } : node;
    (kidsByParent[node.parentCite] ??= []).push(shownNode);
  }
  const shown = overlay
    ? roots.map((node) => ({ ...node, bills: overlay.nodes[node.cite]?.bills ?? 0 }))
    : roots;
  return (
    <div className="law-outline" data-law-outline>
      {shown.length === 0 ? (
        <p className="empty box">The source lists nothing under this part.</p>
      ) : (
        <PhoneRows total={shown.length} noun="parts on this page">
          <ul>
            {shown.map((node, i) => (
              <OutlineRow
                key={node.cite}
                row={i}
                abbr={abbr}
                node={node}
                kidsByParent={kidsByParent}
                view={view}
                session={session}
                phone={phone}
                subject={subject}
              />
            ))}
          </ul>
        </PhoneRows>
      )}
      {capped ? (
        <p className="note">The outline shows the first part of this branch; open a part to go deeper.</p>
      ) : null}
      {moreHref || total !== undefined ? (
        <Pager
          summary={rangeSummary({ one: "Part", many: "Parts" }, start, shown.length, total)}
          nextHref={moreHref}
          nextLabel={`Next ${formatCount(LAW_LIST_ROWS)} parts`}
        />
      ) : null}
    </div>
  );
}

export const LAW_CAPS = { nodes: WEB_NODE_CAP, levels: 2 } as const;
