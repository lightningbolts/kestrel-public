// Compare bills across legislatures (K-58, decision 0069): 2 to 6 bills side by side, their stored
// summaries, what each does section by section, and the stored AI synthesis of how they differ.
// The page only reads precomputed rows (rules 24 and 25). A signed-in reader may ask for a
// synthesis, which queues a worker job under a per-user daily limit (rule 18); nothing here calls
// a model. Every bill links to its own page.
import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import * as route from "@/lib/route";
import { currentUserId } from "@/lib/workspace-slots/server";
import { requestComparisonAction } from "@/lib/actions/compare";
import { PageShell } from "@/components/PageShell";
import { PersonName } from "@/components/PersonName";
import { SourceLine } from "@/components/SourceLine";
import { StageBar } from "@/components/StageBar";
import { billLabel, MatchedSections, summaryRows, SynthesisBox, TextFallback } from "@/components/Compare";
import {
  compareHref,
  loadCompareBills,
  matchSections,
  MAX_BILLS,
  MIN_BILLS,
  parseBillIds,
  REFUSED_MESSAGES,
  SPONSORS_NAMED,
  staleBills,
  synthesisFor,
  type CompareBill,
} from "@/lib/data/compare";
import { loadBillMachineText } from "@/lib/data/pageLoads";
import { withPublic } from "@/lib/data/public";
import { billVersions, versionText } from "@/lib/data/versions";
import { searchAll } from "@/lib/data/search";
import { MIN_QUERY, normalizeQuery, type SearchItem } from "@/lib/search";
import { formatDate, plural, sharedZone, sponsorRole } from "@/lib/format";

export const dynamic = "force-dynamic";

const DESCRIPTION = "Bills from different legislatures side by side: where each stands, what each does, and how they differ.";

type Query = Record<string, string | string[] | undefined>;

/** The tab title names the bills compared. The read is the page's own cached read. */
export async function generateMetadata({ searchParams }: { searchParams: Promise<Query> }): Promise<Metadata> {
  const bills = await loadCompareBills(parseBillIds((await searchParams).bills));
  const title = bills.length < MIN_BILLS ? "Compare bills" : `Compare ${bills.map(billLabel).join(", ")}`;
  return { title, description: DESCRIPTION };
}

const ASKED: Record<string, string> = {
  queued: "Your comparison is being written and is usually ready within a few minutes. Reload this page to see it.",
  open: "A comparison of these bills is already being written. Reload this page in a few minutes to see it.",
  ...REFUSED_MESSAGES,
};

/**
 * The bill search the page was missing (audit 2026-12-06, finding 19). It is a plain GET form to
 * /compare, so it searches and lists results with scripts off; each result's Add link puts its id
 * in ?bills=. It reads the same bill results as /api/search (lib/data/search searchAll).
 */
function BillSearch({ ids, q, results }: { ids: string[]; q: string; results: SearchItem[] }) {
  const shown = new Set(ids);
  const matches = results.filter((r) => !shown.has(r.id));
  return (
    <div className="compare-search">
      <form action="/compare" method="get" role="search" className="compare-search-form">
        {ids.map((id) => (
          <input key={id} type="hidden" name="bills" value={id} />
        ))}
        <label htmlFor="compare-q">Add bill to compare</label>
        <input id="compare-q" name="q" type="search" defaultValue={q} placeholder="Bill number or words in the title" />
        <button className="btn" type="submit">
          Search
        </button>
      </form>
      {q ? (
        matches.length === 0 ? (
          <p className="note">No bills match &ldquo;{q}&rdquo;.</p>
        ) : (
          <ul className="compare-results">
            {matches.map((r) => (
              <li key={r.id}>
                <Link href={compareHref([...ids, r.id])}>
                  Add {r.number ?? r.title}
                </Link>
                <span className="note">
                  {" "}
                  {[r.title !== r.number ? r.title : null, r.context].filter(Boolean).join(", ")}
                </span>
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  );
}

/** The at-a-glance facts, once for the table and once for a phone's stacked blocks (finding F2). */
function glanceParts(): { label: string; value: (b: CompareBill) => ReactNode }[] {
  return [
    { label: "Legislature", value: (b) => b.jurisdictionName },
    { label: "Session", value: (b) => b.sessionName },
    { label: "Stage", value: (b) => <StageBar stage={b.stage} abbr={b.abbr} /> },
    { label: "Sponsors", value: (b) => <Sponsors bill={b} /> },
    {
      label: "Introduced",
      value: (b) => (b.introducedOn ? <span className="nowrap">{formatDate(b.introducedOn)}</span> : <span className="note">Not recorded</span>),
    },
    {
      label: "Last action",
      value: (b) => (
        <>
          {b.lastActionOn ? formatDate(b.lastActionOn) : <span className="note">None recorded</span>}
          {b.lastAction ? <span className="block note">{b.lastAction}</span> : null}
        </>
      ),
    },
  ];
}

function Sponsors({ bill }: { bill: CompareBill }) {  if (bill.sponsors.length === 0) return <span className="note">None recorded</span>;
  const named = bill.sponsors.slice(0, SPONSORS_NAMED);
  const more = bill.sponsors.length - named.length;
  return (
    <ul className="plain-list">
      {named.map((s, i) => (
        <li key={`${s.personId ?? s.name}-${i}`}>
          <PersonName id={s.personId} name={s.name} party={s.party} district={s.district} />
          {sponsorRole(s.kind) ? <span className="note">, {sponsorRole(s.kind)}</span> : null}
        </li>
      ))}
      {more > 0 ? <li className="note">and {plural(more, "more sponsor")}</li> : null}
    </ul>
  );
}

export default route.public(async function ComparePage({ searchParams }: { searchParams: Promise<Query> }) {
  const query = await searchParams;
  const asked = typeof query.asked === "string" ? ASKED[query.asked] : undefined;
  const ids = parseBillIds(query.bills);
  const q = normalizeQuery(typeof query.q === "string" ? query.q : "");
  const [bills, userId, found] = await Promise.all([
    loadCompareBills(ids),
    currentUserId(),
    q.length >= MIN_QUERY ? withPublic((client) => searchAll(client, q)) : Promise.resolve([]),
  ]);
  const billResults = found.find((g) => g.kind === "bills")?.items ?? [];
  const shownIds = bills.map((b) => b.id);
  const crumbs = (
    <>
      <Link href="/">Kestrel</Link> / <Link href="/bills">Bills</Link> / Compare
    </>
  );

  if (bills.length < MIN_BILLS) {
    return (
      <PageShell crumbs={crumbs} title="Compare bills">
        <div className="bill-area compare-page">
        <p className="empty box">Search for 2 to 6 bills to compare side by side.</p>
        <BillSearch ids={shownIds} q={q} results={billResults} />
        {bills.length === 1 ? (
          <p>
            <Link href={bills[0]!.href}>Back to {billLabel(bills[0]!)}</Link>
          </p>
        ) : null}
        </div>
      </PageShell>
    );
  }

  const [state, machine] = await Promise.all([
    withPublic((client) => synthesisFor(client, shownIds)),
    Promise.all(shownIds.map((id) => loadBillMachineText(id))),
  ]);
  // The bills' one zone when they share it; Washington's when they span zones (decision 0114).
  const timeZone = sharedZone(bills.map((b) => ({ legislature: b.abbr, timeZone: b.timeZone })));
  const rows = matchSections(bills.map((b) => ({ id: b.id, sections: b.detail?.body.sections ?? [] })));
  const parts = summaryRows(bills);
  // Bills to add: the machine-matched bills of any bill here, from legislatures not already here,
  // best match first.
  const inSet = new Set(shownIds);
  const legislatures = new Set(bills.map((b) => b.abbr));
  const candidates = new Map<string, (typeof machine)[number]["related"][number]>();
  for (const m of machine) {
    for (const r of m.related) {
      if (r.policy || inSet.has(r.billId) || legislatures.has(r.abbr)) continue;
      const had = candidates.get(r.billId);
      if (!had || r.similarity > had.similarity) candidates.set(r.billId, r);
    }
  }
  const toAdd = [...candidates.values()].sort((a, b) => b.similarity - a.similarity).slice(0, 10);
  const stale = state.synthesis ? staleBills(state.synthesis, bills) : [];
  const canAsk = bills.every((b) => b.detail || b.plain);
  // Nothing written to compare: show each bill's latest text instead (finding F32).
  const noWritten = !state.synthesis && bills.every((b) => !b.plain && !b.detail);
  const texts = noWritten
    ? await Promise.all(
        bills.map((b) =>
          withPublic(async (client) => {
            const versions = await billVersions({ client }, b.id);
            const latest = [...versions].reverse().find((v) => v.hasText) ?? null;
            if (!latest) return { bill: b, label: null as string | null, text: "", asOf: null as Date | null };
            const body = await versionText({ client }, b.id, latest.id, 1600);
            return {
              bill: b,
              label: latest.label,
              text: body?.sections.map((s) => s.body).join("\n\n") ?? "",
              asOf: latest.readAt ?? null,
            };
          }),
        ),
      )
    : [];

  const askForm = (label: string) => (
    <form action={requestComparisonAction} className="m-0">
      <input type="hidden" name="bills" value={shownIds.join(",")} />
      <button type="submit" className="btn primary">
        {label}
      </button>
    </form>
  );
  const here = compareHref(shownIds);

  return (
    <PageShell
      crumbs={crumbs}
      eyebrow={plural(bills.length, "bill")}
      title="Compare bills"
      meta={bills.map(billLabel).join(", ")}
    >
      <div className="bill-area compare-page">
      <section>
        <h2>At a glance</h2>
        <div className="box scroll-x compare-glance">
          <table className="t">
            <thead>
              <tr>
                <th>
                  <span className="sr-only">Bill</span>
                </th>
                {bills.map((b) => (
                  <th key={b.id}>
                    <Link className="bill-no" href={b.href}>
                      {billLabel(b)}
                    </Link>
                    <span className="block note">{b.title}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {glanceParts().map((part) => (
                <tr key={part.label}>
                  <th scope="row">{part.label}</th>
                  {bills.map((b) => (
                    <td key={b.id}>{part.value(b)}</td>
                  ))}
                </tr>
              ))}
              {bills.length > MIN_BILLS ? (
                <tr>
                  <th scope="row">
                    <span className="sr-only">Remove</span>
                  </th>
                  {bills.map((b) => (
                    <td key={b.id}>
                      <Link href={compareHref(shownIds.filter((x) => x !== b.id))}>Remove {billLabel(b)}</Link>
                    </td>
                  ))}
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
        {/* A phone stacks each bill as its own block, so a two-bill comparison never reads as one
            (finding F2). */}
        <div className="compare-glance-cards">
          {bills.map((b) => (
            <article key={b.id} className="compare-bill-block">
              <h3>
                <Link className="bill-no" href={b.href}>
                  {billLabel(b)}
                </Link>
              </h3>
              <p className="note">{b.title}</p>
              <dl className="facts">
                {glanceParts().map((part) => (
                  <div key={part.label}>
                    <dt>{part.label}</dt>
                    <dd>{part.value(b)}</dd>
                  </div>
                ))}
                {bills.length > MIN_BILLS ? (
                  <div>
                    <dt>
                      <span className="sr-only">Remove</span>
                    </dt>
                    <dd>
                      <Link href={compareHref(shownIds.filter((x) => x !== b.id))}>Remove {billLabel(b)}</Link>
                    </dd>
                  </div>
                ) : null}
              </dl>
            </article>
          ))}
        </div>
        <SourceLine sources={bills.map((b) => ({ adapter: b.adapter, asOf: b.asOf }))} timeZone={timeZone} />
      </section>

      {bills.length < MAX_BILLS ? (
        <section className="section">
          <h2>Add another bill</h2>
          <BillSearch ids={shownIds} q={q} results={billResults} />
        </section>
      ) : null}

      {noWritten ? <TextFallback bills={bills} texts={texts} timeZone={timeZone} /> : null}

      {noWritten ? null : (
      <section className="section" id="synthesis">
        <h2>How they differ</h2>
        {asked ? <p className="box pad m-0" role="status">{asked}</p> : null}
        {state.synthesis ? (
          <SynthesisBox synthesis={state.synthesis} bills={bills} stale={stale} timeZone={timeZone} />
        ) : (
          <div className="box pad box-stack">
            <p className="m-0">No comparison of these bills has been written yet.</p>
            {state.pending ? (
              // The notice above already says a requested comparison is on its way.
              query.asked === "queued" || query.asked === "open" ? null : (
                <p className="note m-0">One is being written now. Reload this page in a few minutes.</p>
              )
            ) : !canAsk ? (
              <p className="note m-0">
                {REFUSED_MESSAGES.summary} Waiting on{" "}
                {bills.filter((b) => !b.detail && !b.plain).map(billLabel).join(", ")}.
              </p>
            ) : userId ? (
              <>
                <p className="note m-0">
                  AI-generated from these bills&apos; summaries, usually ready within a few minutes. Signed-in accounts have a
                  daily limit.
                </p>
                {askForm("Write a comparison")}
              </>
            ) : (
              <p className="note m-0">
                <Link href={`/sign-in?redirect_url=${encodeURIComponent(here)}`}>Sign in</Link> to request an AI-generated
                comparison of these bills.
              </p>
            )}
          </div>
        )}
        {state.synthesis && stale.length > 0 && userId && canAsk && !state.pending ? (
          <p className="row-actions">{askForm("Update comparison")}</p>
        ) : null}
      </section>
      )}

      {noWritten ? null : (
      <section className="section">
        <h2>Summaries</h2>
        <div className="box scroll-x">
          <table className="t">
            <thead>
              <tr>
                <th>
                  <span className="sr-only">Part</span>
                </th>
                {bills.map((b) => (
                  <th key={b.id}>
                    <span className="bill-no">{billLabel(b)}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {parts.map((p) => (
                <tr key={p.label}>
                  <th scope="row">{p.label}</th>
                  {bills.map((b) => (
                    <td key={b.id}>{p.cell(b)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="note">
          <strong>Machine-written.</strong> Based on each bill&apos;s newest summarized version
          {bills.some((b) => b.detail)
            ? ` (${bills.filter((b) => b.detail).map((b) => `${billLabel(b)}: ${b.detail!.versionLabel}`).join("; ")})`
            : ""}. Check the official text before relying on them.
        </p>
        <SourceLine
          sources={[
            ...bills.flatMap((b) => (b.plain ? [{ adapter: "bill-summary", asOf: b.plain.createdAt }] : [])),
            ...bills.flatMap((b) => (b.detail ? [{ adapter: "bill-detail", asOf: b.detail.createdAt }] : [])),
          ]}
          timeZone={timeZone}
        />
      </section>
      )}

      {noWritten ? null : (
      <section className="section">
        <h2>What each bill does, section by section</h2>
        <p className="note">
          Sections from each bill&apos;s detailed summary. Sections that share most of their key words sit on one row; the
          match is by words, not by meaning.
        </p>
        <MatchedSections bills={bills} rows={rows} />
      </section>
      )}

      {bills.length < MAX_BILLS && toAdd.length > 0 ? (
        <section className="section">
          <h2>Add a similar bill</h2>
          <div className="box pad">
            <ul className="m-0">
              {toAdd.map((r) => (
                <li key={r.billId}>
                  <Link href={compareHref([...shownIds, r.billId])}>Add {billLabel(r)}</Link>
                  <span className="note">
                    , {r.jurisdictionName}, {r.sessionName}, {Math.round(r.similarity * 100)}% shared text
                  </span>
                  <span className="block">{r.title}</span>
                </li>
              ))}
            </ul>
          </div>
          <SourceLine
            sources={[
              {
                adapter: "related-bills",
                asOf: toAdd.reduce<Date>((a, r) => (new Date(r.computedAt) > a ? new Date(r.computedAt) : a), new Date(0)),
              },
            ]}
            timeZone={timeZone}
          />
        </section>
      ) : null}
      </div>
    </PageShell>
  );
});
