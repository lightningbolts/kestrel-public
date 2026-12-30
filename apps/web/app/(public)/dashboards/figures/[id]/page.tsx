// The bills (or members) behind one dashboard number (spec section 7: "Every number links to the
// bills behind it"). The list is the one the dashboard job stored with the number, so the count
// on the dashboard and the length of this list always agree.
import type { Metadata } from "next";
import Link from "next/link";
import { perRequest } from "@/lib/requestCache";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { PanelSource, PANEL_TITLES, figureTitle, formatValue, showsOne } from "@/components/Dashboard";
import { PersonName } from "@/components/PersonName";
import { PageShell } from "@/components/PageShell";
import { ShareButton } from "@/lib/workspace-slots/client";
import { Pager } from "@/components/Pager";
import { rangeSummary } from "@/lib/paging";
import { figurePage, type FigurePage } from "@/lib/data/dashboards";
import { clampedPage, lastPageOf, pageParam } from "@/lib/params";
import { formatDate } from "@/lib/format";
import { POPULATION_DATE } from "@/lib/map/copy";
import { isStage, stageLabel } from "@/lib/stages";
import { StageBar } from "@/components/StageBar";
import { BILL_TYPE_LABELS, type BillTypeGroup } from "@/lib/map/billTypes";

export const dynamic = "force-dynamic";

/**
 * What a figure counts, after its value in the title ("12 bills introduced"), with the singular for a
 * value of 1, and what the list below it holds when that is not plain from the title. The
 * explanation goes on the meta line, not in the title (decision 0083).
 */
type Words = { one: string; many: string; behind?: string };
const same = (words: string, behind?: string): Words => ({ one: words, many: words, behind });
const MEASURE_WORDS: Record<FigurePage["figure"]["measure"], Words> = {
  seats: { one: "seat", many: "seats" },
  delegates: { one: "delegate (non-voting)", many: "delegates (non-voting)" },
  introduced: { one: "bill introduced", many: "bills introduced" },
  passed: { one: "bill passed", many: "bills passed" },
  bills: { one: "bill", many: "bills" },
  sponsored: { one: "bill sponsored", many: "bills sponsored" },
  unity: same("average party unity", "These are the bills with roll call votes counted in this average."),
  unity_votes: { one: "roll call on these bills", many: "roll calls on these bills" },
  enacted: { one: "bill enacted", many: "bills enacted" },
  enactment_rate: same("of this session's bills enacted", "These are the bills enacted."),
  acted_7d: { one: "bill acted on in the last seven days", many: "bills acted on in the last seven days" },
  actions_per_week: {
    one: "action a week over the last four weeks",
    many: "actions a week over the last four weeks",
    behind: "These are the bills acted on in the last four weeks.",
  },
  median_days: {
    one: "day (median) to pass the first chamber",
    many: "days (median) to pass the first chamber",
    behind: "These are the bills that passed the first chamber.",
  },
  multi_sponsor: { one: "bill with two or more sponsors", many: "bills with two or more sponsors" },
  bipartisan_share: same("of bills with two or more sponsors are bipartisan", "These are the bipartisan bills."),
  top_topic: same("change in share of bills from the previous session", "These are the bills on this topic."),
  share_change: same("change in share of bills from the previous session", "These are the bills on this topic."),
  referred: { one: "bill referred to committee", many: "bills referred to committee" },
  reported: { one: "bill reported out of committee", many: "bills reported out of committee" },
  reported_share: same("of referred bills reported out", "These are the bills reported out."),
  waiting: { one: "bill still in committee", many: "bills still in committee" },
  passed_share: same("of sponsored bills passed their chamber", "These are the bills that passed."),
  missed_rate: same("of roll call votes missed", "These are the bills where this member missed a roll call."),
  cosponsor_bipartisan: same(
    "of sponsored bills with two or more sponsors are bipartisan",
    "These are the bills with two or more sponsors.",
  ),
  polsby_popper: same("Polsby–Popper compactness score (1 is a circle)", "These are the district's members."),
  residents_per_seat: same(`estimated residents per seat (${POPULATION_DATE})`, "These are the chamber's members."),
};

function measureWords(f: FigurePage["figure"]): Words & { words: string } {
  const w = MEASURE_WORDS[f.measure];
  // Singular when the number as shown reads 1 ("1 action a week" for 0.96), K-322.
  return { ...w, words: showsOne(f) ? w.one : w.many };
}

/** A stage's figure is stored under the stage's code; show its name, "To the President" for Congress. */
function labelOf(f: FigurePage["figure"]): string {
  if (f.panel === "bottlenecks" && f.measure === "bills" && isStage(f.grp)) return stageLabel(f.grp, f.scope);
  return f.label;
}

function backLink(scope: string, legislature: FigurePage["legislature"], type: BillTypeGroup = "all"): { href: string; label: string } {
  // The dashboard or map counting the same bill-type group (K-453).
  const q = type === "all" ? "" : `?type=${type}`;
  if (legislature && legislature.abbr === scope) return { href: `/dashboards/${scope}${q}`, label: legislature.title };
  return { href: `/dashboards/districts/${scope}${q}`, label: "District map" };
}

// `cache` lets the title and the page share one read per request.
const loadFigurePage = perRequest((id: string, page: number) =>
  sharedRead(["figure", id, page], (client) => figurePage(client, id, page)),
);

/**
 * The figure at the page asked for, or at its last page when the address asks past it (K-413):
 * `?page=999999` shows the last page and names no cache entry of its own.
 */
const loadFigure = perRequest((id: string, asked: number) =>
  clampedPage(asked, (page) => loadFigurePage(id.toLowerCase(), page), (d) => lastPageOf(d.figure.total, d.pageSize)),
);

export async function generateMetadata({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}): Promise<Metadata> {
  const { id } = await params;
  const data = /^[0-9a-f-]{36}$/i.test(id) ? (await loadFigure(id, pageParam((await searchParams).page))).data : null;
  if (!data) return { title: "Figure not found" };
  const f = data.figure;
  const w = measureWords(f);
  return { title: figureTitle(labelOf(f), formatValue(f), w.words), description: w.behind };
}

export default route.public(async function FigurePageView({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) notFound();
  const { page, data } = await loadFigure(id, pageParam((await searchParams).page));
  if (!data) notFound();
  const { figure: f, panel, chamberName, bills, members, pageSize } = data;
  const back = backLink(f.scope, data.legislature, f.billType);
  const pages = Math.max(1, Math.ceil(f.total / pageSize));
  const from = (page - 1) * pageSize + 1;
  const to = Math.min(f.total, page * pageSize);
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/dashboards">Dashboards</Link> / <Link href={back.href}>{back.label}</Link> / {PANEL_TITLES[f.panel]}
        </>
      }
      // The panel's name is the last crumb; the eyebrow adds the chamber and session.
      eyebrow={[chamberName, panel.sessionName, f.billType === "all" ? null : BILL_TYPE_LABELS[f.billType]]}
      title={figureTitle(labelOf(f), formatValue(f), measureWords(f).words)}
      meta={measureWords(f).behind}
      actions={
        <ShareButton
          target={{
            type: "figure",
            id: f.id,
            url: `/dashboards/figures/${f.id}`,
            title: figureTitle(labelOf(f), formatValue(f), measureWords(f).words),
            jurisdiction: data.legislature?.title ?? null,
          }}
        />
      }
    >
      {/* The dashboards' look, from the State board (K-378, decision 0449). */}
      <div className="dash">
      <section>
        {f.total === 0 ? (
          <p className="empty box">
            {f.kind === "members" ? "No members match this figure." : "No bills match this figure."}{" "}
            <Link href={back.href}>Back to the dashboard</Link>.
          </p>
        ) : f.kind === "members" ? (
          <div className="box scroll-x">
            <table className="t">
              <thead>
                <tr>
                  <th scope="col">Member</th>
                </tr>
              </thead>
              <tbody>
                {members.map((m) => (
                  <tr key={m.id}>
                    <td>
                      <PersonName id={m.id} name={m.name} party={m.party} district={m.district} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="box scroll-x">
            <table className="t">
              <thead>
                <tr>
                  <th scope="col">Bill</th>
                  <th scope="col">Title</th>
                  <th scope="col">Stage</th>
                  <th scope="col">Last action</th>
                </tr>
              </thead>
              <tbody>
                {bills.map((b) => (
                  <tr key={b.id}>
                    <td>
                      <Link className="bill-no" href={b.path}>
                        {b.identifier}
                      </Link>
                    </td>
                    <td>
                      <span className="clamp-3" title={b.title}>
                        {b.title}
                      </span>
                    </td>
                    <td>{isStage(b.stage) ? <StageBar stage={b.stage} lastLive={b.lastLive} abbr={b.abbr} /> : b.stage}</td>
                    <td>{formatDate(b.lastActionOn)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {pages > 1 ? (
          <Pager
            summary={rangeSummary(
              f.kind === "members" ? { one: "Member", many: "Members" } : { one: "Bill", many: "Bills" },
              from,
              to - from + 1,
              f.total,
            )}
            firstHref={page > 1 ? `/dashboards/figures/${id}` : null}
            prevHref={page > 1 ? `/dashboards/figures/${id}?page=${page - 1}` : null}
            nextHref={page < pages ? `/dashboards/figures/${id}?page=${page + 1}` : null}
          />
        ) : null}
        <PanelSource panel={panel} shown={[f]} />
      </section>
      </div>
    </PageShell>
  );
});
