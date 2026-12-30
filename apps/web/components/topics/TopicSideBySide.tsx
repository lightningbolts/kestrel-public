// Side-by-side states on the workspace topic comparison page (K-951). The chosen legislatures'
// columns load one after another on one public connection, one SQL statement per state, in their
// own Suspense boundary. On a phone the columns stack; nothing scrolls the page sideways.
import Link from "next/link";
import { Suspense, type ReactNode } from "react";
import { MultiMenuSelect } from "@/components/MultiMenuSelect";
import { legislatureName } from "@/lib/congress";
import { formatCount, formatDate } from "@/lib/format";
import { publicConnection, sharedRead } from "@/lib/cache";
import { topicStateSide, type LoadedLegislature, type TopicStateSide } from "@/lib/data/topicCompare";
import { statePanelHref, type TopicAddress } from "@/lib/topics/address";
import { ALL_LEGISLATURES, COPY, NO_HEADINGS, NOT_LOADED, fill } from "@/lib/topics/copy";
import { headingName } from "@/lib/topics/display";
import { timed, topicToday, type ReadResult } from "@/lib/topics/reads";
import { TopicLoading } from "@/components/topics/TopicLoading";
import "./topics.css";

type SideWorkspace = { billBase: string };

function SideForm({ addr, loaded }: { addr: TopicAddress; loaded: LoadedLegislature[] }) {
  const p = new URLSearchParams();
  if (addr.q) p.set("q", addr.q);
  if (addr.years) p.set("years", addr.years);
  if (addr.chamber) p.set("chamber", addr.chamber);
  if (addr.status) p.set("status", addr.status);
  if (addr.sort !== "total") p.set("sort", addr.sort);
  if (addr.state) p.set("state", addr.state);
  const options = [...loaded]
    .sort((a, b) => (a.kind === "federal" ? -1 : b.kind === "federal" ? 1 : a.name.localeCompare(b.name)))
    .map((l) => ({ value: l.abbr, label: legislatureName(l) }));
  return (
    <form method="get" action={addr.base} className="topic-side-form" data-hold-nav="">
      {[...p].map(([k, v]) => (
        <input key={k} type="hidden" name={k} value={v} />
      ))}
      <div className="field">
        <span className="label">States</span>
        <MultiMenuSelect
          name="states"
          label="States"
          anyLabel={ALL_LEGISLATURES}
          many="legislatures"
          options={options}
          values={addr.states}
        />
      </div>
      <button className="btn" type="submit">
        Compare
      </button>
    </form>
  );
}

function countLink(addr: TopicAddress, abbr: string, group: "enacted" | "open" | "ended", n: number) {
  if (n <= 0) return <span>{formatCount(n)}</span>;
  return (
    <Link className="fig" href={statePanelHref(addr, abbr, { group, show: "bills", page: 1 })} prefetch={false}>
      {formatCount(n)}
    </Link>
  );
}

function headingsCell(addr: TopicAddress, data: TopicStateSide) {
  if (data.headings === null) return <span className="muted">{NOT_LOADED}</span>;
  if (!data.headed) return <span className="muted">{NO_HEADINGS}</span>;
  if (data.headings <= 0) return <span>{formatCount(data.headings)}</span>;
  return (
    <Link className="fig" href={statePanelHref(addr, data.abbr, { show: "sections", page: 1 })} prefetch={false}>
      {formatCount(data.headings)}
    </Link>
  );
}

function SideColumn({
  addr,
  data,
  workspace,
}: {
  addr: TopicAddress;
  data: TopicStateSide;
  workspace: SideWorkspace;
}) {
  const filtered = Boolean(addr.years || addr.chamber || addr.status);
  const noBills = data.bills.length === 0;
  const noSections = data.sections.length === 0;
  // The counts above already say 0, so a part with nothing is left out. What must be said is why
  // sections could not match: a code that is not loaded is not a state without law.
  const whyNoSections =
    data.headings === null ? COPY.codes_missing : !data.headed ? COPY.codes_unheaded : null;
  return (
    <article className="topic-side-col" data-side-abbr={data.abbr}>
      <h3>
        <Link href={statePanelHref(addr, data.abbr)} prefetch={false}>
          {data.name}
        </Link>
      </h3>
      <dl className="topic-side-counts">
        <div>
          <dt>{COPY.group_enacted}</dt>
          <dd>{countLink(addr, data.abbr, "enacted", data.enacted)}</dd>
        </div>
        <div>
          <dt>{COPY.group_open}</dt>
          <dd>{countLink(addr, data.abbr, "open", data.open)}</dd>
        </div>
        <div>
          <dt>{COPY.group_ended}</dt>
          <dd>{countLink(addr, data.abbr, "ended", data.ended)}</dd>
        </div>
        <div>
          <dt>{COPY.headings_column}</dt>
          <dd>{headingsCell(addr, data)}</dd>
        </div>
        <div>
          <dt>Latest action</dt>
          <dd>{data.latest ? formatDate(data.latest) : <span className="muted">—</span>}</dd>
        </div>
      </dl>
      {noBills ? (
        filtered ? (
          <p className="note">{COPY.none_in_state_filtered}</p>
        ) : noSections ? (
          <p className="note">{COPY.none_in_state}</p>
        ) : null
      ) : (
        <>
          <h4>{fill(COPY.state_bills_title, { state: data.name })}</h4>
          <ul className="topic-side-list">
            {data.bills.map((b) => (
              <li key={b.id}>
                <Link className="bill-no" href={`${workspace.billBase}/${b.id}`} prefetch={false}>
                  {b.identifier}
                </Link>
                <span className="topic-side-title">{b.title}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {noSections ? (
        whyNoSections ? <p className="note">{fill(whyNoSections, { states: data.name })}</p> : null
      ) : (
        <>
          <h4>{fill(COPY.state_sections_title, { state: data.name })}</h4>
          <ul className="topic-side-list">
            {data.sections.map((s) => (
              <li key={s.id}>
                <Link className="topic-cite" href={s.href} prefetch={false}>
                  {s.cite}
                </Link>
                <span className="topic-heading">{headingName(s.heading)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </article>
  );
}

async function SideColumns({
  addr,
  workspace,
}: {
  addr: TopicAddress;
  workspace: SideWorkspace;
}) {
  const on = publicConnection();
  const filters = {
    ...(addr.years ? { window: addr.years } : {}),
    ...(addr.chamber ? { chamber: addr.chamber } : {}),
    ...(addr.status ? { status: addr.status } : {}),
  };
  const day = topicToday();
  const results: (ReadResult<TopicStateSide | null> | null)[] = [];
  try {
    for (const abbr of addr.states) {
      const res = await timed(
        sharedRead(
          [
            "topic-side",
            abbr,
            addr.active.bills,
            addr.active.headings,
            filters.window ?? "",
            filters.chamber ?? "",
            filters.status ?? "",
            day,
          ],
          (client) =>
            topicStateSide(client, {
              q: addr.active.bills,
              headingsQuery: addr.active.headings,
              abbr,
              filters,
              today: day,
            }),
          { on },
        ),
      );
      results.push(res);
    }
  } finally {
    await on.close();
  }
  if (results.some((r) => r?.kind === "timeout")) {
    return (
      <p className="empty box" role="status">
        {COPY.timeout}
      </p>
    );
  }
  const columns = results
    .map((r) => (r?.kind === "ok" ? r.value : null))
    .filter((v): v is TopicStateSide => v !== null);
  if (columns.length === 0) {
    return (
      <p className="empty box" role="status">
        {COPY.timeout}
      </p>
    );
  }
  return (
    <div className="topic-side-grid">
      {columns.map((c) => (
        <SideColumn key={c.abbr} addr={addr} data={c} workspace={workspace} />
      ))}
    </div>
  );
}

export function TopicSideBySide({
  addr,
  loaded,
  workspace,
  sources,
}: {
  addr: TopicAddress;
  loaded: LoadedLegislature[];
  workspace: SideWorkspace;
  /** The as-of line and sources of the figures. */
  sources: ReactNode;
}) {
  return (
    <section className="section panel topic-side" data-topic-side="">
      <div className="section-head k-head">
        <h2>{COPY.ws_side_title}</h2>
      </div>
      <p className="note">{COPY.ws_side_help}</p>
      <SideForm addr={addr} loaded={loaded} />
      {addr.states.length >= 2 ? (
        <>
          <Suspense fallback={<TopicLoading />}>
            <SideColumns addr={addr} workspace={workspace} />
          </Suspense>
          {sources}
        </>
      ) : null}
    </section>
  );
}
