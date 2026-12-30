// The K-238 and K-239 panels of the workspace dashboard (decision 0315): needs attention, cutoffs,
// this week by day, and the district map with its table. Every count links to its bills
// (InsightCount), every panel ends with its sources and as-of time (InsightPanelSection), and the
// rows are the insights job's precomputed rows (AGENTS.md rule 25). Labels here are placeholders
// until Neon's words arrive; the pull request lists them.
import Link from "next/link";
import Form from "next/form";
import { Fragment } from "react";
import { MenuSelect } from "./MenuSelect";
import {
  ALL_MEASURES,
  ATTENTION_KEYS,
  ATTENTION_WORDS,
  districtFigure,
  type AttentionKey,
  type DistrictMapRow,
  type DistrictMember,
  type FigureQuery,
  type HearingRow,
  type Insights,
  type LegacyCutoffRow,
  figureHref,
} from "@/lib/data/insights";

// The chosen-map default moved to lib/data/insights (K-729) so the AI facts builder shares it; the
// component's importers keep this name.
export { defaultMap } from "@/lib/data/insights";
import { DEFAULT_TIME_ZONE, formatDate, formatTime, plural } from "@/lib/format";
import { STATE_NAMES } from "@/lib/fips";
import { Pager } from "./Pager";
import { PhoneRows, ShowAllLink } from "./PhoneRows";
import { DASHBOARD_ROWS, later } from "@/lib/phoneRows";
import { PersonName } from "./PersonName";
import { WS_DISTRICT_COPY as DCOPY } from "@/lib/map/workspace-district-copy";
import { DISTRICT_MAP_MODES } from "@/lib/map/district-modes";
import { WorkspaceDistrictMap, type DistrictMapDistrict } from "@/components/map/WorkspaceDistrictMap";
import { InsightCount, InsightPanelSection, PositionFor } from "./InsightPanel";
import { logHref } from "@/lib/lobbying/prefill";

// The district map draws at 5 tracked bills in a legislature (decision 0697, the owner's call),
// below AGENTS.md section 8's 20 for charts: it shows where the bills are, with the table below.
const MAP_MIN_BILLS = 5;
/** Days left at or under this show in the warning color (decision 0315). */
const CUTOFF_WARN_DAYS = 3;
/** This week shows this many rows, then a link to the rest (decision 0315). */
export const WEEK_ROWS = 60;
/** Members per page in the district table: the busiest first, the rest on the pages after (K-1063). */
export const DISTRICT_ROWS = 10;

/** The members with the most tracked bills behind them first; ties keep the district order. */
export function busiestFirst(members: readonly DistrictMember[]): DistrictMember[] {
  const bills = (m: DistrictMember) => new Set(ALL_MEASURES.flatMap((k) => m.figures[k])).size;
  return members.map((m) => ({ m, n: bills(m) })).sort((a, b) => b.n - a.n).map((x) => x.m);
}

const ATTENTION_LABELS: Record<AttentionKey, { label: string; note: string }> = {
  cutoff_risk: {
    label: ATTENTION_WORDS.cutoff_risk,
    note: "in the next 14 days",
  },
  hearings: { label: ATTENTION_WORDS.hearings, note: "in the next 7 days" },
  votes: { label: ATTENTION_WORDS.votes, note: "in the last 7 days" },
  review: { label: ATTENTION_WORDS.review, note: "a newer version is out" },
  no_position: {
    label: ATTENTION_WORDS.no_position,
    note: "tracked but not graded",
  },
};

/** `log`: the viewer may add to the lobbying log, so hearings offer "Log a contact" (K-241). */
type Ctx = { slug: string; client: string | null; j: string | null; log?: boolean };

export function AttentionPanel({ view, ctx }: { view: Insights; ctx: Ctx }) {
  return (
    <InsightPanelSection name="attention" meta={view.meta.attention} note="What needs you now">
      <div className="box scroll-x">
        <table className="t" data-attention="">
          <tbody>
            {ATTENTION_KEYS.map((k) => (
              <tr key={k} data-key={k}>
                <td data-label="">
                  {ATTENTION_LABELS[k].label} <span className="note">{ATTENTION_LABELS[k].note}</span>
                </td>
                <td className="num">
                  <InsightCount
                    slug={ctx.slug}
                    n={view.attention[k].length}
                    q={{ panel: "attention", key: k, ...q(ctx) }}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </InsightPanelSection>
  );
}

function q(ctx: Ctx): Pick<FigureQuery, "client" | "j"> {
  return { client: ctx.client, j: ctx.j };
}

export function CutoffsPanel({ view, ctx }: { view: Insights; ctx: Ctx }) {
  const { upcoming, missed } = view.cutoffs;
  const many = view.legislatures.length > 1 && !ctx.j;
  return (
    <InsightPanelSection
      name="cutoffs"
      meta={view.meta.cutoffs}
      note="Cutoffs in the next 14 days and the tracked bills they bind"
    >
      {upcoming.length === 0 ? (
        <p className="empty box">No cutoffs in the next 14 days for tracked bills.</p>
      ) : (
        <div className="box scroll-x">
          <table className="t" data-cutoffs="">
            <thead>
              <tr>
                <th scope="col">Cutoff</th>
                <th scope="col" className="num">
                  Days left
                </th>
                <th scope="col" className="num">
                  You support: would die
                </th>
                <th scope="col" className="num">
                  You oppose: still alive
                </th>
                <th scope="col" className="num">
                  Other tracked bills
                </th>
              </tr>
            </thead>
            <tbody>
              {upcoming.map((c) => (
                <tr key={c.id} data-cutoff={c.id}>
                  <td data-label="">
                    <time dateTime={c.on}>{formatDate(c.on, { weekday: true })}</time>
                    {": "}
                    {c.url ? <a href={c.url}>{c.label}</a> : c.label}
                    {many ? <span className="note"> {c.legislature}</span> : null}
                    {c.chamber_name ? <span className="note">, {c.chamber_name}</span> : null}
                    {c.exempt_note ? <div className="note">{c.exempt_note}</div> : null}
                  </td>
                  <td className="num">
                    <span className={c.days_left <= CUTOFF_WARN_DAYS ? "warn-text" : undefined} data-days={c.days_left}>
                      {c.days_left === 0 ? "Today" : c.days_left}
                    </span>
                  </td>
                  {c.cutoff_kind === "other" ? (
                    <td className="num note" colSpan={3}>
                      Date only
                    </td>
                  ) : (
                    (["risk", "threat", "other"] as const).map((side) => (
                      <td key={side} className="num">
                        <InsightCount
                          slug={ctx.slug}
                          n={c[`${side}_bill_ids`].length}
                          q={{
                            panel: "cutoffs",
                            cutoff: c.id,
                            side,
                            ...q(ctx),
                          }}
                        />
                      </td>
                    ))
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {missed.length > 0 ? (
        <>
          {/* A heading above the box, not a caption the browser centres (L-N3c); it still names the table. */}
          <h3 id="cutoffs-missed">
            Likely dead: open tracked bills past a cutoff of the current session (
            <InsightCount
              slug={ctx.slug}
              n={new Set(missed.map((m) => m.bill_id)).size}
              q={{ panel: "cutoffs", cutoff: "missed", ...q(ctx) }}
            />
            )
          </h3>
          <PhoneRows show={DASHBOARD_ROWS} total={missed.length} noun="bills">
            <div className="box scroll-x" data-missed="">
              <table className="t" aria-labelledby="cutoffs-missed">
                <thead>
                  <tr>
                    <th scope="col">Bill</th>
                    <th scope="col">Position</th>
                    <th scope="col">Cutoff</th>
                  </tr>
                </thead>
                <tbody>
                  {missed.map((m, i) => (
                    <tr key={`${m.bill_id}|${m.position}`} {...later(i, DASHBOARD_ROWS)}>
                      <td data-label="">
                        <Link className="bill-no" href={`/w/${ctx.slug}/bills/${m.bill_id}`}>
                          {m.identifier}
                        </Link>
                        <span className="clamp-3" title={m.title}>
                          {m.title}
                        </span>
                      </td>
                      <td>
                        <PositionFor value={m.position} clientName={m.clientName} />
                      </td>
                      <td>
                        Likely dead under the <time dateTime={m.on}>{formatDate(m.on)}</time>{" "}
                        {m.url ? <a href={m.url}>{m.label}</a> : m.label}
                        {m.exempt_note ? <div className="note">{m.exempt_note}</div> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </PhoneRows>
        </>
      ) : null}
    </InsightPanelSection>
  );
}

function dayOf(r: HearingRow | LegacyCutoffRow): string {
  if (r.kind === "cutoff") return r.on;
  if (r.day) return r.day;
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: DEFAULT_TIME_ZONE,
  }).format(new Date(r.at));
}

function Testimony({ t }: { t: NonNullable<HearingRow["testimony"]> }) {
  const sides = (["pro", "con", "other"] as const).filter((s) => t.orgs[s] > 0 || t.people[s] > 0);
  if (sides.length === 0) return null;
  const word = { pro: "Pro", con: "Con", other: "Other" } as const;
  return (
    <div className="note" data-testimony="">
      Signed in:{" "}
      {sides.map((s, i) => (
        <span key={s}>
          {i > 0 ? "; " : ""}
          {word[s]} {plural(t.orgs[s], "organization")}
          {t.org_names[s].length > 0
            ? ` (${t.org_names[s].join(", ")}${t.orgs[s] > t.org_names[s].length ? ", and others" : ""})`
            : ""}
          {t.people[s] > 0 ? `, ${plural(t.people[s], "person", "people")}` : ""}
        </span>
      ))}
    </div>
  );
}

export function WeekPanel({ view, ctx, all, allHref }: { view: Insights; ctx: Ctx; all: boolean; allHref: string }) {
  const rows = all ? view.thisWeek : view.thisWeek.slice(0, WEEK_ROWS);
  const days = new Map<string, (HearingRow | LegacyCutoffRow)[]>();
  for (const r of rows) {
    const d = dayOf(r);
    days.set(d, [...(days.get(d) ?? []), r]);
  }
  const many = view.legislatures.length > 1 && !ctx.j;
  let before = 0;
  return (
    <InsightPanelSection
      name="this_week"
      meta={view.meta.this_week}
      note="Hearings and possible committee votes in the next 7 days"
    >
      {view.thisWeek.length === 0 ? (
        <p className="empty box">Nothing scheduled for tracked bills.</p>
      ) : (
        // Past the server's 60 rows the "Show all N rows" link is the list's one control, and a
        // reader who followed it sees every row.
        <PhoneRows
          key={all ? "all" : "some"}
          show={DASHBOARD_ROWS}
          total={rows.length}
          noun="items"
          defaultOpen={all}
          ownControl={!all && view.thisWeek.length > WEEK_ROWS}
        >
            {[...days].map(([day, list]) => {
              // The row's place across every day, so a phone folds the week and not each day.
              const first = before;
              before += list.length;
              return (
              <Fragment key={day}>
                <h3 id={`week-${day}`} {...later(first, DASHBOARD_ROWS)}>
                  <time dateTime={day}>{formatDate(day, { weekday: true })}</time>
                </h3>
                <div className="box scroll-x" data-day={day} {...later(first, DASHBOARD_ROWS)}>
                  <table className="t" aria-labelledby={`week-${day}`}>
                    <thead>
                      <tr>
                        <th scope="col">Time</th>
                        <th scope="col">What</th>
                        <th scope="col">Bill</th>
                      </tr>
                    </thead>
                    <tbody>
                      {list.map((r, i) =>
                        r.kind === "cutoff" ? (
                          <tr key={`c${i}`} {...later(first + i, DASHBOARD_ROWS)}>
                            <td data-label="">All day</td>
                            <td>Cutoff: {r.url ? <a href={r.url}>{r.label}</a> : r.label}</td>
                            <td>
                              <InsightCount
                                slug={ctx.slug}
                                n={r.bill_ids.length}
                                q={{
                                  panel: "cutoff",
                                  on: r.on,
                                  label: r.label,
                                  ...q(ctx),
                                }}
                              />{" "}
                              open {r.bill_ids.length === 1 ? "bill" : "bills"}
                            </td>
                          </tr>
                        ) : (
                          <tr key={`h${i}`} {...later(first + i, DASHBOARD_ROWS)}>
                            <td data-label="">
                              <time dateTime={r.at}>{formatTime(r.at, r.tz ?? DEFAULT_TIME_ZONE)}</time>
                            </td>
                            <td>
                              {r.kind === "vote" ? "Possible committee vote" : "Public hearing"}
                              {r.committee ? `, ${r.committee}` : ""}
                              {many && r.legislature ? <span className="note"> ({r.legislature})</span> : null}
                              {r.status && r.status !== "scheduled" ? <span className="note"> ({r.status})</span> : null}
                              {r.location || r.agenda_url ? (
                                <div className="note">
                                  {r.location ?? ""}
                                  {r.location && r.agenda_url ? ". " : ""}
                                  {r.agenda_url ? <a href={r.agenda_url}>Agenda</a> : null}
                                </div>
                              ) : null}
                              {r.testimony ? <Testimony t={r.testimony} /> : null}
                            </td>
                            <td>
                              <Link className="bill-no" href={`/w/${ctx.slug}/bills/${r.bill_id}`}>
                                {r.identifier}
                              </Link>{" "}
                              <PositionFor value={r.position} clientName={r.clientName} />
                              {ctx.log && r.day ? (
                                <div className="no-print">
                                  <Link
                                    className="note"
                                    data-log-contact=""
                                    href={logHref(ctx.slug, {
                                      on: r.day,
                                      bill: r.identifier,
                                      j: r.abbr,
                                      client: ctx.client,
                                      contact: r.committee,
                                      subject: r.title,
                                    })}
                                  >
                                    Log a contact
                                  </Link>
                                </div>
                              ) : null}
                            </td>
                          </tr>
                        ),
                      )}
                    </tbody>
                  </table>
                </div>
              </Fragment>
              );
            })}
            {!all && view.thisWeek.length > WEEK_ROWS ? (
              <p className="note" data-week-more="" data-hold-nav="">
                <ShowAllLink href={allHref}>Show all {view.thisWeek.length} rows</ShowAllLink>
              </p>
            ) : null}
        </PhoneRows>
      )}
    </InsightPanelSection>
  );
}

export function mapName(r: Pick<DistrictMapRow, "layer" | "abbr">): string {
  return `${STATE_NAMES[r.abbr] ?? r.abbr.toUpperCase()}, ${DCOPY.layers[r.layer]}`;
}

export function DistrictsPanel({
  view,
  ctx,
  map,
  members,
  tilesUrl,
  page,
  pageHref,
  hidden,
}: {
  view: Insights;
  ctx: Ctx;
  map: DistrictMapRow | null;
  members: DistrictMember[];
  tilesUrl: string | null;
  page: number;
  pageHref: (page: number) => string;
  /** Query parameters the map switch form keeps. */
  hidden: Record<string, string>;
}) {
  const fig = (m: DistrictMember | null, districtId: string, measure: (typeof ALL_MEASURES)[number], n: number) =>
    map ? (
      <InsightCount
        slug={ctx.slug}
        n={n}
        q={{
          panel: "district",
          layer: map.layer,
          state: map.abbr,
          district: districtId,
          person: m?.personId,
          measure,
          ...q(ctx),
        }}
      />
    ) : null;
  const districts: DistrictMapDistrict[] = map
    ? [...new Map(members.map((m) => [m.districtId, m])).values()].map((m) => {
        const counts = Object.fromEntries(
          DISTRICT_MAP_MODES.map((k) => [k, districtFigure(members, m.districtId, k).length]),
        ) as DistrictMapDistrict["counts"];
        return {
          id: m.districtId,
          name: m.districtName || m.code,
          counts,
          members: members
            .filter((x) => x.districtId === m.districtId)
            .map((x) => ({ id: x.personId, name: x.name, party: x.party })),
        };
      })
    : [];
  // One address for the map to finish with a district and a measure: four written out for each of a
  // hundred districts was most of the panel's weight (K-1063).
  const billsHref = map ? figureHref(ctx.slug, { panel: "district", layer: map.layer, state: map.abbr, ...q(ctx) }) : "";
  const pages = Math.ceil(members.length / DISTRICT_ROWS);
  // A page past the end (a stale link, a hand-typed number) shows the last page.
  page = Math.min(page, Math.max(1, pages));
  const shown = busiestFirst(members).slice((page - 1) * DISTRICT_ROWS, page * DISTRICT_ROWS);
  return (
    <InsightPanelSection name="districts" meta={view.meta.districts} note={DCOPY.note}>
      {!map ? (
        <p className="empty box">{DCOPY.empty}</p>
      ) : (
        <>
          <div className="view-switch">
            {view.districts.length > 1 ? (
              <Form action={`/w/${ctx.slug}/insights`} scroll={false} data-keep-scroll="" className="row menu-form" data-map-switch="">
                {Object.entries(hidden).map(([k, v]) => (
                  <input key={k} type="hidden" name={k} value={v} />
                ))}
                <span className="label-inline">{DCOPY.layerLabel}</span>
                <MenuSelect
                  name="dmap"
                  label={DCOPY.layerLabel}
                  defaultValue={`${map.layer}:${map.abbr}`}
                  submitOnChange
                  // The tracked legislatures, busiest first, so the map opens on one of them (W13).
                  options={[...view.districts]
                    .sort(
                      (a, b) =>
                        b.bill_ids.length - a.bill_ids.length ||
                        mapName(a).localeCompare(mapName(b)),
                    )
                    .map((r) => ({
                      value: `${r.layer}:${r.abbr}`,
                      label: mapName(r),
                      help: DCOPY.layers[r.layer],
                    }))}
                />
                <noscript>
                  <button type="submit" className="btn">
                    Show
                  </button>
                </noscript>
              </Form>
            ) : (
              <p className="note">{mapName(map)}</p>
            )}
          </div>
          {map.bill_ids.length >= MAP_MIN_BILLS ? (
            <WorkspaceDistrictMap
              key={`${map.layer}:${map.abbr}`}
              tilesUrl={tilesUrl}
              layer={map.layer}
              bbox={map.bbox}
              districts={districts}
              billsHref={billsHref}
            />
          ) : (
            <p className="note" data-map-too-few="">
              {DCOPY.tooFew}
            </p>
          )}
          {members.length === 0 ? (
            <p className="empty box mt-4">{DCOPY.empty}</p>
          ) : (
            <PhoneRows show={DASHBOARD_ROWS} total={shown.length} noun="members on this page">
              <div className="box scroll-x mt-4">
                <table className="t" data-ws-districts="">
                  <caption className="sr-only">{DCOPY.table.caption}</caption>
                  <thead>
                    <tr>
                      <th scope="col">{DCOPY.table.district}</th>
                      <th scope="col">{DCOPY.table.member}</th>
                      {ALL_MEASURES.map((k) => (
                        <th key={k} scope="col" className="num">
                          {DCOPY.table[k]}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((m, i) => (
                      <tr key={`${m.districtId}|${m.personId}`} data-district={m.code} {...later(i, DASHBOARD_ROWS)}>
                        <td data-label="">{m.code}</td>
                        <td>
                          <PersonName id={m.personId} name={m.name} party={m.party} />
                        </td>
                        {ALL_MEASURES.map((k) => (
                          <td key={k} className="num">
                            {fig(m, m.districtId, k, m.figures[k].length)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </PhoneRows>
          )}
          {pages > 1 ? (
            <Pager
              summary={`Page ${page} of ${pages}`}
              firstHref={page > 1 ? pageHref(1) : null}
              prevHref={page > 1 ? pageHref(page - 1) : null}
              nextHref={page < pages ? pageHref(page + 1) : null}
            />
          ) : null}
          {map.unlinked_casts > 0 ? (
            <p className="note">{DCOPY.unlinked.replace("{n}", String(map.unlinked_casts))}</p>
          ) : null}
          {map.layer === "congress" ? <p className="note">{DCOPY.senators}</p> : null}
        </>
      )}
    </InsightPanelSection>
  );
}
