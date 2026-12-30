// The four views of a rule code (K-1233, decision 1001): the Treemap, Icicle, Outline, and Web a code
// of statutes has (LawViews.tsx, StatuteWeb.tsx), counted by the register filings that change each part.
import Link from "next/link";
import { LawIcicle, LawTreemap, StatuteOutline, StatuteViewSwitch } from "@/components/LawViews";
import { StatuteWeb } from "@/components/StatuteWeb";
import type { RuleViewsData } from "@/lib/data/ruleViews";
import { formatCount, plural } from "@/lib/format";
import { withQuery } from "@/lib/paging";
import { LAW_LIST_ROWS, SHADE_MIN_BILLS, STATUTE_VIEWS, listedPage, ruleViewHref, shadeTotal, webTree, type StatuteView } from "@/lib/statutes/views";

type Query = Record<string, string | string[] | undefined>;
const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v) ?? "";

/** The view and the page of parts an address asks for; a rule page opens as an outline. */
export function ruleViewQuery(query: Query): { view: StatuteView; parts: string | null } {
  const view = one(query.view) as StatuteView;
  const parts = one(query.parts);
  return { view: STATUTE_VIEWS.includes(view) ? view : "outline", parts: parts && parts.length <= 200 ? parts : null };
}

export function RuleViewToolbar({ abbr, cite, view }: { abbr: string; cite: string | null; view: StatuteView }) {
  return (
    <div className="law-toolbar">
      <StatuteViewSwitch subject="rules" abbr={abbr} cite={cite} view={view} />
    </div>
  );
}

export function RuleViews({
  abbr,
  cite,
  scope,
  view,
  parts: after,
  data,
  changesHref,
}: {
  abbr: string;
  /** The part whose children are drawn; null for the whole code. */
  cite: string | null;
  /** What the count is about: "the WAC", "WAC 16-104". */
  scope: string;
  view: StatuteView;
  parts: string | null;
  data: RuleViewsData;
  /** Where the filings behind the counts are listed. */
  changesHref: string;
}) {
  const { children, subtree, total, ready, filings } = data;
  const page = listedPage(children, after);
  const next = page.more && page.last ? withQuery(ruleViewHref(abbr, cite, "outline"), {}, { parts: page.last.cite }) : null;
  const outline = (
    <StatuteOutline
      subject="rules"
      abbr={abbr}
      view="outline"
      roots={page.rows}
      subtree={subtree.rows}
      capped={subtree.capped}
      moreHref={next}
      start={page.start}
      total={children.length > LAW_LIST_ROWS ? children.length : undefined}
    />
  );
  const tree = view === "web" ? webTree(abbr, children, subtree.rows, "rules") : null;
  const shared = { subject: "rules", abbr, view, changesHref, table: false } as const;
  return (
    <>
      <p className="note law-bill-total">
        {!ready ? (
          "Filings have not been counted by part yet."
        ) : total > 0 ? (
          <>
            <Link href={changesHref} prefetch={false}>{plural(total, "filing")}</Link> on file {total === 1 ? "adds, amends, or repeals" : "add, amend, or repeal"} {scope}.
          </>
        ) : (
          `No filing on file adds, amends, or repeals ${scope}.`
        )}
      </p>
      {view === "treemap" ? (
        <LawTreemap {...shared} nodes={children} moreHref="#every-part" />
      ) : view === "icicle" ? (
        <LawIcicle {...shared} cite={cite} roots={children} subtree={subtree.rows} capped={subtree.capped} />
      ) : tree ? (
        <StatuteWeb
          subject="rules"
          abbr={abbr}
          roots={tree.roots}
          kids={tree.children}
          edges={[]}
          bills={filings}
          billTotal={total}
          changesHref={changesHref}
          outlineHref={ruleViewHref(abbr, cite, "outline")}
          fallback={outline}
        />
      ) : (
        outline
      )}
      {view === "treemap" || view === "icicle" ? (
        <>
          <p className="note">
            Area is the sections under a part.
            {shadeTotal(children) >= SHADE_MIN_BILLS ? " A filing that only mentions a part does not shade it." : null}
          </p>
          <details className="more law-every" id="every-part">
            <summary>List every part ({formatCount(children.length)})</summary>
            {outline}
          </details>
        </>
      ) : null}
    </>
  );
}
