// The K-242 panels of the workspace dashboard (decision 0318): the team's last 7 days, for members
// only, and the pipeline over time, stacked by stage group. Every count links to its bills
// (InsightCount), and every panel ends with its sources and as-of time. The trend is a chart only
// with 20 or more bills behind it, and a table otherwise (AGENTS.md section 8). The stage groups use
// the sequential scale (--s1 to --s4), never party or position colors. Labels are Neon's (Gemini),
// applied verbatim (K-456).
import type { CSSProperties } from "react";
import {
  TREND_GROUPS,
  TREND_SIDES,
  trendSample,
  type FigureQuery,
  type Insights,
  type PanelMeta,
  type Trend,
  type TrendGroup,
  type TrendSide,
} from "@/lib/data/insights";
import { formatDate, plural } from "@/lib/format";
import { MIN_CHART_BILLS } from "./Dashboard";
import { InsightCount, InsightPanelSection } from "./InsightPanel";
import { Segmented } from "./Segmented";
import { TrendSides } from "./TrendSides";

type Ctx = { slug: string; client: string | null; j: string | null };

const ROLE_LABELS: Record<string, string> = { owner: "Owner", admin: "Admin", editor: "Editor", viewer: "Viewer" };

export const TREND_LABELS: Record<TrendGroup, string> = {
  committee: "Introduced or in committee",
  moving: "Out of committee",
  passed: "Passed both or sent to the executive",
  enacted: "Enacted",
};
const SIDE_LABELS: Record<TrendSide, string> = { all: "All positions", support: "Support", oppose: "Oppose" };

function q(ctx: Ctx): Pick<FigureQuery, "client" | "j"> {
  return { client: ctx.client, j: ctx.j };
}

export function TeamPanel({ view, ctx }: { view: Insights; ctx: Ctx }) {
  const team = view.team;
  if (!team) return null;
  return (
    <InsightPanelSection name="team" meta={view.meta.team} note="Positions, notes, and logged contacts in the last 7 days">
      {team.members.length === 0 ? (
        <p className="empty box">No team members yet.</p>
      ) : (
        <div className="box scroll-x">
          <table className="t" data-team="">
            <caption className="sr-only">Each member&apos;s work on tracked bills in the last 7 days</caption>
            <thead>
              <tr>
                <th scope="col">Member</th>
                <th scope="col" className="num">
                  Positions set
                </th>
                <th scope="col" className="num">
                  Notes
                </th>
                <th scope="col" className="num">
                  Contacts logged
                </th>
              </tr>
            </thead>
            <tbody>
              {team.members.map((m) => (
                <tr key={m.user_id} data-member={m.user_id}>
                  <td data-label="">
                    {m.name} <span className="note">{ROLE_LABELS[m.role] ?? m.role}</span>
                  </td>
                  <td className="num">
                    <InsightCount
                      slug={ctx.slug}
                      n={m.position_bill_ids.length}
                      q={{ panel: "team", member: m.user_id, what: "positions", ...q(ctx) }}
                    />
                  </td>
                  <td className="num">
                    <InsightCount
                      slug={ctx.slug}
                      n={m.note_bill_ids.length}
                      q={{ panel: "team", member: m.user_id, what: "notes", ...q(ctx) }}
                    />
                  </td>
                  <td className="num">
                    {Object.keys(m.contacts_by_bill).length > 0 ? (
                      <InsightCount
                        slug={ctx.slug}
                        n={m.contacts}
                        q={{ panel: "team", member: m.user_id, what: "contacts", ...q(ctx) }}
                      />
                    ) : (
                      <span className="note">{m.contacts}</span>
                    )}
                    {m.contacts_other > 0 ? (
                      <div className="note" data-contacts-other="">
                        {plural(m.contacts_other, "with no tracked bill", "with no tracked bill")}
                      </div>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="note" data-unassigned="">
        Tracked bills with no one assigned:{" "}
        <InsightCount slug={ctx.slug} n={team.unassigned.length} q={{ panel: "team", what: "unassigned", ...q(ctx) }} />
      </p>
    </InsightPanelSection>
  );
}

/** The trend's own line under the panel: it reads app.ws_pipeline_daily, not ws_panels. */
function trendMeta(trend: Trend, meta: PanelMeta): PanelMeta {
  return { ...meta, computedAt: trend.computedAt ?? meta.computedAt };
}

function TrendHead({ side, sideHref }: { side: TrendSide; sideHref: (s: TrendSide) => string }) {
  return (
    <>
      <div className="section-head k-head">
        <h2 id="panel-trend">Pipeline over time</h2>
        <span className="note">Tracked bills by stage, one count a day (Washington time)</span>
      </div>
      <div className="view-switch" data-trend-side="">
        <Segmented
          label="Position"
          current={side}
          options={TREND_SIDES.map((s) => ({ value: s, label: SIDE_LABELS[s], href: sideHref(s) }))}
        />
      </div>
    </>
  );
}

/** The panel with all three positions drawn at once: a click on the switch only shows another one
 * (TrendSides, client side), so it never asks the server for the page again and never moves the
 * reader's place. */
export function TrendPanelSwitch({
  trends,
  meta,
  ctx,
  side,
  sideHref,
}: {
  trends: Record<TrendSide, Trend>;
  meta: PanelMeta;
  ctx: Ctx;
  side: TrendSide;
  sideHref: (s: TrendSide) => string;
}) {
  return (
    <section className="section panel" data-panel="trend" aria-labelledby="panel-trend">
      <div className="section-head k-head">
        <h2 id="panel-trend">Pipeline over time</h2>
        <span className="note">Tracked bills by stage, one count a day (Washington time)</span>
      </div>
      <TrendSides
        initial={side}
        label="Position"
        options={TREND_SIDES.map((s) => ({ value: s, label: SIDE_LABELS[s], href: sideHref(s) }))}
        panels={Object.fromEntries(
          TREND_SIDES.map((s) => [s, <TrendBody key={s} trend={trends[s]} meta={meta} ctx={ctx} side={s} />]),
        )}
      />
    </section>
  );
}

export function TrendPanel({
  trend,
  meta,
  ctx,
  side,
  sideHref,
}: {
  trend: Trend;
  meta: PanelMeta;
  ctx: Ctx;
  side: TrendSide;
  sideHref: (s: TrendSide) => string;
}) {
  return (
    <section className="section panel" data-panel="trend" aria-labelledby="panel-trend">
      <TrendHead side={side} sideHref={sideHref} />
      <TrendBody trend={trend} meta={meta} ctx={ctx} side={side} />
    </section>
  );
}

function TrendBody({ trend, meta, ctx, side }: { trend: Trend; meta: PanelMeta; ctx: Ctx; side: TrendSide }) {
  const days = trendSample(trend.days);
  const latest = days.at(-1);
  const max = Math.max(1, ...days.map((d) => d.total));
  const fig = (day: string, bucket?: TrendGroup): FigureQuery => ({ panel: "trend", on: day, bucket, lean: side, ...q(ctx) });
  return (
    <>
      {days.length === 0 || !latest ? (
        <p className="empty box">
          No daily counts yet. The dashboard job saves one each day, starting the first day it runs.
        </p>
      ) : (
        <>
          {trend.billCount >= MIN_CHART_BILLS ? (
            <figure className="chart box pad" data-trend-chart="">
              <ol className="trend-cols" aria-hidden="true">
                {days.map((d) => (
                  <li key={d.day} className="trend-col" title={`${formatDate(d.day)}: ${plural(d.total, "bill")}`}>
                    {TREND_GROUPS.map((g, i) =>
                      d.counts[g] > 0 ? (
                        <span
                          key={g}
                          className={`trend-seg ts${i + 1}`}
                          style={{ "--h": d.counts[g] / max } as CSSProperties}
                        />
                      ) : null,
                    )}
                  </li>
                ))}
              </ol>
              <div className="trend-axis note" aria-hidden="true">
                <span>{formatDate(days[0]?.day ?? latest.day)}</span>
                <span>{formatDate(latest.day)}</span>
              </div>
              <figcaption>
                <ul className="legend" data-trend-legend="">
                  {TREND_GROUPS.map((g, i) => (
                    <li key={g}>
                      <span className={`legend-bar ts${i + 1}`} /> {TREND_LABELS[g]}
                      <span className="num">
                        <InsightCount slug={ctx.slug} n={latest.counts[g]} q={fig(latest.day, g)} />
                      </span>
                    </li>
                  ))}
                </ul>
                <span className="note">Counts for {formatDate(latest.day)}.</span>
              </figcaption>
            </figure>
          ) : null}
          <details className="more mt-3" open={trend.billCount < MIN_CHART_BILLS} data-trend-table="">
            <summary>Daily counts</summary>
            <div className="scroll-x">
              <table className="t stack">
                <caption className="sr-only">Tracked bills by stage group on each day</caption>
                <thead>
                  <tr>
                    <th scope="col">Day</th>
                    {TREND_GROUPS.map((g) => (
                      <th key={g} scope="col" className="num">
                        {TREND_LABELS[g]}
                      </th>
                    ))}
                    <th scope="col" className="num">
                      Total
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {[...days].reverse().map((d) => (
                    <tr key={d.day} data-day={d.day}>
                      <td data-label="">
                        <time dateTime={d.day}>{formatDate(d.day)}</time>
                      </td>
                      {TREND_GROUPS.map((g) => (
                        <td key={g} className="num" data-label={TREND_LABELS[g]}>
                          <InsightCount slug={ctx.slug} n={d.counts[g]} q={fig(d.day, g)} />
                        </td>
                      ))}
                      <td className="num" data-label="Total">
                        <InsightCount slug={ctx.slug} n={d.total} q={fig(d.day)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </>
      )}
      <p className="source">Source: Kestrel daily snapshots of your lists.</p>
      {trendMeta(trend, meta).computedAt ? null : <p className="source">No daily counts yet.</p>}
    </>
  );
}
